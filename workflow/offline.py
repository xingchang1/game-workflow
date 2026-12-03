"""Explicitly simulated stage I/O used by research smoke and unit tests."""
import shutil
from build import IMPLEMENTATION, build_repository_web
from common import document, read_json, sha256, write_json
from contracts import ASSET_BRIEF, BRIEF_FIELDS, REPO_REVIEW_FIELDS, V2_REVIEW_FIELDS
from reference_input import REFERENCE_INPUT
from repository_input import REPO_INPUT, SOURCE_SPEC

from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures"


class Offline:
    source = "simulated_model_fixture"
    browser_source = "simulated_browser_fixture"

    def __init__(self, root, simulation="pass"):
        self.root = root
        self.simulation = simulation

    def command(self, phase, role):
        return ["offline_fixture", phase, role]

    def put(self, relative, text="研发测试夹具。"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")

    def invoke(self, phase, session, command, prompt, logfile):
        write_json(logfile, {"source": self.source, "session": session})
        repository = (self.root / REPO_INPUT).is_file()
        if phase == "design":
            for file in ("prd", "gdd", "acceptance"):
                if file == "gdd" and self.simulation == "missing":
                    continue
                self.put(f"design/{file}.md")
            if repository or (self.root / REFERENCE_INPUT).is_file():
                write_json(self.root / ASSET_BRIEF, {
                    "items": [{**dict.fromkeys(BRIEF_FIELDS, "研发测试夹具"), "id": "fixture-image"}],
                })
                self.put("design/audio.md")
                if session == "design":
                    self.put("design/reference_notes.md")
            if repository:
                snapshot = document(self.root, REPO_INPUT)
                first = next(item for item in snapshot["files"] if "snapshot" in item)
                self.put(SOURCE_SPEC, f"研发测试夹具。目录快照 {snapshot['snapshot_sha256']}，输入 {first['path']}。")
                if session == "design":
                    write_json(self.root / IMPLEMENTATION, {
                        "source_stack": "夹具中的 GDScript 片段",
                        "source_evidence": [first["path"]],
                        "target_stack": "HTML + JavaScript",
                        "reason": "夹具验证可用浏览器原生实现",
                    })
            if session == "design":
                plan = "web_plan.json" if repository else "offline/browser_plan.json"
                shutil.copy2(FIXTURES / plan, self.root / "design/browser_plan.json")
        elif phase == "art":
            self.put("design/art_direction.md")
            path = "game/assets/fixture.txt"
            self.put(path)
            write_json(self.root / "assets/asset_manifest.json", {"assets": [{
                "source": "offline_fixture", "license": "本项目原创研发夹具",
                "path": path, "purpose": "验证文件交接", "sha256": sha256(self.root / path),
            }]})
        elif phase == "code":
            self.put("development/code_reference.md")
        elif phase in {"develop", "repair"}:
            if self.simulation == "reference" and session == "develop-00":
                write_json(self.root / "development/handoff.json", {"status": "code_reference_needed"})
                version = {"runtime_version": "浏览器原生 JavaScript"} if repository else {"godot_version": "4.x"}
                write_json(self.root / "development/code_request.json", {"problem": "模拟输入", **version})
                return
            handoff = {"status": "ready"}
            if repository:
                self.put("game/public/index.html", '<!doctype html>\n'
                         '<html lang="en" data-game-state="WEB OK"><head><meta charset="utf-8">'
                         '<link rel="icon" href="data:,"><title>Workflow fixture</title></head><body>'
                         '<p>Repository fixture</p><script>addEventListener("keydown", event => {'
                         'if (event.code === "Space") document.documentElement.dataset.gameState = "SPACE OK";'
                         '});</script></body></html>')
                handoff.update(stack=document(self.root, IMPLEMENTATION)["target_stack"],
                               build={"mode": "static", "directory": "public"})
            else:
                shutil.copytree(FIXTURES / "web_game", self.root / "game", dirs_exist_ok=True)
            self.put("README.md")
            write_json(self.root / "development/handoff.json", handoff)
            write_json(self.root / "development/code_sources.json", {"sources": [], "reason": "研发测试夹具"})
            if phase == "repair":
                self.put("development/repair.md")
        elif phase == "qa":
            fields = REPO_REVIEW_FIELDS if repository else V2_REVIEW_FIELDS
            review = {key: {"status": "passed", "evidence": "模拟报告"} for key in fields}
            write_json(self.root / "qa/review.json", {**review, "issues": []})

    @property
    def build_source(self):
        return "repository_web_build_fixture" if (self.root / IMPLEMENTATION).is_file() else "simulated_godot_fixture"

    def build_command(self):
        return ["offline_fixture", "build"]

    def build(self, report):
        if (self.root / IMPLEMENTATION).is_file():
            build_repository_web(self.root, {}, {}, report)
            write_json(report, {**read_json(report), "scope": "research_fixture"})
            return
        self.put("web/index.html", "<p>研发测试夹具（模拟构建）</p>")
        write_json(report, {"source": self.build_source, "status": "passed"})

    def browser(self, directory, attempt):
        failed = (self.simulation == "always-fail" or (attempt == 0 and self.simulation == "fail-once"))
        result = {"source": self.browser_source, "status": "failed" if failed else "passed",
                  "cases": [], "reason": "模拟测试失败" if failed else "模拟测试通过"}
        write_json(directory / "browser.json", result)
        return result
