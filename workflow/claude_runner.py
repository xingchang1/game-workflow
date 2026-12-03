"""Run a fresh Claude Code session for one stage."""
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Thread
from time import monotonic

from common import Failure, sanitize, tool_env, write_json
from models import api_key, configured_models, request_model
from trace import HEADER

TOOLS = {
    "design": "Read,Write,Edit,Glob,Grep,Skill",
    "art": "Read,Write,Edit,Glob,Grep,Skill,Bash,WebFetch",
    "code": "Read,Write,Edit,Glob,Grep,Skill,Bash,WebFetch",
    "develop": "Read,Write,Edit,Glob,Grep,Skill,Bash",
    "repair": "Read,Write,Edit,Glob,Grep,Skill,Bash",
    "qa": "Read,Write,Edit,Glob,Grep,Skill",
    "trace": "Read,Write",
}


PARTIAL_MESSAGES = "--include-partial-messages"
DELTA_FIELDS = {"text_delta": "text", "thinking_delta": "thinking", "input_json_delta": "partial_json"}
DOCUMENT_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep", "Skill"}
PRIVATE_RUN_INPUTS = ("reference_input", "local_cli", "history", "trace", "prompts", "workflow")


def parse_event(line):
    try:
        event = json.loads(line)
        return event if isinstance(event, dict) else {}
    except ValueError:
        return {}


def model_progress(event):
    if event.get("type") == "stream_event":
        payload = event.get("event")
        if not isinstance(payload, dict) or payload.get("type") != "content_block_delta":
            return False
        delta = payload.get("delta")
        if not isinstance(delta, dict):
            return False
        kind = delta.get("type")
        field = DELTA_FIELDS.get(kind) if isinstance(kind, str) else None
        value = delta.get(field)
        return isinstance(value, str) and bool(value.strip())
    if event.get("isApiErrorMessage") or event.get("error"):
        return False
    if event.get("type") == "result":
        return event.get("subtype") == "success" and not event.get("is_error")
    if event.get("type") == "user":
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        return isinstance(content, list) and any(isinstance(block, dict) and block.get("type") == "tool_result"
                                                 and not block.get("is_error") for block in content)
    if event.get("type") != "assistant":
        return False
    message = event.get("message")
    blocks = message.get("content") if isinstance(message, dict) else None
    return isinstance(blocks, list) and any(
        isinstance(block, dict) and (
            block.get("type") == "tool_use" and isinstance(block.get("name"), str) and bool(block["name"])
            or block.get("type") in ("text", "thinking")
            and isinstance(block.get(block["type"]), str) and bool(block[block["type"]].strip()))
        for block in blocks)


def run_until_idle(command, prompt, cwd, env, timeout, on_event=None):
    """Watch model activity while preserving only the normal session events."""
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=cwd, env=env, encoding="utf-8", errors="replace")
    lines = Queue()
    output = []
    stderr = []

    def read_stdout():
        try:
            with process.stdout:
                for line in process.stdout:
                    lines.put(line)
        finally:
            lines.put(None)

    def read_stderr():
        with process.stderr:
            stderr.append(process.stderr.read())

    readers = [Thread(target=read_stdout, daemon=True), Thread(target=read_stderr, daemon=True)]
    for reader in readers:
        reader.start()
    deadline = monotonic() + timeout
    try:
        try:
            with process.stdin:
                process.stdin.write(prompt)
        except BrokenPipeError:
            pass
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise Empty
            line = lines.get(timeout=remaining)
            if line is None:
                returncode = process.wait(timeout=max(0, deadline - monotonic()))
                break
            event = parse_event(line)
            if model_progress(event):
                deadline = monotonic() + timeout
            if event and event.get("type") != "stream_event":
                output.append(line)
                if on_event is not None:
                    on_event(event)
    except Empty as error:
        raise subprocess.TimeoutExpired(command, timeout, output="".join(output)) from error
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        for reader in readers:
            reader.join(timeout=1)
    return subprocess.CompletedProcess(command, returncode, "".join(output), "".join(stderr))


class Claude:
    source = "claude_code_cli_local_session"

    def __init__(self, config, tools, capture, workspace):
        self.config = config
        self.tools = tools
        self.capture = capture
        self.root = workspace
        self.models = configured_models(config)
        self.progress = None
        self.handoff = None

    def command(self, phase, agent, *, text_only=False, documents_only=False):
        allowed = "" if text_only else TOOLS[phase]
        if documents_only:
            allowed = ",".join(tool for tool in allowed.split(",") if tool in DOCUMENT_TOOLS)
        command = [
            self.tools["claude"], "-p", "--model", request_model(self.models.text(phase)), "--tools", allowed,
            "--allowedTools", allowed, "--permission-mode", "dontAsk",
            "--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence",
            "--output-format", "stream-json", "--verbose",
        ]
        godot_pipeline = self.config.get("godot_pipeline")
        if documents_only or godot_pipeline:
            deny = ["Bash", "PowerShell", "WebFetch", "WebSearch", "Agent"]
            if documents_only:
                for folder in PRIVATE_RUN_INPUTS:
                    deny.extend((f"Read(./{folder})", f"Read(./{folder}/**)"))
                deny.extend(("Read(./references/code_index.json)", "Read(./run_manifest.json)"))
                if godot_pipeline:
                    deny.extend(("Read(./run.lock)", "Read(./game/assets)", "Read(./game/assets/**)"))
            if godot_pipeline:
                protected = (*PRIVATE_RUN_INPUTS, ".claude", "references", "run_manifest.json", "run.lock")
                if documents_only:
                    protected += ("design", "assets", "game/assets")
                for path in protected:
                    for tool in ("Edit", "Write"):
                        deny.extend((f"{tool}(./{path})", f"{tool}(./{path}/**)"))
            settings = {"permissions": {"blockReadsOutsideWorkingDirectories": True,
                                        "blockWritesOutsideWorkingDirectories": True,
                                        "deny": deny}}
            command.extend(["--settings", json.dumps(settings, separators=(",", ":"))])
        if agent:
            frozen = (self.root / ".claude/agents" / f"{agent}.md").read_text(encoding="utf-8")
            _, header, body = frozen.split("---", 2)
            fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
            if fields["name"] != agent or fields["model"] != "inherit" or not body.strip():
                raise Failure("invalid_agent", "冻结的 Agent 定义无效")
            spec = f"prompts/{phase}.agent.json"
            write_json(self.root / spec, {agent: {
                "description": fields["description"], "prompt": body.strip(),
                "model": "inherit", "tools": allowed.split(","),
            }})
            command.extend(["--agents", spec, "--agent", agent])
        if text_only or phase == "trace":
            command.extend(["--max-turns", "1" if text_only else "5"])
        elif agent:
            command.append(PARTIAL_MESSAGES)
        if self.config.get("godot_pipeline") and phase == "design":
            command.extend(["--effort", "low"])
        return command

    def report_actions(self, event):
        if event.get("type") != "assistant":
            return
        message = event.get("message")
        blocks = message.get("content") if isinstance(message, dict) else None
        if not isinstance(blocks, list):
            return
        for block in blocks:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            tool = block.get("name")
            arguments = block.get("input")
            if not isinstance(arguments, dict):
                continue
            target = arguments.get("file_path") or arguments.get("path")
            if tool not in {"Read", "Write", "Edit", "Glob", "Grep"} or not isinstance(target, str):
                continue
            path = Path(target)
            if path.is_absolute():
                try:
                    target = path.relative_to(self.root).as_posix()
                except ValueError:
                    target = "工作目录外的路径"
            action = {"Read": "读取", "Write": "写入", "Edit": "修改", "Glob": "查找", "Grep": "搜索"}[tool]
            self.progress(f"{action} {sanitize(target, self.models.secrets())}")

    def invoke(self, phase, session, command, prompt, logfile):
        profile = self.models.text(phase)
        model = request_model(profile)
        token = self.models.require_key(phase, session)
        route_label = f"阶段 {session} · Profile {self.models.text_name(phase)}"
        env = tool_env()
        for configured in self.models.profiles.values():
            env.pop(configured.get("key_env") or "", None)
        for key in tuple(env):
            if (key.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_", "CLAUDE_CODE_OAUTH"))
                    or key in {"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SUBAGENT_MODEL",
                               "CLAUDECODE", "GAME_WORKFLOW_MODELS_CONFIG", "GAME_WORKFLOW_IMAGE_PROFILE"}):
                env.pop(key)
        start_stage = getattr(self.capture, "begin_stage", None)
        base_url = start_stage(phase, session, self.handoff) if start_stage else self.config["proxy_url"]
        env.update(
            ANTHROPIC_BASE_URL=base_url,
            ANTHROPIC_CUSTOM_HEADERS=f"{HEADER}: {self.capture.run_id}.{session}",
            ANTHROPIC_AUTH_TOKEN=token,
            ANTHROPIC_MODEL=model, ANTHROPIC_DEFAULT_OPUS_MODEL=model,
            ANTHROPIC_DEFAULT_SONNET_MODEL=model, ANTHROPIC_DEFAULT_HAIKU_MODEL=model,
            CLAUDE_CODE_SUBAGENT_MODEL=model, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
            CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1", CLAUDE_CODE_DISABLE_ARTIFACT="1",
            CLAUDE_CODE_SKIP_PROMPT_HISTORY="1", DISABLE_TELEMETRY="1",
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        )
        if self.config.get("claude_max_retries") is not None:
            env.pop("CLAUDE_CODE_RETRY_WATCHDOG", None)
            env["CLAUDE_CODE_MAX_RETRIES"] = str(self.config["claude_max_retries"])
        if self.config.get("disable_native_thinking") and model.startswith("deepseek-"):
            env["MAX_THINKING_TOKENS"] = "0"
        if os.name == "nt" and (bash := self.tools.get("git_bash")):
            env["CLAUDE_CODE_GIT_BASH_PATH"] = bash
        image = self.models.image() if phase == "art" else None
        if image and (image_token := api_key(image)):
            env["GAME_WORKFLOW_IMAGE_PROFILE"] = json.dumps({
                name: image[name] for name in ("url", "model", "endpoint_id", "size") if name in image
            })
            env["GAME_WORKFLOW_IMAGE_API_KEY"] = image_token
        env["NO_PROXY"] = ",".join(filter(None, [env.get("NO_PROXY"), "127.0.0.1", "localhost"]))
        evidence = {"source": self.source, "session": session,
                    "profile": self.models.text_name(phase), "request_model": model}
        idle_watch = PARTIAL_MESSAGES in command
        timeout = self.config["stage_timeout"]
        try:
            if idle_watch:
                result = run_until_idle(command, prompt, self.root, env, timeout,
                                        self.report_actions if self.progress else None)
            else:
                result = subprocess.run(command, input=prompt, cwd=self.root, env=env, capture_output=True,
                                        encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired as error:
            evidence.update(status="timeout", timeout_seconds=timeout,
                            timeout_kind="model_inactivity" if idle_watch else "elapsed")
            if idle_watch and isinstance(error.output, str):
                evidence["events"] = [event for line in error.output.splitlines() if (event := parse_event(line))]
            write_json(logfile, sanitize(evidence, self.models.secrets()))
            reason = f"连续 {timeout} 秒未收到有效模型输出" if idle_watch else "Claude Code 超时"
            raise Failure("stage_timeout", f"{route_label} · {reason}") from error
        except OSError as error:
            raise Failure("claude_failed", f"{route_label} · Claude Code 启动失败") from error
        events = [event for line in result.stdout.splitlines() if (event := parse_event(line))]
        evidence.update(exit_code=result.returncode,
                        events=events, stderr=result.stderr[-8000:])
        write_json(logfile, sanitize(evidence, self.models.secrets()))
        try:
            handoff_accepted = self.capture.check(session)
        except Failure as error:
            raise Failure(error.code, f"{route_label} · {error}") from error
        final = next((event for event in reversed(events) if event.get("type") == "result"), {})
        if start_stage and handoff_accepted:
            evidence["status"] = "handoff_accepted"
            write_json(logfile, sanitize(evidence, self.models.secrets()))
            return final.get("session_id")
        if result.returncode or final.get("subtype") != "success" or final.get("is_error"):
            raise Failure("claude_failed", f"{route_label} · Claude Code 未返回成功结果，详见脱敏 CLI 记录")
        return final.get("session_id")
