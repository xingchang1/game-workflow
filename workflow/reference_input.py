"""Prepare a bounded read-only source input for the planning session."""
from pathlib import Path

from common import sha256

REFERENCE_INPUT = "reference_input/thunderfall.md"
EXCERPTS = {
    "data.js": ((90, 105, "关卡配置与参数"),),
    "engine.js": ((44, 61, "关卡状态重置与续战"), (103, 124, "输入反馈、波次和过关触发"),
                  (148, 184, "程序编排波次与关卡参数的关系"),
                  (190, 194, "攻击预警数据"), (263, 274, "击杀与计分事件"),
                  (326, 336, "预警与实际伤害窗口"), (366, 374, "过关计分与状态切换")),
    "render.js": ((273, 292, "用同一攻击状态绘制预警和激活段"),),
    "app.js": ((70, 88, "结算展示与按钮"), (89, 106, "HUD 从运行状态读取数据"),
               (133, 147, "表现与声音消费事件"), (192, 207, "输入快照与模拟步进")),
    "audio.js": ((35, 53, "事件对应的声音反馈"),),
}


def prepare_reference(root, source):
    parts = ["# Thunderfall 工程参考输入", "",
             "原路径以 astra-reference/works/thunderfall/ 为前缀。",
             "仓库根 LICENSE 和作品 README 标注 CC0-1.0。仅用这些片段理解实现结构。", ""]
    for name, excerpts in EXCERPTS.items():
        path = Path(source) / name
        if not path.is_file():
            parts.extend([f"缺少 {name}，请记录缺口并用本轮设计决策补齐。", ""])
            continue
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        parts.extend([f"## works/thunderfall/{name}", "", f"源码 SHA-256 {sha256(path)}", ""])
        for first, last, purpose in excerpts:
            if last > len(lines):
                parts.extend([f"第 {first}–{last} 行不可用。用途为{purpose}。", ""])
                continue
            parts.extend([f"第 {first}–{last} 行，{purpose}。", "", "```js",
                          *lines[first - 1:last], "```", ""])
    target = root / REFERENCE_INPUT
    target.parent.mkdir()
    target.write_text("\n".join(parts), encoding="utf-8")
