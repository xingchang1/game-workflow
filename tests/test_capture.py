"""Exercise the real capture process with synthetic loopback upstreams."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sys
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))
from capture import Capture, audit, mitmdump_command
from common import Failure, load_config, read_json, write_json
from trace import HEADER
from run import Production, main as workflow_main
from claude_runner import PARTIAL_MESSAGES, model_progress


@contextmanager
def fake_messages(label, expected_path, status=200):
    observed = []

    class Messages(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            path = self.path.partition("?")[0]
            observed.append((path, self.headers["Host"], self.headers["Authorization"], body))
            code = status if path == expected_path else 404
            content = ({"type": "message", "model": body["model"],
                        "content": [{"type": "text", "text": "GW-OPUS-OK"}]} if code == 200
                       else {"type": "error", "message": self.headers["Authorization"]})
            self.send_response(code)
            streaming = code == 200 and body.get("stream") is True
            self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
            self.end_headers()
            if not streaming:
                self.wfile.write(json.dumps(content).encode())
                return
            events = [
                {"type": "message_start", "message": {
                    **content, "id": "msg_fixture", "role": "assistant", "content": [],
                    "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 0},
                }},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "GW-OPUS-OK"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                 "usage": {"output_tokens": 5}},
                {"type": "message_stop"},
            ]
            for event in events:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Messages) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://{label}:{server.server_port}", observed
        finally:
            server.shutdown()
            thread.join()


def test_mixed_capture(config, mitmdump, out, fixture_id):
    with (fake_messages("127.0.0.1", "/v1/messages") as (opus, opus_seen),
          fake_messages("localhost", "/api/compatible/v1/messages") as (flash, flash_seen),
          fake_messages("127.0.0.1", "/failed/v1/messages", status=401) as (blocked, blocked_seen)):
        routes = {
            "design": {"url": opus, "path": "/v1/messages", "profile": "claude",
                       "model": "claude-opus-5-5", "response_models": ["claude-opus-5-5"]},
            "art": {"url": flash + "/api/compatible", "path": "/api/compatible/v1/messages",
                    "profile": "ark_text", "model": "deepseek-v4-1-flash-261017",
                    "response_models": ["deepseek-v4-1-flash-261017"]},
            "qa": {"url": blocked, "path": "/failed/v1/messages", "profile": "ark_text",
                   "model": "fixture-auth", "response_models": ["fixture-auth"]},
        }
        capture = Capture(config, mitmdump, fixture_id, routes=routes, disable_thinking=True)
        opener = build_opener(ProxyHandler({}))
        with capture:
            for phase, route in routes.items():
                auth = "Bearer " + f"synthetic-{phase}-credential"
                body = {"model": route["model"], "messages": [{"role": "user", "content": "只回复 GW-OPUS-OK"}]}
                request = Request(config["proxy_url"] + "/v1/messages", data=json.dumps(body).encode(),
                                  headers={HEADER: f"{fixture_id}.{phase}", "Content-Type": "application/json",
                                           "Authorization": auth})
                if phase == "qa":
                    try:
                        with opener.open(request, timeout=10):
                            raise AssertionError("Expected upstream auth failure")
                    except HTTPError as error:
                        assert error.code == 401
                    try:
                        capture.check(phase)
                        raise AssertionError("Expected capture auth diagnosis")
                    except Failure as error:
                        assert error.code == "upstream_auth_failed" and "401" in str(error)
                else:
                    with opener.open(request, timeout=10) as response:
                        assert json.load(response)["model"] == route["model"]
                    capture.check(phase)
        assert opus_seen[0][:3] == ("/v1/messages", opus.split("://")[1], "Bearer " + "synthetic-design-credential")
        assert flash_seen[0][:3] == ("/api/compatible/v1/messages", flash.split("://")[1],
                                     "Bearer " + "synthetic-art-credential")
        assert blocked_seen[0][0] == "/failed/v1/messages"
        assert "thinking" not in opus_seen[0][3] and flash_seen[0][3]["thinking"] == {"type": "disabled"}
    trace = audit(mitmdump, capture.raw, out / "trace", fixture_id, emit=True, expected_reply="GW-OPUS-OK")
    for phase in ("design", "art"):
        session = trace["sessions"][f"{fixture_id}.{phase}"]
        assert not session["issues"] and session["request_models"] == session["provider_response_models"]
    assert trace["sessions"][f"{fixture_id}.qa"]["issues"] == ["no_successful_response", "upstream_auth_failed"]
    copy = (out / "trace/flows.jsonl").read_text(encoding="utf-8")
    assert all(f"synthetic-{phase}-credential" not in copy for phase in routes)
    assert "[REDACTED]" in copy


def test_claude_fixture(config, config_path, fixture_id):
    secret = "synthetic-opus-credential-used-only-on-loopback"
    with fake_messages("127.0.0.1", "/v1/messages") as (upstream, observed):
        def loopback_capture(config, mitmdump, run_id, *, routes, **kwargs):
            assert set(routes) == {"design"} and routes["design"]["path"] == "/v1/messages"
            routes = {"design": {**routes["design"], "url": upstream}}
            return Capture(config, mitmdump, run_id, routes=routes, **kwargs)

        class ActivityFixtureProduction(Production):
            def command(self, phase, agent, *, text_only=False):
                return [*super().command(phase, agent, text_only=text_only), PARTIAL_MESSAGES]

        options = ["--config", str(config_path)] if config_path else []
        with (patch("run.Capture", side_effect=loopback_capture),
              patch("run.Production", ActivityFixtureProduction),
              patch("claude_runner.model_progress", wraps=model_progress) as progress,
              patch.dict(os.environ, {"OPUS_GATEWAY_API_KEY": secret})):
            code = workflow_main([*options, "--models-config", str(ROOT / "workflow/models.example.json"),
                                  "--proxy-url", config["proxy_url"], "smoke", "--live-opus", "--run-id", fixture_id])
        assert code == 0
        assert any(call.args[0].get("type") == "stream_event" and model_progress(call.args[0])
                   for call in progress.call_args_list)
        assert len(observed) == 1 and observed[0][:3] == ("/v1/messages", upstream.split("://")[1], f"Bearer {secret}")
    out = Path(config["runs_dir"]) / fixture_id
    for relative in ("run_manifest.json", "opus_smoke.json", "trace/index.json"):
        path = out / relative
        evidence = read_json(path)
        evidence["scope"] = "research_synthetic"
        write_json(path, evidence)
    report = read_json(out / "opus_smoke.json")
    assert report["status"] == "passed" and report["trace_status"] == "verified"
    assert report["request_models_observed"] == report["response_models"] == ["claude-opus-5-5"]
    files = ["run_manifest.json", "opus_smoke.json", "trace/index.json", "local_cli/design.json"]
    assert (out / "trace/flows.jsonl").exists() == config["export_redacted_trace"]
    if config["export_redacted_trace"]:
        files.append("trace/flows.jsonl")
    for relative in files:
        assert secret not in (out / relative).read_text(encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--claude-fixture", action="store_true", help="Also run Claude Code against a loopback fixture")
    args = parser.parse_args()
    config = load_config(args.config)
    mitmdump = mitmdump_command(config)
    if not mitmdump:
        parser.error("没有可用的 mitmdump")
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    config["proxy_url"] = f"http://127.0.0.1:{port}/anthropic"
    fixture_id = "research-synthetic-capture-" + uuid4().hex[:10]
    out = Path(config["runs_dir"]) / fixture_id
    secret = "synthetic-capture-value-for-redaction"
    capture = Capture(config, mitmdump, fixture_id)
    with capture:
        request = Request(config["proxy_url"] + "/v1/messages",
                          data=json.dumps({"model": "wrong-fixture-model", "message": secret}).encode(),
                          headers={HEADER: f"{fixture_id}.fixture", "Content-Type": "application/json",
                                   "Authorization": f"Bearer {secret}"})
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=10):
                raise AssertionError("Unexpected successful routing of a synthetic incorrect model")
        except HTTPError as error:
            if error.code != 409:
                raise
        session = capture.control_request("health")[f"{fixture_id}.fixture"]
        assert session == {"ok": 0, "rejected": 1}
    summary = audit(mitmdump, capture.raw, out / "trace", fixture_id, emit=True)
    summary["scope"] = "research_synthetic"
    write_json(out / "trace/index.json", summary)
    session = summary["sessions"][f"{fixture_id}.fixture"]
    assert session["requests"] == 1 and session["failed_requests"] == 1
    assert "wrong_route_or_request_model" in session["issues"]
    assert summary["status"] == "pending_verification"
    copy = (out / "trace/flows.jsonl").read_text(encoding="utf-8")
    assert secret not in copy and "[REDACTED]" in copy
    (out / "README.txt").write_text(
        "研发集成测试。合成请求仅在本机被代理拒绝，产物用于验证进程、路由拦截、落盘及脱敏。",
        encoding="utf-8")
    print(f"{fixture_id} passed (synthetic route rejection and redaction)")
    mixed = fixture_id + "-mixed"
    test_mixed_capture(config, mitmdump, Path(config["runs_dir"]) / mixed, mixed)
    print(f"{mixed} passed (two upstream routes, auth failure, redacted trace)")
    if args.claude_fixture:
        cli_id = fixture_id + "-cli"
        test_claude_fixture(config, args.config, cli_id)
        print(f"{cli_id} passed (Claude Code and SSE on loopback)")


if __name__ == "__main__":
    main()
