"""Shared configuration and file contracts."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
from subprocess import TimeoutExpired, run
from time import sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
LOCAL_CONFIG_NAMES = {"config.local.json", "settings.local.json", "models.local.json"}
MODEL = "deepseek-flash"
UPSTREAM = "api.deepseek.com"
TRANSIENT_UPSTREAM_STATUSES = frozenset({429, 500, 502, 503, 504, 529})
AUTH = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
SECRET_FIELD = re.compile(
    r"(?i)authorization|cookie|api[-_ ]?key|auth[-_ ]?token|access[-_ ]?token|"
    r"refresh[-_ ]?token|client[-_ ]?secret|credential|password|x[-_]?key"
)
SECRET_VALUE = re.compile(
    r"""(?i)\b(?:sk-[\w-]{8,}|ark-[\w-]{24,}|gh[pousr]_[\w-]{12,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)"""
    r"""|\bBearer[ \t]+[\w./+=-]{6,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"""
)
SECRET_ASSIGNMENT = re.compile(
    r"""(?i)(?P<name>[\w-]*(?:api[-_ ]?key|auth[-_ ]?token|access[-_ ]?token|"""
    r"""password|authorization|cookie|client[-_ ]?secret)[\w-]*["']?\s*[:=]\s*)"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|(?:Bearer[ \t]+)?[^,\s;}]+)"""
)
LOCAL_PATH = re.compile(
    r"""(?i)\bfile:/+[^\r\n"'<>;,|]*|(?<![\w:/])[a-z]:[\\/][^\r\n"'<>;,|]*|\\\\[^ \r\n"'<>]+"""
    r"""|(?<![:/\w])/(?:Users|home|tmp|private|var|mnt|work)/[^\r\n"'<>;,|]*"""
)

TERMINAL_CONTROL = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x1b\x07]*(?:\x07|\x1b\\)|[ -/]*[@-~])"
)


def clean_terminal(value):
    if isinstance(value, str):
        return TERMINAL_CONTROL.sub("", value)
    if isinstance(value, dict):
        return {key: clean_terminal(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean_terminal(item) for item in value]
    return value


class Failure(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def replace_file(pending, path):
    for attempt in range(6):
        try:
            pending.replace(path)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 5:
                raise
            sleep(0.04 * (attempt + 1))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + ".tmp")
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    replace_file(pending, path)


def sanitize(value, known=()):
    if isinstance(value, dict):
        if value.get("type") == "base64" and "data" in value:
            value = {**value, "data": "[REDACTED_BINARY]"}
        return {
            sanitize(str(key), known): "[REDACTED]" if SECRET_FIELD.search(str(key))
            else sanitize(item, known)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item, known) for item in value]
    if isinstance(value, str):
        value = clean_terminal(value)
        for secret in known:
            value = value.replace(secret, "[REDACTED]")
        value = SECRET_ASSIGNMENT.sub(r"\g<name>[REDACTED]", value)
        value = SECRET_VALUE.sub("[REDACTED]", value)
        return LOCAL_PATH.sub("[LOCAL_PATH]", value)
    return value


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def contained(base, relative):
    path = base / relative
    resolved = path.resolve()
    if Path(relative).is_absolute() or not resolved.is_relative_to(base.resolve()):
        raise Failure("invalid_artifact", "产物路径必须位于运行目录内")
    for component in (path, *path.parents):
        if component == base:
            break
        if is_link(component):
            raise Failure("invalid_artifact", "产物路径包含链接或目录联接")
    return path


def is_link(path):
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(entry.st_mode) or bool(
        getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@contextmanager
def exclusive_lock(path, error_code, message):
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise Failure(error_code, message) from error
        yield


def tree_hashes(base):
    return {
        path.relative_to(base).as_posix(): sha256(require_file(base, path.relative_to(base)))
        for path in sorted(base.rglob("*")) if path.is_file()
    }


def require_file(base, relative):
    path = contained(base, relative)
    if not path.is_file() or not path.stat().st_size:
        raise Failure("missing_artifact", f"缺少有效产物 {relative}")
    return path


def document(base, relative):
    try:
        value = read_json(require_file(base, relative))
    except (ValueError, UnicodeError) as error:
        raise Failure("invalid_artifact", f"JSON 无法解析 {relative}") from error
    if not isinstance(value, dict):
        raise Failure("invalid_artifact", f"JSON 须是对象 {relative}")
    return value


def load_config(path=None, **overrides):
    config = read_json(ROOT / "workflow/config.example.json")
    if path:
        custom = read_json(path)
        if not isinstance(custom, dict) or custom.keys() - config.keys() - {"model"}:
            raise Failure("invalid_config", "配置项无效，请参考 config.example.json")
        config.update({key: value for key, value in custom.items() if key != "model"})
    config.update({name: value for name, value in overrides.items() if value is not None})
    for key, value in config.items():
        if key in {"max_repairs", "max_idle_retries", "claude_max_retries", "upstream_retry_delay", "seedream_workers",
                   "stage_timeout", "build_timeout", "model_attempts", "export_redacted_trace", "tap_live_viewer"}:
            continue
        if value is None and key in {"web_template", "browser_executable", "mitmdump_python", "delivery_remote"}:
            continue
        if not isinstance(value, str) or not value.strip() or SECRET_VALUE.search(value):
            raise Failure("invalid_config", f"配置项 {key} 无效")
    proxy = urlsplit(config["proxy_url"])
    if (proxy.scheme != "http" or proxy.hostname != "127.0.0.1" or not proxy.port
            or proxy.netloc != f"127.0.0.1:{proxy.port}" or proxy.path != "/anthropic"
            or proxy.query or proxy.fragment):
        raise Failure("invalid_config", "代理须使用 http://127.0.0.1:<端口>/anthropic")
    for key in ("export_redacted_trace", "tap_live_viewer"):
        if type(config[key]) is not bool:
            raise Failure("invalid_config", f"{key} 须为布尔值")
    for key, maximum in (("max_repairs", 5), ("max_idle_retries", 5),
                         ("claude_max_retries", 15), ("upstream_retry_delay", 300), ("seedream_workers", 16),
                         ("stage_timeout", 14400), ("build_timeout", 1800), ("model_attempts", 5)):
        if key == "claude_max_retries" and config[key] is None:
            continue
        minimum = 1 if key in {"stage_timeout", "build_timeout", "seedream_workers", "model_attempts"} else 0
        if type(config[key]) is not int or not minimum <= config[key] <= maximum:
            raise Failure("invalid_config", f"{key} 的允许范围为 {minimum} 到 {maximum}")
    directories = ("runs_dir", "traces_dir", "thunderfall_reference", "browser_cache", "playwright")
    for key in directories:
        if not Path(config[key]).is_absolute():
            raise Failure("invalid_config", f"{key} 须是绝对路径")
    traces = Path(config["traces_dir"]).resolve()
    runs = Path(config["runs_dir"]).resolve()
    if any(traces.is_relative_to(path) or path.is_relative_to(traces) for path in (ROOT, runs)):
        raise Failure("invalid_config", "原始抓包目录须独立于项目与运行目录")
    return config


def executable(value, name):
    if value != "auto":
        return str(Path(value).resolve()) if Path(value).is_file() else shutil.which(value)
    found = shutil.which(name)
    if found:
        return found
    if name == "node":
        node = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs/node.exe"
        return str(node) if node.is_file() else None
    if name != "claude":
        return None
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    candidates = [Path.home() / ".local/bin/claude.exe"]
    candidates += sorted((local / "Microsoft/WinGet/Packages").glob("Anthropic.ClaudeCode*/claude.exe"))
    return next((str(path) for path in candidates if path.is_file()), None)


def tool_env():
    env = os.environ.copy()
    for key in tuple(env):
        if SECRET_FIELD.search(key) or key in {"DEEPSEEK_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}:
            env.pop(key)
    return env


def command_args(exe, *args):
    prefix = [exe] if isinstance(exe, (str, os.PathLike)) else exe
    return [*prefix, *args]


def version(exe, flag="--version"):
    if exe:
        try:
            result = run(command_args(exe, flag), capture_output=True, encoding="utf-8", errors="replace",
                         timeout=15, env=tool_env())
            if result.returncode == 0 and result.stdout.strip():
                return sanitize(result.stdout.strip().splitlines()[0])
        except (OSError, TimeoutExpired):
            pass
    return None
