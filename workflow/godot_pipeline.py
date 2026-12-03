"""Document-first Godot production with resumable, evidence-driven testing."""
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
from time import sleep
from uuid import uuid4

from browser import DEFAULT_VIEWPORT, godot_viewport, run_browser, validate_godot_plan
from build import IMPLEMENTATION, export_web, validate_game, validate_implementation
from claude_runner import Claude
from common import Failure, ROOT, contained, document, require_file, sanitize, sha256, tree_hashes, write_json
from contracts import ASSET_BRIEF, delivery_files, package, priority_assets, validate_assets, validate_code
from delivery_trace import SEEDREAM_TRACE, event_counts, interaction_events, seedream_index, write_interactions
from full_trace import FULL_TRACE_VERSION, image_calls, verify_image_receipts
from gameplay_art import SUBJECT_ART_VERSION, inspect_cutout, inspect_sheet, sprite_expectations, subject_layouts
from git_delivery import deliver_game
from image_assets import prepare_priority_images
from local_delivery import FINAL, FINAL_GUIDE, LOCAL_TIMELINE, make_local_delivery, sync_final_trace
from models import configured_models
from repository_input import REPO_INPUT, SOURCE_SPEC
from ui_text import (UI_TEXT_HANDOFF, UI_TEXT_PLAN, UI_TEXT_VERSION, include_chinese_font, inspect_screenshot,
                     load_ui_text_handoff, validate_ui_text)

STACK = "Godot 4 + GDScript"
PLAN = "design/browser_plan.json"
DESIGN = (SOURCE_SPEC, "design/gdd.md", IMPLEMENTATION, ASSET_BRIEF, PLAN)
ASSETS = ("design/art_direction.md", "assets/asset_manifest.json", "assets/seedream/index.json")
DEVELOPMENT = ("game/project.godot", "game/export_presets.cfg", "README.md", "STRUCTURE.md",
               "development/handoff.json", "development/code_sources.json")
WEB_FILES = ("web/index.html", "web/index.js", "web/index.pck", "web/index.wasm")
TRACE = LOCAL_TIMELINE
GAME_ROLES = ("design", "develop", "repair")
RETRY_MODEL_ERRORS = {"stage_timeout", "upstream_unavailable", "trace_pending", "invalid_artifact", "missing_artifact"}

PLANNING = f"""
这是快速规格提取阶段。目标技术栈固定为 {STACK}。用精确、简短的文档提取原游戏的主要功能，优先写出核心操作、胜败、进度和可见反馈。按交付列表逐个落盘。规格和 GDD 各控制在约 1200 个汉字，保留核心参数及来源文件位置。源代码只供本阶段取证。

1. design/source_spec.md 记录主要功能、操作、核心规则和源码文件位置。原实现的次要变体只需概括。
2. design/gdd.md 写可玩的最小完整循环、画面/音效基线和验收项。优先让一条主路径可玩，然后补代表性内容。
3. design/implementation.json 的 source_stack 和 reason 均为非空字符串。target_stack 为 "{STACK}"，source_evidence 为快照索引中的原路径字符串数组。可在 source_stack 一个字符串里概括原语言、引擎、渲染和构建。
4. design/asset_brief.json 写 items 数组。确需出图的标为 P0，优先 1–4 张可复用图；其余可用程序绘制并标 P1。每项含 id、purpose、trigger、priority、view、composition、palette_material、background、safe_area、prompt。背景项 id 以 bg- 起头。程序绘制仍登记一项 P1。
5. design/browser_plan.json 用 "surface":"canvas"，cases 按顺序以 load、input 开头，最多 6 个可复现的用例。每项含 id、expected、steps。expected 是与 HTML 的 data-game-state 精确匹配的非空字符串，如 "title" 或 "playing|attack"。选用跨帧稳定、由游戏真实事件或状态驱动的标签，帧数、坐标和计时留作规格描述。重开可以回到先前状态。
   示例用例是 {{"id":"load","expected":"title","steps":[]}} 和 {{"id":"input","expected":"playing","steps":[{{"action":"press","key":"Enter"}}]}}。实际发出输入的用例须有步骤。press 和 hold 用 Playwright 键名，如 Space、ArrowRight、Escape 或 j。hold 的 ms 为 1 到 10000 的整数。click 用浏览器画布坐标，默认视口为 960×640，也可在 viewport 中指定 width 和 height。优先安排键盘操作和可复现的结算或重来。开发用 JavaScriptBridge 发布真实状态。
   玩法需要完整显示主角或关键单位时，在进入玩法的用例填 framing，例如 [{{"id":"hero","area":[0,80,960,480],"max_size":[300,260]}}]。area 是应容纳角色的 [x,y,宽,高]，max_size 是角色的尺寸上限，均使用游戏逻辑坐标。其他类型的游戏在顶层用 framing_not_applicable 字符串说明本局的画面约束。
用文件工具写齐本轮交付后简短返回。无需另写 PRD、音频或参考说明。
""".strip()

IMPLEMENT = f"""
按交接文档独立完成 {STACK} 工程。保留真实游戏状态和可玩的完整循环。入口场景、脚本和素材放 game/，以 Godot Compatibility 渲染；提供名称为 Web、platform 为 Web、variant/thread_support=false、variant/extensions_support=false 的导出预设。只用 res:// 相对资源路径。
对照浏览器计划实现输入和实际可观察的状态。在 Web 平台用 JavaScriptBridge 把真实的场景或行为状态写到 document.documentElement 的 data-game-state，测试会真实发送输入并核对状态和截图。调度已核验素材清单内的图片及回执。根据清单里的尺寸、用途和构图，用 Godot 按路径加载这些文件，在说明中记录实际用图，程序绘制其余画面和反馈。
若验收计划含 framing，将角色实际绘制边界发布到 document.documentElement.dataset.gameBounds，格式为按 id 索引的 [x,y,宽,高]。贴图精灵用实际节点变换乘以 Sprite2D.get_rect()，坐标与画面验收计划一致。
交付 README.md（Godot 打开方法、控制、运行和测试方式）、STRUCTURE.md（关键场景、脚本、资源和状态的路径/职责）及 development/code_sources.json（独立实现可用空 sources 和 reason）。完成工程和说明后再写 development/handoff.json，设 status=ready、stack={STACK}、build.mode=godot。调度据此接手构建和实机测试。
""".strip()


PLANNING_SUBJECTS = """
主体美术是策划必交项。先从原源码提取实际出现在玩法中的主体和关键姿态，包括玩家控制单位、AI 对手及决定交互的主要对象。记录各主体的源码依据、可辨认的造型与操作/AI 触发的姿态。主要主体优先于背景和装饰；上面的 1–4 张建议不限制所需的主体图。
角色叠到舞台上的部位须是 PNG alpha 透明。主体需求直接写透明背景，取消纸板、白底、米底和平面底色说明。实际有敌人的游戏须用至少一条真实操作路径看到敌人入场，再检查其贴图。
在 asset_brief.json 的对应素材项上添加 gameplay，例如 {"role":"player","evidence":"源码相对路径与行为依据","poses":{"idle":"待机的完整造型","attack":"攻击时可区分的姿势"}}。role 取 player（玩家控制）、opponent（对手）、interactive（核心交互物）。id 是运行和验收共用的素材 ID，主体图片为透明 P0，purpose 明确写在实际玩法画面渲染。真正静止的主体用一个姿态；随玩法可见变化的主体按原动作提取 2–6 种关键姿态，例如待机、移动、攻击、受击、蓄力或技能，按本游戏实际规则选择。调度为每种主要造型出独立的贴图或同角色多姿态图集，poses 的键序决定格子顺序。选择卡可复用这些图；对局使用同一张生成素材。几何绘制用于必要的特效、碰撞、HUD 等。若源码的核心画面确实没有需要生成图片的主体，才在顶层写 gameplay_art_not_applicable，说明依据。
在真实输入后的 browser_plan.json 用例上添加 sprites，例如 {"actor-player":"idle","actor-rival":"idle"}。键匹配素材 id，值匹配该主体 poses 中的键。每种实际出现的 role 至少覆盖一个代表主体；若该类别有变姿态的主体，用真实操作或可复现的 AI 反馈验收同一代表主体的至少两种姿态。例如入场验收双方待机，攻击后验收玩家攻击和对手受击。选择在正常玩法中可见且可稳定抓取的时点，并继续保留 framing。用例仍最多 6 项。
""".strip()

PLANNING_UI_TEXT = """
从源码提取玩家实际阅读的语言和关键界面文案，写入 browser_plan.json 的 ui_text。中文界面用 {"locale":"zh-CN","checks":{"load":["准确的标题"],"input":["进入玩法后可见的中文 HUD 标签"]}}。每条填写对应场景可稳定看到、确实要渲染的原文短语。暂停、结算和剧情等核心用例有中文时也可加检查。明确无文字的场景在 exemptions 用用例 ID 说明。其他语言或无文字游戏用对应 locale（无文字为 und）和 reason 说明源码证据。
""".strip()

IMPLEMENT_UI_TEXT = """
按 browser_plan.json 的 ui_text 在真实界面呈现指定语言和文案。旧规划没有 ui_text 时，在 development/ui_text.json 登记本轮实际语言及关键显示文案。中文结构为 {"locale":"zh-CN","checks":{"load":["屏幕实际标题"],"input":["游戏内实际 HUD 文案"]}}，checks 的键是冻结用例 ID，值是实机出现的文本数组。非中文或无文字界面写对应 locale 和 reason。已冻结的文案验收条件保持原样。
中文使用随工程交付的 res://assets/fonts/SourceHanSansCN-Regular.otf，调度会在导出前放入字体和许可证。绑定到真实 Godot 界面的 Theme、Label、Button、RichTextLabel，以及 _draw() 的 draw_string/draw_multiline_string 等所有会显示中文的绘制路径。使用 UTF-8，保留正常可读的字号、对比度和布局。HTML/CSS 字体只影响 HTML 元素，Windows 系统字体无法为 Godot Web 画布稳定提供中文字形。调度会从实际 Web 截图中识别计划要求的中文，缺字框、乱码和未出现的文案会触发返修。
""".strip()

IMPLEMENT_SUBJECTS = """
有 gameplay 的 P0 图是实际玩法主体素材。以 assets/asset_manifest.json 的 path 和 frames 为准，把每个主体真实渲染到对局或主要可玩场景，选择卡可复用。建议用 Sprite2D 的 texture 和 region_rect 切片。根据动作/AI 状态切换 Seedream 图集姿态，并保证关键姿态有可见时长。用动作切片及引擎动画表现主体，程序绘图承担 HUD、碰撞和附加特效。将姿态与绑定代码路径写入 STRUCTURE.md。
Web 平台从真正渲染的节点读取贴图路径、当前裁剪矩形和可见性，发布到 document.documentElement.dataset.gameSprites。格式为按素材 ID 索引的 {"texture":"res://assets/seedream/actor.png","region":[x,y,width,height],"visible":true}，region 对应当前 Sprite2D.region_rect，整图则使用实际贴图尺寸。只为实际在屏幕上绘制的节点报告 visible；实时更新，不从验收计划写固定值。测试会发送真实输入，并按生成回执核对相应主体在画面里的贴图和动作格。测试需要两个不同姿态时，应由游戏动作或 AI 反馈真正改变贴图裁剪。
""".strip()


class GodotPipeline:
    def __init__(self, flow, tools):
        self.flow = flow
        self.root = flow.root
        self.tools = tools
        self.config = flow.config
        self.models = configured_models(self.config)
        self.routes = self.models.routes(GAME_ROLES)
        if any(not self.models.text(phase)["model"].lower().startswith("deepseek-")
               for phase in ("develop", "repair")):
            raise Failure("invalid_models", "Godot 开发和返修须配置 DeepSeek")
        self.state = flow.manifest.setdefault("automation", {"attempt": 0, "checkpoints": {}})
        self.design_version = flow.manifest.get("design_version", flow.manifest["workflow_version"])
        self.subject_art = self.design_version >= SUBJECT_ART_VERSION
        self.check_ui_text = flow.manifest["workflow_version"] >= UI_TEXT_VERSION
        self.implementation_prompt = IMPLEMENT + ("\n\n" + IMPLEMENT_SUBJECTS if self.subject_art else "")
        if self.check_ui_text:
            self.implementation_prompt += "\n\n" + IMPLEMENT_UI_TEXT
        self.config.update(godot_pipeline=True, max_idle_retries=0)
        if flow.manifest.get("routing", {}).get("stages", self.routes) != self.routes:
            raise Failure("resume_blocked", "本轮模型路由发生变化，请恢复原配置")
        flow.manifest["routing"] = {"stages": self.routes, "recorder": "claude-tap"}
        flow.flush()

    def use(self, key, previous_stage=None):
        saved = self.state["checkpoints"].get(key)
        if saved is None and previous_stage:
            entry = next((stage for stage in reversed(self.flow.manifest["stages"])
                          if stage["stage"].split("-resume-", 1)[0] == previous_stage
                          and stage["status"] == "passed"), {})
            saved = entry.get("output_sha256")
        if saved is None:
            return False
        current = {name: sha256(require_file(self.root, name)) for name in saved}
        if current != saved:
            raise Failure("checkpoint_changed", f"断点 {key} 的交付文件发生变化")
        self.state["checkpoints"][key] = saved
        return True

    def save(self, key, files):
        self.state["checkpoints"][key] = {name: sha256(require_file(self.root, name)) for name in files}
        self.flow.flush()

    def capture(self):
        if self.flow.backend is None:
            try:
                from tap_recorder import TapCapture
            except (ImportError, OSError) as error:
                raise Failure("capture_unavailable", f"claude-tap 无法加载 · {sanitize(str(error))}") from error
            capture = self.network.enter_context(TapCapture(
                self.root, self.flow.id, self.routes, self.flow.progress,
                retry_delay=self.config["upstream_retry_delay"], viewer=self.config["tap_live_viewer"],
            ))
            self.flow.backend = Claude(self.config, self.tools, capture, self.root)
            self.flow.backend.progress = self.flow.progress
        return self.flow.backend.capture

    def model(self, phase, inputs, outputs, validator, instruction, iteration=None):
        self.capture()
        count = self.config["model_attempts"]
        note = instruction
        for attempt in range(count):
            try:
                self.flow.agent(phase, inputs, outputs, validator, iteration=iteration, extra=note)
                return
            except Failure as error:
                if error.code not in RETRY_MODEL_ERRORS or attempt + 1 == count:
                    raise
                if error.code == "upstream_unavailable":
                    self.flow.manifest["stages"][-1]["retained_gateway_failure"] = True
                note = instruction + f"\n上次需要修正的检查结果为 {sanitize(str(error))}。"
                self.flow.progress(f"{phase} 重试 {attempt + 2}/{count} · {sanitize(str(error))}")
                if error.code in {"upstream_unavailable", "trace_pending"}:
                    sleep(self.config["upstream_retry_delay"])

    def validate_stack(self):
        if validate_implementation(self.root)["target_stack"] != STACK:
            raise Failure("invalid_artifact", f"技术栈固定为 {STACK}")

    def validate_plan(self):
        checks = ((IMPLEMENTATION, self.validate_stack),
                  (PLAN, lambda: validate_godot_plan(document(self.root, PLAN),
                                                     require_framing=self.design_version >= 6,
                                                     require_ui_text=self.design_version >= UI_TEXT_VERSION)),
                  (ASSET_BRIEF, lambda: priority_assets(self.root)))
        errors = []
        for path, check in checks:
            try:
                check()
            except Failure as error:
                errors.append(f"{path} · {error}")
        if errors:
            raise Failure("invalid_artifact", " / ".join(errors))
        if self.subject_art:
            subject_layouts(document(self.root, ASSET_BRIEF), document(self.root, PLAN)["cases"])

    def prepare_design(self):
        if not self.use("design", "design") and not self.recover_design():
            instruction = PLANNING + ("\n\n" + PLANNING_SUBJECTS if self.subject_art else "")
            if self.design_version >= UI_TEXT_VERSION:
                instruction += "\n\n" + PLANNING_UI_TEXT
            self.model("design", (REPO_INPUT,), DESIGN, self.validate_plan, instruction)
        self.flow.manifest["implementation_sha256"] = sha256(self.root / IMPLEMENTATION)
        self.save("design", DESIGN)

    def recover_design(self):
        stage = next((entry for entry in reversed(self.flow.manifest["stages"])
                      if entry["stage"].split("-resume-", 1)[0] == "design" and entry.get("cli_session_id")), {})
        if stage.get("error_code") != "invalid_artifact" or not stage.get("cli_session_id"):
            return False
        return self.adopt_checkpoint("design", stage, DESIGN, self.validate_plan)

    def adopt_checkpoint(self, phase, stage, files, validate):
        session = stage["stage"]
        evidence = f"trace/attempts/{session}.jsonl"
        try:
            for name in files:
                require_file(self.root, name)
            with require_file(self.root, evidence).open(encoding="utf-8") as stream:
                proof = [json.loads(line) for line in stream]
            if not any(item.get("stage") == session and item.get("http") == 200 and item.get("complete")
                       and {"Write", "Edit"}.intersection(item.get("tools", ())) for item in proof):
                return False
            validate()
        except (Failure, ValueError):
            return False
        self.flow.step(f"{phase}-checkpoint", "workflow_validator", (evidence, *files), files,
                       ["workflow/godot_pipeline.py", "adopt_checkpoint"], validate, model_session=session)
        self.flow.progress(f"校验并复用 {session} 已交付的文件")
        return True

    def sprite_checks(self, cases):
        if not self.subject_art:
            return None
        layouts = subject_layouts(document(self.root, ASSET_BRIEF), cases)
        assets = document(self.root, ASSETS[1])["assets"]
        return sprite_expectations(layouts, cases, assets)

    def validate_art(self):
        validate_assets(self.root, require_priority=bool(priority_assets(self.root)))
        if self.subject_art:
            self.sprite_checks(document(self.root, PLAN)["cases"])

    def generate_art(self, root, items, stage):
        workers = min(len(items), self.config["seedream_workers"])
        self.flow.progress(f"Seedream 并发 {workers} 路 · {len(items)} 张 P0 图")
        with self.capture().images(stage) as record:
            for attempt in range(self.config["model_attempts"]):
                try:
                    prepare_priority_images(root, items, self.models.image(), workers, self.flow.progress,
                                            gameplay=self.subject_art, record=record, attempt=attempt + 1)
                    return
                except Failure as error:
                    if error.code != "seedream_incomplete" or attempt + 1 == self.config["model_attempts"]:
                        raise
                    self.flow.progress("Seedream 等待重试 · 已成功的图片从回执复用")
                    sleep(self.config["upstream_retry_delay"])

    def rejected_cutouts(self, items):
        specs = {item["id"]: item for item in items}
        rejected = []
        for receipt in document(self.root, ASSETS[1])["assets"]:
            name = receipt.get("brief_id")
            if name not in specs or receipt.get("generator") != "seedream" or name.startswith("bg-"):
                continue
            picture = require_file(self.root, receipt["path"]).read_bytes()
            poses = specs[name].get("gameplay", {}).get("poses") if self.subject_art else None
            try:
                inspect_sheet(picture, poses) if poses else inspect_cutout(picture)
            except Failure as error:
                self.flow.progress(f"素材复核失败 · {name} · {error}")
                rejected.append(name)
        return rejected

    def refresh_cutouts(self, items, rejected):
        self.state["cutout_refresh"] = rejected
        self.flow.flush()
        spec = {item["id"]: item for item in items}
        refresh = [
            {**spec[name], "background": "PNG alpha 透明，没有纸板、白底、米底、场景或投影",
             "prompt": spec[name]["composition"] + "。按既有构图画主体，主体之间完全透明。"}
            for name in rejected
        ]
        staging = contained(self.root, "assets/cutout-refresh")
        manifest = document(self.root, ASSETS[1])
        index = document(self.root, ASSETS[2])
        paths = tuple(f"game/assets/seedream/{name}.png" for name in rejected)
        outputs = (ASSETS[1], ASSETS[2], *paths)

        def replace():
            self.generate_art(staging, refresh, "art-refresh")
            obtained = {row["brief_id"]: row for row in document(staging, ASSETS[2])["assets"]}
            merged = [obtained.get(row.get("brief_id"), row) for row in manifest["assets"]]
            for name, relative in zip(rejected, paths):
                source = require_file(staging, relative)
                shutil.copy2(source, contained(self.root, relative))
                shutil.copy2(require_file(staging, f"assets/seedream/{name}.json"),
                             contained(self.root, f"assets/seedream/{name}.json"))
            write_json(self.root / ASSETS[1], {**manifest, "assets": merged})
            write_json(self.root / ASSETS[2], {**index, "assets": merged, "failures": {}})
            self.validate_art()

        self.flow.step("art-refresh", "seedream_images", (ASSET_BRIEF,), outputs,
                       ["workflow/image_assets.py", "prepare_priority_images"], replace)
        self.save("art-refresh", outputs)
        self.save("art", ASSETS)

    def prepare_art(self):
        items = priority_assets(self.root)
        pending = self.state.get("cutout_refresh")
        if pending:
            if not self.use("art-refresh", "art-refresh"):
                self.refresh_cutouts(items, pending)
            else:
                self.save("art", ASSETS)
                self.validate_art()
            return
        if self.use("art", "art"):
            self.validate_art()
            if self.check_ui_text and "qa" not in self.state["checkpoints"]:
                if rejected := self.rejected_cutouts(items):
                    self.refresh_cutouts(items, rejected)
            return

        def prepare():
            if items:
                self.generate_art(self.root, items, "art")
            else:
                write_json(self.root / ASSETS[2], {"assets": [], "failures": {}})
            records = document(self.root, ASSETS[2])["assets"]
            write_json(self.root / ASSETS[1], {"assets": records, "reason": "P0 实图由 Seedream 生成，其余按 GDD 程序绘制"})
            direction = ["# 素材交接", "", "按 GDD 实现画面、HUD 与反馈。"]
            direction.extend(["", *(f"- `{item['path']}` 用于 {item['purpose']}" for item in records)])
            (self.root / ASSETS[0]).write_text("\n".join(direction) + "\n", encoding="utf-8")
            self.validate_art()

        self.flow.step("art", "seedream_images", (ASSET_BRIEF,), ASSETS, ["workflow/image_assets.py"], prepare)
        self.save("art", ASSETS)

    def prepare_redevelopment(self, parent):
        origin = document(parent, "run_manifest.json")
        checkpoints = origin.get("automation", {}).get("checkpoints", {})
        validate_assets(parent, require_priority=bool(priority_assets(parent)))
        art = document(parent, ASSETS[1])["assets"]
        scope = (
            ("design", DESIGN, DESIGN, self.validate_plan),
            ("art", ASSETS, (*ASSETS, *(item["path"] for item in art)), self.validate_art),
        )
        for phase, outputs, files, validator in scope:
            if self.use(phase):
                continue
            approved = checkpoints.get(phase, {})
            if any(approved.get(name) != sha256(require_file(parent, name)) for name in outputs):
                raise Failure("resume_blocked", f"来源运行的 {phase} 与原验收校验值不一致")

            def reuse():
                for name in files:
                    target = contained(self.root, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(require_file(parent, name), target)
                validator()

            self.flow.step(f"{phase}-reused", "verified_parent_run", (), outputs,
                           ["workflow/godot_pipeline.py", "prepare_redevelopment"], reuse,
                           parent_run=parent.name)
            self.save(phase, outputs)

    def prepare_visual_repair(self, parent, issue):
        published = document(parent, "qa/report.json")
        if published.get("source") != "playwright_real_browser" or published.get("status") != "passed":
            raise Failure("repair_blocked", "原交付缺少通过的实机证据")
        names = ("game", "design", "assets", *DEVELOPMENT[2:])
        if (parent / UI_TEXT_HANDOFF).is_file():
            names += (UI_TEXT_HANDOFF,)
        files = list(delivery_files(parent, names))
        game = {name.as_posix(): sha256(file) for file, name in files if name.parts[0] == "game"}
        if not game or game != published.get("game_sha256"):
            raise Failure("repair_blocked", "原工程与已验收版本的校验值不符")
        plan = document(parent, PLAN)
        cases = validate_godot_plan(plan)
        case_id = issue.get("case")
        framing = issue.get("framing", [])
        text_spec = issue.get("ui_text")
        if not isinstance(framing, list) or not (framing or text_spec):
            raise Failure("invalid_request", "画面工单须提供 framing 或 ui_text 的可复测要求")
        screenshot_cases = []
        if framing:
            case = next((item for item in cases if item["id"] == case_id), None)
            if case is None:
                raise Failure("invalid_request", "画面位置工单须指定原验收用例")
            affected = {check.get("id") for check in framing if isinstance(check, dict)
                        and isinstance(check.get("id"), str)}
            case["framing"] = [check for check in case.get("framing", ()) if check["id"] not in affected] + framing
            screenshot_cases.append(case_id)
        text_checks = {}
        if text_spec is not None:
            text_checks = validate_ui_text(text_spec, cases, required=True)
            if not text_checks:
                raise Failure("invalid_request", "中文显示工单须指定截图里可识别的中文")
            plan["ui_text"] = text_spec
            screenshot_cases.extend(text_checks)
        validate_godot_plan(plan, require_framing=self.design_version >= 6)
        proof = {item["id"]: item for item in published["cases"]}
        shots = {}
        for name in dict.fromkeys(screenshot_cases):
            if proof.get(name, {}).get("status") != "passed" or proof[name].get("screenshot") != f"{name}.png":
                raise Failure("repair_blocked", f"工单缺少用例 {name} 的原始实机截图")
            shots[name] = require_file(parent, f"qa/screenshots/{name}.png")

        details = [issue["problem"]]
        if framing:
            details.append("按已冻结的 framing 条件复现并修正角色实际绘制")
        baseline = {name: inspect_screenshot(shots[name], expected) for name, expected in text_checks.items()}
        for name, result in baseline.items():
            if result["missing"]:
                details.append(f"原 Web 截图 {name} 未识别到 " + "、".join(result["missing"]))

        for source, relative in files:
            target = contained(self.root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        write_json(self.root / PLAN, plan)
        screenshots = []
        for source in shots.values():
            screenshot = f"qa/before/{source.name}"
            target = contained(self.root, screenshot)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            screenshots.append(screenshot)
        failure_report = "qa/reported-issue.json"
        write_json(self.root / failure_report, sanitize({
            **issue, "parent_run": parent.name, "screenshots": screenshots,
            "details": details, "baseline_ui_text": baseline,
        }))
        for phase, outputs, validator in (
            ("design", DESIGN, self.validate_plan),
            ("art", ASSETS, self.validate_art),
            ("develop", DEVELOPMENT, self.validate_game),
        ):
            self.flow.step(f"{phase}-reused", "verified_parent_run", (), outputs,
                           ["workflow/godot_pipeline.py", "prepare_visual_repair"], validator,
                           parent_run=parent.name)
            self.save(phase, outputs)
        self.flow.manifest["development_ready"] = True
        self.state.update(attempt=1, failure_report=failure_report, repair_limit=1 + self.config["max_repairs"])
        self.flow.flush()

    def validate_game(self):
        validate_game(self.root)
        handoff = document(self.root, "development/handoff.json")
        build = handoff.get("build")
        if (handoff.get("status") != "ready" or handoff.get("stack") != STACK
                or not isinstance(build, dict) or build.get("mode") != "godot"):
            raise Failure("invalid_artifact", "开发交接须为 ready、Godot 4 + GDScript、build.mode=godot")
        validate_code(self.root, allow_reuse=False)
        self.validate_art()

    def development_outputs(self):
        plan = document(self.root, PLAN)
        if self.check_ui_text and "ui_text" not in plan:
            return (*DEVELOPMENT, UI_TEXT_HANDOFF)
        return DEVELOPMENT

    def handoff_text_plan(self):
        self.use("ui-text")
        saved = self.state["checkpoints"].get("ui-text", {})
        relative = UI_TEXT_PLAN if UI_TEXT_PLAN in saved else UI_TEXT_HANDOFF
        return load_ui_text_handoff(self.root, relative)

    def browser_plan(self):
        plan = document(self.root, PLAN)
        if self.check_ui_text and "ui_text" not in plan:
            spec = self.handoff_text_plan()
            if UI_TEXT_PLAN not in self.state["checkpoints"].get("ui-text", {}):
                validate_ui_text(spec, plan["cases"], required=True)
                write_json(self.root / UI_TEXT_PLAN, spec)
                self.save("ui-text", (UI_TEXT_PLAN,))
            plan["ui_text"] = spec
        validate_godot_plan(plan, require_ui_text=self.check_ui_text)
        return plan

    def validate_development(self):
        self.validate_game()
        if self.check_ui_text and UI_TEXT_HANDOFF in self.development_outputs():
            plan = document(self.root, PLAN)
            validate_ui_text(self.handoff_text_plan(), plan["cases"], required=True)

    def recover_model_output(self, name, outputs):
        stage = next((entry for entry in reversed(self.flow.manifest["stages"])
                      if entry["stage"].split("-resume-", 1)[0] == name), None)
        return (stage and stage["status"] in {"interrupted", "failed"}
                and self.adopt_checkpoint(name, stage, outputs, self.validate_development))

    def prepare_game(self):
        if self.state.get("failure_report"):
            return
        outputs = self.development_outputs()
        if not self.use("develop", "develop-00") and not self.recover_model_output("develop-00", outputs):
            self.model("develop", (*DESIGN, *ASSETS), outputs, self.validate_development,
                       self.implementation_prompt, iteration=0)
        self.flow.manifest["development_ready"] = True
        self.save("develop", outputs)

    def archive_web(self):
        web = contained(self.root, "web")
        if web.is_dir():
            history = contained(self.root, "history")
            history.mkdir(exist_ok=True)
            web.rename(contained(history, f"web-{uuid4().hex[:10]}"))

    def build(self, attempt):
        key = f"build-{attempt:02d}"
        report = f"build/attempt-{attempt:02d}/report.json"
        if self.use(key, key):
            return report
        plan = self.browser_plan()
        fonts = ()
        if validate_ui_text(plan.get("ui_text"), plan["cases"]):
            fonts = include_chinese_font(self.root)
            self.flow.progress("构建携带中文字体 · Source Han Sans CN")
        self.archive_web()

        def export():
            try:
                export_web(self.root, self.tools["godot"], self.config, self.root / report)
            except Failure as error:
                if not (self.root / report).is_file():
                    write_json(self.root / report, {"status": "failed", "source": "godot_cli", "reason": str(error)})
                if error.code in {"invalid_artifact", "missing_artifact"}:
                    raise Failure("build_failed", str(error)) from error
                raise

        self.flow.step(key, "godot_cli", (*self.development_outputs(), *fonts), (report, *WEB_FILES),
                       [self.tools["godot"], "--headless", "--export-release", "Web"], export)
        self.save(key, (report, *WEB_FILES))
        return report

    def browser(self, attempt, build):
        directory = self.root / f"qa/attempt-{attempt:02d}"
        relative = (directory / "browser.json").relative_to(self.root).as_posix()
        plan = self.browser_plan()
        inputs = (PLAN, build, *WEB_FILES)
        if UI_TEXT_HANDOFF in self.development_outputs():
            inputs += (UI_TEXT_PLAN,)

        def play():
            report = run_browser(self.root / "web", plan, directory, self.config, repository=True,
                                 progress=self.flow.progress, sprites=self.sprite_checks(plan["cases"]))
            if report["status"] != "passed":
                raise Failure("qa_failed", "Playwright 核心路径未通过")

        self.flow.step(f"qa-{attempt:02d}", "playwright_real_browser", inputs, (relative,),
                       ["workflow/browser.py", "run_browser"], play)
        self.save("qa-browser", (relative, *WEB_FILES))
        return relative

    def failure(self, attempt, error):
        folder = f"qa/attempt-{attempt:02d}"
        browser = self.root / folder / "browser.json"
        build = self.root / f"build/attempt-{attempt:02d}/report.json"
        details = [str(error)]
        screenshots = []
        if error.code == "qa_failed" and browser.is_file():
            report = document(browser.parent, browser.name)
            details.extend(f"{case['id']} · 预期 {case.get('expected')}，实际 {case.get('actual')} · {case.get('error', '')}"
                           for case in report.get("cases", []) if case.get("status") == "failed")
            for case in report.get("cases", []):
                if (case.get("ui_text_result", {}).get("status") == "failed"
                        or any(item["status"] == "failed" for field in ("framing_results", "sprite_results")
                               for item in case.get(field, ()))):
                    screenshot = case.get("screenshot")
                    if screenshot and (browser.parent / screenshot).is_file():
                        screenshots.append(f"{folder}/{screenshot}")
            details.extend(report.get("page_errors", [])[:3])
            details.extend(report.get("runtime_errors", [])[:3])
            if report.get("error"):
                details.append(report["error"])
        elif build.is_file():
            report = document(build.parent, build.name)
            details.extend((report.get("commands") or [{}])[-1].get("output", "").splitlines()[-20:])
        output = f"{folder}/failure.json"
        write_json(self.root / output, {"error": error.code, "details": sanitize(details), "attempt": attempt,
                                        "screenshots": screenshots})
        self.flow.progress("待修复 · " + sanitize(" / ".join(details[:3]))[:700])
        return output

    def publish_qa(self, attempt, build, browser):
        report = document(self.root, browser)
        if report["status"] != "passed":
            raise Failure("qa_failed", "浏览器结果未通过")
        cases = report["cases"]
        self.validate_game()
        write_json(self.root / "qa/report.json", {**report, "browser_status": "passed", "attempt": attempt,
                   "build_report": "build/report.json", "browser_report": browser,
                   "game_sha256": self.game_hashes(),
                   "web_sha256": tree_hashes(self.root / "web")})
        shutil.copy2(self.root / build, self.root / "build/report.json")
        shots = []
        for case in cases:
            source = require_file((self.root / browser).parent, case["screenshot"])
            target = contained(self.root, Path("qa/screenshots") / source.name)
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(source, target)
            shots.append(target.relative_to(self.root).as_posix())
        self.flow.manifest["qa_status"] = "passed"
        self.save("qa", ("qa/report.json", "build/report.json", *shots, *WEB_FILES))
        self.flow.progress(f"实机验收通过 · {len(cases)}/{len(cases)} 条核心路径")

    def game_hashes(self):
        return {relative.as_posix(): sha256(file) for file, relative in delivery_files(self.root, ("game",))}

    def browser_viewport_changed(self, failure_report):
        if not failure_report:
            return False
        path = Path(failure_report).with_name("browser.json")
        if not (self.root / path).is_file():
            return False
        previous = document(self.root, path)
        return (previous["status"] == "failed"
                and previous.get("viewport", DEFAULT_VIEWPORT) != godot_viewport(document(self.root, PLAN)))

    def verify_game(self):
        if self.use("qa"):
            report = document(self.root, "qa/report.json")
            if report["web_sha256"] != tree_hashes(self.root / "web"):
                raise Failure("checkpoint_changed", "已验收的 Web 产物发生变化")
            if "game_sha256" in report and report["game_sha256"] != self.game_hashes():
                raise Failure("checkpoint_changed", "已验收的 Godot 工程发生变化")
            self.validate_game()
            return
        if self.use("qa-browser"):
            attempt = self.state["attempt"]
            self.publish_qa(attempt, f"build/attempt-{attempt:02d}/report.json", f"qa/attempt-{attempt:02d}/browser.json")
            return
        limit = self.state.get("repair_limit", self.config["max_repairs"])
        if self.flow.manifest.get("error_code") == "qa_retry_limit":
            limit = self.state["attempt"] + max(1, self.config["max_repairs"])
        previous_failure = self.state.get("failure_report")
        if self.browser_viewport_changed(previous_failure) and self.state.get("viewport_retest") != previous_failure:
            attempt = self.state["attempt"]
            if (self.root / f"build/attempt-{attempt:02d}/report.json").is_file():
                attempt += 1
            self.state.update(attempt=attempt, viewport_retest=previous_failure)
            limit = max(limit, attempt)
        self.state["repair_limit"] = limit
        self.flow.flush()
        while self.state["attempt"] <= limit:
            attempt = self.state["attempt"]
            failure_report = self.state.get("failure_report")
            if failure_report and attempt and self.browser_viewport_changed(failure_report):
                self.flow.progress("已对齐浏览器视口和验收计划 · 重建后直接复测")
            elif failure_report and attempt:
                repair = f"repair-{attempt:02d}"
                outputs = self.development_outputs()
                if not self.use(repair, repair) and not self.recover_model_output(repair, outputs):
                    self.flow.progress(f"修复构建或实机失败 · {failure_report}")
                    repair_inputs = (*DESIGN, *ASSETS, failure_report)
                    evidence = document(self.root, failure_report)
                    repair_inputs += tuple(evidence.get("screenshots") or
                                           ([evidence["screenshot"]] if evidence.get("screenshot") else ()))
                    if (self.root / UI_TEXT_PLAN).is_file():
                        repair_inputs += (UI_TEXT_PLAN,)
                    self.model("repair", repair_inputs, outputs,
                               self.validate_development, "只修复失败报告中可复现的阻断，保留冻结策划和测试。\n"
                               + self.implementation_prompt, iteration=attempt)
                self.save(repair, outputs)
                self.save("develop", outputs)
            try:
                self.use("design")
                self.use("art")
                build = self.build(attempt)
                browser = self.browser(attempt, build)
            except Failure as error:
                if error.code not in {"build_failed", "qa_failed"}:
                    raise
                self.flow.manifest["qa_status"] = "failed"
                self.state["failure_report"] = self.failure(attempt, error)
                self.state["attempt"] += 1
                self.flow.flush()
                continue
            self.publish_qa(attempt, build, browser)
            return
        raise Failure("qa_retry_limit", "自动返修已达到本轮上限，失败证据与工程断点已保存")

    def trace(self):
        assets = document(self.root, ASSETS[1])["assets"]
        full = self.flow.manifest["workflow_version"] >= FULL_TRACE_VERSION
        inherited = self.flow.manifest.get("redevelop_of") or self.flow.manifest.get("repair_of")
        generated = image_calls(self.root)
        if full:
            refreshed = set(self.state.get("cutout_refresh", ()))
            verify_image_receipts(generated, [asset for asset in assets
                                  if not inherited or asset.get("brief_id") in refreshed])
        if self.use("trace"):
            return
        self.flow.progress("核对 Claude Code 与 Seedream 的原始请求和响应")
        attempts = self.root / "trace/attempts"
        combined = self.root / TRACE[1]
        required = {stage.get("model_session", stage["stage"]) for stage in self.flow.manifest["stages"]
                    if stage["status"] == "passed" and (stage.get("correlation") or stage.get("model_session"))}
        verified = set()
        models = set()
        calls = []
        counts = Counter({"messages": 0, "token_count": 0, "image": 0})
        for path in sorted(attempts.glob("*.jsonl")):
            with path.open(encoding="utf-8") as stream:
                calls.extend(json.loads(line) for line in stream)
        calls.extend(generated)
        for value in calls:
            kind = value.get("kind", "messages")
            counts[kind] += 1
            if value.get("http") == 200 and value.get("complete"):
                if kind == "messages":
                    verified.add(value["stage"])
                if value.get("model_returned"):
                    models.add(value["model_returned"])
        if not required or not required <= verified:
            raise Failure("trace_pending", "已完成的文本模型阶段缺少 claude-tap 的完整 HTTP/SSE 证据")
        events = interaction_events(self.root, self.flow.manifest, calls)
        write_interactions(combined, events)
        write_json(self.root / SEEDREAM_TRACE, seedream_index(self.root, self.flow.manifest, generated))
        write_json(self.root / TRACE[0], {"source": "claude-tap", "status": "verified", "redaction": "not_exported",
                   "calls": len(calls), "call_counts": dict(counts), "event_counts": event_counts(events),
                   "response_models": sorted(models), "verified_stages": sorted(required), "image_source_run": inherited,
                   "design_source_run": inherited,
                   "interactions": TRACE[1], "local_database": "trace/claude-tap.sqlite3",
                   "build_report": "build/report.json", "playtest_report": "qa/report.json",
                   "seedream": SEEDREAM_TRACE, "database_scope": "local_delivery"})
        self.flow.manifest["trace_status"] = "verified"
        self.flow.manifest["response_models"] = sorted(models)
        self.save("trace", (*TRACE, SEEDREAM_TRACE))

    def finish_local_delivery(self):
        target = contained(self.root, FINAL)
        sync_final_trace(self.root, target, self.flow.manifest)
        self.flow.flush()
        self.flow.progress(f"本机交付目录 {target}")

    def run(self):
        self.flow.backend = None
        with ExitStack() as self.network:
            self.prepare_design()
            self.prepare_art()
            self.prepare_game()
            self.verify_game()
        if self.use("local-delivery"):
            self.finish_local_delivery()
            return
        self.trace()
        trace_files = (*TRACE, SEEDREAM_TRACE) if (self.root / SEEDREAM_TRACE).is_file() else TRACE
        if not self.use("package"):
            model_summary = "\n".join(
                f"- {phase} 请求 `{route['model']}`（`{route['profile']}`）"
                for phase, route in self.routes.items())
            observed = "、".join(self.flow.manifest["response_models"])
            (self.root / "MODEL.md").write_text(
                f"# 模型与轨迹\n\n{model_summary}\n\n实际返回模型 {observed}。\n\n"
                "Claude Code 和 Seedream 的请求摘要见 `trace/interactions.jsonl`。"
                "Seedream 生成回执见 `assets/asset_manifest.json`。实机复核见 `qa/report.json`。\n",
                encoding="utf-8")
            if not (self.root / "release.zip").exists():
                self.flow.step("package", "workflow_packager", ("qa/report.json", *trace_files), ("release.zip",),
                               ["workflow/contracts.py", "package"], lambda: package(self.root, self.flow.manifest))
            self.flow.manifest["release"] = "release.zip"
            self.save("package", ("release.zip",))
        if not self.use("git"):
            self.flow.step("git", "git", ("release.zip", "qa/report.json", *trace_files), ("delivery/git.json",),
                           [self.tools["git"], "commit"], lambda: deliver_game(
                               self.tools["git"], ROOT, self.root, self.flow.manifest["game_slug"], self.flow.id,
                               self.config["delivery_remote"], self.flow.progress))
            self.save("git", ("delivery/git.json",))
        delivery_outputs = (FINAL_GUIDE, *(f"{FINAL}/{name}" for name in LOCAL_TIMELINE))
        self.flow.step("local-delivery", "workflow_packager", ("delivery/git.json", "qa/report.json", *trace_files),
                       delivery_outputs, ["workflow/local_delivery.py", "make_local_delivery"],
                       lambda: make_local_delivery(self.root, self.flow.manifest))
        self.save("local-delivery", delivery_outputs)
        self.finish_local_delivery()
