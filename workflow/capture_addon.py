"""mitmdump addon. Live mode guards routing. Read mode audits persisted flows."""
import asyncio
import json
import os
from pathlib import Path
import sys
from time import monotonic
from urllib.parse import urlsplit

from mitmproxy import ctx, http, io

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SECRET_FIELD, TRANSIENT_UPSTREAM_STATUSES, sanitize, write_json
from trace import HEADER, PHASE, inspect, parse_body, copy_record

RUN_ID = os.environ.get("GAME_CAPTURE_RUN_ID")
CONTROL_ID = os.environ.get("GAME_CAPTURE_CONTROL")
AUDIT_FILE = os.environ.get("GAME_CAPTURE_AUDIT")
OUT = os.environ.get("GAME_CAPTURE_OUTPUT")
EMIT = os.environ.get("GAME_CAPTURE_EMIT") == "1"
VERIFY_ONLY = os.environ.get("GAME_CAPTURE_VERIFY_ONLY") == "1"
EXPECTED_REPLY = os.environ.get("GAME_CAPTURE_EXPECTED_REPLY")
DISABLE_THINKING = os.environ.get("GAME_CAPTURE_DISABLE_THINKING") == "1"
ROUTES = json.loads(os.environ.get("GAME_CAPTURE_ROUTES", "{}"))
COUNTS = {}
RETRY_DELAY = int(os.environ.get("GAME_CAPTURE_RETRY_DELAY", "0"))
RETRY_AFTER = {}
MESSAGE_PATH = "/anthropic/v1/messages"
AUX_PATH = MESSAGE_PATH + "/count_tokens"


async def request(flow):
    if AUDIT_FILE:
        return
    path, separator, query = flow.request.path.partition("?")
    if path in {"/health", "/stop"} and flow.request.headers.get("X-Game-Workflow-Control") == CONTROL_ID:
        flow.response = http.Response.make(200, json.dumps({"run_id": RUN_ID, "sessions": COUNTS}),
                                           {"Content-Type": "application/json"})
        if path == "/stop":
            asyncio.get_running_loop().call_later(0.15, ctx.master.shutdown)
        return
    phase = flow.request.headers.pop(HEADER, "")
    flow.metadata["game_workflow_phase"] = phase
    body = parse_body(flow.request.get_text(strict=False))
    stage = phase.partition(".")[2].partition("-")[0]
    route = ROUTES.get(stage)
    valid = (PHASE.fullmatch(phase) and phase.startswith(RUN_ID + ".") and route
             and path in {MESSAGE_PATH, AUX_PATH} and flow.request.method == "POST"
             and body and body.get("model") == route["model"])
    if not valid:
        flow.response = http.Response.make(409, '{"error":{"message":"workflow route rejected"}}',
                                           {"Content-Type": "application/json"})
        COUNTS.setdefault(phase, {"ok": 0, "rejected": 0})["rejected"] += 1
        return
    if path == MESSAGE_PATH:
        while (remaining := RETRY_AFTER.get(phase, 0) - monotonic()) > 0:
            await asyncio.sleep(remaining)
    upstream = urlsplit(route["url"])
    messages = route["path"]
    # Set the connection destination and the HTTP Host before mitmproxy opens the upstream.
    flow.request.url = f"{upstream.scheme}://{upstream.netloc}{messages}" + path.removeprefix(MESSAGE_PATH) + separator + query
    flow.request.host_header = upstream.netloc
    flow.metadata["game_workflow_route"] = {
        "upstream": upstream.hostname, "path": messages, "model": route["model"],
        "profile": route["profile"],
        "response_models": route["response_models"],
    }
    if DISABLE_THINKING and path == MESSAGE_PATH and route["model"].startswith("deepseek-"):
        flow.metadata["game_workflow_thinking_override"] = "disabled"
        body["thinking"] = {"type": "disabled"}
        flow.request.set_text(json.dumps(body, ensure_ascii=False))


def responseheaders(flow):
    if not AUDIT_FILE and "text/event-stream" in flow.response.headers.get("content-type", ""):
        flow.response.stream = True


def response(flow):
    if not AUDIT_FILE and "game_workflow_route" in flow.metadata:
        phase = flow.metadata["game_workflow_phase"]
        status = flow.response.status_code
        state = COUNTS.setdefault(phase, {"ok": 0, "rejected": 0})
        if status in {401, 403}:
            state["auth_error"] = status
        if flow.request.path.split("?", 1)[0].endswith("/v1/messages"):
            state["last_status"] = status
            if RETRY_DELAY and status in TRANSIENT_UPSTREAM_STATUSES:
                RETRY_AFTER[phase] = monotonic() + RETRY_DELAY
            if 200 <= status < 300:
                state["ok"] += 1


def audit_saved():
    records = []
    known = set()
    with Path(AUDIT_FILE).open("rb") as stream:
        for flow in io.FlowReader(stream).stream():
            if not isinstance(flow, http.HTTPFlow):
                continue
            path = flow.request.path.split("?", 1)[0]
            if not path.endswith("/v1/messages"):
                continue
            response = flow.response
            for message in (flow.request, response):
                if message is not None:
                    for name, value in message.headers.items(multi=True):
                        if SECRET_FIELD.search(name):
                            fragments = [value, value.removeprefix("Bearer ").removeprefix("bearer ")]
                            if "cookie" in name.lower():
                                fragments.extend(part.partition("=")[2].strip()
                                                 for part in value.split(";"))
                            known.update(fragment for fragment in fragments if len(fragment) >= 6)
            content_type = response.headers.get("content-type", "") if response else ""
            records.append({
                "phase": flow.metadata.get("game_workflow_phase"),
                "thinking_override": flow.metadata.get("game_workflow_thinking_override"),
                "upstream": flow.request.host,
                "method": flow.request.method,
                "path": path,
                "route": flow.metadata.get("game_workflow_route"),
                "request_time": flow.request.timestamp_start,
                "response_time": response.timestamp_end if response else None,
                "status": response.status_code if response else 0,
                "request": parse_body(flow.request.get_text(strict=False)),
                "response": parse_body(response.get_text(strict=False),
                                       "text/event-stream" in content_type) if response else None,
            })
    records.sort(key=lambda item: item["request_time"] or 0)
    result = inspect(records, RUN_ID, require_tools=EXPECTED_REPLY is None, expected_reply=EXPECTED_REPLY)
    known = sorted(known, key=len, reverse=True)
    result = sanitize(result, known)
    if EMIT:
        destination = Path(OUT) / "flows.jsonl"
        with destination.open("x", encoding="utf-8") as stream:
            for item in records:
                safe = copy_record(item, known)
                stream.write(json.dumps(safe, ensure_ascii=False) + "\n")
        result["redaction"] = "applied"
        result["copy"] = destination.name
    else:
        result["redaction"] = "not_exported"
        if not VERIFY_ONLY:
            result["status"] = "pending_verification"
    write_json(Path(OUT) / "index.json", result)


def running():
    if AUDIT_FILE:
        try:
            audit_saved()
        except Exception as error:
            write_json(Path(OUT) / "index.json", {
                "source": "mitmproxy_network_capture", "status": "pending_verification",
                "redaction": "pending", "issues": [type(error).__name__],
            })
        ctx.master.shutdown()
