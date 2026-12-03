"""Regression coverage for Chinese text in exported game screenshots."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))
from browser import validate_godot_plan
from build import pending_project_font
from common import Failure, sha256, write_json
from godot_pipeline import GodotPipeline
from ui_text import (FONT_DIR, FONT_FILES, UI_TEXT_HANDOFF, UI_TEXT_PLAN, bundled_font_paths, include_chinese_font,
                     inspect_cases, load_ui_text_handoff, validate_ui_text, verify_case_text)


class UiTextTests(unittest.TestCase):
    def test_existing_ui_handoff_maps_each_case_to_its_expected_text(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            cases = [{"id": "load"}, {"id": "input"}]
            checks = [{"case": "load", "texts": ["标题"]}, {"case": "input", "texts": ["生命"]}]
            write_json(root / UI_TEXT_HANDOFF, {"language": "zh-CN", "checks": checks})
            spec = load_ui_text_handoff(root)
            self.assertEqual(validate_ui_text(spec, cases, required=True),
                             {"load": ["标题"], "input": ["生命"]})
            write_json(root / UI_TEXT_HANDOFF, {"language": "zh-CN", "checks": [*checks, checks[0]]})
            with self.assertRaises(Failure):
                load_ui_text_handoff(root)

    def test_repair_handoff_can_change_without_changing_the_frozen_text_check(self):
        with TemporaryDirectory() as folder:
            pipeline = GodotPipeline.__new__(GodotPipeline)
            pipeline.root = Path(folder).resolve()
            frozen = pipeline.root / UI_TEXT_PLAN
            draft = pipeline.root / UI_TEXT_HANDOFF
            expected = {"locale": "zh-CN", "checks": {"load": ["标题"], "input": ["生命"]}}
            write_json(frozen, expected)
            write_json(draft, {**expected, "checks": {"load": ["新标题"], "input": ["新的提示"]}})
            pipeline.state = {"checkpoints": {"ui-text": {UI_TEXT_PLAN: sha256(frozen)}}}
            self.assertEqual(pipeline.handoff_text_plan(), expected)
            write_json(frozen, {"locale": "und", "reason": "无文字"})
            with self.assertRaises(Failure):
                pipeline.handoff_text_plan()

    def test_only_the_supplied_font_is_accepted_as_a_workflow_resource(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            supplied = set(include_chinese_font(root))
            self.assertEqual(bundled_font_paths(root, supplied), supplied)
            changed = f"{FONT_DIR}/{FONT_FILES[0]}"
            (root / changed).write_bytes(b"unexpected file")
            self.assertEqual(bundled_font_paths(root, supplied), supplied - {changed})

    def test_cold_font_import_never_masks_unrelated_build_errors(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            relative = "interface.otf"
            log = (f"ERROR: No loader found for resource: res://{relative} (expected type: unknown)\n"
                   f"ERROR: Error loading custom project font 'res://{relative}'\n")
            self.assertFalse(pending_project_font(log, root))
            (root / relative).touch()
            self.assertTrue(pending_project_font(log, root))
            self.assertFalse(pending_project_font(log + "SCRIPT ERROR: Parse error\n", root))

    def test_plan_requires_visible_chinese_in_successive_core_scenes(self):
        plan = {
            "surface": "canvas",
            "cases": [{"id": "load", "steps": [], "expected": "title"},
                      {"id": "input", "steps": [{"action": "press", "key": "Enter"}], "expected": "play"}],
        }
        with self.assertRaises(Failure):
            validate_godot_plan(plan, require_ui_text=True)
        plan["ui_text"] = {"locale": "zh-CN", "checks": {"load": ["开始游戏"]}}
        with self.assertRaises(Failure):
            validate_godot_plan(plan, require_ui_text=True)
        plan["ui_text"]["checks"]["input"] = ["生命"]
        self.assertEqual(len(validate_godot_plan(plan, require_ui_text=True)), 2)

    def test_game_state_pass_does_not_pass_an_unreadable_screenshot(self):
        font = ImageFont.truetype(ROOT / "workflow/fonts/SourceHanSansCN-Regular.otf", 68)
        expected = ["开始游戏"]
        with TemporaryDirectory() as folder:
            root = Path(folder)
            screenshot = root / "load.png"
            for text, status in (("5F00 59CB 6E38 620F", "failed"), ("开始游戏", "passed")):
                with self.subTest(text=text):
                    image = Image.new("RGB", (800, 400), "#241c25")
                    ImageDraw.Draw(image).text((120, 100), text, fill="#fff2ce", font=font)
                    image.save(screenshot)
                    case = {"id": "load", "actual": "title", "status": "passed"}
                    report = {"status": "passed", "cases": [case]}
                    inspect_cases(report, root, {"load": expected})
                    self.assertEqual(report["status"], status)
                    self.assertEqual(case["status"], status)
                    if status == "passed":
                        verify_case_text(case, expected)
                    else:
                        self.assertEqual(case["ui_text_result"]["missing"], expected)
                        with self.assertRaises(Failure):
                            verify_case_text(case, expected)
