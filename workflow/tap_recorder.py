"""Record real Claude Code HTTP/SSE with claude-tap's proxy and SQLite writer."""
import asyncio
from collections import Counter
from contextlib import contextmanager
import json
import os
import sqlite3
from queue import Empty, Queue
from threading import Thread
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4
import webbrowser

from aiohttp import ClientSession, ClientTimeout, web
from claude_tap.live import LiveViewerServer
from claude_tap.proxy import proxy_handler
from claude_tap.trace import create_trace_writer
from claude_tap.trace_store import get_trace_store, reset_trace_store

from common import Failure, TRANSIENT_UPSTREAM_STATUSES, clean_terminal, sanitize
from full_trace import (COUNT_TOKENS_PATH, IMAGE_CLIENT, IMAGE_PROVIDER, MESSAGES_PATH,
                        image_calls, image_session_labels, request_path)
from trace import HEADER


def append_attempt(path, evidence):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(sanitize(evidence), ensure_ascii=False) + "\n")


class StageTrace:
    def __init__(self, capture, stage, route, store, handoff):
        self.file = capture.root / "trace/attempts" / f"{stage}.jsonl"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.writer = create_trace_writer(store=store, client="claude", proxy_mode="reverse",
                                          metadata={"run_id": capture.run_id, "stage": stage,
                                                    "profile": route["profile"]})
        self.route = route
        self.stage = stage
        self.header = f"{capture.run_id}.{stage}"
        self.status = None
        self.logged_requests = Counter()
        self.complete = 0
        self.incomplete = 0
        self.auxiliary_errors = 0
        self.message_errors = 0
        self.wrong_model = False
        self.pending = 0
        self.handoff = handoff
        self.handoff_accepted = False
        self.retry_at = 0.0
        self.retry_delay = capture.retry_delay

    async def write(self, record):
        await self.writer.write(record)
        path = request_path(record)
        self.logged_requests[path] += 1
        response = record.get("response", {})
        code = response.get("status")
        body = response.get("body")
        model = body.get("model") if isinstance(body, dict) else None
        failed = (type(code) is int and code >= 400) or bool(response.get("error") or record.get("transport_error"))
        evidence = {
            "kind": "messages", "path": path, "stage": self.stage, "session": self.writer.session_id,
            "time": record.get("timestamp"), "request_id": record.get("request_id"),
            "http": code, "duration_ms": record.get("duration_ms"),
            "model_requested": self.route["model"], "model_returned": model,
        }
        if record.get("transport_error"):
            evidence["transport_error"] = True
        if path == COUNT_TOKENS_PATH:
            self.auxiliary_errors += int(failed)
            append_attempt(self.file, {**evidence, "kind": "token_count",
                                       "complete": not failed and type(code) is int and 200 <= code < 300})
            if failed and not self.message_errors and not self.incomplete and not self.wrong_model:
                row = self.store.load_session_row(self.writer.session_id)
                if row and row["summary_json"]:
                    summary = json.loads(row["summary_json"])
                    summary.update(status="active", error="", auxiliary_errors=self.auxiliary_errors)
                    self.store.store_summary(self.writer.session_id, summary)
            return
        if path != MESSAGES_PATH:
            return
        self.message_errors += int(failed)
        content = body.get("content", []) if isinstance(body, dict) else []
        if not isinstance(content, list):
            content = []
        allowed = {self.route["model"], *self.route["response_models"]}
        if code == 200 and isinstance(model, str) and model.lower() not in {item.lower() for item in allowed}:
            self.wrong_model = True
        events = response.get("sse_events") or []
        finished = any(event.get("event") == "message_stop" for event in events) if events else (
            isinstance(body, dict) and bool(body.get("stop_reason")))
        complete = bool(code == 200 and finished and isinstance(model, str) and model)
        self.complete += int(complete)
        self.incomplete += int(code == 200 and not complete)
        self.status = code
        if code in TRANSIENT_UPSTREAM_STATUSES:
            self.retry_at = monotonic() + self.retry_delay
        evidence.update(complete=complete, tools=[block.get("name") for block in content
                                                  if isinstance(block, dict) and block.get("type") == "tool_use"])
        append_attempt(self.file, evidence)

    def close(self):
        summary = self.writer.get_summary()
        if (self.auxiliary_errors and self.complete and not self.message_errors
                and not self.incomplete and not self.wrong_model and not self.writer.storage_error_count):
            summary.update(has_error=False, error="", auxiliary_errors=self.auxiliary_errors)
            try:
                self.store.finalize_session(self.writer.session_id, summary)
            except sqlite3.Error as error:
                raise Failure("trace_pending", "无法保存策划会话的辅助请求统计") from error
        else:
            self.writer.close()

    async def wait(self):
        for _ in range(100):
            if not self.pending:
                return
            await asyncio.sleep(0.05)
        raise Failure("trace_pending", "claude-tap 请求尚未保存")


class ImageTrace:
    def __init__(self, capture, stage):
        self.capture = capture
        self.writer = create_trace_writer(store=capture.store, client=IMAGE_CLIENT, proxy_mode="direct",
                                          metadata={"run_id": capture.run_id, "stage": stage, "source": "seedream",
                                                    "provider": IMAGE_PROVIDER})

    def record(self, asset_id, attempt, packet, validation, error=""):
        return self.capture._submit(self._record(asset_id, attempt, packet, validation, error))

    async def _record(self, asset_id, attempt, packet, validation, error):
        packet["capture"] = {"asset_id": asset_id, "attempt": attempt, "validation": validation}
        if error:
            packet["capture"]["validation_error"] = error
        await self.writer.write_next_turn(packet)
        if self.writer.storage_error_count:
            raise Failure("trace_pending", "Seedream 原始请求或回包保存失败")
        return packet["request_id"]


class WorkflowViewer(LiveViewerServer):
    def __init__(self, root):
        super().__init__(dashboard_mode=True)
        self.root = root

    def label_image_sessions(self, sessions):
        candidates = [session for session in sessions if session.get("agent") in {IMAGE_CLIENT, IMAGE_PROVIDER}]
        if candidates:
            labels = image_session_labels(image_calls(self.root))
            for session in candidates:
                session.update(labels.get(session["id"], {}))

    async def _handle_sessions(self, request):
        response = await super()._handle_sessions(request)
        if response.status != 200:
            return response
        data = json.loads(response.body)
        self.label_image_sessions(data["sessions"])
        return web.json_response(data)

    async def _handle_session_records(self, request):
        response = await super()._handle_session_records(request)
        if response.status == 200:
            data = json.loads(response.body)
            self.label_image_sessions((data["session"],))
            return web.json_response(clean_terminal(data))
        return response


class TapCapture:
    def __init__(self, root, run_id, routes, progress, *, retry_delay=0, viewer=True):
        self.root = root
        self.run_id = run_id
        self.routes = routes
        self.progress = progress
        self.retry_delay = retry_delay
        self.viewer_enabled = viewer
        self.ready = Queue(1)
        self.active = None
        self.thread = None

    def __enter__(self):
        self.previous_db = os.environ.get("CLOUDTAP_DB")
        os.environ["CLOUDTAP_DB"] = str(self.root / "trace/claude-tap.sqlite3")
        self.thread = Thread(target=self._run, daemon=True)
        self.thread.start()
        try:
            value = self.ready.get(timeout=15)
            if isinstance(value, Exception):
                raise Failure("capture_failed", f"claude-tap 启动失败 · {sanitize(str(value))}") from value
            self.base_url, viewer_url = value
            if viewer_url:
                self.progress(f"claude-tap 实时查看器 {viewer_url}")
                webbrowser.open(viewer_url)
            return self
        except Empty as error:
            self.__exit__()
            raise Failure("capture_failed", "claude-tap 启动超时") from error
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        if self.thread and self.thread.is_alive() and hasattr(self, "loop"):
            self.loop.call_soon_threadsafe(self.stop.set)
            self.thread.join(timeout=15)
        if self.previous_db is None:
            os.environ.pop("CLOUDTAP_DB", None)
        else:
            os.environ["CLOUDTAP_DB"] = self.previous_db

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as error:
            if self.ready.empty() and not hasattr(self, "base_url"):
                self.ready.put(error)
        finally:
            reset_trace_store()

    async def _serve(self):
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        self.store = get_trace_store()
        self.app = web.Application(client_max_size=0)
        self.app["trace_ctx"] = {}
        self.app.router.add_post(MESSAGES_PATH, self._proxy)
        self.app.router.add_post(COUNT_TOKENS_PATH, self._proxy)
        runner = web.AppRunner(self.app, shutdown_timeout=3)
        await runner.setup()
        viewer = None
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
            if self.viewer_enabled:
                viewer = WorkflowViewer(self.root)
                await viewer.start()
            timeout = ClientTimeout(total=None, connect=20, sock_read=240)
            async with ClientSession(auto_decompress=False, trust_env=True, timeout=timeout) as session:
                self.session = session
                self.ready.put((f"http://127.0.0.1:{port}", viewer.url if viewer else None))
                await self.stop.wait()
                await self._close_text_stage()
        finally:
            if viewer:
                await viewer.stop()
            await runner.cleanup()

    async def _proxy(self, request):
        active = self.active
        if active is None or request.headers.get(HEADER) != active.header:
            return web.json_response({"error": {"message": "workflow session rejected"}}, status=409)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            return web.json_response({"error": {"message": "invalid Messages body"}}, status=400)
        if not isinstance(body, dict) or body.get("model") != active.route["model"]:
            return web.json_response({"error": {"message": "workflow model rejected"}}, status=409)
        if request.path == MESSAGES_PATH and active.complete and active.handoff and active.handoff():
            if not active.handoff_accepted:
                self.progress(f"{active.stage} 工程交接已校验 · 转入 Godot 构建")
            active.handoff_accepted = True
            return web.json_response({"type": "error", "error": {
                "type": "invalid_request_error", "message": "Game workflow accepted the completed handoff.",
            }}, status=400)
        active.pending += 1
        try:
            delay = active.retry_at - monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            started = monotonic()
            previous = active.logged_requests[request.path]
            if request.path == MESSAGES_PATH:
                self.progress(f"{active.stage} 请求 {active.route['model']} · 第 {previous + 1} 次")
            response = await proxy_handler(request)
            if response.status == 502 and active.logged_requests[request.path] == previous:
                await active.write({
                    "timestamp": datetime.now(timezone.utc).isoformat(), "request_id": f"req_{uuid4().hex[:12]}",
                    "turn": active.writer.count + 1, "duration_ms": int((monotonic() - started) * 1000),
                    "request": {"method": request.method, "path": request.path, "headers": {}, "body": body},
                    "response": {"status": 502, "headers": {}, "body": None},
                    "transport_error": True, "response_source": "local_proxy",
                })
            if request.path == MESSAGES_PATH:
                self.progress(f"{active.stage} 模型响应 HTTP {response.status} · {monotonic() - started:.1f}s")
            return response
        finally:
            active.pending -= 1

    def _submit(self, coroutine):
        if not self.thread or not self.thread.is_alive():
            coroutine.close()
            raise Failure("capture_failed", "claude-tap 已退出")
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout=12)

    async def _close_text_stage(self):
        if self.active:
            await self.active.wait()
            self.active.close()
            self.active = None

    @contextmanager
    def images(self, stage):
        async def open_session():
            await self._close_text_stage()
            return ImageTrace(self, stage)

        session = self._submit(open_session())
        try:
            yield session.record
        finally:
            async def close_session():
                session.writer.close()
            self._submit(close_session())

    def begin_stage(self, phase, session, handoff=None):
        async def switch():
            await self._close_text_stage()
            route = self.routes[phase]
            self.active = StageTrace(self, session, route, self.store, handoff)
            context = self.app["trace_ctx"]
            context.clear()
            context.update(target_url=route["url"], writer=self.active, session=self.session,
                           store_stream_events=True, trace_path_prefixes=("/v1/messages",))
        self._submit(switch())
        return self.base_url

    def check(self, session):
        active = self.active
        if active is None or session != active.stage:
            raise Failure("route_unverified", "claude-tap 会话标识不匹配")
        self._submit(active.wait())
        if active.status in TRANSIENT_UPSTREAM_STATUSES:
            raise Failure("upstream_unavailable", f"模型网关暂不可用（HTTP {active.status}）")
        if active.status in {401, 403}:
            raise Failure("upstream_auth_failed", f"模型网关鉴权失败（HTTP {active.status}）")
        if active.status and active.status != 200:
            raise Failure("upstream_rejected", f"模型网关拒绝请求（HTTP {active.status}）")
        if active.wrong_model:
            raise Failure("route_unverified", "claude-tap 记录的响应模型与配置不符")
        if not active.complete or active.incomplete or active.writer.dropped_trace_records:
            raise Failure("trace_pending", "claude-tap 未保存完整的 Messages 响应")
        return active.handoff_accepted
