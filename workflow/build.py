"""Godot export and stack-selected Web builds."""
import os
from pathlib import Path
import re
import shutil
import sys
from subprocess import run, TimeoutExpired

from common import (Failure, clean_terminal, contained, document, require_file, sanitize, tool_env, tree_hashes,
                    write_json)
from contracts import delivery_files, text_fields
from models import configured_models
from repository_input import REPO_INPUT

IMPLEMENTATION = "design/implementation.json"
BUILD_HANDOFF = "development/handoff.json"
GODOT_ERRORS = re.compile(r"(?m)^[ \t]*(?:SCRIPT ERROR|ERROR):[ \t]*(.+)$")


def validate_implementation(root):
    plan = document(root, IMPLEMENTATION)
    text_fields(plan, ("source_stack", "target_stack", "reason"), "技术栈方案")
    sources = plan.get("source_evidence")
    indexed = {item["path"] for item in document(root, REPO_INPUT)["files"]}
    if (not isinstance(sources, list) or not sources
            or any(not isinstance(path, str) or path not in indexed for path in sources)):
        raise Failure("invalid_artifact", "技术栈方案须引用仓库快照索引中的原路径")
    return plan


def web_build_plan(root):
    plan = validate_implementation(root)
    handoff = document(root, BUILD_HANDOFF)
    build = handoff.get("build")
    if handoff.get("status") != "ready" or handoff.get("stack") != plan["target_stack"] or not isinstance(build, dict):
        raise Failure("invalid_artifact", "开发交接须写明策划选定的技术栈及 Web 构建方式")
    mode = build.get("mode")
    if mode == "static":
        directory = build.get("directory")
        if not isinstance(directory, str) or not directory.strip():
            raise Failure("invalid_artifact", "静态构建须指定相对 game/ 的发布目录")
        require_file(root / "game", Path(directory) / "index.html")
    elif mode == "command":
        commands = build.get("commands")
        if (not isinstance(commands, list) or not commands
                or any(not isinstance(argv, list) or not argv or not all(
                    isinstance(arg, str) and arg.strip() and "\0" not in arg for arg in argv)
                    for argv in commands)):
            raise Failure("invalid_artifact", "命令构建须提供非空 argv 数组列表")
    elif mode != "godot":
        raise Failure("invalid_artifact", "Web 构建方式须为 static、command 或 godot")
    return build


def build_repository_web(root, config, tools, report_path):
    build = web_build_plan(root)
    if build["mode"] == "godot":
        checks = config.get("build_tools", {})
        if tools.get("godot") and checks.get("web_template"):
            export_web(root, tools["godot"], config, report_path)
            return
        write_json(report_path, {"source": "godot_cli", "status": "failed",
                                 "reason": "本轮选用 Godot，缺少可用引擎或匹配的 Web 模板"})
        raise Failure("build_failed", "本轮选用 Godot，缺少可用引擎或匹配的 Web 模板")

    web = root / "web"
    game = root / "game"
    output = {"source": "repository_web_build", "mode": build["mode"], "commands": [], "status": "failed"}
    try:
        web.mkdir(exist_ok=False)
        if build["mode"] == "static":
            source = contained(game, build["directory"])
            for path, relative in delivery_files(game, [source.relative_to(game).as_posix()]):
                destination = web / relative.relative_to(source.relative_to(game))
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        else:
            env = tool_env()
            for profile in configured_models(config).profiles.values():
                env.pop(profile.get("key_env") or "", None)
            env["GAME_WORKFLOW_WEB_OUTPUT"] = str(web)
            runtimes = {"python": sys.executable, "node": tools.get("node")}
            for argv in build["commands"]:
                args = [runtimes.get(argv[0]) or argv[0], *argv[1:]]
                record = {"argv": argv}
                output["commands"].append(record)
                result = run(args, cwd=game, env=env, capture_output=True, encoding="utf-8",
                             errors="replace", timeout=config["build_timeout"])
                record.update(exit_code=result.returncode, output=(result.stdout + result.stderr)[-20000:])
                if result.returncode:
                    raise Failure("build_failed", "Web 构建命令失败，详见本轮构建报告")
        require_file(web, "index.html")
        tree_hashes(web)
        output["status"] = "passed"
    except (OSError, ValueError, TimeoutExpired, Failure) as error:
        reason = str(error) if isinstance(error, Failure) else {
            TimeoutExpired: "Web 构建超时",
            FileNotFoundError: "找不到本轮 Web 构建工具或文件",
        }.get(type(error), "Web 构建无法完成，请检查构建命令与输出目录")
        output["reason"] = reason
        raise Failure("build_failed", reason) from error
    finally:
        write_json(report_path, sanitize(output, configured_models(config).secrets()))


def template_status(config, version):
    custom = config["web_template"]
    if custom:
        return Path(custom).is_file()
    if not version:
        return False
    template_version = re.match(r"\d+\.\d+(?:\.\d+)?\.[^.]+", version)
    appdata = os.environ.get("APPDATA")
    return bool(appdata and template_version and (Path(appdata) / "Godot/export_templates" /
                template_version[0] / "web_nothreads_release.zip").is_file())


def read_settings(path, sections):
    # Godot config files contain Variant values, including multiline input maps.
    # Check only the scalar settings used by this gate. Godot parses the full file on import.
    values = {name: {} for name in sections}
    section = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        header = re.fullmatch(r"\[([A-Za-z0-9_.-]+)\]", line)
        if header:
            section = header[1]
            continue
        key, equal, value = line.partition("=")
        key = key.strip()
        if equal and key in sections.get(section, ()):
            if key in values[section]:
                raise Failure("invalid_artifact", f"{path.name} 重复定义了 {section}/{key}")
            values[section][key] = value.strip()
    return values


def validate_game(root):
    project = read_settings(require_file(root, "game/project.godot"), {
        "rendering": ("renderer/rendering_method",), "application": ("run/main_scene",),
    })
    preset = read_settings(require_file(root, "game/export_presets.cfg"), {
        "preset.0": ("name", "platform"),
        "preset.0.options": ("variant/thread_support", "variant/extensions_support"),
    })
    if project["rendering"].get("renderer/rendering_method") != '"gl_compatibility"':
        raise Failure("invalid_artifact", "Godot 渲染器须使用 Compatibility")
    scene = project["application"].get("run/main_scene", "").strip('"')
    if not scene.startswith("res://"):
        raise Failure("invalid_artifact", "入口场景须使用 res:// 相对工程路径")
    require_file(root / "game", scene.removeprefix("res://"))
    if (preset["preset.0"].get("name") != '"Web"' or preset["preset.0"].get("platform") != '"Web"'
            or preset["preset.0.options"].get("variant/thread_support") != "false"
            or preset["preset.0.options"].get("variant/extensions_support") != "false"):
        raise Failure("invalid_artifact", "须提供名为 Web 的单线程、无扩展导出预设")


def pending_project_font(log, game):
    errors = GODOT_ERRORS.findall(log)
    if len(errors) != 2:
        return False
    for message in errors:
        if match := re.fullmatch(r"Error loading custom project font 'res://([^']+)'", message):
            relative = match[1]
            if Path(relative).suffix.lower() not in {".otf", ".ttf", ".ttc", ".otc", ".woff", ".woff2"}:
                return False
            missing_loader = f"No loader found for resource: res://{relative} (expected type: unknown)"
            return missing_loader in errors and contained(game, relative).is_file()
    return False


def execute_godot(command, root, output, timeout):
    record = {"argv": command}
    output["commands"].append(record)
    result = run(command, cwd=root, env=tool_env(), capture_output=True, encoding="utf-8",
                 errors="replace", timeout=timeout)
    log = clean_terminal(result.stdout + result.stderr)
    record.update(exit_code=result.returncode, output=log[-20000:])
    return result.returncode, log


def export_web(root, godot, config, report_path):
    validate_game(root)
    web = root / "web"
    web.mkdir(exist_ok=False)
    game = root / "game"
    preset = game / "export_presets.cfg"
    original = preset.read_bytes()
    base = [godot, "--headless", "--path", str(game)]
    commands = [
        [*base, "--log-file", str(report_path.with_name("import.log")), "--import"],
        [*base, "--log-file", str(report_path.with_name("export.log")), "--export-release", "Web",
         str(web / "index.html")],
    ]
    report_path.parent.mkdir(parents=True, exist_ok=True)
    output = {"source": "godot_cli", "commands": [], "status": "failed"}
    try:
        if config["web_template"]:
            from json import dumps
            text = original.decode("utf-8-sig")
            template = dumps(Path(config["web_template"]).resolve().as_posix(), ensure_ascii=False)
            if re.search(r"(?m)^custom_template/release\s*=", text):
                text = re.sub(r"(?m)^custom_template/release\s*=.*$", lambda _: f"custom_template/release={template}", text)
            else:
                text = text.replace("[preset.0.options]", f"[preset.0.options]\ncustom_template/release={template}", 1)
            preset.write_text(text, encoding="utf-8")
        for command in commands:
            status, log = execute_godot(command, root, output, config["build_timeout"])
            if command is commands[0] and status == 0 and pending_project_font(log, game):
                output["commands"][-1]["note"] = "项目字体在初次导入前尚未注册，重新核对导入结果"
                check = [*base, "--log-file", str(report_path.with_name("import-verify.log")), "--import"]
                status, log = execute_godot(check, root, output, config["build_timeout"])
            if status or GODOT_ERRORS.search(log):
                raise Failure("build_failed", "Godot 命令失败，详见本轮构建报告")
        for filename in ("index.html", "index.js", "index.pck", "index.wasm"):
            require_file(web, filename)
        output["status"] = "passed"
    except TimeoutExpired as error:
        raise Failure("build_failed", "Godot 构建超时") from error
    finally:
        if config["web_template"]:
            preset.write_bytes(original)
        write_json(report_path, sanitize(output))
