# 借影 · Godot 4 Web 重建

散场后的皮影戏台，学徒阿照在三折之内挑断捆住师父的三根红线。
本工程按 `design/source_spec.md`、`design/gdd.md`、`design/browser_plan.json` 与
`design/implementation.json` 独立实现，技术栈固定为 **Godot 4 + GDScript**，
Compatibility 渲染器、Web 单线程导出。

## 打开与运行

1. 用 Godot 4.7 或更新版本打开 `game/project.godot`（本次构建环境为 4.7.2；导入前请确认
   `game/assets/fonts/SourceHanSansCN-Regular.otf` 与
   `game/assets/seedream/` 下的 P0 贴图已就位，见「中文字体」与「素材」两节）。
2. 首次导入后按 F5（或运行主场景 `res://scenes/Main.tscn`）即可在桌面窗口试玩。
3. 逻辑分辨率固定 1280×720；舞台区为屏幕 `(40,104)-(1240,616)`，脚底线 y=560。

命令行运行：

```bash
godot --path game
```

## 操作

| 动作 | 按键 |
|---|---|
| 走位 | ←/→ 或 A/D |
| 出枪 | J（按下→松开：轻点＝平刺；按住 ≥0.30 秒再松＝上挑） |
| 架枪 | K（直刺临身 0.32 秒内架住＝振刀） |
| 移灯（大小影） | L |
| 闪步 | 空格＋方向（无方向后撤） |
| 身段回灯 | Q |
| 补给灯芯 | E |
| 推进台词 | 空格 / 回车（每句需按一次） |
| 幕间暂停 | Esc |
| 失败 / 结局默认按钮 | 空格 |

鼠标可点击标题、暂停、失败与结局页上的按钮（坐标与 GDD 一致）。

## 一局流程

标题 → 序幕 4 句 → 第 1 折「借灯」（无敌人，走位／移灯／金印／蓄满上挑断线）→
收场 4 句 → 第 2 折「夺声」（刀手，甲 2，破甲后断线）→ 收场 →
第 3 折「还名」（黑将军，甲 3，会学招，破甲后断线）→ 收场 →
尾声（左灯盏＝留灯结局，右幕口＝开幕结局）→ 结局页（得分、还枪／振刀／闪避统计、重开／回封面）。

第 1 折金印有吸附：向右走进 563±20 即停在 563；该折不计灯油，灯气保持 100。
第 2、3 折在敌人 `recover`（收势）或 `stun`（僵直）时出枪才能破甲；
破甲数在失败重试后保留，心火与灯油回满。

## 状态与验收接口

每帧通过 `Engine.get_singleton("JavaScriptBridge")` 写入：

- `document.documentElement.dataset.gameState`：固定字段顺序的完整 JSON：
  `scene, act, state, paused, hp, max_hp, oil, wick, shadow, charging, enemy, enemy_hp,
  thread, hero_x, parries, hits, retries, scene_id, ending`。
- `dataset.gameSprites`：主角／敌方贴图路径、是否加载、裁剪矩形与可见性。
- `dataset.gameBounds`：`{"hero":[x,y,w,h]}`，主角当前实际绘制边界（屏幕坐标）。
  使用贴图时由 `Sprite2D.get_global_transform() * Sprite2D.get_rect()` 计算；
  无贴图时使用程序绘制范围。
- `dataset.gameFont`（诊断，不参与冻结比对）：实际加载到的中文字体
  `{"path","loaded","source","family"}`；`source` 为 `import`（导入的 FontFile）、
  `raw`（直接读取 otf 字节）或 `missing`。Web 验收应为 `loaded:true`。

浏览器计划中的五条主路径对应：

| case | 触发 |
|---|---|
| `load` | 打开即为标题，`scene=title`，`hero_x=205` |
| `input` | 点击 (640,498) 开始正篇，空格 ×4 走完序幕 → `fight/act0`，`hero_x=205` |
| `paused` | 战斗中 Esc → `paused=true` |
| `resume` | 再按 Esc → `paused=false` |
| `cut-thread` | 按住 → 1600ms（吸附至 563）、按 L（大影）、按住 J 900ms 松手（上挑）→ 0.85s 后进入 `story/act0-end`，`thread=cut`、`shadow=big` |

## 测试方式

本阶段不执行构建与 Playwright（由调度负责）。调度按下列顺序复跑即覆盖浏览器计划：

1. 导出前把 `SourceHanSansCN-Regular.otf` 与许可证放入 `game/assets/fonts/`，把 4 张
   P0 PNG 放入 `game/assets/seedream/`，再执行
   `godot --headless --path game --import` 完成资源导入。
2. 用 `game/export_presets.cfg` 的 `Web` 预设导出到静态目录，本地静态托管。
3. 浏览器打开页面，等待 `document.documentElement.dataset.gameState` 出现后逐条执行
   `design/browser_plan.json` 的五条用例（`load / input / paused / resume / cut-thread`），
   逐字比对 expected；`input` 用例额外核对 `dataset.gameBounds` 的 `hero` 矩形在
   `area [0,95,1280,541]` 内且不超过 `[360,320]`。
4. 中文截图验收：`load` 截图需 OCR 识别到 `借影`，`input` 截图需识别到 `心火`；
   同时确认标题按钮、底部操作提示、台词框与暂停/失败/结局页中文均为正常字形，
   没有十六进制缺字框或乱码。页面里先确认 `dataset.gameFont` 为
   `{"loaded":true,...}`，再判断截图；`loaded:false` 说明字体未随包或未被加载。
5. 主线补测：第 2 折破甲 2 次后到金印（713）断线；第 3 折连续同招触发学招掉血；
   心火归零后空格重开；尾声在左（hero_x<300）或右（hero_x>900）按 J 进入两个结局。

## Web 导出

`game/export_presets.cfg` 已包含唯一预设：

- 名称 `Web`，平台 `Web`
- `variant/thread_support=false`
- `variant/extensions_support=false`
- 工程渲染器为 `gl_compatibility`

调度可直接执行 Godot Web 导出；工程不依赖网络、不依赖外部音频。
音效全部在 `game/scripts/AudioSynth.gd` 内运行时合成。

## 中文字体

返修统一使用随工程交付的 **Source Han Sans CN**：

- 字体路径：`game/assets/fonts/SourceHanSansCN-Regular.otf`（调度在导出前放入）
- 许可证：SIL Open Font License 1.1，随字体放入 `game/assets/fonts/`（如 `OFL.txt`），
  导出时一并随包。
- 加载方式（**运行时**，不在 `project.godot` 设 `gui/theme/custom_font`）：
  1. `game/scripts/UiFont.gd` 是唯一字体入口：先 `ResourceLoader.load()` 取导入后的
     `FontFile`，失败时用 `FileAccess.get_file_as_bytes()` 直接读 otf 字节构造
     `FontFile`；成功后缓存并设为 `ThemeDB.fallback_font`。
  2. `Game._ready()` 最先调用 `UiFont.install()`，早于 StageView / HUD 创建，首帧标题
     就有字形；HUD 的 `theme` 由 `UiFont.make_theme()` 生成，绑定 `default_font` 与
     `Label/Button/RichTextLabel` 等字体项。
  3. `Hud.gd` 与 `StageView.gd` 中全部 `draw_string` / `draw_multiline_string`
     显式传入 `UiFont.get_font()`。
- 为什么不在 `project.godot` 配 `gui/theme/custom_font`：ThemeDB 在引擎启动、首次资源
  导入之前就加载该设置。干净的构建目录里字体还没有导入缓存，会报
  `No loader found for resource: res://assets/fonts/SourceHanSansCN-Regular.otf`，
  使 `godot --import` 直接失败（`build/attempt-01` 即此原因）。运行时加载不依赖启动
  顺序，且导入完成后 `res://` 路径已重映射到 `.fontdata`。
- 若字体文件暂缺（例如只在未注入素材的工作副本里打开编辑器），`UiFont` 会退回引擎
  默认字体以便运行，但 Web 验收必须以随包字体为准；缺少该文件即视为交付未就绪。
  可通过 `dataset.gameFont.loaded` 直接确认。
- 可复测文案：标题 `借影`、战斗 HUD `心火`；字幕、按钮与底部操作提示同字体渲染。

## 素材

`assets/asset_manifest.json` 登记的 4 张 P0 图由工程按清单路径加载：

- `game/assets/seedream/bg-stage.png` — 三折共用戏台底图
- `game/assets/seedream/bg-ending.png` — 结局页黎明外景
- `game/assets/seedream/hero-azhao.png` — 主角阿照（程序去底、裁边后按动作节点摆放）
- `game/assets/seedream/foe-set.png` — 刀手＋黑将军并排图（程序去底并按中缝切分）

说明：本次返修的工作副本中未出现上述 PNG 二进制（仅有 `assets/seedream/index.json` 回执）；
但构建尝试 `build/attempt-00` 的导入日志显示 Godot 已在 `res://assets/seedream/` 扫描并导入
这 4 张图，说明调度在构建时会按素材清单注入。工程对缺失文件做了运行时降级：
`ResourceLoader.exists()` 为假时改用程序绘制的皮影舞台、主角与敌人，因此**无贴图也能完整通关**；
贴图一旦按清单路径放入并经 Godot 导入，运行时会自动改用贴图并重新计算主角边界。

其余画面（红线、金印、灯焰、蓄力金条、提示牌、粒子、HUD、按钮）均由程序绘制，
遵循 `design/art_direction.md` 与 GDD 的配色和布局。

## 已知差异

- 原快照的 `.webp` 立绘、语音与 `audio.devtools` 仅登记无二进制，本轮不复用其像素与音频；
  音效改为运行时合成。
- 外传三折、戏班商店、连台与练场按 `source_spec.md` 第 10 节不实现。
- 「续演」按钮直入第三折「还名」，作为单折挑战入口。
- 存档使用内存态；刷新页面即回到标题（原实现为 localStorage，本轮不复刻）。
- 本轮为 `repair-02`：修复 `repair-01` 引入的构建阻断。`build/attempt-01` 在
  `godot --import` 阶段因 `gui/theme/custom_font` 早于首次字体导入被加载而失败
  （`No loader found for resource`）；现改为运行时加载随包字体，并保留原始 otf
  字节兜底。标题、按钮、战斗 HUD、提示与台词仍全部走 Source Han Sans CN。
  Godot 导入/导出与 Playwright 实测仍由调度执行。详见 `development/repair.md`。
