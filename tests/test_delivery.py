"""Tests for readable reports, replayable evidence, and portable previews."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workflow"))
from common import clean_terminal, sanitize, sha256
from delivery_trace import interaction_events
from local_delivery import FINAL, LOCAL_TIMELINE, sync_final_trace
from play import preview_server
from run import arguments


class DeliveryTests(unittest.TestCase):
    def test_terminal_controls_removed_from_nested_reports(self):
        value = {"output": ["\x1b[90m\x1b[1mfirst_scan_filesystem\x1b[22m |",
                            "\x1b]8;;https://example.com\x07link\x1b]8;;\x07"]}
        self.assertEqual(clean_terminal(value), {"output": ["first_scan_filesystem |", "link"]})
        self.assertEqual(sanitize(value), clean_terminal(value))

    def test_redevelop_uses_a_delivered_run_as_source(self):
        args = arguments(["run", "--redevelop", "previous", "--run-id", "next"])
        self.assertEqual((args.redevelop, args.run_id, args.repo_path, args.repair), ("previous", "next", None, None))

    def test_final_timeline_synchronizes_after_a_partial_copy(self):
        with TemporaryDirectory(dir=ROOT / "runs", prefix="timeline-sync-") as folder:
            root = Path(folder).resolve()
            ready = root / FINAL
            prior = ('{"stage":"qa-00"}\n', '{"stage":"qa-00"}\n')
            final = ('{"status":"verified"}\n', '{"stage":"qa-00"}\n{"stage":"git","status":"passed"}\n')
            for relative, before, after in zip(LOCAL_TIMELINE, prior, final):
                for directory, content in ((root, before), (ready, after)):
                    path = directory / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
            checkpoint = {name: sha256(root / name) for name in LOCAL_TIMELINE}
            manifest = {"automation": {"checkpoints": {"trace": checkpoint}}}
            (root / LOCAL_TIMELINE[0]).write_bytes((ready / LOCAL_TIMELINE[0]).read_bytes())
            sync_final_trace(root, ready, manifest)
            self.assertEqual(checkpoint, {name: sha256(ready / name) for name in LOCAL_TIMELINE})
            self.assertEqual(manifest["local_delivery"], FINAL)
            for name in LOCAL_TIMELINE:
                self.assertEqual((root / name).read_bytes(), (ready / name).read_bytes())

    def test_timeline_keeps_failed_build_playtest_and_historical_receipt(self):
        with TemporaryDirectory(dir=ROOT / "runs", prefix="timeline-test-") as folder:
            root = Path(folder).resolve()
            self.assertEqual(root.parent, (ROOT / "runs").resolve())
            reports = {
                "build/attempt-00/report.json": {"commands": [{"argv": ["godot"], "exit_code": 1}]},
                "qa/attempt-01/browser.json": {"cases": [{"id": "load", "status": "passed", "steps": [],
                                                        "actual": "title", "expected": "title"}]},
                "assets/asset_manifest.json": {"assets": [{"generator": "seedream", "brief_id": "hero",
                                                           "model": "seedream", "request_id": "receipt"}]},
            }
            for name, value in reports.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value), encoding="utf8")
            manifest = {"stages": [
                {"stage": "build-00", "source": "godot_cli", "status": "failed",
                 "outputs": ["build/attempt-00/report.json"]},
                {"stage": "repair-01", "source": "claude_code_cli_local_session", "status": "passed"},
                {"stage": "qa-01", "source": "playwright_real_browser", "status": "passed",
                 "outputs": ["qa/attempt-01/browser.json"]},
            ]}
            records = interaction_events(root, manifest, [])
            self.assertTrue(any(x["kind"] == "build" and x["status"] == "failed" for x in records))
            self.assertTrue(any(x["kind"] == "playtest" and x["actual"] == "title" for x in records))
            self.assertTrue(any(x["kind"] == "stage" and x["stage"] == "repair-01" for x in records))
            receipt = next(x for x in records if x["kind"] == "image_receipt")
            self.assertNotIn("http", receipt)

    def test_preview_ignores_cached_game_file(self):
        with TemporaryDirectory(dir=ROOT / "runs", prefix="play-test-") as folder:
            web = Path(folder).resolve()
            self.assertEqual(web.parent, (ROOT / "runs").resolve())
            (web / "index.html").write_text("title", encoding="utf8")
            (web / "index.pck").write_bytes(b"new game")
            with preview_server(web, 0) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    root = f"http://127.0.0.1:{server.server_port}"
                    with urlopen(root + "/", timeout=3) as page:
                        self.assertTrue(page.geturl().endswith(server.game_prefix + "index.html"))
                    request = Request(root + server.game_prefix + "index.pck",
                                      headers={"If-Modified-Since": "Sat, 01 Jan 2050 00:00:00 GMT"})
                    with urlopen(request, timeout=3) as game:
                        self.assertEqual(game.read(), b"new game")
                        self.assertEqual(game.headers["Cache-Control"], "no-store")
                finally:
                    server.shutdown()
                    thread.join()
