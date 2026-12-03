"""Keep auxiliary failures and every real image attempt without mislabelling text sessions."""
import asyncio
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw
from claude_tap.trace_store import TraceStore

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))
from common import Failure, read_json, write_json
from contracts import BRIEF_FIELDS
from full_trace import COUNT_TOKENS_PATH, IMAGE_CLIENT, MESSAGES_PATH, image_calls, verify_image_receipts
from godot_pipeline import ASSETS, GodotPipeline
from image_assets import prepare_priority_images
from tap_recorder import StageTrace, TapCapture
from trace import HEADER

PNG = BytesIO()
image = Image.new("RGBA", (32, 32))
ImageDraw.Draw(image).ellipse((5, 5, 26, 26), fill=(100, 76, 40, 255))
image.save(PNG, format="PNG")
IMAGE_DATA = base64.b64encode(PNG.getvalue()).decode("ascii")
TOKEN = "fixture-image-private-key"


class Provider(BaseHTTPRequestHandler):
    images = 0

    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        code = 200
        if self.path == COUNT_TOKENS_PATH:
            code, body = 404, {"error": {"message": "token count unavailable"}}
        elif self.path == MESSAGES_PATH:
            body = {"model": data["model"], "stop_reason": "end_turn", "content": [{"type": "text", "text": "plan"}]}
        else:
            Provider.images += 1
            if Provider.images == 1:
                code, body = 429, {"error": {"message": "image capacity"}}
            else:
                body = {"model": "seedream-fixture",
                        "data": [{"b64_json": "eA==" if Provider.images == 2 else IMAGE_DATA}]}
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Request-Id", f"fixture-{Provider.images}")
        self.send_header("Set-Cookie", f"private={TOKEN}")
        encoded = json.dumps(body).encode()
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


@contextmanager
def local_provider():
    Provider.images = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class FullTraceTests(unittest.TestCase):
    def setUp(self):
        base = (ROOT / "runs").resolve()
        base.mkdir(exist_ok=True)
        directory = TemporaryDirectory(dir=base, prefix="unit-full-trace-")
        self.root = Path(directory.name).resolve()
        self.assertEqual(self.root.parent, base)
        self.addCleanup(directory.cleanup)

    def test_capture_reports_optional_404_and_all_seedream_attempts(self):
        with local_provider() as upstream, patch("tap_recorder.webbrowser.open") as open_viewer:
            routes = {"design": {"profile": "test", "model": "opus-fixture", "response_models": [], "url": upstream}}
            with TapCapture(self.root, "fixture", routes, lambda *_: None) as capture:
                proxy = capture.begin_stage("design", "design")
                url = open_viewer.call_args.args[0]
                payload = json.dumps({"model": "opus-fixture", "messages": [{"role": "user", "content": "spec"}]}).encode()

                def ask(path):
                    return urlopen(Request(proxy + path, data=payload, method="POST",
                                           headers={"Content-Type": "application/json", HEADER: "fixture.design"}),
                                   timeout=5)
                with self.assertRaises(HTTPError) as error:
                    ask(COUNT_TOKENS_PATH)
                self.assertEqual(error.exception.code, 404)
                error.exception.close()

                with ask(MESSAGES_PATH) as response:
                    self.assertEqual(response.status, 200)
                self.assertFalse(capture.check("design"))
                item = {**dict.fromkeys(BRIEF_FIELDS, "asset prompt"), "id": "actor", "priority": "P0"}
                profile = {"url": upstream + "/api/v3/images/generations", "model": "seedream-fixture",
                           "endpoint_id": "ep-fixture",
                           "size": "1280x1280", "key": TOKEN}
                with capture.images("art") as record:
                    for attempt in (1, 2, 3):
                        if attempt < 3:
                            with self.assertRaisesRegex(Failure, "P0"):
                                prepare_priority_images(self.root, [item], profile, 1, lambda *_: None,
                                                        record=record, attempt=attempt)
                        else:
                            prepare_priority_images(self.root, [item], profile, 1, lambda *_: None,
                                                    record=record, attempt=attempt)
                with urlopen(url.rstrip("/") + "/api/sessions?limit=20", timeout=5) as response:
                    sessions = {session["agent"]: session for session in json.load(response)["sessions"]}
                self.assertEqual(sessions["Claude Code"]["status"], "complete")
                session = sessions[IMAGE_CLIENT]
                self.assertEqual(session["record_count"], 3)
                self.assertEqual((session["provider"], session["model"], session["request_routes"]),
                                 ("Seedream", "seedream-fixture", ["ep-fixture"]))
                with urlopen(url.rstrip("/") + "/api/sessions/" + session["id"] + "/records",
                             timeout=5) as response:
                    detail = json.load(response)
                    saved = detail["records"]
                self.assertEqual(detail["session"]["model"], "seedream-fixture")
                self.assertEqual(saved[-1]["request"]["body"]["model"], "ep-fixture")
                self.assertEqual(saved[-1]["response"]["body"]["model"], "seedream-fixture")
                self.assertEqual([record["response"]["status"] for record in saved], [429, 200, 200])
                self.assertEqual(saved[0]["response"]["body"], {"error": {"message": "image capacity"}})
                self.assertEqual(saved[1]["capture"]["validation"], "failed")
                self.assertEqual(saved[-1]["response"]["body"]["data"][0]["b64_json"], IMAGE_DATA)
                self.assertIn("asset prompt", saved[-1]["request"]["body"]["prompt"])
                self.assertNotIn(TOKEN, json.dumps(saved))

        assets = read_json(self.root / "assets/seedream/index.json")["assets"]
        write_json(self.root / ASSETS[1], {"assets": assets})
        calls = image_calls(self.root)
        self.assertEqual([item["attempt"] for item in calls], [1, 2, 3])
        verify_image_receipts(calls, assets)
        with self.assertRaisesRegex(Failure, "原始轨迹"):
            verify_image_receipts(calls[:-1], assets)

        pipeline = GodotPipeline.__new__(GodotPipeline)
        pipeline.root = self.root
        pipeline.state = {"checkpoints": {}}
        manifest = {"workflow_version": 9, "stages": [{"stage": "design", "status": "passed", "correlation": "test"}]}
        pipeline.flow = SimpleNamespace(manifest=manifest, flush=lambda: None, progress=lambda *_: None)
        pipeline.trace()
        index = read_json(self.root / "trace/index.json")
        self.assertEqual(index["call_counts"], {"messages": 1, "token_count": 1, "image": 3})
        self.assertEqual(index["response_models"], ["opus-fixture", "seedream-fixture"])
        seedream = read_json(self.root / index["seedream"])
        self.assertEqual((seedream["status"], seedream["http_attempts_this_run"]), ("recorded", 3))
        self.assertEqual([row["http"] for row in seedream["http_attempts_at_source"]], [429, 200, 200])
        self.assertEqual(seedream["local_capture_database"], "trace/claude-tap.sqlite3")
        self.assertNotIn(TOKEN, json.dumps(seedream))
        summary = (self.root / "trace/interactions.jsonl").read_text(encoding="utf8")
        self.assertNotIn(IMAGE_DATA, summary)
        self.assertNotIn(TOKEN, summary)

    def test_a_real_messages_error_remains_an_error(self):
        store = TraceStore(self.root / "trace/claude-tap.sqlite3")
        capture = SimpleNamespace(root=self.root, run_id="fixture", retry_delay=0)
        stage = StageTrace(capture, "design", {"profile": "test", "model": "opus", "response_models": []}, store, None)

        async def record():
            for index, (path, code) in enumerate(((MESSAGES_PATH, 400), (COUNT_TOKENS_PATH, 404), (MESSAGES_PATH, 200))):
                await stage.write({"request_id": str(index), "turn": index,
                                   "request": {"path": path, "body": {"model": "opus"}},
                                   "response": {"status": code, "body": {"model": "opus", "stop_reason": "end_turn"}}})
        try:
            asyncio.run(record())
            stage.close()
            self.assertEqual(store.load_session_row(stage.writer.session_id)["status"], "error")
        finally:
            store.close()
