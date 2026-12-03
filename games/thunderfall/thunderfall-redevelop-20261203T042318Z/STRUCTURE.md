# 工程结构

```
game/
  project.godot                 Godot 4 项目设置（480×800、canvas_items、GL Compatibility）
  export_presets.cfg            Web 导出预设；单线程、无扩展
  icon.svg                      项目图标
  scenes/
    main.tscn                   唯一入口场景：Main → World + HUD(CanvasLayer)
  scripts/
    main.gd                     模拟核心：状态机、玩家、波次、首领、计分、升级、续关、Web 状态
    game_world.gd               画面层：背景平铺、实体绘制、精灵与程序化回退、精灵报告
    hud.gd                      实时 HUD 与机库/暂停/升级/胜负界面、按钮回调
    hud_bars.gd                 HUD 自绘层：机体/护盾/炸弹格、关卡进度、超载槽、首领血条
    game_assets.gd              按清单路径载入 Seedream PNG；alpha 裁切、打包 AtlasTexture
    synth_audio.gd              AudioStreamGenerator 实时合成音效
  assets/
    seedream/                   bg-stage-sky.png / ship-player-set.png / boss-flagship.png（调度注入）
    fonts/                      SourceHanSansCN-Regular.otf（调度注入）
```

## 场景与图层

`scenes/main.tscn` 只有三个节点：

- `Main`（`main.gd`）——逻辑与状态机，拥有全部游戏数据。
- `World`（`game_world.gd`）——背景精灵（`z_index=-10`）、玩家/首领精灵（`z_index=1`）以及
  `_draw()` 绘制的敌人、弹幕、激光、掉落、爆炸与飘字。
- `HUD`（`CanvasLayer`，layer=10）——独立于世界画面，承载 `Control` 树：HUD 文本、按钮、
  自定义条与所有模态覆盖层。

HUD 与底图分离：背景与战斗实体在 `World`，血量/分数/进度/首领条/超载槽和所有结算信息在 HUD
每帧从 `main` 的真实字段读取。

## 状态机（main.gd）

`mode` 取值：`hangar` / `playing` / `paused` / `upgrade` / `gameover` / `victory`。

- `hangar`：←/→ 选择；Enter 标准出击；T 验收出击。
- `playing`：固定子步 `1/60`，每帧 `dt` 先截到 0.12。暂停不推进 `stage_time` 或任何弹幕。
- 关间 `upgrade`：`boss_defeated && stage_time >= max(stage_duration, kill+wait)` 后进入；
  选卡后 `stage_index += 1` 并开始下一关；第 5 关后进入 `victory`。
- `gameover`：机体为 0；C 续关，R 回机库。
- `victory`：R 回机库，T 重开验收。

唯一对外状态按 `design/gdd.md` 的优先级派生，见 `current_state()`：

```
hangar / upgrade / gameover / victory / paused
> bomb-used (bomb_used_timer > 0)
> boss (boss_active)
> moved (player.travel > 8)
> playing
```

## 战斗数据要点

- 逻辑画布 480×800；移动边界 x 18–462、y 88–765。
- 三机：鹰隼 F-01（5/2、330、1.00/1.00、2 弹、脉冲）、棱镜 P-02（4/2、300、1.08/1.00、2 弹、激光）、
  堡垒 B-03（7/3、260、0.90/0.95、3 弹、脉冲）。
- 射击间隔 0.145 / 射速系数；武器等级 1–5；脉冲 3+2·floor((lv−1)/2) 发，激光穿透 4，追踪 4.8 rad/s
  转向，新星范围伤害 50%。
- 受击核半径 5；护盾先扣；受击后无敌 2.1s、连击清零；13s 无伤回 1 盾；
  护盾 0、机体 ≤1、有炸弹时自动引爆炸弹。
- 擦弹：距核心 `23+r` 内但未命中，得 25 分、充能 +1.4。
- 炸弹：清敌弹/激光，敌 800 / 首领 480，无敌 2.2s。
- 超载：100 充能，8s 伤害 ×1.65 / 射速 ×1.4，开场清弹 + 1s 无敌。
- 敌人血量乘 `1 + 0.17·关卡序号`；波次间隔 `3.8 − 0.24·关卡序号`，8 种模板轮换。
- 首领血量 `[6000, 10500, 16500, 22000, 28000]`；入场无敌 2s；65%/30% 阶段转换 1.15s
  （验收模式压缩到 0.30s）；单次伤害停在阈值，不能跳阶段。
- 结关加分 `3000 + 机体×300`；击杀分按连击倍率 `min(5, 1+floor(combo/8))`。

## 资源与绘制

- 背景：`bg-stage-sky.png` 以 480 宽度等比缩放、纵向循环平铺；无文件时程序化海面/云/金属结构。
- 战机：`ship-player-set.png` 三列 alpha 包围盒裁切；无文件时按三种舰形多边形绘制。
- 首领：`boss-flagship.png` alpha 包围盒裁切；无文件时绘制对称宽翼旗舰与发光核心。
- 敌弹最后绘制，白描边；激光预警细红线闪烁、生效变宽变亮；掉落物圆框带 P/L/A/N 字母，
  最后 2 秒闪烁。
- HUD 使用 `Theme.default_font = SourceHanSansCN-Regular.otf`；所有 `Label`/`Button`/
  `RichTextLabel` 以及 `_draw()` 中的 `draw_string` 都使用该字体对象。

## Web 诊断字段

`main.gd::_update_publish()`：

- `document.documentElement.dataset.gameState`：唯一状态字符串，状态变化时即时写入，
  键盘事件处理完成后也会立刻刷新。
- `dataset.gameSprites`：JSON，包含 `player` / `boss` / `background` 的贴图路径、裁剪区域、
  可见性与位置，用于核对 Seedream 贴图是否真的出现在节点上。
- `dataset.gameBounds`：JSON，按 id 记录可见精灵经实际节点变换得到的 `[x,y,w,h]`。

## 本地素材注入

```
game/assets/fonts/SourceHanSansCN-Regular.otf
game/assets/seedream/bg-stage-sky.png
game/assets/seedream/ship-player-set.png
game/assets/seedream/boss-flagship.png
```

`build/attempt-00/import.log` 显示 Godot 已成功导入上述 PNG 与字体，说明路径和导入流程有效。
代码路径、裁切与报告均已就绪；某次构建若缺少文件则程序化回退，不阻塞构建。正式截图使用调度
注入的实图与字体。

## 返修要点（repair-01）

- `main.gd` / `game_world.gd` 中所有取值为 `Variant` 的 `:=` 声明已改为显式 `Vector2` / `float`，
  消除 attempt-00 的 8 条 `Parse Error`。
- 战斗 HUD 的关卡名 Label 只显示 `stage_title()` 原文；验收标记在计时行，避免冻结文案被后缀污染。
- `development/ui_text.json` 使用 `locale` + 按用例 ID 索引的 `checks` 结构登记实机文案。
