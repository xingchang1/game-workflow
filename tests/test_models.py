"""Offline checks for model selection, capture validation and asset requests."""
import base64
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))

from claude_runner import Claude, run_until_idle
from common import Failure, load_config, read_json, write_json
import image_assets
from models import EXAMPLE, api_key, load_models
from trace import inspect


class ModelProfiles(unittest.TestCase):
    def setUp(self):
        (ROOT / "runs").mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=ROOT / "runs", prefix="models-unit-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "models.local.json"
        self.value = read_json(EXAMPLE)
        self.value["default_agent_profile"] = "ark_text"
        self.value["profiles"]["ark_text"]["key"] = "test-text-credential"
        self.value["profiles"]["seedream"]["key"] = "test-image-credential"

    def load(self, *, opus_planning=False):
        write_json(self.path, self.value)
        return load_models(self.path, opus_planning=opus_planning)

    def test_skill_can_override_the_agent_model_on_same_upstream(self):
        self.value["profiles"]["qa_model"] = {
            **self.value["profiles"]["ark_text"], "model": "alternate-qa",
        }
        self.value["skills"]["playtest-release"]["profile"] = "qa_model"
        models = self.load()
        routes = models.routes(("develop", "repair", "qa"))
        self.assertEqual(routes["qa"]["model"], "alternate-qa")
        self.assertEqual(routes["repair"], routes["develop"])
        self.assertEqual(routes["develop"]["url"], "https://ark.cn-beijing.volces.com/api/compatible")
        self.assertNotIn("credential", json.dumps(routes))

    def test_role_key_goes_to_claude_and_is_removed_from_cli_evidence(self):
        models = self.load()
        cfg = load_config()
        cfg["models"] = models
        capture = SimpleNamespace(run_id="test", check=lambda session: None)
        backend = Claude(cfg, {"claude": "claude.exe"}, capture, self.root)
        command = backend.command("design", None)
        token = api_key(models.text("design"))
        self.assertEqual(command[command.index("--model") + 1], "deepseek-v4-1-flash-261017")
        self.assertNotIn(token, command)
        log = self.root / "log.json"
        event = json.dumps({"type": "result", "subtype": "success", "result": token})
        with patch("claude_runner.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stdout=event, stderr="")) as proc:
            backend.invoke("design", "design", command, "test", log)
        self.assertEqual(proc.call_args.kwargs["env"]["ANTHROPIC_AUTH_TOKEN"], token)
        self.assertNotIn(token, log.read_text(encoding="utf-8"))

    def test_opus_opt_in_and_distinct_endpoints(self):
        self.assertEqual(self.load().text_name("design"), "ark_text")
        models = self.load(opus_planning=True)
        routes = models.routes(("design", "art", "code", "develop", "repair", "qa", "trace"))
        opus, flash = routes.pop("design"), routes["art"]
        self.assertEqual((opus["profile"], opus["model"]), ("claude", "claude-opus-5-5"))
        self.assertEqual(opus["url"] + opus["path"], self.value["profiles"]["claude"]["url"])
        self.assertEqual(opus["path"], "/v1/messages")
        self.assertTrue(all(route == flash for route in routes.values()))
        self.assertEqual(flash["path"], "/api/compatible/v1/messages")
        self.assertEqual(models.image()["model"], "doubao-seedream-5-5-261028")
        self.value["profiles"]["claude"]["anthropic_url"] += "/v1/messages"
        with self.assertRaisesRegex(Failure, "design.*claude.*Base URL"):
            self.load(opus_planning=True)

    def test_stage_credential_isolation_and_auth_failure(self):
        cfg = load_config()
        cfg["models"] = self.load(opus_planning=True)
        opus_token = "fake-test-opus-credential"
        flash_token = self.value["profiles"]["ark_text"]["key"]
        image_token = self.value["profiles"]["seedream"]["key"]
        capture = SimpleNamespace(run_id="test", check=lambda session: None)
        backend = Claude(cfg, {"claude": "claude.exe"}, capture, self.root)
        log = self.root / "log.json"
        result = SimpleNamespace(returncode=0, stdout=json.dumps({
            "type": "result", "subtype": "success", "result": f"{opus_token} {flash_token} {image_token}",
        }), stderr="")
        with (patch.dict(os.environ, {"OPUS_GATEWAY_API_KEY": opus_token}),
              patch("claude_runner.subprocess.run", return_value=result) as proc):
            for phase in ("design", "art", "code", "develop", "repair", "qa"):
                backend.invoke(phase, phase, backend.command(phase, None), "test", log)
                env = proc.call_args.kwargs["env"]
                self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], opus_token if phase == "design" else flash_token)
                self.assertNotIn("OPUS_GATEWAY_API_KEY", env)
                self.assertNotIn("GAME_WORKFLOW_MODELS_CONFIG", env)
                if phase == "art":
                    self.assertEqual(env["GAME_WORKFLOW_IMAGE_API_KEY"], image_token)
                    self.assertNotIn("credential", env["GAME_WORKFLOW_IMAGE_PROFILE"])
                else:
                    self.assertNotIn("GAME_WORKFLOW_IMAGE_API_KEY", env)
                for token in (opus_token, flash_token, image_token):
                    self.assertNotIn(token, log.read_text(encoding="utf-8"))
            with patch.object(capture, "check", side_effect=Failure("upstream_auth_failed", "HTTP 401")):
                with self.assertRaisesRegex(Failure, "design.*claude.*401"):
                    backend.invoke("design", "design", backend.command("design", None), "test", log)
                self.assertEqual(proc.call_count, 7)

    def test_ark_response_is_validated_against_its_captured_route(self):
        route = {
            "upstream": "ark.cn-beijing.volces.com", "path": "/api/compatible/v1/messages",
            "model": "deepseek-v4-1-flash-261017",
        }
        record = {
            "phase": "test.design", "status": 200, **route, "route": route,
            "request": {"model": route["model"], "messages": [{"role": "user", "content": "Hi"}]},
            "response": [{"type": "message_start", "message": {"model": route["model"]}},
                         {"type": "message_stop"}],
        }
        self.assertEqual(inspect([record], "test", require_tools=False)["status"], "verified")
        record["path"] = "/api/v3/v1/messages"
        self.assertEqual(inspect([record], "test", require_tools=False)["status"], "pending_verification")

    def test_seedream_uses_the_configured_endpoint_and_keeps_the_key_out_of_output(self):
        self.load()

        def chunk(name, content):
            return struct.pack(">I", len(content)) + name + content + struct.pack(">I", zlib.crc32(name + content))

        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        png += chunk(b"IDAT", zlib.compress(b"\0\0\0\0\0")) + chunk(b"IEND", b"")
        response = io.BytesIO(json.dumps({"data": [{"b64_json": base64.b64encode(png).decode()}]}).encode())
        response.headers = {"X-Request-Id": "test-image-000"}
        output = self.root / "sprite.png"
        report = io.StringIO()
        with patch("image_assets.urlopen", return_value=response) as send, redirect_stdout(report):
            result = image_assets.main(["--models-config", str(self.path), "--output", str(output)],
                                       default_prompt="a test icon")
        self.assertEqual(result, 0)
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, self.value["profiles"]["seedream"]["url"])
        self.assertEqual(json.loads(request.data)["model"], "ep-20261201171949-g8kmf")
        self.assertEqual(output.read_bytes(), png)
        self.assertEqual(json.loads(report.getvalue())["request_id"], "test-image-000")
        self.assertNotIn("test-image-credential", report.getvalue())
        opaque = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        opaque += chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + chunk(b"IEND", b"")
        response = io.BytesIO(json.dumps({"data": [{"b64_json": base64.b64encode(opaque).decode()}]}).encode())
        response.headers = {"X-Request-Id": "test-image-001"}
        scoped = {key: value for key, value in self.value["profiles"]["seedream"].items()
                  if key in {"url", "model", "endpoint_id", "size"}}
        output = self.root / "backdrop.png"
        with (patch.dict(os.environ, {"GAME_WORKFLOW_IMAGE_PROFILE": json.dumps(scoped),
                                      "GAME_WORKFLOW_IMAGE_API_KEY": "test-scoped-image-credential"}),
              patch("image_assets.urlopen", return_value=response) as send, redirect_stdout(io.StringIO())):
            result = image_assets.main(["--output", str(output), "--background", "opaque"],
                                       default_prompt="a test background")
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(send.call_args.args[0].data)["background"], "opaque")
        self.assertEqual(output.read_bytes(), opaque)


class PlanningTimeout(unittest.TestCase):
    def test_model_output_keeps_planning_alive_past_the_old_elapsed_timeout(self):
        script = """import json, sys, time
sys.stdin.read()
for i in range(6):
    time.sleep(0.4)
    print(json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
          "delta": {"type": "text_delta", "text": "fixture-progress"}}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success"}), flush=True)
"""
        result = run_until_idle([sys.executable, "-u", "-c", script], "fixture", ROOT, os.environ, 1.5)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"type": "result", "subtype": "success"})

    def test_heartbeats_and_error_messages_do_not_extend_the_idle_limit(self):
        script = """import json, sys, time
sys.stdin.read()
for i in range(10):
    time.sleep(0.25)
    print(json.dumps({"type": "stream_event", "event": {"type": "ping"}}), flush=True)
    print(json.dumps({"type": "assistant", "isApiErrorMessage": True,
                     "message": {"content": [{"type": "text", "text": "fixture error"}]}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success"}), flush=True)
"""
        with self.assertRaises(subprocess.TimeoutExpired):
            run_until_idle([sys.executable, "-u", "-c", script], "fixture", ROOT, os.environ, 1.5)


if __name__ == "__main__":
    unittest.main()
