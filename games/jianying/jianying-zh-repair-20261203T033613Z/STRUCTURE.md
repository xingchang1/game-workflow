# 工程结构

```
development/
├─ handoff.json             交付状态、状态契约、验收场景与验证记录
├─ repair.md                repair-02 构建失败复现、字体加载改动与复测步骤
└─ code_sources.json        代码来源与素材来源登记

game/
├─ project.godot            1280×720、Compatibility 渲染、主场景入口
├─ export_presets.cfg       Web 预设（单线程、无扩展）
├─ scenes/
│  └─ Main.tscn             唯一场景：Node2D + Game.gd
├─ scripts/
│  ├─ Game.gd               主状态机、战斗模拟、流程、输入、data-game-state
│  ├─ StageView.gd          舞台/角色绘制、贴图加载去底裁切、data-game-bounds/sprites
│  ├─ Hud.gd                HUD、标题、台词、暂停、失败、结局界面
│  ├─ UiFont.gd             唯一中文字体入口（Source Han Sans CN / Theme）
│  └─ AudioSynth.gd         运行时合成音效与低音底色
└─ assets/
   ├─ fonts/                随包 SourceHanSansCN-Regular.otf 与许可证（调度导出前注入）
   └─ seedream/             素材清单路径（4 张 P0 PNG，运行时加载）
```

## 关键状态（Game.gd）

| 变量 | 含义 |
|---|---|
| `scene` | `title / story / fight / ending` |
| `act` | 0＝借灯，1＝夺声，2＝还名，3＝尾声 |
| `state` | `play / cut / dead / choice` |
| `paused` | Esc 幕间，仅战斗中 |
| `hp / max_hp` | 心火，初始 5 |
| `oil` | 灯气 0–100；第 1 折固定 100 |
| `wick` | 灯油剩余整秒；第 1 折固定 235 |
| `shadow` | `small / big` |
| `charging` | J 按住未松 |
| `enemy / enemy_hp` | 敌人状态与剩余甲 |
| `thread` | `intact / cut` |
| `hero_x` | 世界坐标，屏幕 x＝hero_x＋40 |
| `parries / hits / retries` | 振刀、受伤点数、重试次数 |
| `scene_id / ending` | `prologue / actN-end / epilogue / ending`；`lamp / open` |

流程：`title → prologue(4 句) → fight0 → act0-end(4 句) → fight1 → act1-end →
fight2 → act2-end → choice(act3) → ending`；失败时 `state=dead`，空格回到本折。

## 折次数据

| 折 | 红线 x | 金印 x | 敌人 | 甲 | 起手序列 |
|---|---|---|---|---|---|
| 0 借灯 | 750 | 563 | — | — | — |
| 1 夺声 | 900 | 713 | 刀手 | 2 | 横扫,直刺,直刺 |
| 2 还名 | 985 | 798 | 黑将军 | 3 | 横扫,直刺,重砸（+0.28s 预警） |

## 绘制层次（StageView.gd）

1. 父节点 `_draw`：背景（`bg-stage` / `bg-ending` 贴图或程序降级）、台板与脚底线、金印、
   红线（完整/断开）、脚下影、无贴图时的程序皮影。
2. 子节点 `HeroSprite`（z=2）与 `BladeSprite/GeneralSprite`（z=1）：贴图角色。
3. 子节点 `Overlay`（z=10）：敌人招式牌、重砸红圈、蓄力条与「挑」、架枪护弧、
   闪步残影、出枪枪线、粒子、尾声灯盏/幕口提示。
4. `CanvasLayer/Hud`：顶栏、心火与灯气、底部提示、台词框、暂停、失败、结局。

## 中文字体（UiFont.gd）

- `res://assets/fonts/SourceHanSansCN-Regular.otf` 是唯一字体来源，由调度在导出前
  放入工程并随包导出。
- `project.godot` **不设** `gui/theme/custom_font`：ThemeDB 在引擎启动、首次资源导入
  之前就加载该设置，干净构建目录会因字体尚无导入缓存而报
  `No loader found for resource`，使 `--import` 失败（`build/attempt-01`）。
- `UiFont.get_font()` 在运行时惰性加载并缓存字体：先 `ResourceLoader.load()`
  取导入后的 `FontFile`；失败则 `FileAccess.get_file_as_bytes()` 读原始 otf 构造
  `FontFile`（`include_filter` 让原始 otf 也随包）。`UiFont.make_theme()` 生成带
  `default_font` 以及 `Label/Button/RichTextLabel/CheckBox/OptionButton/LineEdit/
  PopupMenu` 字体项的 `Theme`，由 `Game._ready()` 挂到 HUD；`UiFont.install()` 把
  同一字体设为 `ThemeDB.fallback_font`，覆盖引擎默认文字。
- `Hud.gd`（HUD、标题、按钮、台词、暂停、失败、结局）与 `StageView.gd`
  （金印、红线、招式牌、蓄力「挑」、尾声道具提示）的全部
  `draw_string` / `draw_multiline_string` 都显式使用 `UiFont.get_font()`，
  不再引用无中文字形的默认字体。
- 诊断：`dataset.gameFont` 写入 `{path, loaded, source, family}`，`source` 为
  `import / raw / missing`，便于实机确认字体确实加载。
- 可复测文案：标题 `借影`、HUD `心火`；均为真实 `_draw()` 文本，不是 HTML 叠加。

## 素材处理（StageView.gd）

- `bg-stage` / `bg-ending`：`draw_texture_rect` 铺满 1280×720（图源为 1280 方形，按构图拉伸，
  使台板地平线落在 GDD 的 y=560）。
- `hero-azhao` / `foe-set`：等比缩到 640 宽 → 用四角平均色推定浅米色底（不写死 `#efe6d6`）→
  逐通道上限 16、总距离 40 的键色去底（保住与底色相近的骨白勾线）→ 用“列/行不透明像素数 ≥2”
  的密度阈值求裁边（避免残留噪点把裁切框撑满画布）→ 用 `Image.create_from_data` 生成去底图 →
  `foe-set` 再按中缝空列切成刀手／将军两张。
- 主角按实际裁剪高度缩放到 300px（宽度上限 340px），脚底贴 y=560；
  边界由 `Sprite2D.get_global_transform() * Sprite2D.get_rect()` 写入 `dataset.gameBounds`；
  `StageView._ready()` 在首帧发布前先算一次，避免首次落值出现零矩形。
- 主角贴图的逐像素去底延迟到第一次进入 `fight/story` 时（`_ensure_hero()`），
  标题首帧不被图像处理阻塞；只尝试一次，失败则整局使用程序绘制。
- 文件缺失或去底失败时，自动退回同尺寸的程序绘制角色，不影响判定与流程。

## 音频（AudioSynth.gd）

`AudioStreamGenerator` 实时合成：移灯 220→330Hz、蓄满 880Hz、断线 1500Hz 叮、
振刀 1200Hz、受伤 160Hz、预警 90Hz、胜利 220Hz 锣、失败 180Hz 锣；
另有随折次变化的极低音持续音。无外部音频依赖。

## 状态发布（Game.gd）

`_publish_now()` 构造固定顺序的 JSON，经
`Engine.get_singleton("JavaScriptBridge").eval(...)` 写入：

- `document.documentElement.dataset.gameState`
- `dataset.gameBounds`（`{"hero":[x,y,w,h]}`）
- `dataset.gameSprites`（贴图路径、加载状态、裁剪、可见性）
- `dataset.gameFont`（字体路径、是否加载、来源与字族，诊断用）

仅在内容变化时写入；暂停、死亡、选择态也会落值。
