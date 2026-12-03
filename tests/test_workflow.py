"""Standard-library research tests for the handoffs and release gates."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))
from browser import validate_godot_plan, validate_plan, validate_repository_plan
from build import IMPLEMENTATION, build_repository_web, validate_game, web_build_plan
from claude_runner import Claude
from common import Failure, load_config, read_json, sanitize, sha256, tree_hashes, write_json
from contracts import ASSET_BRIEF, BRIEF_FIELDS, package, validate_assets, validate_review
from models import EXAMPLE, ROLES, configured_models, load_models
from offline import Offline
from reference_input import REFERENCE_INPUT
from repository_input import REPO_INPUT, SOURCE_SPEC, validate_source_directory
from run import Workflow, arguments, gateway_failure, main, resume_checkpoint
from trace import copy_record, inspect, parse_body


class Workflows(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "runs"
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch, prefix="unit-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "config.json"
        write_json(self.config, {"max_repairs": 1})

    def run_workflow(self, run_id, scenario):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = main(["--config", str(self.config), "--runs-dir", str(self.root),
                         "smoke", "--run-id", run_id, "--simulate", scenario])
        return code, read_json(self.root / run_id / "run_manifest.json")

    def test_godot_playtest_accepts_restarting_to_the_initial_state(self):
        plan = {"surface": "canvas", "cases": [
            {"id": "load", "expected": "menu", "steps": []},
            {"id": "input", "expected": "playing", "steps": [{"action": "press", "key": "Enter"}]},
            {"id": "restart", "expected": "menu", "steps": [{"action": "press", "key": "Escape"}]},
        ], "comparison": {"scenario": "Additional design notes"}}
        self.assertEqual(validate_godot_plan(plan), plan["cases"])
        with self.assertRaises(Failure):
            validate_repository_plan(plan)

    def test_godot_playtest_validates_actor_framing(self):
        framing = {"id": "hero", "area": [0, 80, 960, 480], "max_size": [300, 260]}
        plan = {"surface": "canvas", "cases": [
            {"id": "load", "expected": "menu", "steps": []},
            {"id": "input", "expected": "playing", "steps": [{"action": "press", "key": "Enter"}],
             "framing": [framing]},
        ]}
        self.assertEqual(validate_godot_plan(plan, require_framing=True)[1]["framing"], [framing])
        for field, invalid in (("area", [0, 80, 0, 480]), ("max_size", [300, True])):
            with self.subTest(field=field):
                bad = {**framing, field: invalid}
                plan["cases"][1]["framing"] = [bad]
                with self.assertRaisesRegex(Failure, "input 的画面检查"):
                    validate_godot_plan(plan)
        del plan["cases"][1]["framing"]
        self.assertEqual(validate_godot_plan(plan), plan["cases"])
        with self.assertRaisesRegex(Failure, "缺少画面验收"):
            validate_godot_plan(plan, require_framing=True)
        plan["framing_not_applicable"] = "This fixture shows only text."
        self.assertEqual(validate_godot_plan(plan, require_framing=True), plan["cases"])

    def test_visual_repair_arguments(self):
        parsed = arguments(["run", "--repair", "parent-run", "--issue-file", "issue.json", "--run-id", "repair-run"])
        self.assertEqual((parsed.repair, parsed.issue_file, parsed.run_id), ("parent-run", Path("issue.json"), "repair-run"))

    def test_stage_handoffs(self):
        code, manifest = self.run_workflow("handoff", "pass")
        self.assertEqual(code, 0)
        self.assertEqual([stage["stage"] for stage in manifest["stages"]],
                         ["design", "art", "develop-00", "build-00", "browser-00", "qa-00"])
        self.assertEqual(manifest["trace_status"], "not_applicable")
        self.assertEqual(manifest["scope"], "research_fixture")
        for stage in manifest["stages"]:
            self.assertTrue(stage["command"])
            self.assertGreaterEqual(stage["seconds"], 0)
            for relative in stage["inputs"] + stage["outputs"]:
                self.assertTrue((self.root / "handoff" / relative).is_file(), relative)
        self.assertEqual(manifest["qa_status"], "passed")
        self.assertFalse((self.root / "handoff" / "release.zip").exists())

    def test_claude_uses_exact_frozen_role(self):
        self.assertEqual(self.run_workflow("role", "pass")[0], 0)
        workspace = self.root / "role"
        backend = Claude(load_config(), {"claude": "claude.exe"}, None, workspace)
        command = backend.command("develop", "godot-developer")
        spec = read_json(workspace / command[command.index("--agents") + 1])
        self.assertEqual(spec["godot-developer"]["model"], "inherit")
        self.assertEqual(command[command.index("--model") + 1], "deepseek-flash")
        self.assertIn("HUD", spec["godot-developer"]["prompt"])
        self.assertNotIn("--bare", command)

    def test_frozen_sources_ignore_only_generated_bytecode(self):
        flow = Workflow(load_config(runs_dir=str(self.root)), "research_fixture", "test", run_id="cache")
        flow.freeze()
        bytecode = flow.root / "workflow/__pycache__/common.cpython-312.pyc"
        bytecode.parent.mkdir()
        bytecode.write_bytes(b"test bytecode fixture")
        flow.check_frozen()
        (flow.root / "workflow/common.py").write_text("# changed source\n", encoding="utf-8")
        with self.assertRaises(Failure) as error:
            flow.check_frozen()
        self.assertEqual(error.exception.code, "frozen_files_changed")

    def test_terminal_marks_incomplete_developer_handoff_as_failed(self):
        class IncompleteDeveloper(Offline):
            def invoke(self, phase, *arguments):
                result = super().invoke(phase, *arguments)
                if phase == "develop":
                    (self.root / "README.md").unlink()
                return result

        flow = Workflow(load_config(runs_dir=str(self.root)), "research_sample", "test", run_id="progress")
        flow.freeze()
        flow.backend = IncompleteDeveloper(flow.root)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with self.assertRaises(Failure) as error:
                flow.stages()
            flow.finish("failed", error.exception)
        self.assertEqual(flow.manifest["stages"][-1]["stage"], "develop-00")
        self.assertEqual(flow.manifest["stages"][-1]["status"], "failed")
        self.assertIn("[==-----] 2/7 progress 开始 开发", output.getvalue())
        self.assertIn("运行失败", output.getvalue())
        self.assertIn("README.md", output.getvalue())

    def test_opus_planning_fixture_is_read_by_flash_and_seedream_handoff_matches(self):
        class OpusHandoff(Offline):
            def invoke(self, phase, session, command, prompt, logfile):
                if phase == "design":
                    reference = (self.root / REFERENCE_INPUT).read_text(encoding="utf-8")
                    assert "works/thunderfall/data.js" in reference and "fixture-stage-source" in reference
                if phase == "art":
                    plan = read_json(self.root / ASSET_BRIEF)["items"][0]
                    assert (self.root / "design/prd.md").read_text(encoding="utf-8").strip()
                    assert (self.root / "design/audio.md").read_text(encoding="utf-8").strip()
                    manifest = read_json(self.root / "run_manifest.json")
                    assert manifest["stages"][0]["model"] == "claude-opus-5-5"
                super().invoke(phase, session, command, prompt, logfile)
                if phase == "art":
                    path = self.root / "assets/asset_manifest.json"
                    manifest = read_json(path)
                    manifest["assets"][0].update(generator="seedream", brief_id=plan["id"],
                                                 prompt=plan["prompt"], model="fixture-seedream",
                                                 request_id="fixture-image-1")
                    write_json(path, manifest)

        ref = self.root / "readonly-reference-fixture"
        ref.mkdir()
        source = ref / "data.js"
        source.write_text("\n" * 89 + "fixture-stage-source\n" * 16, encoding="utf-8")
        config = load_config(runs_dir=str(self.root), thunderfall_reference=str(ref))
        local_example = read_json(EXAMPLE)
        local_example["default_agent_profile"] = "ark_text"
        path = self.root / "model-fixture.json"
        write_json(path, local_example)
        config["models"] = load_models(path, opus_planning=True)
        flow = Workflow(config, "research_sample", "test", run_id="mixed-handoff")
        flow.freeze()
        flow.backend = OpusHandoff(flow.root, "reference")
        with contextlib.redirect_stdout(io.StringIO()):
            flow.stages()
        stages = {entry["stage"]: entry for entry in flow.manifest["stages"]}
        for phase in ("art", "code", "develop-00", "develop-01", "qa-00"):
            self.assertEqual(stages[phase]["profile"], "ark_text")
        self.assertEqual(stages["design"]["output_sha256"][ASSET_BRIEF],
                         stages["art"]["input_sha256"][ASSET_BRIEF])
        self.assertIn("development/code_reference.md", stages["develop-01"]["inputs"])
        self.assertEqual(source.read_text(encoding="utf-8").count("fixture-stage-source"), 16)
        manifest = flow.root / "assets/asset_manifest.json"
        invalid = read_json(manifest)
        invalid["assets"][0]["brief_id"] = "missing"
        write_json(manifest, invalid)
        with self.assertRaisesRegex(Failure, "Seedream"):
            validate_assets(flow.root)

    def test_own_game_directory_routes_to_opus_and_hands_off_to_flash(self):
        repo = self.root / "项目夹具"
        game = repo / "game"
        game.mkdir(parents=True)
        source = game / "main.gd"
        source.write_text("# current own game fixture\n", encoding="utf-8")
        (game / "settings.json").write_text('{"api_key": "dummy-test-secret"}', encoding="utf-8")
        (game / "asset.png").write_bytes(b"synthetic binary fixture")
        (game / ".env").write_text("SECRET=dummy-value", encoding="utf-8")
        write_json(game / "models.local.json", {"key": "opaque-test-secret"})
        (game / "node_modules").mkdir()
        (game / "node_modules/vendor.js").write_text("// generated dependency", encoding="utf-8")
        (repo / "outside.gd").write_text("# outside the selected game", encoding="utf-8")
        config = read_json(self.config)
        profiles = read_json(EXAMPLE)
        profiles["default_agent_profile"] = "ark_text"
        models = self.root / "repo-models.json"
        write_json(models, profiles)
        with (patch("run.probe") as probe, patch("run.live_run") as live,
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors):
            code = main(["--config", str(self.config), "--models-config", str(models),
                         "--runs-dir", str(self.root), "smoke", str(game),
                         "--simulate", "reference", "--run-id", "repo-handoff"])
        self.assertEqual(code, 0, errors.getvalue())
        probe.assert_not_called()
        live.assert_not_called()
        out = self.root / "repo-handoff"
        index = read_json(out / REPO_INPUT)
        self.assertRegex(index["snapshot_sha256"], r"^[0-9a-f]{64}$")
        files = {entry["path"]: entry for entry in index["files"]}
        self.assertEqual(set(files), {"asset.png", "main.gd", "settings.json"})
        self.assertEqual(files["asset.png"]["availability"], "inventory_only")
        self.assertEqual(files["settings.json"]["availability"], "excluded_content")
        restored = (out / files["main.gd"]["snapshot"]).read_text(encoding="utf-8")
        self.assertEqual(restored, "# current own game fixture\n")
        self.assertEqual(files["main.gd"]["sha256"], sha256(source))
        source.write_text("# later source edit\n", encoding="utf-8")
        self.assertEqual((out / files["main.gd"]["snapshot"]).read_text(encoding="utf-8"), restored)
        self.assertIn(index["snapshot_sha256"], (out / SOURCE_SPEC).read_text(encoding="utf-8"))
        manifest = read_json(out / "run_manifest.json")
        self.assertEqual(manifest["input_mode"], "own_game_repo")
        self.assertEqual(manifest["scope"], "research_fixture")
        stages = {entry["stage"]: entry for entry in manifest["stages"]}
        self.assertEqual(stages["design"]["profile"], "claude")
        self.assertIn(REPO_INPUT, stages["design"]["inputs"])
        for stage in ("art", "code", "develop-00", "develop-01", "qa-00"):
            self.assertEqual(stages[stage]["profile"], "ark_text")
            self.assertIn(SOURCE_SPEC, stages[stage]["inputs"])
            self.assertNotIn(REPO_INPUT, stages[stage]["inputs"])
            self.assertNotIn("references/code_index.json", stages[stage]["inputs"])
            self.assertEqual(stages["design"]["output_sha256"][SOURCE_SPEC],
                             stages[stage]["input_sha256"][SOURCE_SPEC])
        self.assertEqual({case["id"] for case in validate_repository_plan(read_json(out / "design/browser_plan.json"))},
                         {"load", "input"})
        self.assertIn("behavior_match", read_json(out / "qa/review.json"))
        stack = read_json(out / IMPLEMENTATION)
        self.assertEqual(stack["source_evidence"], ["main.gd"])
        self.assertEqual(stack["target_stack"], "HTML + JavaScript")
        self.assertIn(IMPLEMENTATION, stages["develop-01"]["inputs"])
        self.assertIn(IMPLEMENTATION, stages["qa-00"]["inputs"])
        self.assertNotIn("game/project.godot", stages["build-00"]["inputs"])
        self.assertFalse((out / "game/project.godot").exists())
        self.assertEqual((out / "web/index.html").read_bytes(), (out / "game/public/index.html").read_bytes())
        self.assertEqual(read_json(out / "build/report.json")["mode"], "static")

        write_json(self.config, {**config, "thunderfall_reference": str(game)})
        with (patch("run.probe") as probe, patch("run.live_run") as live,
              contextlib.redirect_stderr(io.StringIO()) as errors):
            code = main(["--config", str(self.config), "--models-config", str(models),
                         "--runs-dir", str(self.root), "run", str(game),
                         "--run-id", "designated-reference"])
        self.assertEqual(code, 2)
        probe.assert_not_called()
        live.assert_not_called()
        self.assertIn("命中配置中的参考项目目录", errors.getvalue())
        self.assertNotIn("--reference-repo", errors.getvalue())
        self.assertFalse((self.root / "designated-reference").exists())

    def test_source_directory_validation_ignores_project_markers(self):
        source = self.root / "own-game"
        source.mkdir()
        write_json(source / "metadata.json", {"id": "thunderfall", "creator": {"name": "jackroc"}})
        (source / "README.md").write_text("# 雷霆战机 · 天穹远征 / THUNDERFALL\n", encoding="utf-8")
        validate_source_directory(source, self.root / "configured-reference")

    def test_repository_qa_accepts_evidence_lists_and_keeps_findings(self):
        path = "qa/review.json"
        review = {
            "behavior_match": {"status": "failed", "evidence": ["Observed state", "Expected state"]},
            "ui_feedback_match": {"status": "passed", "evidence": "The HUD updated"},
            "asset_coverage": {"status": "passed", "evidence": ["Screenshot shows the asset"]},
            "issues": [{"owner": "develop", "problem": "State mismatch", "evidence": ["Case 1"]}],
        }
        write_json(self.root / path, review)
        self.assertEqual(validate_review(self.root, path, version=4, repository=True), review)
        for invalid in ([], [" "], ["Valid text", 3]):
            with self.subTest(evidence=invalid):
                review["behavior_match"]["evidence"] = invalid
                write_json(self.root / path, review)
                with self.assertRaisesRegex(Failure, "behavior_match.*evidence"):
                    validate_review(self.root, path, version=4, repository=True)

    def test_repository_arguments_accept_paths_and_resume_ids_directly(self):
        self.assertEqual(arguments(["run", str(self.root)]).repo_path, self.root)
        self.assertEqual(arguments(["run", "--resume", "example-run"]).resume, "example-run")
        self.assertTrue(arguments(["run", "--live", "--resume", "--run-id", "example-run"]).resume)
        with patch("run.wait_for_pause_audit", side_effect=Failure("fixture", "stop before any model call")) as wait:
            with contextlib.redirect_stderr(io.StringIO()):
                result = main(["--models-config", str(EXAMPLE), "run", "--resume", "example-run"])
        self.assertEqual(result, 2)
        self.assertEqual(wait.call_args.args[1], "example-run")

    def test_legacy_gateway_timeout_is_recognized_for_resuming(self):
        flow = SimpleNamespace(root=self.root)
        stage = {"stage": "design", "error_code": "claude_failed"}
        for status, expected in ((504, True), (403, False)):
            with self.subTest(status=status):
                write_json(self.root / "local_cli/design.json", {
                    "session": "design", "exit_code": 1, "events": [
                        {"type": "assistant", "error": "server_error"},
                        {"type": "result", "is_error": True, "result": f"API Error: {status} Gateway response"},
                    ],
                })
                self.assertIs(gateway_failure(flow, stage), expected)

    def test_removed_repository_flags_are_rejected(self):
        for option in ("--own-game-repo", "--reference-repo"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                main(["run", option, str(self.root)])
            self.assertEqual(error.exception.code, 2)

    def test_repository_build_commands_use_selected_stack_and_fresh_output(self):
        game = self.root / "game"
        game.mkdir()
        write_json(self.root / REPO_INPUT, {"files": [{"path": "package.json"}]})
        write_json(self.root / IMPLEMENTATION, {"source_stack": "Web JavaScript", "target_stack": "TypeScript",
                                               "source_evidence": ["package.json"], "reason": "test"})
        script = game / "test_builder.py"
        script.write_text(
            "from pathlib import Path\nimport os\n"
            "assert not os.environ.get('OPUS_GATEWAY_API_KEY')\n"
            "assert Path.cwd().name == 'game'\n"
            "web = Path(os.environ['GAME_WORKFLOW_WEB_OUTPUT'])\n"
            "(web / 'index.html').write_text('<p>build output</p>', encoding='utf-8')\n",
            encoding="utf-8")
        handoff = self.root / "development/handoff.json"
        build = {"mode": "command", "commands": [["python", "test_builder.py"]]}
        write_json(handoff, {"status": "ready", "stack": "Godot", "build": build})
        with self.assertRaisesRegex(Failure, "技术栈"):
            web_build_plan(self.root)
        write_json(handoff, {"status": "ready", "stack": "TypeScript", "build": build})
        report = self.root / "build/report.json"
        with patch.dict(os.environ, {"OPUS_GATEWAY_API_KEY": "synthetic-test-credential"}):
            build_repository_web(self.root, load_config(), {}, report)
        self.assertEqual((self.root / "web/index.html").read_text(encoding="utf-8"), "<p>build output</p>")
        result = read_json(report)
        self.assertEqual((result["mode"], result["status"], result["commands"][0]["exit_code"]),
                         ("command", "passed", 0))

    def test_repository_preflight_requires_godot_and_tap(self):
        checks = dict.fromkeys(("claude", "chromium", "auth_available", "git", "claude_tap", "godot", "web_template",
                                "pillow"), True)
        with patch("run.probe", return_value=({}, checks)) as probe, contextlib.redirect_stdout(io.StringIO()):
            code = main(["--models-config", str(EXAMPLE), "preflight", "--repository"])
            checks["godot"] = None
            missing_engine = main(["--models-config", str(EXAMPLE), "preflight", "--repository"])
        self.assertEqual(code, 0)
        self.assertEqual(missing_engine, 2)
        self.assertEqual(probe.call_args.args[0]["models"].text_name("design"), "claude")

    def test_opus_missing_key_stops_before_probe_and_writes_pending_report(self):
        out = io.StringIO()
        with (patch.dict(os.environ, {"OPUS_GATEWAY_API_KEY": ""}), patch("run.probe") as probe,
              contextlib.redirect_stderr(out)):
            result = main(["--models-config", str(EXAMPLE), "--runs-dir", str(self.root),
                           "smoke", "--live-opus", "--run-id", "opus-no-key"])
        self.assertEqual(result, 2)
        probe.assert_not_called()
        self.assertIn("design · Profile claude", out.getvalue())
        report = read_json(self.root / "opus-no-key/opus_smoke.json")
        self.assertEqual(report["status"], "pending_live_test")
        self.assertEqual(report["request_models_observed"], [])
        self.assertIsNone(report["trace"])

    def test_design_resume_preserves_existing_files_and_art_retries_in_place(self):
        class TimedOutDesign(Offline):
            def invoke(self, phase, *args):
                if phase == "design":
                    self.put("design/prd.md", "# 已完成策划草稿")
                    self.put("design/gdd.md", "# 已完成规则草稿")
                    self.put("design/browser_plan.json", "partial JSON")
                    raise Failure("stage_timeout", "fixture timeout")
                return super().invoke(phase, *args)

        class ContinueFromFiles(Offline):
            def invoke(self, phase, session, command, prompt, logfile):
                if phase == "design":
                    stage = read_json(self.root / "run_manifest.json")["stages"][-1]
                    assert "design/prd.md" in stage["inputs"] and "design/prd.md" not in stage["outputs"]
                    assert "design/gdd.md" in stage["inputs"] and "design/gdd.md" not in stage["outputs"]
                    assert "design/browser_plan.json" in stage["outputs"]
                    for name in stage["outputs"]:
                        if name == "design/browser_plan.json":
                            write_json(self.root / name, read_json(ROOT / "tests/fixtures/offline/browser_plan.json"))
                        elif name == ASSET_BRIEF:
                            write_json(self.root / name, {
                                "items": [{**dict.fromkeys(BRIEF_FIELDS, "fixture"), "id": "fixture-image"}],
                            })
                        else:
                            self.put(name)
                    return
                if session == "art":
                    self.put("design/art_direction.md", "existing fixture art direction")
                    raise Failure("stage_timeout", "fixture timeout")
                return super().invoke(phase, session, command, prompt, logfile)

        config = load_config(runs_dir=str(self.root), max_idle_retries=0)
        config["traces_dir"] = str(self.root / "trace-fixture")
        Path(config["traces_dir"]).mkdir()
        flow = Workflow(config, "research_sample", "fixture", run_id="idle-planning")
        flow.freeze()
        flow.manifest["routing"] = {"stages": configured_models(config).routes(ROLES)}
        flow.backend = TimedOutDesign(flow.root)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Failure) as error:
                flow.stages()
            flow.finish("failed", error.exception)
        prd = (flow.root / "design/prd.md").read_bytes()
        gdd = (flow.root / "design/gdd.md").read_bytes()
        (Path(config["traces_dir"]) / f"{flow.id}.mitm").touch()
        config["max_idle_retries"] = 1
        resumed, _, _ = resume_checkpoint(config, flow.id)
        self.assertEqual(resumed.resume_options, {"append_capture": True})
        resumed.backend = ContinueFromFiles(resumed.root)
        with contextlib.redirect_stdout(io.StringIO()):
            resumed.stages()
        stages = [(entry["stage"], entry["status"]) for entry in resumed.manifest["stages"]]
        self.assertEqual(stages[:4], [("design", "failed"), ("design-resume-01", "passed"),
                                     ("art", "failed"), ("art-resume-01", "passed")])
        self.assertTrue(resumed.manifest["stages"][0]["retained_timeout"])
        self.assertTrue(resumed.manifest["stages"][2]["retained_timeout"])
        self.assertEqual((resumed.root / "design/prd.md").read_bytes(), prd)
        self.assertEqual((resumed.root / "design/gdd.md").read_bytes(), gdd)
        self.assertEqual(resumed.manifest["qa_status"], "passed")

    def test_qa_resume_preserves_verified_build_and_browser_evidence(self):
        class IdleQA(Offline):
            def invoke(self, phase, *args):
                if phase == "qa":
                    raise Failure("stage_timeout", "fixture timeout")
                return super().invoke(phase, *args)

        config = load_config(runs_dir=str(self.root), max_idle_retries=0)
        config["traces_dir"] = str(self.root / "trace-fixture")
        Path(config["traces_dir"]).mkdir()
        flow = Workflow(config, "production", "fixture", run_id="idle-qa")
        flow.freeze()
        flow.manifest["routing"] = {"stages": configured_models(config).routes(ROLES)}
        flow.backend = IdleQA(flow.root)
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Failure) as error:
                flow.stages()
            flow.finish("failed", error.exception)
        raw = Path(config["traces_dir"]) / f"{flow.id}.mitm"
        raw.write_bytes(b"synthetic audit fixture")
        sessions = {entry["correlation"]: {"issues": []}
                    for entry in flow.manifest["stages"] if entry.get("correlation") and entry["status"] == "passed"}
        write_json(flow.root / "trace/index.json", {
            "scope": "research_fixture", "capture_name": raw.name, "capture_sha256": sha256(raw),
            "sessions": sessions, "issues": ["session_or_tool_verification_pending"], "redaction": "applied",
        })
        resumed, _, _ = resume_checkpoint(config, flow.id)
        self.assertEqual(resumed.resume_options, {"append_capture": True, "qa_start": 0, "existing_browser": True})
        resumed.backend = Offline(resumed.root)
        with (patch.object(resumed.backend, "build", side_effect=AssertionError("unexpected rebuild")),
              patch.object(resumed.backend, "browser", side_effect=AssertionError("unexpected browser replay")),
              contextlib.redirect_stdout(io.StringIO())):
            resumed.qa_stages(sha256(resumed.root / "design/browser_plan.json"), existing_browser=True)
        self.assertEqual(resumed.manifest["stages"][-1]["stage"], "qa-00-resume-01")
        self.assertEqual(resumed.manifest["qa_status"], "passed")

    def test_missing_handoff_fails_before_art(self):
        code, manifest = self.run_workflow("missing", "missing")
        self.assertEqual(code, 2)
        self.assertEqual(manifest["error_code"], "missing_artifact")
        self.assertEqual([stage["stage"] for stage in manifest["stages"]], ["design"])

    def test_two_runs_and_duplicate_id(self):
        self.assertEqual(self.run_workflow("first", "pass")[0], 0)
        original = (self.root / "first/run_manifest.json").read_bytes()
        self.assertEqual(self.run_workflow("second", "missing")[0], 2)
        self.assertEqual(self.run_workflow("first", "missing")[0], 2)
        self.assertEqual((self.root / "first/run_manifest.json").read_bytes(), original)
        self.assertNotEqual(read_json(self.root / "second/run_manifest.json")["status"], "passed")

    def test_repair_and_repeat_browser_plan(self):
        code, manifest = self.run_workflow("retry", "fail-once")
        self.assertEqual(code, 0)
        by_name = {stage["stage"]: stage for stage in manifest["stages"]}
        self.assertEqual(by_name["browser-00"]["status"], "failed")
        self.assertIn("qa/report.json", by_name["repair-01"]["inputs"])
        self.assertEqual(by_name["browser-00"]["inputs"], by_name["browser-01"]["inputs"])
        root = self.root / "retry"
        self.assertEqual(read_json(root / "qa/attempt-00/browser.json")["status"], "failed")
        self.assertTrue((root / "build/attempt-00/web/index.html").is_file())
        self.assertEqual(read_json(root / "qa/report.json")["status"], "passed")

    def test_v2_routes_qa_feedback_and_repeats_frozen_plan(self):
        class RoutedReview(Offline):
            def invoke(self, phase, session, *arguments):
                result = super().invoke(phase, session, *arguments)
                if session == "qa-00":
                    path = self.root / "qa/review.json"
                    review = read_json(path)
                    review["readability"]["status"] = "failed"
                    review["story_progression"]["status"] = "not_run"
                    review["issues"] = [
                        {"owner": "art", "problem": "角色和危险的轮廓相同", "evidence": "load.png"},
                        {"owner": "design", "problem": "触发条件未交代", "evidence": "choice_a.png"},
                    ]
                    write_json(path, review)
                return result

        flow = Workflow(load_config(runs_dir=str(self.root)), "research_sample", "test", run_id="v2")
        flow.freeze()
        flow.backend = RoutedReview(flow.root)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            flow.stages()
        stages = {stage["stage"]: stage for stage in flow.manifest["stages"]}
        self.assertEqual(list(stages)[6:9], ["design-01", "art-01", "repair-01"])
        for name in ("design-01", "art-01", "repair-01"):
            self.assertIn("qa/report.json", stages[name]["inputs"])
        self.assertIn("design/prd.md", stages["art"]["inputs"])
        self.assertIn("design/prd.md", stages["qa-00"]["inputs"])
        self.assertEqual(stages["browser-00"]["inputs"], stages["browser-01"]["inputs"])
        self.assertEqual(flow.manifest["human_input_count"], 1)
        self.assertEqual(flow.manifest["qa_status"], "passed")
        self.assertIn("开始第 2/", output.getvalue())
        plan = read_json(flow.root / "design/browser_plan.json")
        choices = validate_plan(plan, require_comparison=True)[-2:]
        self.assertEqual(choices[0]["setup"], choices[1]["setup"])
        plan["comparison"]["choices"][1]["steps"] = choices[0]["steps"]
        with self.assertRaises(Failure):
            validate_plan(plan, require_comparison=True)

    def test_retry_limit(self):
        code, manifest = self.run_workflow("retry-limit", "always-fail")
        self.assertEqual(code, 2)
        self.assertEqual(manifest["error_code"], "qa_retry_limit")
        self.assertEqual(manifest["qa_status"], "failed")
        self.assertEqual([s["stage"] for s in manifest["stages"] if s["stage"].startswith("repair")],
                         ["repair-01"])

    def test_game_gate_accepts_godot_multiline_input_maps(self):
        code, _ = self.run_workflow("godot-config", "pass")
        self.assertEqual(code, 0)
        root = self.root / "godot-config"
        project = root / "game/project.godot"
        with project.open("a", encoding="utf-8") as out:
            out.write('\n[input]\nmove_left={\n"deadzone":0.2,\n"events":[]\n}\n'
                      'move_right={\n"deadzone":0.2,\n"events":[]\n}\n')
        validate_game(root)

    def test_optional_code_reference(self):
        code, manifest = self.run_workflow("research", "reference")
        self.assertEqual(code, 0)
        phases = [stage["stage"] for stage in manifest["stages"]]
        self.assertEqual(phases[2:5], ["develop-00", "code", "develop-01"])

    def test_credentials_do_not_enter_config_or_report(self):
        fake = "sk-" + "simulated-credential-1234"
        config = self.root / "wrong.json"
        write_json(config, {"api_key": fake})
        with self.assertRaises(Failure) as raised:
            load_config(config)
        self.assertNotIn(fake, str(raised.exception))
        with patch.dict(os.environ, {"ANTHROPIC_AUTH_TOKEN": fake}):
            code, manifest = self.run_workflow("secret-check", "pass")
        self.assertEqual(code, 0)
        for path in (self.root / "secret-check").rglob("*"):
            if path.is_file():
                self.assertNotIn(fake.encode(), path.read_bytes())
        report = sanitize({"authorization": f"Bearer {fake}", "cookie": "demo=key",
                           "error": f"api_key={fake} in C:/Users/test/work"})
        self.assertNotIn(fake, json.dumps(report))
        self.assertNotIn("C:/Users", json.dumps(report))

    def test_package_gate_and_exclusions(self):
        code, manifest = self.run_workflow("package-fixture", "pass")
        self.assertEqual(code, 0)
        root = self.root / "package-fixture"
        with self.assertRaises(Failure):
            package(root, manifest)
        # Explicit test-only fixture to exercise the archive allowlist.
        manifest.update(scope="production", trace_status="verified")
        write_json(root / "qa/report.json", {
            "source": "playwright_real_browser", "status": "passed",
            "web_sha256": tree_hashes(root / "web"), "cases": [
                {"id": case, "status": "passed", "screenshot": f"{case}.png"}
                for case in ("load", "input", "win", "lose", "restart")
            ],
        })
        write_json(root / "trace/index.json", {"status": "verified", "redaction": "applied"})
        (root / "trace/flows.jsonl").write_text("{}\n", encoding="utf-8")
        (root / "MODEL.md").write_text("Test only\n", encoding="utf-8")
        (root / "qa/screenshots").mkdir()
        for case in ("load", "input", "win", "lose", "restart"):
            (root / f"qa/screenshots/{case}.png").write_bytes(b"test fixture")
        excluded = ("game/.env", "game/export_credentials.cfg", "game/local.mitm",
                    "game/.godot/cache", "game/.venv/private")
        for relative in excluded:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test private file")
        web = root / "web/index.html"
        accepted = web.read_bytes()
        web.write_bytes(b"modified after QA")
        with self.assertRaises(Failure):
            package(root, manifest)
        web.write_bytes(accepted)
        for redaction in ("applied", "not_exported"):
            with self.subTest(redaction=redaction):
                write_json(root / "trace/index.json", {"status": "verified", "redaction": redaction})
                archive_path = root / package(root, manifest)
                with ZipFile(archive_path) as archive:
                    self.assertIsNone(archive.testzip())
                    names = set(archive.namelist())
                    self.assertNotIn("request.txt", names)
                    self.assertTrue({"game/project.godot", "web/index.html", "trace/index.json"} <= names)
                    self.assertTrue(set(excluded).isdisjoint(names))
                    self.assertEqual("trace/flows.jsonl" in names, redaction == "applied")
                archive_path.unlink()


class TraceEvidence(unittest.TestCase):
    def records(self):
        start = {"type": "message_start", "message": {"model": "deepseek-flash"}}
        use = {"type": "content_block_start", "index": 0,
               "content_block": {"type": "tool_use", "id": "T1", "name": "Read", "input": {}}}
        end = {"type": "content_block_stop", "index": 0}
        stop = {"type": "message_stop"}
        return [
            {"phase": "test.design", "upstream": "api.deepseek.com", "status": 200,
             "request": {"model": "deepseek-flash", "stream": True, "messages": [{"role": "user", "content": "test"}]},
             "response": [start, use, end, stop]},
            {"phase": "test.design", "upstream": "api.deepseek.com", "status": 200,
             "request": {"model": "deepseek-flash", "stream": True, "messages": [
                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "T1", "content": "OK"}]}
             ]}, "response": [start, stop]},
        ]

    def test_sse_and_tool_pairing(self):
        raw = 'event: message_stop\r\ndata: {"type":"message_stop"}\r\n\r\n'
        self.assertEqual(parse_body(raw, streaming=True), [{"type": "message_stop"}])
        summary = inspect(self.records(), "test")
        self.assertEqual(summary["status"], "verified")
        self.assertEqual(summary["sessions"]["test.design"]["paired_tools"], ["Read"])

    def test_sse_preserves_unicode_separators_inside_json(self):
        event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "a\u2028b\u2029c"}}
        sse = "event: content_block_delta\r\ndata: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n"
        self.assertEqual(parse_body(sse, streaming=True), [event])

    def test_incomplete_stream_or_unpaired_tools_stay_pending(self):
        records = self.records()
        records[0]["response"].pop()
        records[1]["request"]["messages"] = [{"role": "user", "content": "no tool result"}]
        summary = inspect(records, "test")
        self.assertEqual(summary["status"], "pending_verification")
        self.assertEqual(set(summary["sessions"]["test.design"]["issues"]),
                         {"missing_message_stop", "unpaired_tool_use_or_result"})

    def test_opus_smoke_reports_observed_response_model_even_on_mismatch(self):
        model = "claude-opus-5-5"
        route = {"upstream": "fixture.invalid", "path": "/v1/messages", "model": model}
        record = {"phase": "test.design", "status": 200, **route, "route": route,
                  "request": {"model": model, "messages": [{"role": "user", "content": "只回复 GW-OPUS-OK"}]},
                  "response": {"type": "message", "model": "fixture-other-model",
                               "content": [{"type": "text", "text": "GW-OPUS-OK"}]}}
        result = inspect([record], "test", require_tools=False, expected_reply="GW-OPUS-OK")
        self.assertEqual(result["status"], "pending_verification")
        self.assertEqual(result["sessions"]["test.design"]["provider_response_models"], ["fixture-other-model"])
        del record["response"]["model"]
        result = inspect([record], "test", require_tools=False, expected_reply="GW-OPUS-OK")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["sessions"]["test.design"]["provider_response_models"], [])

    def test_wrong_run_or_model_stays_pending(self):
        records = self.records()
        records[0]["phase"] = "unrelated.art"
        records[1]["request"]["model"] = "unexpected"
        summary = inspect(records, "test")
        self.assertEqual(summary["status"], "pending_verification")
        self.assertIn("unexpected_session", summary["issues"])
        self.assertIn("wrong_route_or_request_model", summary["sessions"]["test.design"]["issues"])

    def test_fragmented_sse_is_reassembled_before_redaction(self):
        secret = "opaque-synthetic-split-credential"
        events = [
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": secret[:11]}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": secret[11:]}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_stop"},
        ]
        copy = copy_record({"response": events}, [secret])
        self.assertEqual(copy["response"]["message"]["content"][0]["text"], "[REDACTED]")
        self.assertIn("message_stop", copy["response"]["event_types"])
        self.assertNotIn(secret, json.dumps(copy))

    def test_redacted_network_copy(self):
        secret = "simulated-unique-secret"
        record = {"headers": {"Cookie": "session=private", "Authorization": f"Bearer {secret}"},
                  "request": {"text": f"echo {secret}", "path": r"D:\work\private", "api_key": secret},
                  "response": {"text": "password=simulated-password"}}
        encoded = json.dumps(copy_record(record, [secret]))
        for value in (secret, "session=private", "simulated-password", "private"):
            self.assertNotIn(value, encoded)


if __name__ == "__main__":
    unittest.main()
