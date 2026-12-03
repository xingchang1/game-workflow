"""Freeze text files from a local game source directory."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath

from common import (LOCAL_CONFIG_NAMES, SECRET_ASSIGNMENT, SECRET_FIELD, SECRET_VALUE, Failure,
                    contained, is_link, sha256, write_json)

REPO_INPUT = "reference_input/source/index.json"
SOURCE_SPEC = "design/source_spec.md"
OWN_REPO_MODE = "own_game_repo"
REPO_REQUEST = "由策划根据本轮本地源码目录的快照提取游戏规格并确定技术栈，再根据策划文档独立实现并交付可玩的 Web 版本。"
TEXT_TYPES = {
    ".md", ".txt", ".gd", ".gdshader", ".tscn", ".tres", ".godot", ".cfg", ".json", ".csv", ".toml",
    ".js", ".mjs", ".jsx", ".ts", ".tsx", ".css", ".html", ".py", ".lua", ".cs", ".cpp", ".c", ".h",
    ".rs", ".yaml", ".yml", ".glsl", ".wgsl", ".hlsl", ".lock", ".ini", ".xml", ".csproj",
    ".uproject", ".uplugin", ".unity", ".prefab", ".gml", ".yy", ".yyp", ".rpy", ".java",
    ".kt", ".vue", ".svelte",
}
FILE_LIMIT = 4 * 1024 * 1024
OMIT_DIRS = {"node_modules", "vendor", "dist", "build", "__pycache__", "third_party", "third-party"}


def safe_path(name):
    path = PurePosixPath(name)
    return (name and not path.is_absolute() and not set(path.parts) & {"..", "."}
            and not any(part.startswith(".") or part.lower() in OMIT_DIRS for part in path.parts)
            and not any(char in name for char in ':\\<>"|?*')
            and not any(ord(char) < 32 for char in name)
            and path.name.lower() not in LOCAL_CONFIG_NAMES
            and not SECRET_VALUE.search(name) and not SECRET_FIELD.search(path.name))


def validate_source_directory(source, reference):
    if not source.is_dir():
        raise Failure("invalid_source_repo", "请选择存在的本机自有游戏源码目录")
    reference_path = Path(reference).resolve()
    if reference_path.is_relative_to(source) or source.is_relative_to(reference_path):
        raise Failure("invalid_source_repo", "该路径命中配置中的参考项目目录。目录复建入口接受自有游戏源码")


def source_files(source):
    for path, directories, filenames in os.walk(source):
        folder = Path(path)
        directories[:] = sorted(name for name in directories if safe_path(name) and not is_link(folder / name))
        for name in sorted(filenames):
            file = folder / name
            if safe_path(name) and not is_link(file) and file.is_file():
                yield file.relative_to(source).as_posix(), file


def prepare_repository(root, source):
    out = root / REPO_INPUT
    total = 0
    inventory = []
    for path, source_file in source_files(source):
        size = source_file.stat().st_size
        entry = {"path": path, "bytes": size}
        inventory.append(entry)
        name = PurePosixPath(path)
        if name.suffix.lower() not in TEXT_TYPES and name.name not in {"LICENSE", "COPYING", "Makefile"}:
            entry["availability"] = "inventory_only"
            continue
        if not size or size > FILE_LIMIT:
            entry["availability"] = "size_limit"
            continue
        with source_file.open("rb") as stream:
            body = stream.read(FILE_LIMIT + 1)
        entry["bytes"] = len(body)
        if not body or len(body) > FILE_LIMIT:
            entry["availability"] = "size_limit"
            continue
        try:
            text = body.decode("utf-8-sig")
        except UnicodeError:
            entry["availability"] = "non_utf8"
            continue
        if "\0" in text or SECRET_VALUE.search(text) or SECRET_ASSIGNMENT.search(text):
            entry["availability"] = "excluded_content"
            continue
        relative = out.parent.relative_to(root) / "files" / path
        snapshot = contained(root, relative)
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with snapshot.open("xb") as output:
            output.write(body)
        entry.update(snapshot=relative.as_posix(), sha256=sha256(snapshot))
        total += len(body)
    if not total:
        raise Failure("invalid_source_repo", "目录中没有可供分析的源码或设计文本")
    snapshot_manifest = json.dumps(inventory, ensure_ascii=False, sort_keys=True).encode("utf-8")
    summary = {"snapshot_sha256": hashlib.sha256(snapshot_manifest).hexdigest(),
               "index": REPO_INPUT, "source_bytes": total}
    write_json(out, {**summary, "files": inventory})
    return summary
