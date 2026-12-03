"""Commit a verified Godot game under games/<name>/<run_id>."""
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from secrets import token_urlsafe
import shutil
from subprocess import TimeoutExpired, run
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from common import Failure, ID, contained, exclusive_lock, sanitize, tool_env, tree_hashes, write_json
from contracts import delivery_files

GITHUB_REMOTE = re.compile(r"https://github\.com/[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+/?")
CONNECTION_ERRORS = re.compile(r"connection was reset|failed to connect|could not resolve host|"
                               r"SSL connect error|RPC failed|TimeoutExpired", re.IGNORECASE)
GIT_BUFFER_BYTES = 64 * 1024 * 1024


def git_call(git, repository, *args, timeout=30, extra_env=None, input_text=None):
    env = tool_env()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    env.update(extra_env or {})
    try:
        return run([git, *args], cwd=repository, env=env, encoding="utf-8", errors="replace",
                   capture_output=True, timeout=timeout, input=input_text)
    except (OSError, TimeoutExpired) as error:
        raise Failure("git_failed", f"Git {args[0]} 无法完成 · {type(error).__name__}") from error


def git_value(git, repo, *args):
    result = git_call(git, repo, *args)
    if result.returncode:
        detail = sanitize(result.stderr.strip())[-800:]
        raise Failure("git_failed", f"Git {args[0]} 失败 · {detail}")
    return result.stdout.strip()


class NoGitRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def github_https_push(git, repo, origin, command, progress):
    """Send a normal Git pack through a loopback relay using Python's HTTPS stack."""
    if not GITHUB_REMOTE.fullmatch(origin):
        return None
    upstream = origin.rstrip("/")
    if not upstream.endswith(".git"):
        upstream += ".git"
    credential = git_call(git, repo, "credential", "fill", timeout=12, input_text=(
        f"protocol=https\nhost=github.com\npath={upstream.removeprefix('https://github.com/')}\n\n"))
    values = dict(line.split("=", 1) for line in credential.stdout.splitlines() if "=" in line)
    if credential.returncode or not values.get("username") or not values.get("password"):
        return None
    authorization = "Basic " + b64encode(f"{values['username']}:{values['password']}".encode()).decode()
    prefix = "/" + token_urlsafe(16)
    opener = build_opener(NoGitRedirects)

    class Relay(BaseHTTPRequestHandler):
        def do_GET(self):
            self.forward("GET", "/info/refs?service=git-receive-pack")

        def do_POST(self):
            self.forward("POST", "/git-receive-pack")

        def forward(self, method, suffix):
            if self.path != prefix + suffix:
                self.send_error(404)
                return
            headers = {"Authorization": authorization, "User-Agent": "game-workflow"}
            for name in ("Content-Type", "Content-Encoding", "Accept", "Git-Protocol"):
                if self.headers.get(name):
                    headers[name] = self.headers[name]
            data = None
            if method == "POST":
                size = self.headers.get("Content-Length", "")
                if not size.isdecimal() or not 0 < int(size) <= GIT_BUFFER_BYTES:
                    self.send_error(413)
                    return
                data = self.rfile.read(int(size))
            try:
                request = Request(upstream + suffix, data=data, headers=headers, method=method)
                with opener.open(request, timeout=35) as response:
                    body = response.read()
                    self.send_response(response.status)
                    self.send_header("Content-Length", str(len(body)))
                    for name in ("Content-Type", "Content-Encoding"):
                        if response.headers.get(name):
                            self.send_header(name, response.headers[name])
                    self.end_headers()
                    self.wfile.write(body)
            except HTTPError as error:
                self.send_error(error.code)
            except (URLError, TimeoutError):
                self.send_error(502)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Relay) as relay:
        url = f"http://127.0.0.1:{relay.server_port}{prefix}"
        config = {
            "GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": f"url.{url}.insteadOf",
            "GIT_CONFIG_VALUE_0": origin, "GIT_CONFIG_KEY_1": "http.version",
            "GIT_CONFIG_VALUE_1": "HTTP/1.1", "GIT_CONFIG_KEY_2": "http.postBuffer",
            "GIT_CONFIG_VALUE_2": str(GIT_BUFFER_BYTES),
        }
        thread = Thread(target=relay.serve_forever, daemon=True)
        thread.start()
        try:
            progress("Git HTTPS 连接重置 · 自动重试上传")
            return git_call(git, repo, *command, timeout=50, extra_env=config)
        finally:
            relay.shutdown()
            thread.join()


def push_game(git, repo, remote, branch, progress):
    command = ("push", remote, f"HEAD:refs/heads/{branch}")
    try:
        result = git_call(git, repo, *command, timeout=35)
        if result.returncode == 0:
            return None
        reason = sanitize(result.stderr.strip())[-800:]
    except Failure as error:
        reason = str(error)
    if CONNECTION_ERRORS.search(reason):
        try:
            origin = git_value(git, repo, "remote", "get-url", "--push", remote)
            result = github_https_push(git, repo, origin, command, progress)
            if result is not None:
                return (sanitize(result.stderr.strip())[-800:] or "Git HTTPS 返回失败") if result.returncode else None
        except (Failure, OSError) as error:
            return sanitize(str(error))[-800:]
    return reason or "Git 返回失败"


def deliver_game(git, repo, root, slug, run_id, remote, progress):
    repo = repo.resolve()
    if Path(git_value(git, repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise Failure("git_failed", "游戏交付须在工作流 Git 仓库的根目录")
    if not ID.fullmatch(slug) or not ID.fullmatch(run_id):
        raise Failure("invalid_run_id", "子游戏名或运行编号不适合用作 Git 目录")
    git_dir = Path(git_value(git, repo, "rev-parse", "--absolute-git-dir"))
    with exclusive_lock(git_dir / "game-workflow.lock", "git_active", "另一个子游戏正在提交，断点已保存"):
        return publish_game(git, repo, root, slug, run_id, remote, progress)


def publish_game(git, repo, root, slug, run_id, remote, progress):
    parent = contained(repo, Path("games") / slug)
    parent.mkdir(parents=True, exist_ok=True)
    destination = contained(parent, run_id)
    relative = destination.relative_to(repo).as_posix()
    files = ("game", "README.md", "STRUCTURE.md", "MODEL.md", "design", "assets/asset_manifest.json", "development/handoff.json",
             "development/code_sources.json", "build/report.json", "qa/report.json", "qa/screenshots",
             "trace/index.json", "trace/interactions.jsonl")
    if (root / "qa/reported-issue.json").is_file():
        files += ("qa/reported-issue.json", "qa/before")
    files += tuple(name for name in ("trace/seedream.json", "development/ui_text.json", "qa/ui_text_plan.json")
                   if (root / name).is_file())

    with TemporaryDirectory(dir=parent, prefix=".delivery-") as scratch:
        scratch = Path(scratch).resolve()
        if scratch.parent != parent:
            raise Failure("git_failed", "交付暂存目录不在子游戏目录内")
        staged = scratch / run_id
        for source, item in delivery_files(root, files):
            target = contained(staged, item)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        if destination.exists():
            if tree_hashes(destination) != tree_hashes(staged):
                raise Failure("git_failed", "该运行的 Git 交付目录已有不同的文件")
        else:
            staged.rename(destination)

    git_value(git, repo, "add", "--", relative)
    diff = git_call(git, repo, "diff", "--cached", "--quiet", "--", relative)
    if diff.returncode == 1:
        progress(f"Git 提交 {relative}")
        git_value(git, repo, "commit", "--only", "-m", f"Deliver {slug} ({run_id})", "--", relative)
    elif diff.returncode != 0:
        raise Failure("git_failed", "无法核对该子游戏的暂存内容")
    commit = git_value(git, repo, "log", "-1", "--format=%H", "--", relative)
    if not commit:
        raise Failure("git_failed", "未找到子游戏的 Git 提交")
    evidence = {"directory": relative, "commit": commit, "remote": remote, "push_status": "local"}
    if remote:
        progress(f"Git 推送 {remote} · {commit[:12]}")
        branch = git_value(git, repo, "symbolic-ref", "--short", "HEAD")
        reason = push_game(git, repo, remote, branch, progress)
        if reason is not None:
            evidence["push_status"] = "pending"
            evidence["reason"] = reason
        else:
            evidence["push_status"] = "pushed"
    write_json(root / "delivery/git.json", evidence)
    if evidence["push_status"] == "pending":
        raise Failure("git_push_pending", "本地 Git 提交已保存，远端推送暂未完成")
    return evidence
