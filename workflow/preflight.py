"""Discover local dependencies without querying an LLM."""
import os
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
import socket
from urllib.parse import urlsplit

from browser import worker
from build import template_status
from capture import mitmdump_command
from common import executable, sanitize, version
from models import ROLES, api_key, configured_models, request_model


def find_git_bash(value):
    if value != "auto" or os.name != "nt":
        return executable(value, "bash")
    if configured := os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"):
        if Path(configured).is_file():
            return str(Path(configured).resolve())
    if git := executable("auto", "git"):
        for parent in Path(git).resolve().parents[:3]:
            bash = parent / "bin/bash.exe"
            if bash.is_file():
                return str(bash)
    return None


def probe(config, browser=True, phases=ROLES, *, check_tap=False, check_sprite_png=False):
    tools = {key: executable(config[key], key) for key in
             ("claude", "godot", "blender", "node", "git")}
    tools["mitmdump"] = mitmdump_command(config)
    tools["git_bash"] = find_git_bash(config["git_bash"])
    checks = {key: version(path) for key, path in tools.items()}
    try:
        checks["claude_tap"] = package_version("claude-tap")
    except PackageNotFoundError:
        checks["claude_tap"] = None
    if check_tap and checks["claude_tap"]:
        try:
            import_module("tap_recorder")
        except (ImportError, OSError) as error:
            checks["claude_tap_installed"] = checks["claude_tap"]
            checks["claude_tap"] = None
            checks["claude_tap_diagnostic"] = sanitize(str(error))
    if check_sprite_png:
        try:
            import_module("PIL.Image")
            checks["pillow"] = package_version("Pillow")
        except (ImportError, OSError, PackageNotFoundError) as error:
            checks["pillow"] = None
            checks["pillow_diagnostic"] = sanitize(str(error))
    checks["web_template"] = template_status(config, checks["godot"])
    models = configured_models(config)
    checks["auth_available"] = all(api_key(models.text(phase)) for phase in phases)
    checks["role_models"] = {phase: request_model(models.text(phase)) for phase in phases}
    image = models.image()
    checks["image_model"] = request_model(image) if image else None
    checks["image_auth_available"] = bool(image and api_key(image))
    checks["playwright"] = Path(config["playwright"], "package.json").is_file()
    checks["chromium"] = None
    if browser and checks["node"] and checks["playwright"]:
        result = worker(config, 25, probe=True)
        checks["chromium"] = result.get("browser_version") if result["status"] == "passed" else None
        if not checks["chromium"]:
            checks["browser_diagnostic"] = sanitize(result.get("error", "Chromium launch failed"))
    with socket.socket() as probe_socket:
        try:
            probe_socket.bind(("127.0.0.1", urlsplit(config["proxy_url"]).port))
            checks["proxy_port_available"] = True
        except OSError:
            checks["proxy_port_available"] = False
    return tools, checks
