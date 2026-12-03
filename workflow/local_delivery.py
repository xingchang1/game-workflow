"""Assemble a local, portable delivery from verified Godot workflow artifacts."""
import argparse
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
from tempfile import mkdtemp

from common import (Failure, ID, ROOT, clean_terminal, contained, document, exclusive_lock, load_config,
                    replace_file, require_file, sanitize, sha256, tree_hashes, write_json)
from contracts import delivery_files
from delivery_trace import (SEEDREAM_TRACE, TRACE_DATABASE, event_counts, interaction_events, recorded_calls,
                            run_lineage, seedream_index, write_interactions)
from ui_text import UI_TEXT_HANDOFF, UI_TEXT_PLAN

FINAL = "delivery/final"
FINAL_GUIDE = FINAL + "/DELIVERY.md"
LOCAL_TIMELINE = ("trace/index.json", "trace/interactions.jsonl")


def sqlite_snapshot(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)) as original:
        with closing(sqlite3.connect(target)) as local:
            original.backup(local)
            if local.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise Failure("trace_pending", "交付用的轨迹数据库未通过完整性检查")


def copy_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def copy_report(source, target):
    if source.suffix.lower() == ".json":
        write_json(target, clean_terminal(document(source.parent, source.name)))
    else:
        copy_file(source, target)


def assemble_delivery(root, target, manifest):
    required = ("game", "web", "design", "README.md", "STRUCTURE.md", "MODEL.md", ".claude/skills",
                "assets/asset_manifest.json", "development/code_sources.json", "development/handoff.json",
                "build/report.json", "qa/report.json", "qa/screenshots", "delivery/git.json")
    for source, relative in delivery_files(root, required):
        if relative.parts[0] in {"qa", "build"}:
            copy_report(source, target / relative)
        else:
            copy_file(source, target / relative)
    for directory, names in (("build", ("report.json",)), ("qa", ("browser.json", "failure.json"))):
        for attempt in sorted((root / directory).glob("attempt-*")):
            for name in names:
                report = attempt / name
                if report.is_file():
                    relative = report.relative_to(root)
                    copy_report(contained(root, relative), target / relative)
                    if name == "failure.json":
                        for screenshot in document(attempt, name).get("screenshots", ()):
                            if (root / screenshot).is_file():
                                copy_file(contained(root, screenshot), contained(target, screenshot))
    for name in ("qa/reported-issue.json", "qa/before", UI_TEXT_HANDOFF, UI_TEXT_PLAN):
        if (root / name).exists():
            for source, relative in delivery_files(root, (name,)):
                copy_report(source, target / relative)

    copy_file(ROOT / "workflow/play.py", target / "play.py")
    database = TRACE_DATABASE
    sqlite_snapshot(require_file(root, database), target / database)
    parents = []
    for parent in run_lineage(root, manifest):
        relative = f"trace/inherited/{parent.name}"
        sqlite_snapshot(require_file(parent, database), target / relative / "claude-tap.sqlite3")
        for name in ("index.json", "interactions.jsonl"):
            source = parent / "trace" / name
            if source.is_file():
                copy_file(source, target / relative / name)
        parents.append({"run_id": parent.name, "directory": relative})
    timeline = interaction_events(root, manifest, recorded_calls(root))
    write_interactions(target / "trace/interactions.jsonl", timeline)
    original = document(root, "trace/index.json")
    if (root / SEEDREAM_TRACE).is_file():
        copy_file(root / SEEDREAM_TRACE, target / SEEDREAM_TRACE)
    else:
        write_json(target / SEEDREAM_TRACE, seedream_index(root, manifest))
    write_json(target / "trace/index.json", sanitize({**original, "event_counts": event_counts(timeline),
                   "seedream": SEEDREAM_TRACE, "database_scope": "local_delivery",
                   "inherited": parents, "run_id": root.name}))
    (target / "DELIVERY.md").write_text(
        f"# 游戏交付\n\n运行编号 **{root.name}**。\n\n"
        "- **game/** 是 Godot 工程，**web/** 是通过实机验收的浏览器成品。\n"
        "- 在这里执行 **python -B play.py**，或在 web 目录执行 **python -B ../play.py**，打开本机 8000 端口。"
        "切换前在上一局终端按 Ctrl+C。\n"
        "- **README.md** 是操作说明，**STRUCTURE.md** 是工程结构，**design/** 是策划和验收计划。\n"
        "- **assets/asset_manifest.json** 是出图回执、素材路径和哈希。\n"
        "- **build/** 与 **qa/** 包含构建、实机用例和截图。**delivery/git.json** 记录 Git 提交及推送结果。\n"
        "- **trace/interactions.jsonl** 汇总已记录的 API 请求、素材回执、构建、复核与返修。"
        "**trace/claude-tap.sqlite3** 保留本机原始网络证据。\n"
        "- **trace/seedream.json** 逐项列出生图来源、真实 HTTP 尝试、复用回执及对应的本机数据库。"
        "状态 **receipts_only** 表示历史素材有回执，缺少当时的接口回包。\n"
        "- **.claude/skills/** 保留本轮工作流技能。复用历史策划或工程时，由 **trace/index.json** 指向本机继承轨迹。\n\n"
        "历史生图回执保留当时可查的请求编号和成果。接口回包以各轮实际捕获的 SQLite 为准。"
        "原始数据库适合本机核验。公开 Git 与试玩压缩包使用轨迹摘要。\n",
        encoding="utf-8")


def make_local_delivery(root, manifest):
    if manifest.get("qa_status") != "passed" or manifest.get("trace_status") != "verified":
        raise Failure("release_blocked", "本机交付需要通过实机复核和轨迹验收")
    qa = document(root, "qa/report.json")
    if qa.get("status") != "passed" or qa.get("web_sha256") != tree_hashes(root / "web"):
        raise Failure("release_blocked", "Web 交付文件与验收时的校验值不一致")
    target = contained(root, FINAL)
    if target.is_dir():
        require_file(root, FINAL_GUIDE)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = Path(mkdtemp(prefix=".final-", dir=target.parent))
    try:
        assemble_delivery(root, pending, manifest)
        pending.rename(target)
    finally:
        if pending.exists() and pending.resolve().parent == target.parent.resolve():
            shutil.rmtree(pending)
    return target


def sync_final_trace(root, target, manifest):
    """Publish the verified delivery timeline back to the run after Git succeeds."""
    checkpoint = manifest.get("automation", {}).get("checkpoints", {}).get("trace")
    traces = (*LOCAL_TIMELINE, SEEDREAM_TRACE) if (target / SEEDREAM_TRACE).is_file() else LOCAL_TIMELINE
    for relative in traces:
        source = require_file(target, relative)
        destination = contained(root, relative)
        digest = sha256(source)
        if not destination.is_file() or sha256(destination) != digest:
            pending = destination.with_name(destination.name + ".delivery.tmp")
            copy_file(source, pending)
            replace_file(pending, destination)
        if checkpoint is not None:
            checkpoint[relative] = digest
    manifest["local_delivery"] = FINAL


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    args = parser.parse_args(argv)
    if not ID.fullmatch(args.run_id):
        parser.error("运行编号无效")
    local = ROOT / "workflow/config.local.json"
    config = load_config(local if local.is_file() else None)
    root = contained(Path(config["runs_dir"]).resolve(), args.run_id)
    with exclusive_lock(root / "run.lock", "run_active", f"{args.run_id} 已在运行"):
        manifest = document(root, "run_manifest.json")
        if manifest.get("status") != "passed":
            parser.error("请选择已交付的运行")
        target = make_local_delivery(root, manifest)
        sync_final_trace(root, target, manifest)
        write_json(root / "run_manifest.json", manifest)
    print(target)


if __name__ == "__main__":
    main()
