"""Plan, validate, and verify Seedream sprites used in live gameplay."""
from io import BytesIO

from common import ID, Failure

SUBJECT_ART_VERSION = 7
SUBJECT_ROLES = ("player", "opponent", "interactive")


def subject_layouts(brief, cases):
    """Require illustrated subjects and playable evidence for each represented role."""
    if not isinstance(brief.get("items"), list):
        raise Failure("invalid_artifact", "主体素材需要 items 清单")
    layouts = {}
    roles = {}
    for item in brief["items"]:
        if "gameplay" not in item:
            continue
        name = item["id"]
        spec = item["gameplay"]
        if (not ID.fullmatch(name) or name.startswith("bg-") or item["priority"].strip().upper() != "P0"
                or not isinstance(spec, dict) or spec.get("role") not in SUBJECT_ROLES
                or not isinstance(spec.get("evidence"), str) or not spec["evidence"].strip()):
            raise Failure("invalid_artifact", f"{name} 的对局主体须为 P0，注明角色类别和源码依据")
        poses = spec.get("poses")
        if (not isinstance(poses, dict) or not 1 <= len(poses) <= 6
                or any(not ID.fullmatch(key) or not isinstance(cue, str) or not cue.strip()
                       for key, cue in poses.items())):
            raise Failure("invalid_artifact", f"{name} 须声明 1–6 个真实玩法姿态及图像要求")
        layouts[name] = spec
        roles.setdefault(spec["role"], []).append(name)

    coverage = {name: set() for name in layouts}
    for case in cases:
        checks = case.get("sprites", {})
        if not isinstance(checks, dict):
            raise Failure("invalid_artifact", f"{case['id']} 的 sprites 须为主体 ID 到姿态 ID 的对象")
        for name, pose in checks.items():
            if name not in layouts or not isinstance(pose, str) or pose not in layouts[name]["poses"]:
                raise Failure("invalid_artifact", f"{case['id']} 引用了未知主体或姿态 {name}")
            if case["id"] != "load":
                coverage[name].add(pose)

    if not layouts:
        reason = brief.get("gameplay_art_not_applicable")
        if not isinstance(reason, str) or not reason.strip():
            raise Failure("invalid_artifact", "请为可见对局主体登记 Seedream P0，或填写 gameplay_art_not_applicable")
    for role, names in roles.items():
        candidates = [name for name in names if len(layouts[name]["poses"]) > 1]
        if candidates:
            covered = any(len(coverage[name]) >= 2 for name in candidates)
        else:
            covered = any(coverage[name] for name in names)
        if not covered:
            required = "在真实输入后的用例中检查同一代表主体的至少两种姿态" if candidates else "在真实输入后的用例中检查主体贴图"
            raise Failure("invalid_artifact", f"{role} 须{required}")
    return layouts


def grid(count):
    if count <= 2:
        return count, 1
    return (2 if count <= 4 else 3), 2


def sheet_prompt(spec):
    poses = spec["poses"]
    columns, rows = grid(len(poses))
    if len(poses) == 1:
        return "生成直接用于对局的完整贴图，主体四周留纯透明安全边。姿态：" + next(iter(poses.values()))
    cells = "\n".join(f"第 {index} 格 {key}：{cue}" for index, (key, cue) in enumerate(poses.items(), 1))
    return (
        f"生成可直接切片使用的透明游戏动作图集，严格分成 {columns} 列 × {rows} 行等尺寸格，"
        "从左上开始按从左到右、从上到下排列。每格只有同一主体的一种完整姿态。保持同一角色脸、服饰、"
        "配色、比例、朝向和落地基线。每格四周留约 10% 的纯透明空白，主体完全在本格内。"
        "不画边框、网格线、背景、标签、字、数值或水印。未指定的格保持透明。\n" + cells
    )


def load_cutout(picture):
    from PIL import Image

    with Image.open(BytesIO(picture)) as image:
        if image.format != "PNG" or image.mode != "RGBA":
            raise Failure("invalid_image", "主体动作图须为透明 RGBA PNG")
        return image.copy()


def inspect_cutout_cell(image, label):
    cell = image.getchannel("A").point([0] * 20 + [255] * 236)
    box = cell.getbbox()
    margin = max(1, min(cell.size) // 100)
    filled = cell.histogram()[255]
    if (box is None or filled < cell.width * cell.height * 0.01
            or min(box[0], box[1], cell.width - box[2], cell.height - box[3]) < margin):
        raise Failure("invalid_image", f"{label} 缺少足够的主体像素或透明安全边")
    if filled / ((box[2] - box[0]) * (box[3] - box[1])) >= 0.98 and has_matte(image.crop(box)):
        raise Failure("invalid_image", f"{label} 的透明边内仍有近乎填满的实色矩形底板")


def has_matte(image):
    reduced = image.convert("RGB").resize((32, 32))
    corners = [reduced.getpixel(point) for point in ((2, 2), (29, 2), (2, 29), (29, 29))]
    if any(max(channel) - min(channel) > 32 for channel in zip(*corners)):
        return False
    base = [sum(channel) / len(corners) for channel in zip(*corners)]
    foreground = sum(any(abs(value - reference) > 40 for value, reference in zip(reduced.getpixel((x, y)), base))
                     for y in range(32) for x in range(32))
    return foreground >= 102


def inspect_cutout(picture):
    inspect_cutout_cell(load_cutout(picture), "透明贴图")


def inspect_sheet(picture, poses):
    """Check both the transparent margin and the silhouette within each expected cell."""
    image = load_cutout(picture)
    columns, rows = grid(len(poses))
    frames = {}
    for index, pose in enumerate(poses):
        row, column = divmod(index, columns)
        left, right = (image.width * p // columns for p in (column, column + 1))
        top, bottom = (image.height * p // rows for p in (row, row + 1))
        cell = image.crop((left, top, right, bottom))
        inspect_cutout_cell(cell, f"动作格 {pose}")
        frames[pose] = [left, top, right - left, bottom - top]
    return frames


def sprite_expectations(layouts, cases, assets):
    """Resolve browser checks to the exact original Seedream texture and frame."""
    receipts = {item.get("brief_id"): item for item in assets if item.get("generator") == "seedream"}
    for name, spec in layouts.items():
        receipt = receipts.get(name, {})
        frames = receipt.get("frames")
        if not isinstance(frames, dict) or set(frames) != set(spec["poses"]):
            raise Failure("invalid_artifact", f"缺少主体 {name} 的 Seedream 姿态回执")
        width, height = receipt.get("width"), receipt.get("height")
        if (type(width) is not int or type(height) is not int
                or any(not isinstance(rect, list) or len(rect) != 4 or any(type(p) is not int for p in rect)
                       or min(rect) < 0 or min(rect[2:]) <= 0 or rect[0] + rect[2] > width
                       or rect[1] + rect[3] > height for rect in frames.values())
                or len({tuple(rect) for rect in frames.values()}) != len(frames)):
            raise Failure("invalid_artifact", f"{name} 的动作图格坐标无效")
    return {
        case["id"]: [
            {"id": name, "pose": pose, "texture": "res://" + receipts[name]["path"].removeprefix("game/"),
             "region": receipts[name]["frames"][pose]}
            for name, pose in case.get("sprites", {}).items()
        ]
        for case in cases if case.get("sprites")
    }
