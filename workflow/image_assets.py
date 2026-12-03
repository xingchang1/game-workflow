"""Generate one PNG from the configured asset-sourcing profile."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from http.client import HTTPException, IncompleteRead
import json
import os
from pathlib import Path
import struct
import sys
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from common import ID, Failure, contained, read_json, sanitize, sha256, write_json
from gameplay_art import inspect_cutout, inspect_sheet, sheet_prompt
from models import api_key, load_models, model_id, request_model



def read_image_response(response, token, packet, status):
    request_id = response.headers.get("X-Request-Id") or response.headers.get("X-Tt-Logid")
    if packet is not None:
        packet["provider_request_id"] = sanitize(request_id, (token,))
        packet["response"].update(status=status, headers=sanitize(dict(response.headers), (token,)))
    try:
        raw = response.read()
    except IncompleteRead as error:
        if packet is not None:
            packet["response"]["partial_body_base64"] = base64.b64encode(error.partial).decode("ascii")
        raise
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        try:
            body = raw.decode("utf-8")
        except UnicodeError:
            body = {"encoding": "base64", "data": base64.b64encode(raw).decode("ascii")}
    if packet is not None:
        packet["response"]["body"] = sanitize(body, (token,))
    return body, request_id


def generate_image(profile, token, model, prompt, background="transparent", *, packet=None):
    payload = {
        "model": model, "prompt": prompt, "size": profile["size"],
        "output_format": "png", "background": background,
        "response_format": "b64_json", "watermark": False,
    }
    request = Request(profile["url"], data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    started = monotonic()
    if packet is not None:
        packet.update(
            timestamp=datetime.now(timezone.utc).isoformat(), request_id=f"img_{uuid4().hex}",
            request={"method": "POST", "path": sanitize(urlsplit(profile["url"]).path, (token,)),
                     "headers": {"Content-Type": "application/json", "Authorization": "***"},
                     "body": sanitize(payload, (token,))},
            response={"status": None, "headers": {}, "body": None},
        )
    try:
        with urlopen(request, timeout=120) as response:
            result, request_id = read_image_response(response, token, packet, getattr(response, "status", None))
    except HTTPError as error:
        with error:
            if packet is not None:
                try:
                    read_image_response(error, token, packet, error.code)
                except (OSError, HTTPException) as read_error:
                    packet["response"]["error"] = sanitize(str(read_error), (token,))
        raise Failure("image_request_failed", f"生图接口返回 HTTP {error.code}") from None
    except (OSError, HTTPException) as error:
        if packet is not None:
            packet["transport_error"] = True
            packet["response"]["error"] = sanitize(str(error), (token,))
        raise Failure("image_request_failed", "生图接口连接失败或超时") from error
    finally:
        if packet is not None:
            packet["duration_ms"] = round((monotonic() - started) * 1000)

    images = result.get("data") if isinstance(result, dict) else None
    if (not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict)
            or not isinstance(images[0].get("b64_json"), str)):
        raise Failure("invalid_image", "生图接口未返回一张 base64 图片")
    return base64.b64decode(images[0]["b64_json"], validate=True), result.get("model"), request_id


def png_size(image, background):
    if (len(image) < 45
            or not image.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR")
            or not image.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")):
        raise Failure("invalid_image", "返回图片缺少 PNG 文件头或结束块")
    width, height, _, color_type = struct.unpack(">IIBB", image[16:26])
    if not width or not height or color_type != (6 if background == "transparent" else 2):
        raise Failure("invalid_image", "返回的 PNG 没有请求的 RGB 或 RGBA 通道格式")
    return width, height


def prepare_priority_images(root, items, profile, workers, progress, *, gameplay=False, record=None, attempt=1):
    if not profile or not (token := api_key(profile)):
        raise Failure("seedream_incomplete", "Seedream 素材配置或凭据未就绪")
    model = request_model(profile)
    index = root / "assets/seedream/index.json"
    ids = [item["id"] for item in items]
    previous_failures = read_json(index).get("failures", {}) if index.is_file() else {}
    if any(not ID.fullmatch(item_id) for item_id in ids):
        raise Failure("invalid_artifact", "P0 素材 ID 须可用作文件名")

    def prepare(item):
        item_id = item["id"]
        relative = f"game/assets/seedream/{item_id}.png"
        output = contained(root, relative)
        pending = output.with_suffix(".png.tmp")
        receipt = contained(root, f"assets/seedream/{item_id}.json")
        background = "opaque" if item_id.startswith("bg-") else "transparent"
        spec = item.get("gameplay") if gameplay else None
        saved = read_json(receipt) if receipt.is_file() else {}
        if saved.get("path") == relative and saved.get("request_id"):
            picture = output if output.is_file() else pending
            if picture.is_file() and saved.get("sha256") == sha256(picture):
                if spec:
                    inspect_sheet(picture.read_bytes(), spec["poses"])
                elif background == "transparent":
                    inspect_cutout(picture.read_bytes())
                if picture == pending:
                    pending.replace(output)
                progress(f"Seedream 复用 {item_id} · {item['purpose']}")
                return saved
        if output.is_file():
            raise Failure("invalid_artifact", f"已存在的素材缺少匹配回执 {item_id}")
        fields = ("purpose", "view", "composition", "palette_material", "background", "safe_area", "prompt")
        prompt = "\n".join(dict.fromkeys(item[field] for field in fields))
        if background == "transparent":
            prompt += ("\n主体轮廓外和主体之间必须是真正的 PNG alpha 透明。"
                       "四周和间隔留空，去掉整张纸、矩形色板、白底、米色底、地面及投影。")
            if item_id in previous_failures:
                prompt += "\n上次校验提示：" + previous_failures[item_id]
        if spec:
            prompt += "\n" + sheet_prompt(spec)
        started = datetime.now(timezone.utc).isoformat()
        progress(f"Seedream 生成 {item_id} · {item['purpose']} · {background}")
        packet = {} if record else None
        try:
            picture, returned, request_id = generate_image(profile, token, model, prompt, background, packet=packet)
            width, height = png_size(picture, background)
            if not request_id:
                raise Failure("invalid_image", f"Seedream 未提供请求 ID {item_id}")
            frames = inspect_sheet(picture, spec["poses"]) if spec else None
            if not spec and background == "transparent":
                inspect_cutout(picture)
        except (Failure, OSError, ValueError) as error:
            if packet:
                record(item_id, attempt, packet, "failed", sanitize(str(error), (token,)))
            if packet and packet.get("provider_request_id"):
                code = error.code if isinstance(error, Failure) else "invalid_image"
                raise Failure(code, f"{error} · 请求 {packet['provider_request_id']}") from error
            raise
        asset = {"source": "Seedream", "generator": "seedream", "license": "火山方舟 Seedream 服务条款",
                 "brief_id": item_id, "purpose": item["purpose"], "path": relative,
                 "prompt": prompt, "model": sanitize(returned or model, (token,)),
                 "request_id": sanitize(request_id, (token,)), "sha256": hashlib.sha256(picture).hexdigest(),
                 "width": width, "height": height, "started_at": started,
                 "finished_at": datetime.now(timezone.utc).isoformat()}
        if frames is not None:
            asset["frames"] = frames
            progress(f"Seedream 动作切片 {item_id} · " + "、".join(frames))
        if packet:
            asset["trace_id"] = record(item_id, attempt, packet, "passed")
        output.parent.mkdir(parents=True, exist_ok=True)
        pending.write_bytes(picture)
        write_json(receipt, asset)
        pending.replace(output)
        return asset

    assets, failures = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        submitted = {executor.submit(prepare, item): item["id"] for item in items}
        for future in as_completed(submitted):
            item_id = submitted[future]
            try:
                assets[item_id] = future.result()
            except (Failure, OSError, ValueError) as error:
                if isinstance(error, Failure) and error.code == "trace_pending":
                    raise
                failures[item_id] = sanitize(str(error), (token,))
                progress(f"Seedream {item_id} 失败 · {failures[item_id]}")
            else:
                progress(f"Seedream {len(assets)}/{len(items)} · {item_id}")
    write_json(index, {"workers": workers, "assets": [assets[item_id] for item_id in ids if item_id in assets],
                       "failures": failures})
    if failures:
        raise Failure("seedream_incomplete", "P0 素材暂未备齐，已保存成功图片与回执")


def main(argv=None, *, default_output=None, default_prompt=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-config", type=Path, help="Local model JSON")
    parser.add_argument("--model", help="Override the selected model or endpoint ID")
    parser.add_argument("--output", type=Path, default=default_output, required=default_output is None)
    parser.add_argument("--prompt-file", type=Path, required=default_prompt is None)
    parser.add_argument("--background", choices=("transparent", "opaque"), default="transparent")
    args = parser.parse_args(argv)
    token = ""
    try:
        scoped = os.environ.get("GAME_WORKFLOW_IMAGE_PROFILE") if args.models_config is None else None
        if scoped:
            profile = json.loads(scoped)
            token = os.environ.get("GAME_WORKFLOW_IMAGE_API_KEY", "")
        else:
            profile = load_models(args.models_config).image()
            token = api_key(profile) if profile else ""
        if not token:
            raise Failure("image_not_configured", "素材生成 Profile 缺少 Key 或已关闭")
        model = args.model or request_model(profile)
        if not model_id(model):
            raise Failure("invalid_image_model", "生图模型标识无效")
        if args.output.suffix.lower() != ".png" or args.output.exists():
            raise Failure("invalid_output", "请提供一个尚不存在的 .png 路径")
        prompt = args.prompt_file.read_text(encoding="utf-8-sig").strip() if args.prompt_file else default_prompt
        if not prompt:
            raise Failure("missing_prompt", "生图提示词为空")
        image, response_model, request_id = generate_image(profile, token, model, prompt, args.background)
        width, height = png_size(image, args.background)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as output:
            output.write(image)
    except (Failure, OSError, ValueError) as error:
        print(sanitize(str(error), (token,) if token else ()), file=sys.stderr)
        return 1

    print(json.dumps({
        "status": "ok", "model_requested": model, "model_returned": sanitize(response_model, (token,)),
        "request_id": sanitize(request_id, (token,)), "output": str(args.output.resolve()),
        "width": width, "height": height, "format": "RGBA PNG" if args.background == "transparent" else "RGB PNG",
        "sha256": hashlib.sha256(image).hexdigest(),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
