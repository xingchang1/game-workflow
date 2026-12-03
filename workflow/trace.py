"""Inspect saved Anthropic JSON/SSE exchanges and build the redacted delivery copy."""
import json
import re

from common import MODEL, UPSTREAM, sanitize
from models import model_id

PROVIDER_MODEL = re.compile(r"deepseek-(?:v\d+(?:\.\d+)?-)?flash(?:-[A-Za-z0-9.]+)*", re.I)
PHASE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
HEADER = "X-Game-Workflow-Session"


def parse_body(text, streaming=False):
    if not text:
        return None
    try:
        if not streaming:
            body = json.loads(text)
            return body if isinstance(body, dict) else None
        events = []
        lines = text.replace("\r\n", "\n").replace("\r", "\n")
        for block in lines.split("\n\n"):
            # SSE lines end at CR/LF; Unicode separators inside JSON are payload data.
            data = "\n".join(line[5:].lstrip(" ") for line in block.split("\n")
                             if line.startswith("data:"))
            if data:
                events.append({"type": "done"} if data == "[DONE]" else json.loads(data))
        return events if events and all(isinstance(event, dict) for event in events) else None
    except ValueError:
        return None


def typed_blocks(messages, kind):
    if not isinstance(messages, list):
        return set()
    return {
        block["tool_use_id" if kind == "tool_result" else "id"]
        for message in messages if isinstance(message, dict)
        for content in [message.get("content")] if isinstance(content, list)
        for block in content if isinstance(block, dict) and block.get("type") == kind
        if isinstance(block.get("tool_use_id" if kind == "tool_result" else "id"), str)
        if kind != "tool_result" or isinstance(block.get("content"), (str, list))
    }


def has_prompt(request, expected):
    for message in request.get("messages", []):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if content == expected or (isinstance(content, list) and any(
                isinstance(block, dict) and block.get("type") == "text" and block.get("text") == expected
                for block in content)):
            return True
    return False


def inspect(records, run_id=None, require_tools=True, expected_reply=None):
    groups = {}
    global_issues = []
    for item in records:
        phase = item["phase"]
        if run_id and (not isinstance(phase, str) or not PHASE.fullmatch(phase)
                       or not phase.startswith(run_id + ".")):
            global_issues.append("unexpected_session")
            continue
        state = groups.setdefault(phase or "historical", {
            "requests": 0, "successes": 0, "versions": set(), "uses": set(),
            "paired": set(), "tool_names": {}, "issues": [], "failed_requests": 0, "request_models": set(),
        })
        state["requests"] += 1
        issues = state["issues"]
        request = item["request"]
        route = item.get("route") or {"upstream": UPSTREAM, "path": "/anthropic/v1/messages", "model": MODEL}
        if (item["upstream"] != route["upstream"] or item.get("path", route["path"]) != route["path"]
                or not request or request.get("model") != route["model"]):
            issues.append("wrong_route_or_request_model")
        if request:
            if request.get("model") == route["model"]:
                state["request_models"].add(route["model"])
            if not isinstance(request.get("messages"), list) or not request["messages"]:
                issues.append("missing_request_messages")
            elif expected_reply is not None and not has_prompt(request, f"只回复 {expected_reply}"):
                issues.append("unexpected_smoke_prompt")
            state["paired"].update(state["uses"] & typed_blocks(request.get("messages"), "tool_result"))
        response = item["response"]
        if not 200 <= item["status"] < 300:
            state["failed_requests"] += 1
            if item["status"] in {401, 403}:
                issues.append("upstream_auth_failed")
            continue
        if isinstance(response, list):
            models = [event.get("message", {}).get("model") for event in response
                      if event.get("type") == "message_start" and isinstance(event.get("message"), dict)]
            if response[-1].get("type") not in {"message_stop", "done"} or not any(
                    event.get("type") == "message_stop" for event in response):
                issues.append("missing_message_stop")
            if any(event.get("type") == "error" for event in response):
                issues.append("stream_error")
            _, blocks, incomplete = assemble_stream(response)
            if expected_reply is not None and not any(event.get("type") == "message_start"
                                                       and isinstance(event.get("message"), dict) for event in response):
                issues.append("missing_message_start")
            if incomplete:
                issues.append("incomplete_content_block")
            for block in blocks:
                if block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                    state["uses"].add(block["id"])
                    state["tool_names"][block["id"]] = block.get("name", "unknown")
                    if not isinstance(block.get("input"), dict):
                        issues.append("invalid_tool_input")
        elif isinstance(response, dict) and request and request.get("stream") is not True:
            models = [response.get("model")]
            blocks = response.get("content")
            if not isinstance(blocks, list):
                blocks = []
            if expected_reply is not None and response.get("type") != "message":
                issues.append("invalid_message")
            state["uses"].update(typed_blocks([response], "tool_use"))
            for block in blocks:
                if isinstance(block, dict) and block.get("id") in state["uses"]:
                    state["tool_names"][block["id"]] = block.get("name", "unknown")
        else:
            models = []
            blocks = []
            issues.append("missing_response_body_or_sse")
        if expected_reply is not None:
            models = [model for model in models if model is not None]
            reply = "".join(block["text"] for block in blocks if isinstance(block, dict)
                            and block.get("type") == "text" and isinstance(block.get("text"), str))
            if reply.strip() != expected_reply or state["uses"]:
                issues.append("unexpected_smoke_reply")
        allowed = {route["model"].lower(), *(entry.lower() for entry in route.get("response_models", []))}
        direct = route["upstream"] == UPSTREAM and route["model"] == MODEL
        if (not models and expected_reply is None) or any(not isinstance(model, str) or
                             (model.lower() not in allowed and not (direct and PROVIDER_MODEL.fullmatch(model)))
                             for model in models):
            issues.append("wrong_or_missing_response_model")
        state["versions"].update(model for model in models if model_id(model))
        state["successes"] += 1

    for state in groups.values():
        if not state["successes"]:
            state["issues"].append("no_successful_response")
        if require_tools and (not state["uses"] or state["uses"] != state["paired"]):
            state["issues"].append("unpaired_tool_use_or_result")
        state["request_models"] = sorted(state["request_models"])
        state["provider_response_models"] = sorted(state.pop("versions"))
        state["tool_use_count"] = len(state.pop("uses"))
        state["paired_tools"] = sorted({str(state["tool_names"].get(key, "unknown")) for key in state["paired"]})
        state.pop("tool_names")
        state["paired_tool_count"] = len(state.pop("paired"))
        state["issues"] = sorted(set(state["issues"]))
    verified = bool(groups) and not global_issues and all(not g["issues"] for g in groups.values())
    return {
        "source": "mitmproxy_network_capture" if run_id else "historical_mitmproxy_network_capture",
        "run_id": run_id, "status": "verified" if verified and run_id else "pending_verification",
        "sessions": groups, "issues": sorted(set(global_issues)),
    }


def assemble_stream(events):
    """Reconstruct logical content before scanning values for sensitive data."""
    active = {}
    completed = []
    message = {}
    invalid = False
    for event in events:
        kind = event.get("type")
        index = event.get("index")
        if kind == "message_start" and isinstance(event.get("message"), dict):
            message.update({key: value for key, value in event["message"].items() if key != "content"})
        elif kind == "message_delta":
            delta = event.get("delta")
            if isinstance(delta, dict):
                message.update({key: value for key, value in delta.items() if key in {"stop_reason", "stop_sequence"}})
            if isinstance(event.get("usage"), dict):
                message["usage"] = {**message.get("usage", {}), **event["usage"]}
        elif kind == "content_block_start" and type(index) is int and isinstance(event.get("content_block"), dict):
            invalid |= index in active
            active[index] = (dict(event["content_block"]), [])
        elif kind == "content_block_delta" and type(index) is int and index in active:
            block, fragments = active[index]
            delta = event.get("delta")
            if not isinstance(delta, dict):
                invalid = True
                continue
            if delta.get("type") == "input_json_delta" and isinstance(delta.get("partial_json"), str):
                fragments.append(delta["partial_json"])
            for field in ("text", "thinking"):
                if delta.get("type") == field + "_delta" and isinstance(delta.get(field), str):
                    block[field] = block.get(field, "") + delta[field]
        elif kind == "content_block_stop" and type(index) is int:
            if index not in active:
                invalid = True
                continue
            block, fragments = active.pop(index)
            if fragments:
                block["input"] = parse_body("".join(fragments))
                invalid |= block["input"] is None
            completed.append(block)
    return message, completed, bool(active or invalid)


def copy_record(record, known):
    """Retain redacted logical bodies and the order of observed SSE event types."""
    response = record.get("response")
    if isinstance(response, list):
        message, blocks, incomplete = assemble_stream(response)
        record = {**record, "response": {
            "format": "anthropic_sse",
            "event_types": [event.get("type") for event in response],
            "message": {**message, "content": blocks},
            "incomplete_content": incomplete,
        }}
    return sanitize(record, known)
