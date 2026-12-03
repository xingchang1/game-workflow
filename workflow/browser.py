"""Validate, serve, and run a Godot Web browser test plan."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from subprocess import run, TimeoutExpired
from threading import Thread

from common import ID, Failure, document, executable, load_config, sanitize, tool_env, write_json
from ui_text import inspect_cases, validate_ui_text

CASES = ("load", "input", "win", "lose", "restart")
CHOICES = ("choice_a", "choice_b")
ACTIONS = {"press", "hold", "click"}
KEY = re.compile(r"[A-Za-z0-9 +_-]{1,40}")
DEFAULT_VIEWPORT = {"width": 960, "height": 640}


def validate_cases(cases, required, *, distinct_states=True):
    if (not isinstance(cases, list) or len(cases) != len(required)
            or [c.get("id") for c in cases if isinstance(c, dict)] != list(required)):
        raise Failure("invalid_artifact", "浏览器计划缺少必需用例或顺序错误")
    for case in cases:
        expected = case.get("expected")
        steps = case.get("steps")
        if not isinstance(expected, str) or not expected.strip() or not isinstance(steps, list):
            raise Failure("invalid_artifact", "浏览器用例须有非空状态和步骤列表")
        if len(steps) > 80 or (case["id"] != "load" and not steps):
            raise Failure("invalid_artifact", "浏览器操作步骤数量无效")
        for step in steps:
            if not isinstance(step, dict) or step.get("action") not in ACTIONS:
                raise Failure("invalid_artifact", "未知浏览器操作")
            if step["action"] != "click" and (
                    not isinstance(step.get("key"), str) or not KEY.fullmatch(step["key"])):
                raise Failure("invalid_artifact", "浏览器按键无效")
            if step["action"] == "hold" and (
                    type(step.get("ms")) is not int or not 1 <= step["ms"] <= 10000):
                raise Failure("invalid_artifact", "按住时长须为 1 到 10000 毫秒")
            if step["action"] == "click" and not all(
                    type(step.get(axis)) in (int, float) and 0 <= step[axis] <= 4096 for axis in ("x", "y")):
                raise Failure("invalid_artifact", "鼠标坐标须在画布范围内")
    states = [case["expected"] for case in cases]
    if distinct_states and len(states) != len(set(states)):
        raise Failure("invalid_artifact", "各阶段须有可区分的状态")


def validate_plan(plan, required=CASES, require_comparison=False, *, distinct_states=True):
    cases = plan.get("cases")
    validate_cases(cases, required, distinct_states=distinct_states)
    comparison = plan.get("comparison")
    if comparison is None and not require_comparison:
        return cases
    if not isinstance(comparison, dict) or not isinstance(comparison.get("scenario"), str) or not comparison["scenario"].strip():
        raise Failure("invalid_artifact", "浏览器计划缺少代表性选择局面")
    setup = comparison.get("setup")
    if not isinstance(setup, dict):
        raise Failure("invalid_artifact", "比较分支缺少共同准备步骤和起始状态")
    validate_cases([{**setup, "id": "load"}], ("load",))
    choices = comparison.get("choices")
    validate_cases(choices, CHOICES)
    if choices[0]["steps"] == choices[1]["steps"] or any(choice["expected"] == setup["expected"] for choice in choices):
        raise Failure("invalid_artifact", "两种选择须有不同的操作与可观察后果")
    if not setup["steps"] and setup["expected"] != cases[0]["expected"]:
        raise Failure("invalid_artifact", "空准备步骤须使用加载状态")
    return [*cases, *({**choice, "setup": setup, "scenario": comparison["scenario"]} for choice in choices)]


def validate_repository_plan(plan, *, distinct_states=True):
    if plan.get("surface", "page") not in ("page", "canvas"):
        raise Failure("invalid_artifact", "浏览器操作面须为 page 或 canvas")
    cases = plan.get("cases")
    ids = [case.get("id") for case in cases if isinstance(case, dict)] if isinstance(cases, list) else []
    if (ids[:2] != ["load", "input"] or len(ids) > 24
            or any(not isinstance(name, str) or not ID.fullmatch(name) or name in CHOICES for name in ids)
            or len(ids) != len(set(ids))):
        raise Failure("invalid_artifact", "仓库复建验收以 load、input 起步，后续使用唯一的可验证用例 ID")
    return validate_plan(plan, ids, distinct_states=distinct_states)


def validate_godot_plan(plan, *, require_framing=False, require_ui_text=False):
    cases = validate_repository_plan({"surface": plan.get("surface"), "cases": plan.get("cases")},
                                     distinct_states=False)
    if plan.get("surface") != "canvas" or len(cases) > 6:
        raise Failure("invalid_artifact", "Godot 测试使用 canvas，保留 2–6 项核心用例")
    godot_viewport(plan)
    has_framing = False
    for case in cases:
        checks = case.get("framing", [])
        if not isinstance(checks, list):
            raise Failure("invalid_artifact", f"{case['id']} 的 framing 须为列表")
        for check in checks:
            if (not isinstance(check, dict) or not isinstance(check.get("id"), str)
                    or not ID.fullmatch(check["id"])
                    or not frame_numbers(check.get("area"), 4)
                    or not frame_numbers(check.get("max_size"), 2)):
                raise Failure("invalid_artifact", f"{case['id']} 的画面检查须给出 id、area 和 max_size")
        has_framing |= bool(checks)
    exemption = plan.get("framing_not_applicable")
    if require_framing and not has_framing and (not isinstance(exemption, str) or not exemption.strip()):
        raise Failure("invalid_artifact", "缺少画面验收，须提供 framing 或填写 framing_not_applicable")
    validate_ui_text(plan.get("ui_text"), cases, required=require_ui_text)
    return cases


def frame_numbers(values, count):
    return (isinstance(values, list) and len(values) == count
            and all(type(value) in (int, float) and 0 <= value <= 4096 for value in values)
            and all(value > 0 for value in values[-2:]))


def godot_viewport(plan):
    viewport = plan.get("viewport", DEFAULT_VIEWPORT)
    if not isinstance(viewport, dict) or any(type(viewport.get(axis)) is not int or
                                             not 1 <= viewport[axis] <= 4096 for axis in DEFAULT_VIEWPORT):
        raise Failure("invalid_artifact", "浏览器视口的 width 和 height 须为 1 到 4096 的整数")
    return {axis: viewport[axis] for axis in DEFAULT_VIEWPORT}


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def worker_command(config):
    return [executable(config["node"], "node"), str(Path(__file__).with_name("browser_worker.mjs"))]


def worker(config, timeout, **parameters):
    command = worker_command(config)
    if not command[0] or not Path(config["playwright"]).is_dir():
        return {"status": "not_run", "error": "未找到 Node.js 或 Playwright npm 包"}
    env = tool_env()
    env["PLAYWRIGHT_BROWSERS_PATH"] = config["browser_cache"]
    parameters.update(playwright=config["playwright"], executable=config["browser_executable"])
    try:
        result = run(command, input=json.dumps(parameters, ensure_ascii=False), env=env,
                     capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            return {"status": "failed", "error": result.stderr[-4000:]}
        return json.loads(result.stdout)
    except (OSError, ValueError, TimeoutExpired) as error:
        return {"status": "failed", "error": str(error)}


def run_browser(web, plan, out, config, fixture=False, repository=False, *, progress=None, sprites=None):
    godot_run = repository and config.get("godot_pipeline")
    viewport = None
    if godot_run:
        cases = validate_godot_plan(plan)
        viewport = godot_viewport(plan)
    elif repository:
        cases = validate_repository_plan(plan)
    else:
        cases = validate_plan(plan, ("load", "input") if fixture else CASES)
    if progress:
        progress("Chromium 执行核心路径 · " + "、".join(case["id"] for case in cases))
    out.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(web)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        report = worker(config, config["stage_timeout"],
                        origin=f"http://127.0.0.1:{server.server_port}", cases=cases, out=str(out),
                        surface=plan.get("surface", "page") if repository else "canvas",
                        viewport=viewport, actionable_errors=bool(godot_run), check_framing=bool(godot_run),
                        sprites=sprites)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    report.update(source="playwright_real_browser", scope="research_fixture" if fixture else "production")
    if viewport:
        report["viewport"] = viewport
    results = report.setdefault("cases", [])
    completed = {case["id"] for case in results}
    for case in cases:
        if case["id"] not in completed:
            results.append({**case, "status": "not_run", "reason": "浏览器未执行到此用例"})
    if godot_run:
        checks = validate_ui_text(plan.get("ui_text"), cases)
        if checks:
            if progress:
                progress("本地 OCR 核对 Web 截图中文 · " + "、".join(checks))
            inspect_cases(report, out, checks)
    write_json(out / "browser.json", sanitize(report))
    if progress:
        labels = {"passed": "通过", "failed": "失败", "not_run": "未执行"}
        for case in results:
            progress(f"Chromium {case['id']} · {labels.get(case['status'], case['status'])}"
                     f" · 预期 {case['expected']}，实际 {case.get('actual') or '无'}")
            for sprite in case.get("sprite_results", ()):
                progress(f"主体 {sprite['id']} · {sprite['pose']} · {labels[sprite['status']]}")
            if proof := case.get("ui_text_result"):
                progress(f"Web 中文 {case['id']} · {labels[proof['status']]} · " + "、".join(proof["expected"]))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    parser.add_argument("--web", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--repository", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new directory")
    report = run_browser(args.web.resolve(), document(args.plan.parent, args.plan.name), args.out.resolve(),
                         load_config(args.config), args.fixture, args.repository)
    print(report["status"])
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
