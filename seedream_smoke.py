#!/usr/bin/env python3
"""Generate and validate one Seedream sprite using the local model JSON."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "workflow"))
from image_assets import main

DEFAULT_OUTPUT = Path("_smoke/seedream-api/space-probe.png")
DEFAULT_PROMPT = (
    "原创2D游戏道具，正俯视图，一台小型橙白配色的太空探测器，主轴朝画面上方。"
    "居中单个主体，完整外轮廓，留出边缘空白。简洁的矢量游戏插画风格，透明背景，"
    "没有地面、投影、文字或标志。"
)


if __name__ == "__main__":
    raise SystemExit(main(default_output=DEFAULT_OUTPUT, default_prompt=DEFAULT_PROMPT))
