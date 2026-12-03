"""Ordered, file-based production and research entry point."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
from subprocess import run as spawn, TimeoutExpired
import sys
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from browser import run_browser, validate_godot_plan, validate_plan, validate_repository_plan, worker_command
from build import IMPLEMENTATION, build_repository_web, export_web, validate_game, validate_implementation, web_build_plan
from capture import Capture, audit, mitmdump_command
from claude_runner import Claude
from common import (Failure, ID, ROOT, TRANSIENT_UPSTREAM_STATUSES, contained, document, exclusive_lock, load_config,
                    read_json, require_file, sanitize, sha256, tool_env, tree_hashes, write_json)
from contracts import (ASSET_BRIEF, package, priority_assets, review_fields, validate_asset_brief, validate_assets,
                       validate_code, validate_review)
from image_assets import prepare_priority_images
from models import ROLES, api_key, configured_models, load_models
from preflight import probe
from reference_input import REFERENCE_INPUT, prepare_reference
from repository_input import (OWN_REPO_MODE, REPO_INPUT, REPO_REQUEST, SOURCE_SPEC,
                              prepare_repository, validate_source_directory)

FIXTURES = ROOT / "tests/fixtures"
DESIGN = ("design/prd.md", "design/gdd.md", "design/acceptance.md", "design/browser_plan.json")
ASSETS = ("design/art_direction.md", "assets/asset_manifest.json")
DESIGN_BRIEFS = (ASSET_BRIEF, "design/audio.md", "design/reference_notes.md")
OPUS_REPLY = "GW-OPUS-OK"
OPUS_PROMPT = f"只回复 {OPUS_REPLY}"
HANDOFF = "development/handoff.json"
CODE = "development/code_sources.json"
DEVELOP = ("game/project.godot", "game/export_presets.cfg", "README.md", CODE)
REVIEW = "qa/review.json"
GAME_SCOPES = {"production", "research_sample"}
PROGRESS_INTERVAL = 30
GAME_MILESTONES = ("design", "art", "develop", "build", "qa", "trace", "package")
STAGE_LABELS = dict(zip(GAME_MILESTONES, ("策划", "素材", "开发", "Web 构建", "QA 复核", "轨迹核验", "出包")))
STAGE_LABELS.update(browser="浏览器测试", repair="开发修复", code="代码参考", git="Git 交付")
STAGE_LABELS["seedream"] = "Seedream 素材生成"
SEEDREAM_INDEX = "assets/seedream/index.json"
INTERRUPTED_TRACE_ISSUES = {"unpaired_tool_use_or_result", "missing_message_stop", "incomplete_content_block",
                            "missing_response_body_or_sse", "wrong_or_missing_response_model",
                            "no_successful_response"}
PROMPT = (
    "你正在执行运行编号 {run_id} 的 {stage} 阶段，当前目录是 {work_dir}。\n"
    "根据原始需求、本阶段 Skill 和上游交付物完成当前工作。以 PRD 的玩家体验与素材需求为依据，"
    "交付下一环节可直接使用的产物。工作集中在当前最影响游戏质量的问题，"
    "写清交付了什么、实际验证了什么，以及还需要补什么。"
    "试玩发现的问题按证据交回策划、美术或开发，修完后复测。阶段间通过当轮文件交接。\n"
    "读取 {input_files}。本阶段 Skill 为 {skill}。交付至 {output_files}。"
    "使用本轮文件和可复现证据。从运行目录根写交付文件。"
    "workflow/、.claude/ 和 references/ 是冻结的只读输入。出包、状态校验和重试由调度负责。"
)


def trace_matches_attempts(trace, completed, interrupted, paused=()):
    reported = trace.get("sessions", {})
    found = set(reported)
    paused = set(paused)
    retained = interrupted | paused
    return (trace.get("redaction") in {"applied", "not_exported"}
            and not (set(trace["issues"]) - {"session_or_tool_verification_pending"})
            and completed == found - retained and paused <= found
            and all(not reported[name]["issues"] for name in completed)
            and all(set(reported[name]["issues"]) <= INTERRUPTED_TRACE_ISSUES for name in found & retained))


def retained_attempt(stage):
    return any(stage.get(field) for field in ("retained_timeout", "retained_gateway_failure", "retained_art_restart",
                                              "retained_capture_failure"))


def gateway_failure(flow, stage):
    if stage.get("error_code") == "upstream_unavailable":
        return True
    name = stage.get("stage", "")
    if stage.get("error_code") != "claude_failed" or not ID.fullmatch(name):
        return False
    path = contained(flow.root, f"local_cli/{name}.json")
    if not path.is_file():
        return False
    cli = read_json(path)
    events = cli.get("events", [])
    final = next((event for event in reversed(events) if event.get("type") == "result"), {})
    assistant = next((event for event in reversed(events) if event.get("type") == "assistant"), {})
    if cli.get("session") != name or (cli.get("exit_code", 0) == 0 and not final.get("is_error")):
        return False
    if assistant.get("error") == "rate_limit":
        return True
    message = re.match(r"\s*API Error:\s*(\d{3})\b", str(final.get("result", "")))
    return (assistant.get("error") == "server_error" and message is not None
            and int(message[1]) in TRANSIENT_UPSTREAM_STATUSES)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Workflow:
    def __init__(self, config, scope, request, feedback=(), run_id=None, repository_mode=None):
        self.config = config
        self.id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:10]
        if not ID.fullmatch(self.id):
            raise Failure("invalid_run_id", "run_id 格式无效")
        if not request.strip() or len(feedback) > 2 or any(not entry.strip() for entry in feedback):
            raise Failure("invalid_request", "需要一条原始需求，最多可附两条非空人工反馈")
        self.root = Path(config["runs_dir"]).resolve() / self.id
        self.root.mkdir(parents=True, exist_ok=False)
        self.manifest = {
            "schema_version": 1, "run_id": self.id, "scope": scope, "started_at": now(),
            "workflow_version": 4 if repository_mode else 3 if scope in GAME_SCOPES else 1,
            "status": "running", "request_model": None,
            "human_input_count": 1 + len(feedback),
            "human_inputs": [{"path": "request.txt", "source": "human" if scope in GAME_SCOPES else "research_fixture"}],
            "stages": [], "qa_status": "not_run",
            "trace_status": "pending_verification" if scope != "research_fixture" else "not_applicable",
        }
        if repository_mode:
            self.manifest["input_mode"] = repository_mode
            self.manifest["human_inputs"][0]["source"] = "repository_path"
        (self.root / "request.txt").write_text(request + "\n", encoding="utf-8")
        for index, entry in enumerate(feedback, 1):
            path = f"feedback/{index:02}.txt"
            (self.root / path).parent.mkdir(exist_ok=True)
            (self.root / path).write_text(entry + "\n", encoding="utf-8")
            self.manifest["human_inputs"].append({"path": path, "source": "human"})
        self.feedback = tuple(entry["path"] for entry in self.manifest["human_inputs"][1:])
        self.flush()
        self.backend = None

    def flush(self):
        write_json(self.root / "run_manifest.json", sanitize(self.manifest))

    @property
    def repository(self):
        return self.manifest.get("input_mode") == OWN_REPO_MODE

    @property
    def stack_selected(self):
        return self.repository and self.manifest["workflow_version"] >= 4

    @property
    def development_files(self):
        return (HANDOFF, "README.md", CODE) if self.stack_selected else DEVELOP

    def freeze(self, repository=None, *, reference_index=None):
        for folder in (".claude/agents", ".claude/skills", "references"):
            shutil.copytree(ROOT / folder, self.root / folder, dirs_exist_ok=reference_index is not None)
        (self.root / "workflow").mkdir(exist_ok=reference_index is not None)
        sources = ROOT / "workflow"
        for path in (*sorted(sources.glob("*.py")), *sorted(sources.glob("*.mjs")), sources / "config.example.json"):
            shutil.copy2(path, self.root / "workflow" / path.name)
        example = read_json(sources / "models.example.json")
        for profile in example["profiles"].values():
            profile["key"] = ""
        write_json(self.root / "workflow/models.example.json", example)
        files = {}
        folders = [".claude", "references", "workflow"]
        if self.repository:
            if reference_index is None:
                self.manifest["source_repository"] = prepare_repository(self.root, repository)
            else:
                index = contained(self.root, REPO_INPUT)
                index.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(reference_index, index)
            folders.append("reference_input")
        elif self.manifest["workflow_version"] >= 3:
            prepare_reference(self.root, self.config["thunderfall_reference"])
            folders.append("reference_input")
        for folder in folders:
            for path in sorted((self.root / folder).rglob("*")):
                if path.is_file():
                    files[path.relative_to(self.root).as_posix()] = sha256(path)
        self.manifest["frozen"] = {"sha256": files}
        self.flush()

    def check_frozen(self):
        frozen = self.manifest["frozen"]["sha256"]
        actual = {
            f"{folder}/{name}": digest
            for folder in {".claude", "references", "workflow", "reference_input"}
            for name, digest in tree_hashes(self.root / folder).items()
            if not (Path(name).suffix == ".pyc" and "__pycache__" in Path(name).parts)
        }
        stack_hash = self.manifest.get("implementation_sha256")
        if stack_hash and sha256(require_file(self.root, IMPLEMENTATION)) != stack_hash:
            raise Failure("frozen_files_changed", "本轮选定的技术栈方案发生变化")
        if actual != frozen:
            changed = sorted(name for name in actual.keys() | frozen.keys() if actual.get(name) != frozen.get(name))
            raise Failure("frozen_files_changed",
                          f"冻结的工作流文件发生变化（{len(changed)} 项）" + "、".join(changed[:5]))

    def progress(self, message):
        if self.manifest["scope"] not in GAME_SCOPES:
            return
        completed = {stage["stage"].split("-", 1)[0] for stage in self.manifest["stages"]
                     if stage["status"] == "passed" and not retained_attempt(stage)}
        if not self.manifest.get("development_ready"):
            completed.discard("develop")
        if not (self.root / "web/index.html").is_file():
            completed.discard("build")
        completed.discard("qa")
        if self.manifest["qa_status"] == "passed":
            completed.add("qa")
        if self.manifest["trace_status"] == "verified":
            completed.add("trace")
        if not self.manifest.get("release"):
            completed.discard("package")
        milestones = (*GAME_MILESTONES, "git") if self.manifest["workflow_version"] >= 5 else GAME_MILESTONES
        total = len(milestones)
        count = next((i for i, phase in enumerate(milestones) if phase not in completed), total)
        bar = "=" * count + "-" * (total - count)
        print(f"[{bar}] {count}/{total} {self.id} {message}", flush=True)

    @contextmanager
    def progress_while(self, label):
        if self.manifest["scope"] not in GAME_SCOPES:
            yield
            return
        stop = Event()
        started = monotonic()

        def update():
            while not stop.wait(PROGRESS_INTERVAL):
                self.progress(f"{label} 进行中 · {monotonic() - started:.0f}s")

        thread = Thread(target=update, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def step(self, name, source, inputs, outputs, command, operation, **metadata):
        entry = {"stage": name, "source": source, "inputs": list(inputs), "outputs": list(outputs),
                 "command": command, "cwd": ".", "started_at": now(), "status": "running", **metadata}
        if command and isinstance(command[0], str) and Path(command[0]).is_absolute():
            entry["command"] = [Path(command[0]).name, *command[1:]]
        self.manifest["stages"].append(entry)
        self.flush()
        label = STAGE_LABELS.get(name.split("-", 1)[0], name)
        self.progress(f"开始 {label} ({name})")
        start = monotonic()
        try:
            entry["input_sha256"] = {name: sha256(require_file(self.root, name)) for name in inputs}
            with self.progress_while(f"{label} ({name})"):
                result = operation()
            entry["output_sha256"] = {name: sha256(require_file(self.root, name)) for name in entry["outputs"]}
            entry["status"] = "passed"
            return result
        except Failure as error:
            entry.update(status="failed", error_code=error.code, diagnostic=str(error))
            raise
        except BaseException as error:
            entry.update(status="failed", error_code=type(error).__name__)
            raise
        finally:
            entry["seconds"] = round(monotonic() - start, 3)
            self.flush()
            elapsed = f"{entry['seconds']:.1f}s"
            if entry["status"] == "passed":
                self.progress(f"{label} ({name}) 已返回 · {elapsed}")
            else:
                self.progress(f"{label} ({name}) 未通过 · {entry.get('error_code', 'unknown')} · {elapsed}")

    def agent(self, phase, inputs, outputs, validator=None, iteration=None, extra="", handoff_only=False):
        logical_stage = phase if iteration is None else f"{phase}-{iteration:02d}"
        retryable = {"stage_timeout"}
        if self.config.get("godot_pipeline"):
            retryable.update({"invalid_artifact", "missing_artifact", "upstream_unavailable",
                              "trace_pending", "process_interrupted"})
        continuing = any(entry["stage"].partition("-resume-")[0] == logical_stage
                         and (entry.get("error_code") in retryable or entry.get("retained_gateway_failure"))
                         for entry in self.manifest["stages"])
        retries = self.config["max_idle_retries"] if self.manifest["scope"] in GAME_SCOPES else 0
        for retry in range(retries + 1):
            promised = outputs
            preserved = {}
            note = extra
            if continuing:
                note += ("\n接续本轮已有工作。核对所有已有文件，只补缺失或校验失败的交付。"
                         "美术继续使用已取得的素材，开发沿用已存在的工程。")
                if logical_stage == "design":
                    preserved = self.valid_design_files(outputs)
                    promised = tuple(path for path in outputs if path not in preserved)
                    note += ("\n已有的有效策划文件只读并保留原文。"
                             "只生成本次交付列表中的文件。交付列表为空时读取现有文件并回复核验结果。")
            try:
                self.agent_attempt(phase, inputs, promised, validator, iteration, note, handoff_only, preserved)
                return
            except Failure as error:
                if error.code != "stage_timeout" or retry == retries:
                    raise
                self.manifest["stages"][-1]["retained_timeout"] = True
                self.flush()
                continuing = True
                self.progress(f"{logical_stage} 无活动超时，从本轮已有文件重试 {retry + 1}/{retries}")

    def agent_attempt(self, phase, inputs, outputs, validator, iteration, extra, handoff_only, preserved):
        documents_only = self.repository and (phase != "design" or iteration is not None)
        session = phase if iteration is None else f"{phase}-{iteration:02d}"
        previous = {stage["stage"] for stage in self.manifest["stages"]}
        if session in previous:
            prefix = session
            retry = 1
            while (session := f"{prefix}-resume-{retry:02d}") in previous:
                retry += 1
            if not (phase == "develop" and self.manifest.get("document_restart") and not (self.root / HANDOFF).exists()):
                extra += "\n接续上次中断的角色工作。先核对本轮已有文件，完成未交接的部分。"
        role, skill_name = ROLES[phase]
        skill = f".claude/skills/{skill_name}/SKILL.md"
        inputs = tuple(dict.fromkeys(("request.txt", *inputs, *preserved, skill,
                                      f".claude/agents/{role}.md", *self.feedback)))
        prompt = PROMPT.format(run_id=self.id, stage=session, work_dir="当前独立运行目录",
                               input_files="、".join(inputs), skill=skill,
                               output_files="、".join(outputs))
        prompt += ("\n在本轮目录交付可供下游直接读取的文件，注明使用的本轮文件、外部来源和实际验证结果。"
                   "凭据和原始抓包由调度管理。")
        if self.repository:
            if documents_only:
                prompt += (f"\n以本阶段列出的文档及 {SOURCE_SPEC} 作为原项目的唯一行为依据，按素材清单使用本轮生成的素材。"
                           "独立实现或修复本轮工程，原项目源码、历史产物和外部代码均在输入范围之外。"
                           "构建、命令执行和实机测试由调度负责。以此输入范围为准。")
            else:
                prompt += "\n策划读取冻结源码，将行为、规则、数据和验收预期整理成可独立实施的文档。用说明表达逻辑，源码引用只记录证据位置。"
            if self.config.get("godot_pipeline"):
                prompt += "\n本次使用 Skill 的「Godot 自动交付」流程。实现栈固定为 Godot 4 + GDScript。"
            elif self.stack_selected:
                prompt += (f"先根据源码证据核实来源栈，在 PRD/GDD 与 {IMPLEMENTATION} 确定本轮实现栈。"
                           if phase == "design" and iteration is None else
                           f"遵循 PRD/GDD 和 {IMPLEMENTATION} 中策划选定的技术栈。")
        if extra:
            prompt += "\n" + extra
        if phase == "art" and not documents_only and self.manifest["scope"] in GAME_SCOPES:
            image = configured_models(self.config).image()
            if image and api_key(image):
                prompt += ("\nSeedream 已就绪。按 asset-sourcing Skill 调用 workflow/image_assets.py，"
                           "工具使用本阶段的图片配置。")
        prompt_path = self.root / "prompts" / f"{session}.txt"
        prompt_path.parent.mkdir(exist_ok=True)
        prompt_path.write_text(prompt + "\n", encoding="utf-8")
        local_log = self.root / "local_cli" / f"{session}.json"
        if documents_only and isinstance(self.backend, Claude):
            command = self.backend.command(phase, role, documents_only=True)
        else:
            command = self.backend.command(phase, role)
        if handoff_only:
            command.extend(["--disallowedTools", "Bash"])

        def execute():
            self.check_frozen()
            handoff = None
            if (self.config.get("godot_pipeline") and isinstance(self.backend, Claude)
                    and phase in {"develop", "repair"} and validator):
                handoff = contained(self.root, HANDOFF)
                previous = handoff.stat().st_mtime_ns if handoff.is_file() else None

                def ready_handoff():
                    try:
                        if require_file(self.root, HANDOFF).stat().st_mtime_ns == previous:
                            return False
                        for artifact in outputs:
                            require_file(self.root, artifact)
                        validator()
                    except (Failure, OSError):
                        return False
                    return True

                self.backend.handoff = ready_handoff
            try:
                session_id = self.backend.invoke(phase, session, command, prompt, local_log)
            finally:
                if handoff is not None:
                    self.backend.handoff = None
                changed = []
                for name, content in preserved.items():
                    path = contained(self.root, name)
                    if not path.is_file() or path.read_bytes() != content:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(content)
                        changed.append(name)
                if changed:
                    raise Failure("protected_design_changed", "已恢复被改动的策划文件 " + "、".join(changed))
            if session_id:
                self.manifest["stages"][-1]["cli_session_id"] = session_id
            self.check_frozen()
            for artifact in outputs:
                require_file(self.root, artifact)
            if validator:
                validator()
            if phase == "develop" and outputs == (HANDOFF,):
                state = document(self.root, HANDOFF)["status"]
                self.manifest["stages"][-1]["outputs"].extend(
                    (path for path in self.development_files if path not in outputs)
                    if state == "ready" else ("development/code_request.json",))

        route = configured_models(self.config).routes((phase,))[phase]
        self.step(session, self.backend.source, (*inputs, prompt_path.relative_to(self.root).as_posix()),
                  outputs, command, execute, prompt_source="script_generated",
                  profile=route["profile"], model=route["model"], correlation=f"{self.id}.{session}")

    def valid_design_files(self, outputs):
        validators = {
            DESIGN[-1]: self.validate_design_plan,
            ASSET_BRIEF: lambda: validate_asset_brief(self.root),
            IMPLEMENTATION: lambda: validate_implementation(self.root),
        }
        preserved = {}
        for name in outputs:
            try:
                file = require_file(self.root, name)
                if name in validators:
                    validators[name]()
                    if name == IMPLEMENTATION and self.config.get("godot_pipeline"):
                        from godot_pipeline import STACK
                        if document(self.root, name)["target_stack"] != STACK:
                            continue
                elif not file.read_text(encoding="utf-8-sig").strip():
                    continue
                preserved[name] = file.read_bytes()
            except (Failure, UnicodeError):
                continue
        return preserved

    def validate_design_plan(self):
        plan = document(self.root, DESIGN[-1])
        if self.config.get("godot_pipeline"):
            validate_godot_plan(plan, require_framing=self.manifest["workflow_version"] >= 6)
        elif self.repository:
            validate_repository_plan(plan)
        else:
            validate_plan(plan, require_comparison=self.manifest.get("workflow_version", 1) >= 2)

    @property
    def needs_priority_assets(self):
        return self.repository and self.manifest["scope"] == "production" and self.manifest.get("workflow_version", 1) >= 3

    def validate_art(self):
        validate_assets(self.root, require_asset=self.manifest["scope"] == "research_sample",
                        require_priority=self.needs_priority_assets)

    def stages(self, after_art=False, develop_attempt=0, after_design=False, resume_code=False):
        research_sample = self.manifest["scope"] == "research_sample"
        version = self.manifest.get("workflow_version", 1)
        briefs = DESIGN_BRIEFS if version >= 3 else ()
        reference = (REPO_INPUT,) if self.repository else (REFERENCE_INPUT,) if briefs else ()
        source_spec = (SOURCE_SPEC,) if self.repository else ()
        if self.stack_selected:
            source_spec += (IMPLEMENTATION,)
        art_inputs = (*DESIGN[:2], *briefs[:2], *source_spec, "references/asset_sources.json")

        design_outputs = (*DESIGN, *briefs, *source_spec)

        def validate_design():
            for name in design_outputs:
                require_file(self.root, name)
            self.validate_design_plan()
            if briefs:
                validate_asset_brief(self.root)
            if self.stack_selected:
                validate_implementation(self.root)
                self.manifest["implementation_sha256"] = sha256(self.root / IMPLEMENTATION)

        if not after_art and not after_design:
            design_note = ("按源码可核实的输入、状态和行为冻结验收计划。" if self.repository else
                           "按 Skill 格式冻结实机操作计划，明确胜败、重开及代表性选择的可见后果。")
            self.agent("design", reference, design_outputs, validate_design, extra=design_note)
        plan_hash = sha256(self.root / DESIGN[-1])
        if not after_art:
            art_note = "研发样品须在本轮取得至少一个会出现在实机画面中的素材。清单记录来源及画面用途。" if research_sample else ""
            if self.needs_priority_assets and (items := priority_assets(self.root)):
                ordinal = sum(stage["stage"].startswith("seedream-") for stage in self.manifest["stages"])
                workers = self.config["seedream_workers"]
                self.step(f"seedream-{ordinal:02d}", "seedream_images", (ASSET_BRIEF,), (SEEDREAM_INDEX,),
                          ["workflow/image_assets.py", "prepare_priority_images"],
                          lambda: prepare_priority_images(self.root, items, configured_models(self.config).image(),
                                                          workers, self.progress))
                art_inputs += (SEEDREAM_INDEX,)
                art_note = (f"读取 {SEEDREAM_INDEX}。P0 图片已生成并放在 game/assets/seedream/，"
                            "直接核对并把索引的 assets 条目逐项登记到 assets/asset_manifest.json，保留路径、回执和 SHA-256。"
                            "复用已生成的 P0 图片，P1 项记录取舍和替代方案。核对现有 game/assets/，写好素材交接后立即结束。")
            self.agent("art", art_inputs, ASSETS,
                       self.validate_art, extra=art_note)
            if sha256(self.root / DESIGN[-1]) != plan_hash:
                raise Failure("qa_plan_changed", "策划冻结的浏览器操作计划发生变化")
        else:
            self.validate_art()
        code_index = () if self.repository else ("references/code_index.json",)
        dev_inputs = (*DESIGN, *briefs, *source_spec, *ASSETS, *code_index)
        handoff_note = ("交接为 ready 前须写齐产物，包括与 game/ 同级的 README.md 和 "
                        "development/code_sources.json。原样使用素材清单中的文件。"
                        "完成交接后由调度构建 Web、执行浏览器测试并按证据派发修复。")
        if self.needs_priority_assets:
            handoff_note += "将清单里的 P0 素材接入对应画面，按文档实现玩法和程序绘制部分。"
        if research_sample:
            handoff_note += "将至少一个清单中的本轮实际素材加载到游戏可见画面，记录其画面位置。"
        handoff_only = develop_attempt > 0
        if handoff_only:
            handoff_note += ("接续本轮现有工程，用文件工具完成编译所需修正和交接文件。"
                             "保留已有场景和玩法，先交付可导出的工程，再根据调度回传的实机报告修复。")
            diagnostics = tuple(path for path in ("game/test_result.txt", "development/resume_diagnostics.json")
                                if (self.root / path).is_file())
            if diagnostics:
                dev_inputs += diagnostics
                handoff_note += "现有诊断可用于定位问题，验收以调度的浏览器报告为准。"
        referenced = "development/code_reference.md"
        if not resume_code:
            if (self.root / "development/code_handoff.json").is_file():
                self.agent("develop", (*dev_inputs, referenced),
                           tuple(dict.fromkeys((HANDOFF, *self.development_files))), self.validate_handoff,
                           iteration=develop_attempt, extra=handoff_note, handoff_only=handoff_only)
            else:
                self.agent("develop", dev_inputs, (HANDOFF,), lambda: self.validate_handoff(allow_reference=True),
                           iteration=develop_attempt, extra=handoff_note, handoff_only=handoff_only)
        state = document(self.root, HANDOFF).get("status")
        if state == "code_reference_needed":
            issue = document(self.root, "development/code_request.json")
            version_field = "runtime_version" if self.stack_selected else "godot_version"
            if not all(isinstance(issue.get(field), str) and issue[field].strip()
                       for field in ("problem", version_field)):
                raise Failure("invalid_artifact", f"代码参考请求缺少问题或 {version_field}")
            code_inputs = () if self.repository else (*reference, *code_index)
            self.agent("code", ("development/code_request.json", DESIGN[1], *briefs[2:], *source_spec, *code_inputs),
                       (referenced,))
            (self.root / HANDOFF).rename(self.root / "development/code_handoff.json")
            self.agent("develop", (*dev_inputs, referenced),
                       tuple(dict.fromkeys((HANDOFF, *self.development_files))),
                       self.validate_handoff, iteration=develop_attempt + 1,
                       extra=f"根据参考报告完成实现，交接状态填写 ready。{handoff_note}",
                       handoff_only=handoff_only)
        self.qa_stages(plan_hash, handoff_only=handoff_only)

    def qa_stages(self, plan_hash, first_attempt=0, handoff_only=False, existing_browser=False, existing_review=False):
        total = self.config["max_repairs"] + 1
        for offset in range(total):
            attempt = first_attempt + offset
            reuse = existing_browser and offset == 0
            if attempt and not reuse:
                self.repair_after_qa(attempt, plan_hash, handoff_only)
            if sha256(require_file(self.root, DESIGN[-1])) != plan_hash:
                raise Failure("qa_plan_changed", "复测须沿用冻结的浏览器操作计划")
            self.progress(f"开始第 {offset + 1}/{total} 次构建与验收")
            if self.qa_attempt(attempt, reuse, reuse_review=reuse and existing_review):
                self.manifest["qa_status"] = "passed"
                self.flush()
                self.progress("浏览器验收通过")
                return
            self.manifest["qa_status"] = "failed"
            self.flush()
            report = document(self.root, "qa/report.json")
            if report["browser_status"] == "not_run":
                self.progress(f"Web 构建未通过，浏览器未运行 · {report['build_report']}")
            else:
                self.progress("浏览器验收未通过，详情见 qa/report.json")
        raise Failure("qa_retry_limit", "构建或验收未通过且已达到修复上限")

    def repair_after_qa(self, iteration, plan_hash, handoff_only):
        previous = f"build/attempt-{iteration - 1:02d}"
        web = self.root / "web"
        if web.exists():
            web.rename(self.root / previous / "web")
        qa_report = "qa/report.json"
        report = document(self.root, qa_report)
        owners = {issue["owner"] for issue in report["review"].get("issues", [])}
        completed = {stage["stage"].partition("-resume-")[0]
                     for stage in self.manifest["stages"] if stage["status"] == "passed" and not retained_attempt(stage)}
        briefs = DESIGN_BRIEFS if self.manifest.get("workflow_version", 1) >= 3 else ()
        source_spec = (SOURCE_SPEC,) if self.repository else ()
        stack_plan = (IMPLEMENTATION,) if self.stack_selected else ()
        if "design" in owners and f"design-{iteration:02d}" not in completed:
            self.agent("design", (*DESIGN, *briefs, *source_spec, *stack_plan, qa_report),
                       (*DESIGN[:-1], *briefs[:2], *source_spec), iteration=iteration,
                       validator=(lambda: validate_asset_brief(self.root)) if briefs else None,
                       extra="修订 QA 问题单里归属 design 的内容，将规则或体验调整交给开发。保留冻结的浏览器计划。")
            if sha256(require_file(self.root, DESIGN[-1])) != plan_hash:
                raise Failure("qa_plan_changed", "策划修复须保留冻结的浏览器计划")
        if "art" in owners and f"art-{iteration:02d}" not in completed:
            research_sample = self.manifest["scope"] == "research_sample"
            self.agent("art", (*DESIGN[:2], *briefs[:2], *source_spec, "references/asset_sources.json", *ASSETS, qa_report),
                       ASSETS, iteration=iteration,
                       validator=self.validate_art,
                       extra="修复 QA 问题单里归属 art 的问题。优先使用已落盘的可用素材，交接更新后的用法、来源和校验值。")
        inputs = (*DESIGN, *briefs, *source_spec, *stack_plan, *ASSETS, "references/code_index.json", qa_report)
        note = "修复工程问题并落实策划、美术的修订。调度会重新构建并执行同一份浏览器计划。"
        if report["browser_status"] == "not_run":
            inputs += (report["build_report"],)
            note += "浏览器尚未运行。按实机构建日志修复首个阻断错误，保留现有玩法和表现，交给调度重新构建。"
        recovery = f"{previous}/recovery.md"
        if (self.root / recovery).is_file():
            inputs += (recovery,)
        self.agent("repair", inputs, ("development/repair.md", *self.development_files),
                   self.validate_dev, iteration=iteration, extra=note, handoff_only=handoff_only)
        (self.root / "development/repair.md").rename(self.root / previous / "repair.md")

    def validate_handoff(self, allow_reference=False):
        state = document(self.root, HANDOFF).get("status")
        if state == "ready":
            self.validate_dev()
            self.manifest["development_ready"] = True
        elif not (allow_reference and state == "code_reference_needed"):
            raise Failure("invalid_artifact", "开发交接必须是 ready 或首次请求代码参考")

    def validate_dev(self, check_assets=True):
        for artifact in self.development_files:
            require_file(self.root, artifact)
        if not self.stack_selected or web_build_plan(self.root)["mode"] == "godot":
            validate_game(self.root)
        validate_code(self.root, allow_reuse=not self.repository)
        if check_assets:
            self.validate_art()

    def qa_attempt(self, attempt, reuse_browser=False, *, reuse_review=False):
        version = self.manifest.get("workflow_version", 1)
        build_dir = self.root / f"build/attempt-{attempt:02d}"
        qa_dir = self.root / f"qa/attempt-{attempt:02d}"
        if not reuse_browser:
            build_dir.mkdir(parents=True)
            qa_dir.mkdir(parents=True)
        build_log = build_dir / "report.json"
        browser_log = qa_dir / "browser.json"
        build_rel = build_log.relative_to(self.root).as_posix()
        browser_rel = browser_log.relative_to(self.root).as_posix()
        tested_web = {}
        if reuse_browser:
            tested_web = tree_hashes(self.root / "web")
        else:
            try:
                self.step(f"build-{attempt:02d}", self.backend.build_source, self.development_files, (build_rel, "web/index.html"),
                          self.backend.build_command(), lambda: self.backend.build(build_log))
            except Failure as error:
                if error.code not in {"build_failed", "missing_artifact"}:
                    raise
                write_json(browser_log, {"source": self.backend.browser_source, "status": "not_run",
                                         "build_report": build_rel, "reason": str(error)})
            else:
                tested_web = tree_hashes(self.root / "web")
                def play():
                    report = self.backend.browser(qa_dir, attempt)
                    require_file(self.root, browser_rel)
                    self.manifest["stages"][-1]["browser_evidence_sha256"] = tree_hashes(qa_dir)
                    if report["status"] != "passed":
                        raise Failure("qa_failed", "浏览器路径未通过")
                try:
                    self.step(f"browser-{attempt:02d}", self.backend.browser_source,
                              (DESIGN[-1], "web/index.html"), (browser_rel,),
                              ["workflow/browser.py", "run_browser"], play, web_sha256=tested_web)
                except Failure as error:
                    if error.code != "qa_failed":
                        raise

        if not reuse_browser and (self.root / REVIEW).exists():
            (self.root / REVIEW).unlink()
        browser = document(self.root, browser_rel)
        if reuse_review:
            validate_review(self.root, REVIEW, version, self.repository)
            self.progress(f"采用已核验的 QA {attempt:02d} 报告")
        elif browser["status"] != "not_run":
            qa_inputs = (DESIGN[0], DESIGN[2], DESIGN[-1], browser_rel, build_rel)
            evidence = f"查看 {qa_dir.relative_to(self.root).as_posix()} 中本次真实截图，填写体验判定。"
            if version >= 3:
                qa_inputs += (DESIGN[1], DESIGN_BRIEFS[1], HANDOFF, ASSETS[1])
            if self.repository:
                qa_inputs += (SOURCE_SPEC,)
                if self.stack_selected:
                    qa_inputs += (IMPLEMENTATION,)
                evidence += "按源码规格核对可见行为、界面反馈和素材覆盖。记录证据和已知差异。"
            if self.manifest["scope"] == "research_sample":
                if ASSETS[1] not in qa_inputs:
                    qa_inputs += (ASSETS[1],)
                evidence += "在 readability.evidence 登记一个本轮取得且在截图中可见的素材，写明清单路径、截图和画面位置。"
            fields = "、".join(review_fields(version, self.repository))
            evidence += (f"在 qa/review.json 顶层逐项填写 {fields}。每项是包含 status 和 evidence 的对象。"
                         "status 取 passed、failed 或 not_run，evidence 写非空字符串或由非空字符串组成的列表。"
                         "issues 为数组，每项填写 owner、problem 和 evidence。")
            self.agent("qa", qa_inputs, (REVIEW,),
                       lambda: validate_review(self.root, REVIEW, version, self.repository),
                       iteration=attempt, extra=evidence)
        if browser["status"] != "not_run":
            shutil.copy2(self.root / REVIEW, qa_dir / "review.json")
        if tested_web and tree_hashes(self.root / "web") != tested_web:
            raise Failure("qa_build_changed", "浏览器测试期间 Web 产物发生变化")
        review = document(self.root, REVIEW) if (self.root / REVIEW).is_file() else {}
        passed = browser["status"] == "passed" and not review.get("issues") and all(
            review.get(key, {}).get("status") == "passed" for key in review_fields(version, self.repository))
        write_json(self.root / "qa/report.json", sanitize({
            **browser, "scope": self.manifest["scope"], "status": "passed" if passed else (
                "not_run" if browser["status"] == "not_run" else "failed"),
            "browser_status": browser["status"], "attempt": attempt, "build_report": build_rel,
            "browser_report": browser_rel, "review": review, "web_sha256": tested_web,
        }))
        if passed:
            shutil.copy2(build_log, self.root / "build/report.json")
            for case in browser["cases"]:
                shot = require_file(qa_dir, case["screenshot"])
                destination = self.root / "qa/screenshots" / shot.name
                destination.parent.mkdir(exist_ok=True)
                shutil.copy2(shot, destination)
        return passed

    def finish(self, status, error=None):
        self.manifest.update(status=status, finished_at=now())
        if error:
            self.manifest.update(error_code=error.code, diagnostic=str(error))
        elif self.manifest["workflow_version"] >= 5:
            self.manifest.pop("error_code", None)
            self.manifest.pop("diagnostic", None)
        self.flush()
        if self.manifest["scope"] == "research_live_opus":
            report_status = ("pending_live_test" if error and error.code == "environment_blocked" else status)
            result = {"status": report_status, "scope": self.manifest["scope"],
                      "run_id": self.id, "stage": "design", "profile": "claude",
                      "request_model": "claude-opus-5-5", "expected_reply": OPUS_REPLY,
                      "request_models_observed": self.manifest.get("observed_request_models", []),
                      "response_models": self.manifest.get("response_models", []),
                      "trace_status": self.manifest["trace_status"],
                      "trace": "trace/index.json" if (self.root / "trace/index.json").is_file() else None}
            if error:
                result.update(error_code=error.code, diagnostic=str(error))
            write_json(self.root / "opus_smoke.json", sanitize(result))
        if error:
            label = "运行已暂停" if status == "paused" else "运行失败"
            self.progress(f"{label} · {error.code} · {sanitize(str(error))}")
        elif self.manifest.get("release"):
            self.progress(f"完成 · {self.root / self.manifest['release']}")


class Production(Claude):
    browser_source = "playwright_real_browser"

    @property
    def build_source(self):
        return "repository_web_build" if self.config.get("stack_selected") else "godot_cli"

    def build_command(self):
        if self.config.get("stack_selected"):
            return ["workflow/build.py", "build_repository_web", web_build_plan(self.root)["mode"]]
        return [self.tools["godot"], "--headless", "--path", "game", "--export-release", "Web", "web/index.html"]

    def build(self, report):
        if self.config.get("stack_selected"):
            build_repository_web(self.root, self.config, self.tools, report)
        else:
            export_web(self.root, self.tools["godot"], self.config, report)

    def browser(self, directory, _):
        return run_browser(self.root / "web", document(self.root, DESIGN[-1]), directory, self.config,
                           repository=self.config.get("repository_rebuild", False))


def require_environment(checks, keys):
    missing = [key for key in keys if not checks[key]]
    if missing:
        raise Failure("environment_blocked", "未满足环境条件 " + "、".join(missing))


def text_phases(rehearsal):
    if rehearsal is trace_smoke:
        return ("trace",)
    if rehearsal is roles_smoke:
        return ("design", "art")
    if rehearsal is opus_smoke:
        return ("design",)
    return ROLES


def live_run(flow, tools, checks, rehearsal=None, disable_thinking=False, after_art=False,
             develop_attempt=0, qa_start=None, after_design=False, resume_code=False, existing_browser=False,
             append_capture=False, existing_review=False):
    required = ["claude", "mitmdump", "proxy_port_available"]
    models_config = configured_models(flow.config)
    for phase in text_phases(rehearsal):
        models_config.require_key(phase)
    if rehearsal is None:
        required += ["chromium"]
        if not flow.stack_selected:
            required += ["godot", "web_template"]
    require_environment(checks, required)
    flow.config["build_tools"] = checks
    flow.config["stack_selected"] = flow.stack_selected
    flow.manifest["tools"] = checks
    routes = models_config.routes(text_phases(rehearsal))
    models = sorted({route["model"] for route in routes.values()})
    flow.manifest["request_model"] = models[0] if len(models) == 1 else None
    flow.manifest["request_models"] = models
    upstreams = sorted({route["url"] for route in routes.values()})
    flow.manifest["routing"] = {"configured_model": flow.manifest["request_model"], "proxy": flow.config["proxy_url"],
                                "upstream": upstreams[0] if len(upstreams) == 1 else None, "stages": routes}
    if disable_thinking:
        flow.manifest["routing"]["thinking_override"] = "disabled"
    flow.flush()
    capture = Capture(flow.config, tools["mitmdump"], flow.id, disable_thinking=disable_thinking,
                      append=append_capture or after_art, routes=routes)
    flow.manifest["raw_capture"] = capture.raw.name
    try:
        with capture:
            flow.backend = Production(flow.config, tools, capture, flow.root)
            if rehearsal:
                rehearsal(flow)
            elif qa_start is not None:
                plan_hash = sha256(require_file(flow.root, DESIGN[-1]))
                flow.qa_stages(plan_hash, first_attempt=qa_start, handoff_only=True,
                               existing_browser=existing_browser, existing_review=existing_review)
            else:
                flow.stages(after_art=after_art, develop_attempt=develop_attempt,
                            after_design=after_design, resume_code=resume_code)
    finally:
        if capture.raw.is_file() and capture.raw.stat().st_size:
            emit = flow.config["export_redacted_trace"]
            flow.progress("开始核验并脱敏网络轨迹" if emit else "开始核验网络轨迹")
            try:
                with flow.progress_while("轨迹核验"):
                    trace = audit(tools["mitmdump"], capture.raw, flow.root / "trace", flow.id, emit=emit,
                                  expected_reply=OPUS_REPLY if rehearsal is opus_smoke else None,
                                  verify_only=not emit)
                sessions = {
                    entry["correlation"] for entry in flow.manifest["stages"]
                    if entry.get("correlation") and entry["status"] == "passed" and not retained_attempt(entry)
                }
                reported = trace.get("sessions", {})
                timed_out = {stage["correlation"] for stage in flow.manifest["stages"] if stage.get("retained_timeout")}
                unavailable = {stage["correlation"] for stage in flow.manifest["stages"]
                               if stage.get("retained_gateway_failure")}
                restarted = {stage["correlation"] for stage in flow.manifest["stages"]
                             if stage.get("retained_art_restart") and stage.get("correlation")}
                capture_failures = {stage["correlation"] for stage in flow.manifest["stages"]
                                    if stage.get("retained_capture_failure")}
                paused = {stage["correlation"] for stage in flow.manifest["stages"] if stage.get("retained_pause")}
                interrupted = timed_out | unavailable | restarted | capture_failures
                verified = bool(sessions) and trace_matches_attempts(trace, sessions, interrupted, paused)
                if interrupted or paused:
                    trace["retained_timeout_sessions"] = sorted(timed_out)
                    if unavailable:
                        trace["retained_gateway_failure_sessions"] = sorted(unavailable)
                    if restarted:
                        trace["retained_art_restart_sessions"] = sorted(restarted)
                    if capture_failures:
                        trace["retained_capture_failure_sessions"] = sorted(capture_failures)
                    if missing := interrupted - reported.keys():
                        trace["retained_timeout_without_capture"] = sorted(missing)
                    if paused:
                        trace["retained_paused_sessions"] = sorted(paused)
                    if verified:
                        trace["status"] = "verified"
                        write_json(flow.root / "trace/index.json", trace)
                if rehearsal in {trace_smoke, roles_smoke}:
                    expected_stages = text_phases(rehearsal)
                    verified = verified and all(
                        {"Read", "Write"} <= set(trace.get("sessions", {}).get(
                            f"{flow.id}.{phase}", {}).get("paired_tools", []))
                        for phase in expected_stages
                    )
                if not verified:
                    trace["status"] = "pending_verification"
                    trace["issues"].append("session_or_tool_verification_pending")
                    write_json(flow.root / "trace/index.json", trace)
                flow.manifest["trace_status"] = trace["status"]
                flow.manifest["observed_request_models"] = sorted({
                    model for state in reported.values() for model in state.get("request_models", [])
                })
                flow.manifest["response_models"] = sorted({
                    model for state in trace.get("sessions", {}).values()
                    for model in state["provider_response_models"]
                })
            except (Failure, OSError, ValueError, TimeoutExpired) as error:
                flow.manifest["trace_diagnostic"] = type(error).__name__
        flow.flush()
    if flow.manifest["trace_status"] != "verified":
        label = "阶段 design · Profile claude · " if rehearsal is opus_smoke else ""
        raise Failure("trace_pending", label + "落盘网络轨迹或脱敏未通过核验，详见 trace/index.json")
    if rehearsal:
        return
    flow.progress("轨迹核验通过")
    flow.check_frozen()
    response_models = "、".join(flow.manifest["response_models"])
    routing = "\n".join(f"- {phase} · {route['profile']} · {route['model']} · {route['url']}"
                        for phase, route in routes.items())
    (flow.root / "MODEL.md").write_text(
        f"# 模型与执行器\n\nClaude Code {checks['claude']}\n\n"
        f"{routing}\n\nAPI 响应标识 {response_models}。\n", encoding="utf-8"
    )
    flow.manifest["status"] = "accepted"
    flow.flush()
    flow.manifest["release"] = flow.step(
        "package", "workflow_packager", ("qa/report.json", "trace/index.json"), ("release.zip",),
        ["workflow/contracts.py", "package"], lambda: package(flow.root, flow.manifest))


def wait_for_pause_audit(config, run_id):
    if not run_id or not ID.fullmatch(run_id):
        return
    root = Path(config["runs_dir"]) / run_id
    if not (root / "pause_request.json").is_file():
        return
    raw = Path(config["traces_dir"]) / f"{run_id}.mitm"
    deadline = monotonic() + max(180, raw.stat().st_size // (1024 * 1024)) + 60
    next_message = monotonic()
    while document(root, "run_manifest.json")["status"] == "running":
        current = monotonic()
        if current >= deadline:
            raise Failure("pause_pending", "暂停抓包尚未整理完成，请稍后续跑")
        if current >= next_message:
            print(f"{run_id} 角色已暂停，等待旧进程保存并脱敏抓包", flush=True)
            next_message = current + PROGRESS_INTERVAL
        sleep(2)


def resume_interrupted_checkpoint(flow, last, stages, *, unavailable=False, restart_art=False,
                                  restart_documents=False, recover_review=False, capture_interrupted=False):
    """Recover an interrupted model role using the same frozen inputs."""
    logical = last["stage"].partition("-resume-")[0]
    phase, _, ordinal = logical.partition("-")
    attempt = int(ordinal) if ordinal.isdecimal() else None
    completed = {stage["stage"].partition("-resume-")[0]
                 for stage in stages if stage["status"] == "passed" and not retained_attempt(stage)}
    options = {"append_capture": True}
    if restart_documents:
        flow.validate_art()
        flow.validate_design_plan()
        options["after_art"] = True
    elif restart_art:
        flow.validate_design_plan()
        validate_asset_brief(flow.root)
        if flow.stack_selected:
            validate_implementation(flow.root)
        options["after_design"] = True
    elif logical == "design" and not completed:
        pass
    elif logical == "art" and "design" in completed and "art" not in completed:
        options["after_design"] = True
    elif {"design", "art"} <= completed:
        for name in ASSETS:
            require_file(flow.root, name)
        flow.validate_art()
        if logical == "code" and document(flow.root, HANDOFF).get("status") == "code_reference_needed":
            options.update(after_art=True, resume_code=True)
        elif phase == "develop" and attempt is not None:
            if (flow.root / "development/code_handoff.json").is_file():
                require_file(flow.root, "development/code_reference.md")
            options.update(after_art=True, develop_attempt=attempt)
        elif phase == "qa" and attempt is not None:
            flow.validate_dev()
            browser = next((item for item in stages if item["stage"] == f"browser-{attempt:02d}"), {})
            qa_dir = flow.root / f"qa/attempt-{attempt:02d}"
            require_file(flow.root, f"qa/attempt-{attempt:02d}/browser.json")
            require_file(flow.root, f"build/attempt-{attempt:02d}/report.json")
            if (not browser.get("web_sha256") or browser["web_sha256"] != tree_hashes(flow.root / "web")
                    or browser.get("browser_evidence_sha256") != tree_hashes(qa_dir)):
                raise Failure("resume_blocked", "当前 Web 构建或浏览器报告无法与上次验收对应")
            options.update(qa_start=attempt, existing_browser=True)
            if recover_review:
                cli = document(flow.root, f"local_cli/{last['stage']}.json")
                result = next((event for event in reversed(cli["events"]) if event.get("type") == "result"), {})
                if (cli.get("exit_code") != 0 or cli.get("session") != last["stage"]
                        or result.get("subtype") != "success" or result.get("is_error")
                        or not last.get("cli_session_id") or result.get("session_id") != last["cli_session_id"]
                        or last.get("outputs") != [REVIEW]
                        or last.get("input_sha256") != {name: sha256(require_file(flow.root, name)) for name in last["inputs"]}):
                    raise Failure("resume_blocked", "上次 QA 会话或报告对应的输入发生变化")
                validate_review(flow.root, REVIEW, flow.manifest.get("workflow_version", 1), flow.repository)
                options["existing_review"] = True
        elif phase in {"design", "art", "repair"} and attempt is not None:
            report = document(flow.root, "qa/report.json")
            if report.get("attempt") != attempt - 1 or report.get("status") not in {"failed", "not_run"}:
                raise Failure("resume_blocked", "缺少本轮修复所需的上次验收报告")
            require_file(flow.root, report["browser_report"])
            require_file(flow.root, report["build_report"])
            options["qa_start"] = attempt
        else:
            raise Failure("resume_blocked", "该阶段缺少可以继续的文件交接")
    else:
        raise Failure("resume_blocked", "该阶段缺少可以继续的上游交接")

    raw = Path(flow.config["traces_dir"]) / f"{flow.id}.mitm"
    if not raw.is_file() or (not restart_art and not last.get("correlation")):
        raise Failure("resume_blocked", "本轮缺少原始抓包或中断会话标识")
    accepted = {stage["correlation"] for stage in stages if stage["status"] == "passed"
                and stage.get("correlation") and not retained_attempt(stage)}
    attempts = {stage["correlation"] for stage in stages if retained_attempt(stage) and stage.get("correlation")}
    if last.get("correlation") and last["status"] == "failed":
        attempts.add(last["correlation"])
    paused = {stage["correlation"] for stage in stages if stage.get("retained_pause")}
    trace_dir = contained(flow.root, "trace")
    if raw.stat().st_size:
        trace = document(flow.root, "trace/index.json")
        if (trace.get("capture_name") != raw.name or trace.get("capture_sha256") != sha256(raw)
                or not trace_matches_attempts(trace, accepted, attempts, paused)):
            raise Failure("resume_blocked", "上次抓包、模型路由或已完成的会话核验失败")
        if recover_review:
            session = trace["sessions"].get(last["correlation"], {})
            if session.get("issues") != [] or not session.get("paired_tool_count"):
                raise Failure("resume_blocked", "上次 QA 报告缺少完整的网络会话和工具配对证据")
    elif accepted or paused or trace_dir.exists() or recover_review:
        raise Failure("resume_blocked", "已有阶段记录与空抓包不一致")
    for stage in stages:
        correlation = stage.get("correlation")
        if stage["status"] == "failed" and correlation and correlation not in attempts | paused:
            raise Failure("resume_blocked", "存在尚未处理的模型阶段失败")

    reason = "art" if restart_art else "gateway" if unavailable else "idle"
    if restart_documents:
        reason = "documents"
    if recover_review:
        reason = "qa-report"
    if capture_interrupted:
        reason = "capture"
    history = contained(flow.root, f"history/before-{reason}-resume-{last['stage']}")
    if capture_interrupted and last.get("retained_capture_failure") and history.exists():
        history = contained(flow.root, f"history/{history.name}-{uuid4().hex[:8]}")
    history.mkdir(parents=True, exist_ok=False)
    saved_manifest = history / "run_manifest.json"
    saved_trace = history / "trace"
    moved = []
    try:
        shutil.copy2(flow.root / "run_manifest.json", saved_manifest)
        if trace_dir.exists():
            trace_dir.rename(saved_trace)
        if recover_review:
            last["output_sha256"] = {REVIEW: sha256(require_file(flow.root, REVIEW))}
            last["recovered_error"] = last.pop("error_code")
            last.pop("diagnostic", None)
            last["status"] = "passed"
        elif restart_documents:
            game = contained(flow.root, "game")
            outputs = [Path("development"), Path("README.md")]
            if game.is_dir():
                outputs.extend(Path("game") / path.name for path in game.iterdir() if path.name.lower() != "assets")
            for relative in outputs:
                source = flow.root / relative
                if source.exists() or source.is_symlink():
                    contained(flow.root, relative)
                    destination = contained(history, relative)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(destination)
                    moved.append((source, destination))
            last["retained_pause"] = True
            flow.manifest["document_restart"] = history.relative_to(flow.root).as_posix()
        elif restart_art:
            passed_design = next(i for i, stage in enumerate(stages) if stage["status"] == "passed"
                                 and stage["stage"].partition("-resume-")[0] == "design")
            for stage in stages[passed_design + 1:]:
                stage["retained_art_restart"] = True
        elif capture_interrupted:
            last["retained_capture_failure"] = True
        else:
            last["retained_gateway_failure" if unavailable else "retained_timeout"] = True
        for field in ("error_code", "diagnostic", "finished_at", "paused_at"):
            flow.manifest.pop(field, None)
        flow.manifest.update(status="running", resumed_at=now(), trace_status="pending_verification",
                             recovery=saved_manifest.relative_to(flow.root).as_posix())
        flow.flush()
    except BaseException:
        for source, destination in reversed(moved):
            destination.rename(source)
        if (history / "game").is_dir():
            (history / "game").rmdir()
        if saved_trace.exists():
            saved_trace.rename(trace_dir)
        saved_manifest.unlink(missing_ok=True)
        history.rmdir()
        raise
    flow.resume_options = options
    return flow, 0, None


def resume_checkpoint(config, run_id, *, from_art=False, from_documents=False):
    """Recover a game run at a verified checkpoint after the underlying issue is fixed."""
    if not run_id or not ID.fullmatch(run_id):
        raise Failure("invalid_run_id", "续跑需要有效的 --run-id")
    flow = Workflow.__new__(Workflow)
    flow.config, flow.id = config, run_id
    flow.root = Path(config["runs_dir"]).resolve() / run_id
    flow.manifest = document(flow.root, "run_manifest.json")
    flow.feedback = tuple(item["path"] for item in flow.manifest["human_inputs"] if item["path"].startswith("feedback/"))
    stages = flow.manifest["stages"]
    effective = [stage for stage in stages if not retained_attempt(stage) and not stage["stage"].startswith("seedream-")]
    states = [(stage["stage"].partition("-resume-")[0], stage["status"]) for stage in effective]
    error = flow.manifest.get("error_code")
    pause_path = flow.root / "pause_request.json"
    pause = document(flow.root, "pause_request.json") if pause_path.is_file() else {}
    last_stage = stages[-1] if stages else {}
    idle_timeout = error == "stage_timeout" and last_stage.get("error_code") == "stage_timeout"
    recover_review = (error == "invalid_artifact" and last_stage.get("error_code") == error
                      and last_stage.get("status") == "failed" and flow.manifest.get("development_ready")
                      and last_stage.get("stage", "").partition("-resume-")[0].partition("-")[0] == "qa"
                      and states[:2] == [("design", "passed"), ("art", "passed")])
    capture_interrupted = (error == "capture_failed" and last_stage.get("error_code") == error
                           and last_stage.get("status") == "failed" and bool(last_stage.get("correlation")))
    art_idle = idle_timeout and last_stage.get("stage", "").partition("-")[0] == "art"
    restart_art = (flow.needs_priority_assets and (from_art or error == "seedream_incomplete")
                   and states[:1] == [("design", "passed")] and not flow.manifest.get("development_ready")
                   and all(name.partition("-")[0] in {"art", "develop", "seedream", "code"} for name, _ in states[1:]))
    restart_documents = (from_documents and flow.repository and states[:2] == [("design", "passed"), ("art", "passed")]
                         and last_stage.get("stage", "").startswith("develop-") and last_stage.get("status") == "failed"
                         and not flow.manifest.get("development_ready")
                         and all(name.partition("-")[0] in {"develop", "code"} for name, _ in states[2:]))
    unavailable = (error in {"claude_failed", "upstream_unavailable"} and last_stage.get("error_code") == error
                   and last_stage.get("status") == "failed" and gateway_failure(flow, last_stage))
    qa_pause = (pause.get("run_id") == run_id and pause.get("checkpoint") == "qa"
                and pause.get("requested_by") == "user" and pause.get("stage") == last_stage.get("stage")
                and pause.get("correlation") == last_stage.get("correlation")
                and error in {"user_pause", "claude_failed", "upstream_unavailable", "route_unverified",
                              "KeyboardInterrupt"}
                and last_stage.get("status") == "failed"
                and pause["stage"].partition("-")[0] in {"design", "art", "repair"})
    incomplete_art = qa_pause and pause["stage"].startswith("art-")
    art_cache = error == "frozen_files_changed" and states == [("design", "passed"), ("art", "failed")]
    qa_retry = ((error == "qa_retry_limit" or qa_pause) and flow.manifest.get("development_ready")
                and states[:2] == [("design", "passed"), ("art", "passed")])
    if (flow.manifest["run_id"] != run_id or flow.manifest["scope"] not in GAME_SCOPES
            or flow.manifest["status"] not in ({"failed", "paused"} if qa_pause or art_idle or restart_art else {"failed"})
            or (from_art and not restart_art)
            or (from_documents and not restart_documents)
            or not (art_cache or idle_timeout or unavailable or qa_retry or restart_art or restart_documents
                    or recover_review or capture_interrupted)):
        raise Failure("resume_blocked", "该运行没有可恢复的阶段检查点")
    previous_route = flow.manifest["routing"]
    routes = configured_models(config).routes(ROLES)
    if previous_route.get("stages"):
        compatible = (previous_route["stages"].keys() == routes.keys()
                      and all(all(routes[phase].get(key) == value for key, value in route.items())
                              for phase, route in previous_route["stages"].items()))
    else:
        compatible = all(route["url"] == previous_route["upstream"] and
                         route["model"] == previous_route["configured_model"] for route in routes.values())
    if not compatible:
        raise Failure("resume_blocked", "续跑须使用本轮原有的角色模型和上游")
    flow.check_frozen()
    if flow.repository:
        snapshot_source = contained(flow.root, "reference_input/source/files")
        try:
            validate_source_directory(snapshot_source, config["thunderfall_reference"])
        except Failure as error:
            raise Failure("resume_blocked", str(error)) from error
    if restart_art or restart_documents or recover_review or idle_timeout or capture_interrupted or (unavailable and not qa_pause):
        return resume_interrupted_checkpoint(flow, last_stage, stages, unavailable=unavailable,
                                             restart_art=restart_art, restart_documents=restart_documents,
                                             recover_review=recover_review, capture_interrupted=capture_interrupted)
    briefs = DESIGN_BRIEFS if flow.manifest.get("workflow_version", 1) >= 3 else ()
    source = (REPO_INPUT, SOURCE_SPEC) if flow.repository else ()
    if flow.stack_selected:
        source += (IMPLEMENTATION,)
    for name in (*DESIGN, *briefs, *source, *ASSETS):
        require_file(flow.root, name)
    flow.validate_design_plan()
    if not incomplete_art:
        flow.validate_art()
    cli = document(flow.root, f"local_cli/{effective[1]['stage']}.json")
    last = next((event for event in reversed(cli["events"]) if event.get("type") == "result"), {})
    if cli["exit_code"] != 0 or last.get("subtype") != "success" or last.get("session_id") != effective[1].get("cli_session_id"):
        raise Failure("resume_blocked", "美术角色缺少完成证据")
    trace = document(flow.root, "trace/index.json")
    raw = Path(config["traces_dir"]) / f"{run_id}.mitm"
    expected_issues = [] if qa_retry and not qa_pause else ["session_or_tool_verification_pending"]
    correlated = {stage["correlation"] for stage in stages if stage.get("correlation")}
    if (trace.get("capture_name") != raw.name or sha256(raw) != trace.get("capture_sha256")
            or trace.get("redaction") not in {"applied", "not_exported"} or trace.get("issues") != expected_issues
            or set(trace["sessions"]) != correlated - set(trace.get("retained_timeout_without_capture", ()))
            or any(session["issues"] or not session["paired_tool_count"]
                   for stage in effective[:2] for session in [trace["sessions"][stage["correlation"]]])):
        raise Failure("resume_blocked", "先前抓包、工具配对或会话证据不完整")
    history_path = "history/before-resume"
    qa_start = None
    if qa_retry:
        flow.validate_dev(check_assets=not incomplete_art)
        report = document(flow.root, "qa/report.json")
        previous = report.get("attempt")
        timed_out = {stage["correlation"] for stage in stages if stage.get("retained_timeout")}
        unavailable_sessions = {stage["correlation"] for stage in stages if stage.get("retained_gateway_failure")}
        restarted = {stage["correlation"] for stage in stages if stage.get("retained_art_restart") and stage.get("correlation")}
        capture_failures = {stage["correlation"] for stage in stages if stage.get("retained_capture_failure")}
        paused = {stage["correlation"] for stage in stages if stage.get("retained_pause")}
        retained = timed_out | unavailable_sessions | restarted | capture_failures | paused
        if qa_pause:
            retained.add(pause["correlation"])
        expected_status = "pending_verification" if qa_pause else "verified"
        if (trace["status"] != expected_status or set(trace.get("retained_timeout_sessions", ())) != timed_out
                or set(trace.get("retained_gateway_failure_sessions", ())) != unavailable_sessions
                or set(trace.get("retained_art_restart_sessions", ())) != restarted
                or set(trace.get("retained_capture_failure_sessions", ())) != capture_failures
                or set(trace.get("retained_paused_sessions", ())) != paused
                or any(set(info["issues"]) - (INTERRUPTED_TRACE_ISSUES if name in retained else set())
                       for name, info in trace["sessions"].items())
                or report.get("status") not in {"failed", "not_run"} or type(previous) is not int
                or previous < 0 or not any(name == f"build-{previous:02d}" for name, _ in states)):
            raise Failure("resume_blocked", "缺少可续跑的构建、验收或轨迹证据")
        require_file(flow.root, report["build_report"])
        require_file(flow.root, report["browser_report"])
        qa_start = previous + 1
        if any((flow.root / f"{folder}/attempt-{qa_start:02d}").exists() for folder in ("build", "qa")):
            raise Failure("resume_blocked", "下一次构建或验收的目录已存在")
        history_path = f"history/before-resume-qa-{qa_start:02d}"
        if qa_pause and (flow.root / history_path).exists():
            history_path += f"-pause-{len(paused) + 1:02d}"
    history = contained(flow.root, history_path)
    history.mkdir(parents=True, exist_ok=False)
    shutil.copy2(flow.root / "run_manifest.json", history / "run_manifest.json")
    contained(flow.root, "trace").rename(history / "trace")
    for name in ("run.py", "capture.py"):
        relative = f"workflow/{name}"
        old = flow.root / relative
        shutil.copy2(old, history / name)
        shutil.copy2(ROOT / relative, old)
        flow.manifest["frozen"]["sha256"][relative] = sha256(old)
    if qa_retry:
        shutil.copy2(flow.root / "qa/report.json", history / "qa_report.json")
        if qa_pause:
            last_stage["retained_pause"] = True
            pause_path.rename(history / "pause_request.json")
    elif art_cache:
        art = effective[1]
        art["recovered_error"] = art.pop("error_code")
        art.pop("diagnostic", None)
        art["status"] = "passed"
    for field in ("error_code", "diagnostic", "finished_at", "paused_at"):
        flow.manifest.pop(field, None)
    flow.manifest.update(status="running", resumed_at=now(), recovery=f"{history_path}/run_manifest.json")
    flow.flush()
    return flow, 0, qa_start


def trace_smoke(flow):
    token = "WORKFLOW TRACE OK"
    (flow.root / "input.txt").write_text(token + "\n", encoding="utf-8")
    prompt = ("使用 Read 读取当前目录 input.txt，再使用 Write 将所读的文本原样写入当前目录 "
              "output.txt。使用文件工具执行两个步骤，并在完成后回复 OK。")
    (flow.root / "trace_prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    command = flow.backend.command("trace", None)

    def execute():
        session = flow.backend.invoke("trace", "trace", command, prompt, flow.root / "local_cli/trace.json")
        if require_file(flow.root, "output.txt").read_text(encoding="utf-8-sig").strip() != token:
            raise Failure("smoke_failed", "真实读写结果与输入不一致")
        return session

    session_id = flow.step("trace", flow.backend.source, ("input.txt", "trace_prompt.txt"), ("output.txt",),
                           command, execute, prompt_source="script_generated", correlation=f"{flow.id}.trace")
    flow.manifest["stages"][-1]["cli_session_id"] = session_id
    flow.flush()


def opus_smoke(flow):
    phase = "design"
    prompt_path = "trace_prompt.txt"
    (flow.root / prompt_path).write_text(OPUS_PROMPT + "\n", encoding="utf-8")
    command = flow.backend.command(phase, None, text_only=True)
    logfile = flow.root / "local_cli/design.json"

    def execute():
        session = flow.backend.invoke(phase, phase, command, OPUS_PROMPT, logfile)
        events = read_json(logfile)["events"]
        result = next((event.get("result") for event in reversed(events) if event.get("type") == "result"), None)
        if not isinstance(result, str) or result.strip() != OPUS_REPLY:
            raise Failure("smoke_failed", "阶段 design · Profile claude · Claude Code 回复与预期标记不一致")
        flow.manifest["stages"][-1]["cli_session_id"] = session

    flow.step(phase, flow.backend.source, (prompt_path,), ("local_cli/design.json",), command, execute,
              profile="claude", model="claude-opus-5-5", correlation=f"{flow.id}.{phase}")


def roles_smoke(flow):
    """Use two production roles to prove a real file handoff across fresh sessions."""
    marker = f"ROLE-HANDOFF-{uuid4().hex}"
    seed = "role_smoke/seed.txt"
    handed_off = "role_smoke/marker.txt"
    returned = "role_smoke/returned.txt"
    (flow.root / seed).parent.mkdir()
    (flow.root / seed).write_text(marker + "\n", encoding="utf-8")
    limitation = "这是研发角色调度短测。本轮只交付标记文件，跳过通常的策划或美术产物。"

    def check_marker(path):
        if require_file(flow.root, path).read_text(encoding="utf-8-sig").strip() != marker:
            raise Failure("role_handoff_failed", f"{path} 的标记不一致")

    flow.agent("design", (seed,), (handed_off,), lambda: check_marker(handed_off),
               extra=f"{limitation} 用 Read 读取 {seed}，用 Write 将标记原样写入 {handed_off}。")
    flow.agent("art", (handed_off,), (returned,), lambda: check_marker(returned),
               extra=f"{limitation} 用 Read 读取 {handed_off}，用 Write 将标记原样写入 {returned}。"
                     "最终回复只返回所读标记，不加格式或说明。")
    sessions = {entry.get("cli_session_id") for entry in flow.manifest["stages"]}
    if None in sessions or len(sessions) != 2:
        raise Failure("role_handoff_failed", "两个角色必须来自不同的 Claude Code 会话")
    events = read_json(require_file(flow.root, "local_cli/art.json"))["events"]
    result = next((event.get("result") for event in reversed(events) if event.get("type") == "result"), None)
    if not isinstance(result, str) or result.strip() != marker:
        raise Failure("role_handoff_failed", "美术角色的最终回复未返回原标记")


def web_smoke(flow, tools, checks):
    require_environment(checks, ["godot"])
    shutil.copytree(FIXTURES / "web_game", flow.root / "game")
    shutil.copy2(FIXTURES / "web_plan.json", flow.root / "browser_plan.json")
    game = flow.root / "game"
    command = [tools["godot"], "--headless", "--path", str(game), "--log-file",
               str(flow.root / "engine.log"), "--quit-after", "12"]

    def run_engine():
        result = spawn(command, env=tool_env(), cwd=flow.root, capture_output=True, encoding="utf-8",
                       errors="replace", timeout=30)
        output = result.stdout + result.stderr
        write_json(flow.root / "engine.json", sanitize(
            {"source": "godot_cli", "exit_code": result.returncode, "output": output}))
        if result.returncode or "SCRIPT ERROR" in output or "ERROR:" in output:
            raise Failure("engine_failed", "Godot 无头夹具运行失败")
    flow.step("godot-engine", "godot_cli", ("game/project.godot",), ("engine.json",), command, run_engine)
    require_environment(checks, ["web_template"])
    backend = Production(flow.config, tools, None, flow.root)
    flow.step("godot-web", "godot_cli", ("game/export_presets.cfg",), ("web/index.html", "build/report.json"),
              backend.build_command(), lambda: backend.build(flow.root / "build/report.json"))
    require_environment(checks, ["chromium"])

    def play():
        report = run_browser(flow.root / "web", document(flow.root, "browser_plan.json"),
                             flow.root / "qa", flow.config, fixture=True)
        flow.manifest["qa_status"] = report["status"]
        if report["status"] != "passed":
            raise Failure("qa_failed", "研发夹具浏览器状态未通过")
    flow.step("browser", "playwright_real_browser", ("web/index.html", "browser_plan.json"), ("qa/browser.json",),
              worker_command(flow.config), play)


GODOT_REQUIREMENTS = ("claude", "godot", "web_template", "chromium", "git", "claude_tap")
GODOT_PAUSES = {"git_push_pending", "git_active", "seedream_incomplete", "stage_timeout",
                "upstream_unavailable", "trace_pending", "capture_unavailable", "qa_retry_limit",
                "ui_ocr_unavailable", "KeyboardInterrupt"}


def run_godot(args, config, source_repo):
    from gameplay_art import SUBJECT_ART_VERSION
    from godot_pipeline import GAME_ROLES, GodotPipeline
    from ui_text import UI_TEXT_VERSION

    if sys.version_info < (3, 11):
        raise Failure("environment_blocked", "Godot 工作流需要 Python 3.11 或更新版本")
    if args.from_art or args.from_documents:
        raise Failure("invalid_config", "Godot 工作流由 --resume 自动选取最近的有效断点")
    runs = Path(config["runs_dir"]).resolve()
    parent = None
    origin_id = args.repair or args.redevelop
    if origin_id:
        if not ID.fullmatch(origin_id):
            raise Failure("invalid_run_id", "来源运行编号无效")
        parent = contained(runs, origin_id)
        origin = document(parent, "run_manifest.json")
        if (origin.get("status") != "passed" or origin.get("workflow_version", 0) < 5
                or origin.get("input_mode") != OWN_REPO_MODE):
            raise Failure("resume_blocked", "返修或重新开发须从已交付的 Godot 运行开始")
    if args.repair:
        issue = document(args.issue_file.parent, args.issue_file.name)
        if not isinstance(issue.get("problem"), str) or not issue["problem"].strip():
            raise Failure("invalid_request", "工单须说明可复现的问题")
    if source_repo or parent:
        slug = origin.get("game_slug", "") if parent else args.game_slug or source_repo.name.lower()
        if not ID.fullmatch(slug):
            raise Failure("invalid_run_id", "请用 --game-slug 指定有效的 Git 子游戏名")
        feedback = [path.read_text(encoding="utf-8-sig") for path in args.feedback]
        request = (issue["problem"] if args.repair else
                   "根据已验收的策划文档和素材从头开发 Godot 工程。" if args.redevelop else
                   "策划从本轮源码快照提取主要功能。开发仅按交接文档与生成素材独立重建 Godot 游戏。")
        flow = Workflow(config, "production", request, feedback, args.run_id, repository_mode=OWN_REPO_MODE)
        version = max(UI_TEXT_VERSION, origin["workflow_version"]) if parent else UI_TEXT_VERSION
        flow.manifest.update(workflow_version=version, game_slug=slug, disable_thinking=args.disable_thinking)
        if args.repair:
            flow.manifest["repair_of"] = parent.name
            design_version = origin.get("design_version", origin["workflow_version"])
            flow.manifest["design_version"] = max(6, design_version) if issue.get("framing") else design_version
            flow.manifest["human_inputs"][0].update(source="reported_issue", issue="issue.json")
            write_json(flow.root / "issue.json", issue)
        elif args.redevelop:
            flow.manifest["redevelop_of"] = parent.name
            flow.manifest["design_version"] = origin.get("design_version", origin["workflow_version"])
            flow.manifest["human_inputs"][0].update(source="verified_parent_run", parent_run=parent.name)
        flow.flush()
    else:
        root = contained(runs, args.run_id)
        flow = Workflow.__new__(Workflow)
        flow.root, flow.id, flow.config, flow.backend = root, args.run_id, config, None

    with exclusive_lock(flow.root / "run.lock", "run_active", f"{flow.id} 已在运行"):
        try:
            if not source_repo and parent is None:
                flow.manifest = document(flow.root, "run_manifest.json")
                if flow.manifest["status"] == "passed":
                    flow.progress("本轮交付已完成")
                    return 0
                flow.feedback = tuple(item["path"] for item in flow.manifest["human_inputs"][1:])
                for stage in flow.manifest["stages"]:
                    if stage["status"] == "running":
                        stage.update(status="interrupted", error_code="process_interrupted")
                flow.manifest.update(status="running", resumed_at=now())
                flow.manifest.pop("finished_at", None)
                flow.flush()
                flow.progress("核对断点并继续")
            elif source_repo:
                flow.progress("冻结策划专用的源码快照")
                flow.freeze(source_repo)
            if prior_run := flow.manifest.get("repair_of") or flow.manifest.get("redevelop_of"):
                parent = contained(runs, prior_run)
                if "frozen" not in flow.manifest:
                    flow.progress(f"复用已验收交付 {prior_run}")
                    flow.freeze(reference_index=require_file(parent, REPO_INPUT))
            flow.check_frozen()
            config["disable_native_thinking"] = flow.manifest.get("disable_thinking", False)
            check_png = flow.manifest.get("design_version", flow.manifest["workflow_version"]) >= SUBJECT_ART_VERSION
            tools, checks = probe(config, phases=GAME_ROLES, check_sprite_png=check_png)
            flow.manifest["tools"] = checks
            flow.flush()
            dependencies = (*GODOT_REQUIREMENTS, "pillow") if check_png else GODOT_REQUIREMENTS
            require_environment(checks, dependencies)
            pipeline = GodotPipeline(flow, tools)
            if flow.manifest.get("redevelop_of"):
                pipeline.prepare_redevelopment(parent)
            elif parent and not pipeline.state.get("failure_report"):
                pipeline.prepare_visual_repair(parent, document(flow.root, "issue.json"))
            pipeline.run()
            flow.finish("passed")
            return 0
        except (Failure, OSError, ValueError, KeyError, ImportError, TimeoutExpired, KeyboardInterrupt) as error:
            failure = error if isinstance(error, Failure) else Failure(type(error).__name__, sanitize(str(error)))
            flow.finish("paused" if failure.code in GODOT_PAUSES else "failed", failure)
            print(f"{flow.id} {failure.code} {sanitize(str(failure))}", file=sys.stderr)
            return 130 if isinstance(error, KeyboardInterrupt) else 2


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Config file (defaults to workflow/config.local.json when present)")
    parser.add_argument("--models-config", type=Path, help="Local model JSON (defaults to workflow/models.local.json)")
    parser.add_argument("--runs-dir", type=Path)
    parser.add_argument("--proxy-url", help="Override the loopback capture URL for this invocation")
    commands = parser.add_subparsers(dest="action", required=True)
    preflight = commands.add_parser("preflight")
    preflight.add_argument("--repository", action="store_true", help="Check Godot production tools and model routing")
    smoke = commands.add_parser("smoke")
    mode = smoke.add_mutually_exclusive_group()
    mode.add_argument("--web", action="store_true")
    mode.add_argument("repo_path", nargs="?", type=Path, help="Local game source directory for an offline handoff test")
    mode.add_argument("--live-trace", dest="rehearsal", action="store_const", const="trace")
    mode.add_argument("--live-roles", dest="rehearsal", action="store_const", const="roles")
    mode.add_argument("--live-opus", dest="rehearsal", action="store_const", const="opus")
    smoke.add_argument("--simulate", choices=("pass", "missing", "fail-once", "always-fail", "reference"),
                       default="pass")
    smoke.add_argument("--run-id")
    production = commands.add_parser("run")
    production.add_argument("--live", action="store_true", help="Enable live mode for --request or --request-file")
    production.add_argument("--research-sample", action="store_true", help="Run the full workflow for a research sample")
    production.add_argument("--opus-planning", action="store_true",
                            help="Use Opus for the research sample planning stage")
    production.add_argument("--disable-thinking", action="store_true",
                            help="Explicitly disable DeepSeek thinking for this run")
    request = production.add_mutually_exclusive_group(required=True)
    request.add_argument("--request")
    request.add_argument("--request-file", type=Path)
    request.add_argument("repo_path", nargs="?", type=Path, help="Local source directory of your own game")
    request.add_argument("--resume", nargs="?", const=True, metavar="RUN_ID",
                         help="Resume a game run at a verified stage checkpoint")
    request.add_argument("--repair", metavar="RUN_ID", help="Repair a reported visual issue in a delivered Godot run")
    request.add_argument("--redevelop", metavar="RUN_ID", help="Create a new Godot game from verified design and assets")
    production.add_argument("--issue-file", type=Path, help="Visual issue JSON for --repair")
    production.add_argument("--feedback", type=Path, action="append", default=[])
    production.add_argument("--run-id")
    production.add_argument("--game-slug", help="Name the game's Git subfolder for a new Godot run")
    checkpoint = production.add_mutually_exclusive_group()
    checkpoint.add_argument("--from-art", action="store_true", help="Restart an interrupted repository run at material preparation")
    checkpoint.add_argument("--from-documents", action="store_true", help="Start fresh implementation from approved design and assets")
    audit_parser = commands.add_parser("trace-audit")
    audit_parser.add_argument("--raw", type=Path, required=True)
    audit_parser.add_argument("--out", type=Path, required=True)
    audit_parser.add_argument("--run-id")
    audit_parser.add_argument("--emit-redacted", action="store_true")
    audit_parser.add_argument("--opus-smoke", action="store_true", help="Verify the Opus text-only smoke trace")
    return parser.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = arguments(argv)
    flow = None
    try:
        local_config = ROOT / "workflow/config.local.json"
        config_path = args.config or (local_config if local_config.is_file() else None)
        config = load_config(config_path, runs_dir=str(args.runs_dir.resolve()) if args.runs_dir else None,
                             proxy_url=args.proxy_url)
        if args.action == "run":
            if (args.from_art or args.from_documents) and not args.resume:
                raise Failure("invalid_config", "指定断点需要与 --resume 一起使用")
            if isinstance(args.resume, str):
                if args.run_id and args.run_id != args.resume:
                    raise Failure("invalid_run_id", "--resume 与 --run-id 的运行编号须一致")
                args.run_id = args.resume
            if (args.request is not None or args.request_file is not None) and not args.live:
                raise Failure("invalid_config", "--request 和 --request-file 需要 --live")
            if args.redevelop and args.game_slug:
                raise Failure("invalid_config", "--redevelop 沿用原交付子游戏名")
            if bool(args.repair) != bool(args.issue_file) or (args.repair and args.game_slug):
                raise Failure("invalid_config", "--repair 与 --issue-file 一起使用，子游戏名沿用原交付")
        opus_short = args.action == "smoke" and args.rehearsal == "opus"
        opus_planning = args.action == "run" and args.opus_planning
        if opus_planning and not args.research_sample:
            raise Failure("invalid_config", "--opus-planning 需要 --research-sample")
        source_repo = getattr(args, "repo_path", None)
        repository_mode = OWN_REPO_MODE if source_repo else None
        if source_repo is not None:
            source_repo = source_repo.resolve()
            if Path(config["runs_dir"]).resolve().is_relative_to(source_repo):
                raise Failure("invalid_source_repo", "运行目录须位于源游戏目录之外")
            validate_source_directory(source_repo, config["thunderfall_reference"])
        from_delivery = args.action == "run" and (args.repair is not None or args.redevelop is not None)
        repository_rebuild = source_repo is not None or from_delivery or (args.action == "preflight" and args.repository)
        stack_selected = repository_rebuild
        godot_workflow = args.action == "run" and (source_repo is not None or from_delivery)
        if args.action == "run" and args.resume and args.run_id and ID.fullmatch(args.run_id):
            previous = Path(config["runs_dir"]) / args.run_id / "run_manifest.json"
            if previous.is_file():
                prior = read_json(previous)
                if prior.get("input_mode") == "reference_repo":
                    raise Failure("resume_blocked", "此运行的参考仓库生成入口已停用，原运行记录已保留")
                repository_rebuild = prior.get("input_mode") == OWN_REPO_MODE
                stack_selected = repository_rebuild and prior["workflow_version"] >= 4
                godot_workflow = repository_rebuild and prior["workflow_version"] >= 5
        config["repository_rebuild"] = repository_rebuild
        if opus_short:
            flow = Workflow(config, "research_live_opus", OPUS_PROMPT, run_id=args.run_id)
        if args.action in {"preflight", "run"} or (args.action == "smoke" and (args.rehearsal or source_repo)):
            config["models"] = load_models(args.models_config,
                                           opus_planning=opus_short or opus_planning or repository_rebuild)
        if opus_short:
            config["models"].require_key("design")
        if args.action == "preflight":
            from godot_pipeline import GAME_ROLES
            phases = GAME_ROLES if args.repository else ROLES
            config["models"].routes(phases)
            _, checks = probe(config, phases=phases, check_tap=args.repository, check_sprite_png=args.repository)
            print(json.dumps(checks, ensure_ascii=False, indent=2))
            required = (*GODOT_REQUIREMENTS, "pillow", "auth_available") if args.repository else (
                "claude", "mitmdump", "chromium", "auth_available", "proxy_port_available", "godot", "web_template")
            return 0 if all(checks[key] for key in required) else 2
        if godot_workflow:
            return run_godot(args, config, source_repo)
        if args.action == "run" and args.game_slug:
            raise Failure("invalid_config", "--game-slug 用于从源码启动新的 Godot 运行")
        if args.action == "trace-audit":
            mitmdump = mitmdump_command(config)
            if not mitmdump or (args.run_id and not ID.fullmatch(args.run_id)):
                raise Failure("invalid_config", "mitmdump 或运行编号无效")
            raw = args.raw.resolve()
            if not raw.is_relative_to(Path(config["traces_dir"]).resolve()) or raw.suffix != ".mitm":
                raise Failure("invalid_config", "原始 .mitm 须位于配置的外部抓包目录")
            print(json.dumps(audit(mitmdump, raw, args.out.resolve(), args.run_id, args.emit_redacted,
                                   expected_reply=OPUS_REPLY if args.opus_smoke else None),
                             ensure_ascii=False, indent=2))
            return 0
        rehearsal = None
        if args.action == "run" and args.resume:
            wait_for_pause_audit(config, args.run_id)
            tools, checks = probe(config)
            required = ["claude", "mitmdump", "proxy_port_available", "chromium"]
            if not stack_selected:
                required += ["godot", "web_template"]
            require_environment(checks, required)
            for phase in ROLES:
                config["models"].require_key(phase)
            if args.from_art:
                flow, develop_attempt, qa_start = resume_checkpoint(config, args.run_id, from_art=True)
            elif args.from_documents:
                flow, develop_attempt, qa_start = resume_checkpoint(config, args.run_id, from_documents=True)
            else:
                flow, develop_attempt, qa_start = resume_checkpoint(config, args.run_id)
            flow.progress("从已验证断点继续")
            disable_thinking = flow.manifest["routing"].get("thinking_override") == "disabled"
            options = getattr(flow, "resume_options", {"after_art": True, "develop_attempt": develop_attempt,
                                                       "qa_start": qa_start})
            live_run(flow, tools, checks, disable_thinking=disable_thinking, **options)
            flow.finish("passed")
            return 0
        if args.action == "run":
            request = REPO_REQUEST if source_repo else args.request
            if request is None:
                request = args.request_file.read_text(encoding="utf-8-sig")
            feedback = [path.read_text(encoding="utf-8-sig") for path in args.feedback]
            scope = "research_sample" if args.research_sample else "production"
            flow = Workflow(config, scope, request, feedback, args.run_id, repository_mode=repository_mode)
            flow.progress("开始环境检查")
        else:
            rehearsal = {"trace": trace_smoke, "roles": roles_smoke, "opus": opus_smoke}.get(args.rehearsal)
            if flow is None:
                scope = f"research_live_{args.rehearsal}" if rehearsal else "research_fixture"
                flow = Workflow(config, scope, REPO_REQUEST if source_repo else "研发测试夹具",
                                run_id=args.run_id, repository_mode=repository_mode)
        if args.action == "run" or rehearsal or args.web:
            tools, checks = probe(config, browser=args.action == "run" or args.web,
                                  phases=text_phases(rehearsal))
            flow.manifest["tools"] = checks
            flow.freeze(source_repo)
            if args.action == "run" or rehearsal:
                live_run(flow, tools, checks, rehearsal=rehearsal,
                         disable_thinking=args.action == "run" and args.disable_thinking)
            else:
                web_smoke(flow, tools, checks)
        else:
            from offline import Offline
            flow.freeze(source_repo)
            flow.backend = Offline(flow.root, args.simulate)
            flow.stages()
        flow.finish("passed")
        if opus_short:
            response = "、".join(flow.manifest["response_models"]) or "响应未提供 model 字段"
            print(f"{flow.id} passed · 请求模型 claude-opus-5-5 · 响应模型 {response} · opus_smoke.json")
        elif not flow.manifest.get("release"):
            print(f"{flow.id} passed")
        return 0
    except (Failure, OSError, ValueError, KeyError, ImportError, TimeoutExpired, KeyboardInterrupt) as error:
        if isinstance(error, Failure):
            failure = error
        elif isinstance(error, FileExistsError):
            failure = Failure("output_exists", "运行目录或产物路径已存在")
        else:
            failure = Failure(type(error).__name__, sanitize(str(error)))
        if flow:
            stages = flow.manifest["stages"]
            art_idle = (failure.code == "stage_timeout" and stages and stages[-1]["stage"].partition("-")[0] == "art")
            flow.finish("paused" if art_idle or failure.code == "seedream_incomplete" else "failed", failure)
        print(f"{flow.id + ' ' if flow else ''}{failure.code} {sanitize(str(failure))}", file=sys.stderr)
        return 130 if isinstance(error, KeyboardInterrupt) else 2


if __name__ == "__main__":
    raise SystemExit(main())
