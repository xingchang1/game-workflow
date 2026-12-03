"""Validate stage handoffs and package one accepted run."""
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

from browser import CASES, CHOICES, validate_godot_plan, validate_repository_plan
from ui_text import (UI_TEXT_HANDOFF, UI_TEXT_PLAN, UI_TEXT_VERSION, bundled_font_paths, load_ui_text_handoff,
                     validate_ui_text, verify_case_text)
from common import (LOCAL_CONFIG_NAMES, SECRET_ASSIGNMENT, SECRET_VALUE, Failure,
                    contained, document, require_file, sha256, tree_hashes)
from gameplay_art import SUBJECT_ART_VERSION, sprite_expectations, subject_layouts
from repository_input import OWN_REPO_MODE

ASSET_FIELDS = ("source", "license", "path", "purpose", "sha256")
ASSET_BRIEF = "design/asset_brief.json"
BRIEF_FIELDS = ("id", "purpose", "trigger", "priority", "view", "composition",
                "palette_material", "background", "safe_area", "prompt")
CODE_FIELDS = ("repository", "revision", "file", "license", "problem", "adaptation")
REVIEW_FIELDS = ("onboarding", "readability", "strategy_change")
V2_REVIEW_FIELDS = (*REVIEW_FIELDS, "failure_clarity", "story_progression", "choice_comparison")
REPO_REVIEW_FIELDS = ("behavior_match", "ui_feedback_match", "asset_coverage")
ISSUE_OWNERS = {"design", "art", "develop"}


def text_fields(item, fields, kind):
    if not isinstance(item, dict) or any(not isinstance(item.get(key), str) or
                                          not item[key].strip() for key in fields):
        raise Failure("invalid_artifact", f"{kind} 缺少有效字段")


def records(root, artifact, key, fields):
    value = document(root, artifact)
    items = value.get(key)
    if not isinstance(items, list):
        raise Failure("invalid_artifact", f"{artifact} 缺少 {key} 列表")
    for item in items:
        text_fields(item, fields, artifact)
    if not items:
        text_fields(value, ("reason",), artifact)
    return items


def validate_asset_brief(root):
    items = records(root, ASSET_BRIEF, "items", BRIEF_FIELDS)
    ids = {item["id"] for item in items}
    if not ids or len(ids) != len(items):
        raise Failure("invalid_artifact", "美术清单须列出素材，且素材 ID 须唯一")
    return ids


def priority_assets(root):
    validate_asset_brief(root)
    return [item for item in document(root, ASSET_BRIEF)["items"] if item["priority"].strip().upper() == "P0"]


def validate_assets(root, require_asset=False, *, require_priority=False):
    assets = records(root, "assets/asset_manifest.json", "assets", ASSET_FIELDS)
    if (require_asset or require_priority) and not assets:
        raise Failure("missing_artifact", "素材须登记至少一个本轮取得的实物文件")
    brief_ids = validate_asset_brief(root) if (root / ASSET_BRIEF).exists() else None
    paths = set()
    for asset in assets:
        if asset.get("generator") == "seedream":
            text_fields(asset, ("prompt", "model", "request_id"), "Seedream 素材溯源")
            if brief_ids is not None:
                text_fields(asset, ("brief_id",), "Seedream 策划清单关联")
                if asset["brief_id"] not in brief_ids:
                    raise Failure("invalid_artifact", "Seedream 素材未关联本轮策划清单")
        relative = Path(asset["path"]).as_posix()
        if not relative.startswith("game/assets/") or relative in paths:
            raise Failure("invalid_artifact", "素材文件须唯一且位于 game/assets/")
        paths.add(relative)
        if sha256(require_file(root, relative)) != asset["sha256"].lower():
            raise Failure("invalid_artifact", f"素材校验失败 {relative}")
    directory = contained(root, "game/assets")
    if directory.is_dir():
        actual = {p.relative_to(root).as_posix() for p in directory.rglob("*")
                  if p.is_file() and not p.name.endswith((".import", ".uid"))}
        unregistered = actual - paths
        if unregistered - bundled_font_paths(root, unregistered):
            raise Failure("invalid_artifact", "素材目录存在未登记文件")
    if require_priority:
        covered = {asset.get("brief_id") for asset in assets if asset.get("generator") == "seedream"}
        missing = [item["id"] for item in priority_assets(root) if item["id"] not in covered]
        if missing:
            raise Failure("missing_artifact", "缺少已登记的 P0 Seedream 素材 " + "、".join(missing))


def validate_code(root, *, allow_reuse=True):
    for record in records(root, "development/code_sources.json", "sources", CODE_FIELDS):
        if not record["repository"].startswith("https://") or record["revision"] in {"master", "main", "latest"}:
            raise Failure("invalid_artifact", "代码来源须有 HTTPS 链接和固定版本标识")
        if record.get("reused") is True:
            if not allow_reuse:
                raise Failure("invalid_artifact", "文档复建须独立实现游戏代码")
            require_file(root, record.get("notice", "development/UNRECORDED_LICENSE"))


def review_fields(version, repository=False):
    if repository:
        return REPO_REVIEW_FIELDS
    return V2_REVIEW_FIELDS if version >= 2 else REVIEW_FIELDS


def validate_review_evidence(item, kind):
    evidence = item.get("evidence")
    lines = evidence if isinstance(evidence, list) else [evidence]
    if not lines or any(not isinstance(line, str) or not line.strip() for line in lines):
        raise Failure("invalid_artifact", f"{kind} 的 evidence 须为非空字符串或非空字符串列表")


def validate_review(root, relative, version=1, repository=False):
    review = document(root, relative)
    fields = review_fields(version, repository)
    for key in fields:
        item = review.get(key)
        text_fields(item, ("status",), f"QA {key}")
        validate_review_evidence(item, f"QA {key}")
        if item["status"] not in {"passed", "failed", "not_run"}:
            raise Failure("invalid_artifact", f"QA {key} 状态无效")
    if version >= 2 or "issues" in review:
        issues = review.get("issues")
        if not isinstance(issues, list):
            raise Failure("invalid_artifact", "QA 须提供 issues 问题数组")
        for item in issues:
            text_fields(item, ("owner", "problem"), "QA 问题")
            validate_review_evidence(item, "QA 问题")
            if item["owner"] not in ISSUE_OWNERS:
                raise Failure("invalid_artifact", "QA 问题须归属 design、art 或 develop")
        if not issues and any(review[key]["status"] != "passed" for key in fields):
            raise Failure("invalid_artifact", "QA 未通过或待验项须附问题及归属")
    return review


BLOCK_NAMES = {".godot", ".venv", "venv", "__pycache__", "node_modules", ".cache",
               "credentials.json", "secrets.json", "export_credentials.cfg"}
BLOCK_EXTENSIONS = {".mitm", ".pem", ".key", ".pfx", ".p12", ".pyc", ".log", ".tmp", ".har"}
TEXT_EXTENSIONS = {".md", ".txt", ".json", ".jsonl", ".gd", ".godot", ".cfg", ".tscn", ".tres",
                   ".ini", ".html", ".js", ".mjs", ".css", ".py", ".svg", ".xml", ".yaml", ".yml", ".csv"}


def delivery_files(root, names):
    for name in names:
        path = contained(root, name)
        if not path.exists():
            raise Failure("missing_artifact", f"交付缺少 {name}")
        for file in sorted(path.rglob("*")) if path.is_dir() else [path]:
            relative = file.relative_to(root)
            parts = {piece.lower() for piece in relative.parts}
            if (parts & BLOCK_NAMES or any(p.startswith(".env") or p in LOCAL_CONFIG_NAMES
                                           for p in parts) or file.suffix.lower() in BLOCK_EXTENSIONS):
                continue
            if any(piece.startswith(".") and piece != ".claude" for piece in relative.parts):
                continue
            contained(root, relative)
            if file.is_file():
                yield file, relative


def package(root, manifest):
    if (manifest.get("scope") not in {"production", "research_sample"} or manifest.get("qa_status") != "passed"
            or manifest.get("trace_status") != "verified"):
        raise Failure("release_blocked", "出包需要浏览器与网络轨迹验收")
    browser = document(root, "qa/report.json")
    release_index = document(root, "trace/index.json")
    if (browser.get("source") != "playwright_real_browser" or browser.get("status") != "passed"
            or release_index.get("status") != "verified"
            or release_index.get("redaction") not in {"applied", "not_exported"}):
        raise Failure("release_blocked", "交付证据状态不符")
    if not browser.get("web_sha256") or browser["web_sha256"] != tree_hashes(root / "web"):
        raise Failure("release_blocked", "当前 Web 文件与浏览器通过时的校验值不一致")
    version = manifest.get("workflow_version", 1)
    design_version = manifest.get("design_version", version)
    repository = manifest.get("input_mode") == OWN_REPO_MODE
    if version < 5:
        checks = validate_review(root, "qa/review.json", version, repository)
        if checks.get("issues") or any(checks[key]["status"] != "passed" for key in review_fields(version, repository)):
            raise Failure("release_blocked", "体验验收仍有未通过项")
    framing = {}
    sprites = {}
    ui_text = {}
    if repository:
        plan = document(root, "design/browser_plan.json")
        planned = (validate_godot_plan(plan, require_framing=design_version >= 6) if version >= 5
                   else validate_repository_plan(plan))
        required = [case["id"] for case in planned]
        if version >= 5:
            framing = {case["id"]: [check["id"] for check in case.get("framing", ())] for case in planned}
            text_spec = plan.get("ui_text")
            if text_spec is None and version >= UI_TEXT_VERSION:
                relative = UI_TEXT_PLAN if (root / UI_TEXT_PLAN).is_file() else UI_TEXT_HANDOFF
                text_spec = load_ui_text_handoff(root, relative)
            ui_text = validate_ui_text(text_spec, planned, required=version >= UI_TEXT_VERSION)
        if design_version >= SUBJECT_ART_VERSION:
            layouts = subject_layouts(document(root, ASSET_BRIEF), planned)
            sprites = sprite_expectations(layouts, planned, document(root, "assets/asset_manifest.json")["assets"])
    else:
        required = [*CASES, *CHOICES]
    if version >= 2 and [case.get("id") for case in browser["cases"]] != required:
        raise Failure("release_blocked", "缺少冻结计划对应的实机证据")
    shots = []
    for case in browser["cases"]:
        if case.get("status") != "passed" or case.get("screenshot") != f"{case['id']}.png":
            raise Failure("release_blocked", "缺少通过用例的截图")
        verify_case_text(case, ui_text.get(case["id"]))
        checks = framing.get(case["id"], [])
        if checks:
            measured = case.get("framing_results")
            passed = [item.get("id") for item in measured
                      if isinstance(item, dict) and item.get("status") == "passed" and item.get("actual")
                      ] if isinstance(measured, list) else []
            if passed != checks:
                raise Failure("release_blocked", f"缺少 {case['id']} 的实际画面验收证据")
        expected_sprites = sprites.get(case["id"], ())
        if expected_sprites:
            measured = case.get("sprite_results")
            if (not isinstance(measured, list) or len(measured) != len(expected_sprites)
                    or any(not isinstance(actual, dict) or actual.get("status") != "passed"
                           or actual.get("id") != expected["id"] or actual.get("pose") != expected["pose"]
                           or actual.get("actual") != {"texture": expected["texture"],
                                                       "region": expected["region"], "visible": True}
                           for actual, expected in zip(measured, expected_sprites))):
                raise Failure("release_blocked", f"缺少 {case['id']} 的实际主体素材验收证据")
        shots.append("qa/screenshots/" + case["screenshot"])
    network_evidence = ["trace/index.json"]
    if version >= 5:
        if release_index.get("source") != "claude-tap" or not release_index.get("verified_stages"):
            raise Failure("release_blocked", "缺少 claude-tap 的实际模型调用证据")
        network_evidence.append("trace/interactions.jsonl")
        if (root / "trace/seedream.json").is_file():
            network_evidence.append("trace/seedream.json")
        workflow_evidence = ["STRUCTURE.md", "development/handoff.json"]
        if (root / UI_TEXT_HANDOFF).is_file():
            workflow_evidence.append(UI_TEXT_HANDOFF)
        if (root / UI_TEXT_PLAN).is_file():
            workflow_evidence.append(UI_TEXT_PLAN)
        if manifest.get("repair_of"):
            issue = document(root, "qa/reported-issue.json")
            before = issue.get("screenshots") or [issue["screenshot"]]
            workflow_evidence.extend(("qa/reported-issue.json", *before))
    elif release_index["redaction"] == "applied":
        network_evidence.append("trace/flows.jsonl")
        workflow_evidence = ["qa/review.json"]
    else:
        workflow_evidence = ["qa/review.json"]
    files = list(delivery_files(root, [
        "README.md", "MODEL.md", "run_manifest.json", "game", "web", ".claude/agents",
        ".claude/skills", "workflow", "references", "assets/asset_manifest.json",
        "development/code_sources.json", "design", "build/report.json",
        "qa/report.json", *workflow_evidence, *network_evidence, *shots,
    ]))
    code = document(root, "development/code_sources.json")
    notices = {source["notice"] for source in code["sources"] if source.get("reused") is True}
    included = {relative.as_posix() for _, relative in files}
    for notice in sorted(notices - included):
        files.extend(delivery_files(root, [notice]))
    if notices - {relative.as_posix() for _, relative in files}:
        raise Failure("release_blocked", "直接复用代码的许可声明未进入包")
    for file, relative in files:
        if file.suffix.lower() in TEXT_EXTENSIONS:
            body = file.read_text(encoding="utf-8-sig")
            if SECRET_VALUE.search(body) and relative.as_posix() != "workflow/common.py":
                raise Failure("release_blocked", f"疑似凭据命中 {relative.as_posix()}")
            if relative.parts[0] in {"trace", "qa", "build"}:
                # Exported reports use the redactor before writing. Strip the safe marker when rescanning.
                body = re.sub(r'"\[REDACTED\]"|\[REDACTED\]', 'REDACTED_SENTINEL', body)
                for match in SECRET_ASSIGNMENT.finditer(body):
                    if not match[0].endswith("REDACTED_SENTINEL"):
                        raise Failure("release_blocked", f"报告疑似含凭据 {relative.as_posix()}")
    destination = root / "release.zip"
    pending = destination.with_suffix(".zip.tmp")
    pending.unlink(missing_ok=True)
    with ZipFile(pending, "x", ZIP_DEFLATED, compresslevel=3) as archive:
        for file, relative in files:
            archive.write(file, relative.as_posix())
    if destination.exists():
        raise Failure("release_blocked", "导出包路径已存在")
    pending.rename(destination)
    return destination.name
