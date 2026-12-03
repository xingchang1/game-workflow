"""Build a readable timeline from recorded API calls and workflow evidence."""
from collections import Counter
import json

from common import Failure, ID, contained, document, read_json, replace_file, sanitize
from full_trace import image_calls

API_KINDS = {"messages", "token_count", "image"}
SEEDREAM_TRACE = "trace/seedream.json"
TRACE_DATABASE = "trace/claude-tap.sqlite3"


def run_lineage(root, manifest):
    visited = {root.name}
    while parent_id := manifest.get("redevelop_of") or manifest.get("repair_of"):
        if not isinstance(parent_id, str) or not ID.fullmatch(parent_id) or parent_id in visited:
            raise Failure("invalid_artifact", "交付的来源运行链无效")
        visited.add(parent_id)
        parent = contained(root.parent, parent_id)
        manifest = document(parent, "run_manifest.json")
        if manifest.get("status") != "passed":
            raise Failure("invalid_artifact", f"来源运行 {parent_id} 尚未验收")
        yield parent


def seedream_index(root, manifest, calls=None):
    calls = image_calls(root) if calls is None else calls
    parents = list(run_lineage(root, manifest))
    captures = []
    received = {}
    for source in (root, *parents):
        attempts = calls if source == root else image_calls(source)
        if not attempts:
            continue
        database = TRACE_DATABASE if source == root else f"trace/inherited/{source.name}/claude-tap.sqlite3"
        captures.append({"run_id": source.name, "local_capture_database": database, "http_attempts": attempts})
        for attempt in attempts:
            if attempt.get("validation") == "passed":
                received[(attempt["request_id"], attempt["provider_request_id"])] = (source.name, database)

    historical = {}
    for source in reversed((root, *parents)):
        for row in document(source, "assets/asset_manifest.json")["assets"]:
            if row.get("generator") == "seedream":
                historical.setdefault(row.get("request_id"), source.name)
    receipts = []
    for asset in document(root, "assets/asset_manifest.json")["assets"]:
        if asset.get("generator") != "seedream":
            continue
        value = {key: asset.get(key) for key in ("brief_id", "path", "model", "request_id", "trace_id")}
        source, database = received.get((value["trace_id"], value["request_id"]),
                                        (historical[value["request_id"]], None))
        receipts.append({**value, "source_run": source, "local_capture_database": database})
    if captures:
        status = "recorded" if all(row["local_capture_database"] for row in receipts) else "mixed"
    else:
        status = "receipts_only" if receipts else "not_used"
    first = captures[0] if captures else {}
    return sanitize({
        "run_id": root.name, "status": status, "reused": bool(parents),
        "http_attempts_this_run": len(calls), "asset_receipts": receipts,
        "http_attempts_at_source": first.get("http_attempts", []),
        "local_capture_database": first.get("local_capture_database"),
        "database_scope": "local_delivery", "captures": captures,
    })


def recorded_calls(root):
    manifest_summary = root / "trace/interactions.jsonl"
    if not manifest_summary.is_file():
        return []
    with manifest_summary.open(encoding="utf-8") as stream:
        return [row for line in stream if line.strip()
                and (row := json.loads(line)).get("kind", "messages") in API_KINDS]


def stage_report(root, stage, filename):
    relative = next((name for name in stage.get("outputs", ()) if name.endswith("/" + filename)), None)
    if relative:
        path = contained(root, relative)
        if path.is_file():
            return relative, read_json(path)
    return None, {}


def interaction_events(root, manifest, calls):
    run_id = root.name
    records = [{"kind": "messages", **item} for item in calls]
    for stage in manifest.get("stages", ()):
        if stage["status"] == "running":
            continue
        event = {"kind": "stage", "stage": stage["stage"], "time": stage.get("started_at"),
                 "source": stage.get("source"), "status": stage["status"], "seconds": stage.get("seconds"),
                 "evidence": [name for name in stage.get("outputs", ()) if (root / name).is_file()]}
        for key in ("error_code", "diagnostic", "parent_run", "model_session"):
            if key in stage:
                event[key] = stage[key]
        records.append(event)
        if event["source"] == "godot_cli":
            report, data = stage_report(root, stage, "report.json")
            if report:
                records.append({**event, "kind": "build", "report": report,
                                "commands": [{k: cmd.get(k) for k in ("argv", "exit_code")}
                                             for cmd in data.get("commands", ())]})
        if event["source"] == "playwright_real_browser":
            report, data = stage_report(root, stage, "browser.json")
            if report:
                for case in data.get("cases", ()):
                    records.append({**event, "kind": "playtest", "report": report, "case": case["id"],
                                    "status": case["status"], "expected": case.get("expected"),
                                    "actual": case.get("actual"), "steps": case.get("steps"),
                                    "ui_text_result": case.get("ui_text_result"),
                                    "error": case.get("error"), "screenshot": case.get("screenshot")})
    asset_file = root / "assets/asset_manifest.json"
    traced_images = {row.get("provider_request_id") for row in records if row["kind"] == "image"}
    if asset_file.is_file():
        for asset in read_json(asset_file).get("assets", ()):
            if asset.get("generator") != "seedream" or asset.get("request_id") in traced_images:
                continue
            records.append({
                "kind": "image_receipt", "stage": "art", "source": "seedream_receipt",
                "time": asset.get("started_at"), "status": "saved", "asset_id": asset.get("brief_id"),
                "model_returned": asset.get("model"), "provider_request_id": asset.get("request_id"),
                "artifact": asset.get("path"), "evidence": ["assets/asset_manifest.json"],
                "source_run": manifest.get("redevelop_of") or manifest.get("repair_of") or run_id,
            })
    records.sort(key=lambda row: (row.get("time") or "", row.get("stage") or "", row["kind"] != "stage"))
    return [sanitize({"run_id": run_id, **row}) for row in records]


def event_counts(records):
    return dict(sorted(Counter(row["kind"] for row in records).items()))


def write_interactions(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".jsonl.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as out:
        for record in records:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    replace_file(temporary, path)
