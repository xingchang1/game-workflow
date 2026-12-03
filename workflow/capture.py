"""Own a run-local reverse capture and verify its on-disk record."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory, gettempdir
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from common import (TRANSIENT_UPSTREAM_STATUSES, Failure, command_args, executable,
                    read_json, sha256, tool_env, write_json)
from models import ROLES, configured_models

ADDON = Path(__file__).with_name("capture_addon.py")


def mitmdump_command(config):
    if python := config.get("mitmdump_python"):
        runtime = executable(python, "python")
        if not runtime:
            return None
        return [runtime, "-I", "-B", "-c",
                "from mitmproxy.tools.main import mitmdump; raise SystemExit(mitmdump())"]
    return executable(config["mitmdump"], "mitmdump")


class Capture:
    def __init__(self, config, mitmdump, run_id, disable_thinking=False, append=False, routes=None):
        self.mitmdump = mitmdump
        self.run_id = run_id
        self.control = uuid4().hex
        self.port = urlsplit(config["proxy_url"]).port
        self.raw = Path(config["traces_dir"]) / f"{run_id}.mitm"
        self.process = None
        self.runtime = None
        self.disable_thinking = disable_thinking
        self.retry_delay = config.get("upstream_retry_delay", 0)
        self.append = append
        self.routes = routes or configured_models(config).routes(ROLES)
        self.upstream = urlsplit(next(iter(self.routes.values()))["url"])

    def control_request(self, path):
        request = Request(f"http://127.0.0.1:{self.port}/{path}",
                          headers={"X-Game-Workflow-Control": self.control})
        with build_opener(ProxyHandler({})).open(request, timeout=1) as response:
            value = json.load(response)
        if value["run_id"] != self.run_id:
            raise Failure("capture_failed", "代理运行编号不匹配")
        return value["sessions"]

    def __enter__(self):
        self.raw.parent.mkdir(parents=True, exist_ok=True)
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", self.port))
            except OSError as error:
                raise Failure("proxy_port_busy", f"端口 {self.port} 已被占用，请停止旧监听或配置独立端口") from error
        if self.append and not self.raw.is_file():
            raise Failure("trace_pending", "续跑需要本轮已有的抓包文件")
        self.raw.touch(exist_ok=self.append)
        env = tool_env()
        env.update(GAME_CAPTURE_RUN_ID=self.run_id, GAME_CAPTURE_CONTROL=self.control,
                   GAME_CAPTURE_ROUTES=json.dumps(self.routes),
                   GAME_CAPTURE_RETRY_DELAY=str(self.retry_delay),
                   GAME_CAPTURE_DISABLE_THINKING="1" if self.disable_thinking else "0")
        for key in ("GAME_CAPTURE_AUDIT", "GAME_CAPTURE_OUTPUT", "GAME_CAPTURE_EMIT"):
            env.pop(key, None)
        try:
            temp_root = Path(gettempdir()).resolve()
            self.runtime = TemporaryDirectory(prefix="game-workflow-capture-", dir=temp_root)
            runtime = Path(self.runtime.name).resolve()
            if runtime.parent != temp_root:
                raise Failure("capture_failed", "无法创建独立的抓包脚本目录")
            for source in ADDON.parent.glob("*.py"):
                shutil.copy2(source, runtime / source.name)
            self.process = subprocess.Popen(command_args(
                self.mitmdump, "--mode", f"reverse:{self.upstream.scheme}://{self.upstream.netloc}",
                "--listen-host", "127.0.0.1", "--listen-port", str(self.port),
                "--set", f"confdir={self.raw.parent / '_proxy'}",
                "--set", "connection_strategy=lazy", "--set", "store_streamed_bodies=true",
                "--set", "flow_detail=0", "--set", "save_stream_filter=~u /v1/messages",
                "-w", ("+" if self.append else "") + str(self.raw), "-s", str(runtime / ADDON.name), "-q",
            ), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 20
            while self.process.poll() is None and time.monotonic() < deadline:
                try:
                    self.control_request("health")
                    return self
                except (URLError, TimeoutError, ValueError, KeyError):
                    time.sleep(0.2)
            raise Failure("capture_failed", "mitmdump 未通过启动探测，请检查版本、端口及抓包目录")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def check(self, phase):
        try:
            sessions = self.control_request("health")
        except (OSError, ValueError, KeyError) as error:
            raise Failure("capture_failed", "运行中的捕获不可用") from error
        stage = sessions.get(f"{self.run_id}.{phase}", {})
        if any(item["rejected"] for item in sessions.values()):
            raise Failure("route_unverified", "代理拒绝了异常的会话、请求路径或模型")
        if stage.get("auth_error"):
            raise Failure("upstream_auth_failed", f"模型网关鉴权失败（HTTP {stage['auth_error']}）")
        if stage.get("last_status") in TRANSIENT_UPSTREAM_STATUSES:
            raise Failure("upstream_unavailable", f"模型网关暂不可用（HTTP {stage['last_status']}）")
        if stage.get("ok", 0) < 1:
            reason = f"上游 HTTP {stage['last_status']}" if stage.get("last_status") else "未收到成功的 Messages 响应"
            raise Failure("route_unverified", reason)

    def __exit__(self, *_):
        try:
            if self.process is not None and self.process.poll() is None:
                try:
                    self.control_request("stop")
                    self.process.wait(timeout=5)
                except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                    self.process.terminate()
                    self.process.wait(timeout=5)
        finally:
            if self.runtime is not None and (self.process is None or self.process.poll() is not None):
                self.runtime.cleanup()
                self.runtime = None


def audit(mitmdump, raw, out, run_id=None, emit=False, expected_reply=None, *, verify_only=False):
    if not raw.is_file() or not raw.stat().st_size:
        raise Failure("trace_pending", "原始 .mitm 为空或缺失")
    if out.exists():
        raise Failure("output_exists", "轨迹核验目录已存在")
    out.mkdir(parents=True)
    env = tool_env()
    env.update(GAME_CAPTURE_AUDIT=str(raw), GAME_CAPTURE_OUTPUT=str(out),
               GAME_CAPTURE_EMIT="1" if emit else "0",
               GAME_CAPTURE_VERIFY_ONLY="1" if verify_only else "0")
    env.pop("GAME_CAPTURE_CONTROL", None)
    env.pop("GAME_CAPTURE_RUN_ID", None)
    env.pop("GAME_CAPTURE_EXPECTED_REPLY", None)
    if expected_reply is not None:
        env["GAME_CAPTURE_EXPECTED_REPLY"] = expected_reply
    if run_id:
        env["GAME_CAPTURE_RUN_ID"] = run_id
    timeout = max(180, raw.stat().st_size // (1024 * 1024))
    result = subprocess.run(command_args(mitmdump, "-n", "-s", str(ADDON), "-q",
                                         "--set", f"confdir={raw.parent / '_proxy'}"), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=timeout)
    index = out / "index.json"
    if result.returncode or not index.is_file():
        raise Failure("trace_pending", "mitmdump 无法核验落盘抓包")
    summary = read_json(index)
    summary["capture_name"] = raw.name
    summary["capture_sha256"] = sha256(raw)
    write_json(index, summary)
    return summary
