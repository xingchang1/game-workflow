"""Verify Chinese player-facing text from the exported game's screenshots."""
from functools import lru_cache
import re
import shutil
import unicodedata

from common import Failure, ROOT, contained, document, require_file, sha256

UI_TEXT_VERSION = 9
UI_TEXT_HANDOFF = "development/ui_text.json"
UI_TEXT_PLAN = "qa/ui_text_plan.json"
CHINESE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
FONT_FILES = ("SourceHanSansCN-Regular.otf", "OFL-SourceHanSans.txt")
FONT_DIR = "game/assets/fonts"


def include_chinese_font(root):
    files = []
    for name in FONT_FILES:
        source = require_file(ROOT / "workflow/fonts", name)
        relative = f"{FONT_DIR}/{name}"
        target = contained(root, relative)
        if not target.is_file() or sha256(target) != sha256(source):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        files.append(relative)
    return tuple(files)


def bundled_font_paths(root, candidates):
    installed = set()
    for name in FONT_FILES:
        relative = f"{FONT_DIR}/{name}"
        if relative in candidates and sha256(require_file(root, relative)) == sha256(
                require_file(ROOT / "workflow/fonts", name)):
            installed.add(relative)
    return installed


def load_ui_text_handoff(root, relative=UI_TEXT_HANDOFF):
    spec = document(root, relative)
    checks = spec.get("checks")
    if isinstance(checks, list):
        if any(not isinstance(row, dict) or not isinstance(row.get("case"), str) for row in checks):
            raise Failure("invalid_artifact", "开发中文验收清单需要 case 和 texts")
        by_case = {row["case"]: row.get("texts") for row in checks}
        if len(by_case) != len(checks):
            raise Failure("invalid_artifact", "开发中文验收用例重复")
        checks = by_case
    return {**spec, "locale": spec.get("locale", spec.get("language")), "checks": checks}


def validate_ui_text(spec, cases, *, required=False):
    if spec is None and not required:
        return {}
    if not isinstance(spec, dict) or not isinstance(spec.get("locale"), str):
        raise Failure("invalid_artifact", "界面验收须声明 ui_text.locale")
    locale = spec["locale"]
    if not re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", locale):
        raise Failure("invalid_artifact", "ui_text.locale 使用 zh-CN、en 或 und 等语言标记")
    if locale.partition("-")[0] != "zh":
        if not isinstance(spec.get("reason"), str) or not spec["reason"].strip() or spec.get("checks"):
            raise Failure("invalid_artifact", "非中文界面须在 ui_text.reason 说明原游戏显示语言")
        return {}
    checks = spec.get("checks")
    exemptions = spec.get("exemptions", {})
    case_ids = {case["id"] for case in cases}
    if (not isinstance(checks, dict) or not checks or not isinstance(exemptions, dict)
            or not set(checks) <= case_ids or not set(exemptions) <= case_ids
            or set(checks) & set(exemptions) or not {"load", "input"} <= (checks.keys() | exemptions.keys())):
        raise Failure("invalid_artifact", "中文界面的 load 和 input 须指定可见文案或说明该场景为何无文字")
    for case, values in checks.items():
        if (not isinstance(values, list) or not 1 <= len(values) <= 6
                or any(not isinstance(value, str) or not 1 <= len(value) <= 80
                       or not CHINESE.search(value) or "\ufffd" in value or "\n" in value for value in values)):
            raise Failure("invalid_artifact", f"中文用例 {case} 须提供 1–6 段实际显示的简短文案")
    if any(not isinstance(reason, str) or not reason.strip() for reason in exemptions.values()):
        raise Failure("invalid_artifact", "中文用例的无文字说明不能为空")
    return checks


def normalized(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold()
                   if char.isalnum())


def missing_text(expected, lines):
    recognized = [normalized(line) for line in lines]
    return [label for label in expected if not any(normalized(label) in line for line in recognized)]


@lru_cache(maxsize=1)
def ocr_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(use_cls=False, text_score=0.60, intra_op_num_threads=2, inter_op_num_threads=1)


def inspect_screenshot(screenshot, expected):
    try:
        rows, _ = ocr_engine()(screenshot.read_bytes(), use_cls=False)
    except Exception as error:
        raise Failure("ui_ocr_unavailable", f"无法在本地识别 Web 截图 {screenshot.name} · {error}") from error
    lines = [{"text": text, "confidence": round(float(score), 3)} for _, text, score in (rows or ())]
    missing = missing_text(expected, [line["text"] for line in lines])
    return {"source": "web_screenshot_ocr", "status": "failed" if missing else "passed",
            "expected": expected, "missing": missing, "recognized": lines}


def inspect_cases(report, out, checks):
    for case in report["cases"]:
        expected = checks.get(case["id"])
        if not expected or case["status"] != "passed":
            continue
        screenshot = require_file(out, f"{case['id']}.png")
        result = inspect_screenshot(screenshot, expected)
        case["ui_text_result"] = result
        if result["missing"]:
            report["status"] = case["status"] = "failed"
            case["error"] = "Web 截图未识别到中文文案 " + "、".join(result["missing"])


def verify_case_text(case, expected):
    if not expected:
        return
    proof = case.get("ui_text_result")
    lines = proof.get("recognized") if isinstance(proof, dict) else None
    if (not isinstance(lines, list) or any(not isinstance(row, dict) or not isinstance(row.get("text"), str)
                                          for row in lines)
            or proof.get("source") != "web_screenshot_ocr" or proof.get("status") != "passed"
            or proof.get("expected") != expected or proof.get("missing") != []
            or missing_text(expected, [row["text"] for row in lines])):
        raise Failure("release_blocked", f"用例 {case['id']} 缺少通过的 Web 中文截图验收证据")
