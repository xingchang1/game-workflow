# 天穹远征 THUNDERFALL — Godot 4 重建版

480×800 纵向卷轴射击。重建依据本轮 `design/source_spec.md`、`design/gdd.md`、
`design/browser_plan.json` 与 `assets/asset_manifest.json`，技术栈为 **Godot 4 + GDScript**，
使用 **GL Compatibility** 渲染器，目标是单线程、无扩展的 Web 导出。

## 打开与运行

1. 用 Godot 4 项目管理器导入 `game/project.godot`。
2. 主场景为 `game/scenes/main.tscn`（`res://scenes/main.tscn`）。
3. 直接按 F5 运行；编辑器内以 480×800 逻辑分辨率居中显示。
4. Web 导出预设名为 `Web`，已写入 `game/export_presets.cfg`：
   - `platform = "Web"`
   - `variant/thread_support = false`
   - `variant/extensions_support = false`
   - `html/focus_canvas_on_start = true`

调度构建 Web 后可静态托管导出目录。工程只使用 `res://` 相对资源路径。

## 操作

| 场景 | 按键 | 行为 |
|---|---|---|
| 机库 | ← / → 或 A / D | 切换三架战机 |
| 机库 | Enter | 标准模式出击（5 关） |
| 机库 | T | 验收模式出击（单关 12 秒） |
| 战斗 | 方向键 / WASD | 移动（x 18–462，y 88–765） |
| 战斗 | Shift | 慢速（×0.48） |
| 战斗 | 自动 | 开火 |
| 战斗 | Space | 炸弹（清弹、无敌 2.2s、对敌 800、对首领 480） |
| 战斗 | E | 超载（充能满 100；8s 伤害 ×1.65、射速 ×1.4，开场清弹 + 1s 无敌） |
| 战斗 | P / Esc | 暂停 / 继续 |
| 战斗（验收模式） | K | 机体直接归零，用于复现 gameover |
| 升级 | 1 / 2 / 3 | 选择升级卡 |
| 结算 | C | 续关（最多 3 次，分数 ×0.65） |
| 结算 | R | 返回机库 |
| 任意状态 | T | 重新开始验收模式（使同一页面的比较分支可独立复现） |

机库、HUD、暂停、升级、胜负结算均有可点击按钮，按钮回调直接调用真实状态机。

## 验收模式（本轮预定差异）

`design/gdd.md` 规定、源游戏没有的自动验收入口：

- 单关，关卡时长 12 秒，首领第 4 秒出现，首领血量 ×0.05（6000 → 300）。
- 阶段切换保留三阶段，但过渡/无敌压缩到 0.30 秒，使 12 秒内可以完成击杀并结关。
- 击杀后拾取窗口 3 秒，结关阈值 `max(12, 击杀时间 + 3)`，因此无操作也能在 12 秒进入 victory。
- 验收模式首领判定区覆盖全宽（`hit_half_w = 240`），保证浏览器验收里不同走位都能真实命中首领；
  标准模式仍使用窄判定区。
- K 键直接归零机体；T 键从任意状态重新开始验收模式。

## 状态发布（Web）

主脚本每帧派生唯一状态，并按以下优先级写入
`document.documentElement.dataset.gameState`：

`hangar`、`upgrade`、`gameover`、`victory`、`paused` > `bomb-used`（1.0 秒）> `boss` >
`moved`（本关累计位移 > 8px）> `playing`

另外通过 `dataset.gameSprites` 发布玩家/首领/背景的实际贴图路径、裁剪矩形、可见性与位置；
通过 `dataset.gameBounds` 发布可见精灵的 `[x, y, w, h]`（按 id 索引）。本项目验收计划未包含
`framing`，该字段为附加诊断信息。

## 中文显示

- 唯一字体路径：`res://assets/fonts/SourceHanSansCN-Regular.otf`（调度在导出前放入字体与许可证）。
- 字体载入后会成为 HUD `Theme.default_font`，作用于 `Label`、`Button`、`RichTextLabel`。
- 程序化 `_draw()` 中的掉落物、擦弹飘字也使用同一字体。
- 若字体文件在开发时尚未放入，代码回退到 `ThemeDB.fallback_font`，但正式截图验收必须使用注入的
  Source Han Sans CN 字体，否则中文会缺字。

## 本轮素材使用

素材清单路径（`game/assets/seedream/`）：

| 文件 | 用途 | 工程内实现 |
|---|---|---|
| `bg-stage-sky.png` | 战斗纵向滚动背景 | `game_world.gd` 按宽度铺满、纵向循环平铺，按关卡乘 `STAGE_TINTS` 色调 |
| `ship-player-set.png` | 三架战机三联图 | `game_assets.gd` 按 alpha 包围盒自动切出左/中/右三个 `AtlasTexture`，用于机库预览与玩家机 |
| `boss-flagship.png` | 首领旗舰 | alpha 包围盒裁切为 `AtlasTexture`，首领战期间按关卡/阶段着色 |

**素材状态：** 工程按清单路径加载上述文件；`build/attempt-00/import.log` 记录 Godot 已成功导入三个
PNG 与 `SourceHanSansCN-Regular.otf`，说明资源路径与导入流程有效。若某次构建时文件尚未注入，全部
实体有程序化多边形/渐变回退，游戏与验收状态不受影响；正式截图应使用调度注入的实图与字体。

## 本轮返修（repair-01）

`qa/attempt-00/failure.json` 的唯一阻断是 GDScript 类型推断解析错误：`main.gd` 的 7 处与
`game_world.gd` 的 1 处 `:=` 右侧根表达式为 `Variant`（Dictionary 取值、数组字面量下标、未类型化
`main` 成员）。这些声明已改为显式 `Vector2` / `float` 类型，并按同样规则静态复核了全部脚本。
详细原因、改动文件与复测步骤见 `development/repair.md`。

同时把战斗 HUD 的关卡名 Label 固定为 `stage_title()` 原文（例如“晨曦海港”），验收标记移到计时行，
保证冻结的 `ui_text` 在实机上逐字出现。

## 测试与验收

1. 调度用 `--headless --path game --import` 导入，再以 `Web` 预设导出静态站点。
2. 浏览器打开导出页，真实发送 `design/browser_plan.json` 的按键步骤。
3. 只读取 `document.documentElement.dataset.gameState` 与冻结的 expected 比对：
   `load→hangar`、`input→moved`、`bomb→bomb-used`、`win→victory`、`paused→paused`、
   `lose→gameover`；比较分支 `setup→moved`、`choice_a→bomb-used`、`choice_b→boss`。
4. 截图核对 `development/ui_text.json` 的“天穹远征”“晨曦海港”逐字出现，以及三张 Seedream
   实图在背景、玩家机、首领舰上的实际呈现。
5. 详细复测步骤与预期证据见 `development/repair.md`。

## 验证范围

本阶段完成：

- 工程、场景、脚本、导出预设与文档落盘。
- 逐条静态核对浏览器计划的时间预算：T → 600ms 位移 → moved；Space → 1.0s bomb-used；
  第 4 秒 boss；12 秒 victory；暂停冻结；K → gameover。
- 修复 attempt-00 构建报告列出的全部 8 条 `Parse Error`，并复核所有 `:=` 声明不再依赖
  `Variant` 推断。
- 检查所有中文显示路径都绑定到同一字体 Theme / 字体对象。
- 未在本阶段执行 Godot 构建或浏览器操作：构建、Playwright、截图由调度执行。实际运行验证结果以
  `development/handoff.json` 的 `validation` 和调度回传的 QA 证据为准。
