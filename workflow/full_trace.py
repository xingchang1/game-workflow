"""Record kinds and release checks for the Godot workflow's full API trace."""
from contextlib import closing
import sqlite3

from common import Failure, require_file, sanitize

FULL_TRACE_VERSION = 8
MESSAGES_PATH = "/v1/messages"
COUNT_TOKENS_PATH = MESSAGES_PATH + "/count_tokens"
IMAGE_CLIENT = "工作流素材阶段"
IMAGE_PROVIDER = "Seedream"


def request_path(record):
    return (record.get("request", {}).get("path") or "").partition("?")[0]


def image_calls(root):
    """Build publishable call metadata directly from the captured Seedream records."""
    database = require_file(root, "trace/claude-tap.sqlite3")
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""
                WITH packets AS (
                    SELECT session_id, COALESCE(json_extract(payload_json, '$.record'), payload_json) AS packet
                    FROM records
                )
                SELECT session_id AS session,
                       json_extract(packet, '$.capture.stage') AS stage,
                       json_extract(packet, '$.capture.asset_id') AS asset_id,
                       json_extract(packet, '$.capture.attempt') AS attempt,
                       json_extract(packet, '$.capture.validation') AS validation,
                       json_extract(packet, '$.capture.validation_error') AS error,
                       json_extract(packet, '$.request.path') AS path,
                       json_extract(packet, '$.timestamp') AS time,
                       json_extract(packet, '$.request_id') AS request_id,
                       json_extract(packet, '$.provider_request_id') AS provider_request_id,
                       json_extract(packet, '$.response.status') AS http,
                       json_extract(packet, '$.duration_ms') AS duration_ms,
                       json_extract(packet, '$.request.body.model') AS model_requested,
                       json_extract(packet, '$.response.body.model') AS model_returned,
                       json_extract(packet, '$.transport_error') AS transport_error,
                       json_type(packet, '$.response.body') = 'object' AS complete
                FROM packets WHERE json_extract(packet, '$.capture.source') = 'seedream'
            """)
            return [sanitize({"kind": "image", **dict(row)}) for row in rows]
    except sqlite3.Error as error:
        raise Failure("trace_pending", "无法读取 Seedream 的本机原始请求记录") from error


def verify_image_receipts(calls, assets):
    accepted = {(call["request_id"], call["asset_id"], call["provider_request_id"])
                for call in calls if call["validation"] == "passed" and call["complete"]
                and not call["transport_error"] and type(call["http"]) is int and 200 <= call["http"] < 300}
    for asset in assets:
        receipt = (asset.get("trace_id"), asset.get("brief_id"), asset.get("request_id"))
        if receipt not in accepted:
            raise Failure("trace_pending", f"{asset.get('brief_id')} 缺少通过素材校验的 Seedream 原始轨迹")


def image_session_labels(calls):
    grouped = {}
    for call in calls:
        models, routes = grouped.setdefault(call["session"], (set(), set()))
        if route := call.get("model_requested"):
            routes.add(route)
        model = call.get("model_returned")
        status = call.get("http")
        if type(status) is int and 200 <= status < 300 and isinstance(model, str) and model and not model.startswith("ep-"):
            models.add(model)
    return {session: {"agent": IMAGE_CLIENT, "provider": IMAGE_PROVIDER,
                      "model": "、".join(sorted(models)) or "回包未报告模型",
                      "request_routes": sorted(routes)}
            for session, (models, routes) in grouped.items()}
