---
name: godot-build
description: 按策划确定的技术栈与素材实现并修复可在浏览器运行的游戏。
---

# Web 实现、构建与修复

## Godot 自动交付

用 `design/source_spec.md`、GDD、浏览器计划和本轮素材独立制作 Godot 4 + GDScript 工程。先完成一局玩法和重玩入口。使用 Compatibility 和单线程 Web 导出预设，将实际玩法状态通过 JavaScriptBridge 写到 HTML 的 `data-game-state`。有主体素材时，从回执读取贴图及姿态矩形，把它们用于实际对局节点，由动作状态切换。通过 `data-game-sprites` 报告节点当前的贴图、裁剪和可见性，以供实机核验。根目录的 `README.md` 记录启动和操作，`STRUCTURE.md` 记录关键场景、状态和资源结构。交接设置 `status=ready`、`stack=Godot 4 + GDScript`、`build.mode=godot`。返修读取调度生成的 `failure.json`，修复确切的构建或实机失败，然后调度重新导出和测试。

## 自有游戏仓库复建

依据 PRD、GDD 与 `design/implementation.json` 选定的技术栈，实施 `design/source_spec.md` 中核实的源游戏行为。在 `game/` 写源工程和必要的构建脚本，按验收操作从游戏真实状态更新 HTML 根节点的 `data-game-state`。交接入口、操作、实际观察到的差异和验证结果。用和 `game/` 同级的 README 记录依赖及构建办法，按下方格式登记代码来源。

`development/handoff.json` 的 `status` 写 `ready`、`stack` 写计划的 `target_stack`，并提供 `build` 对象。已可直接发布的项目用 `{"mode":"static","directory":"public"}`，其中 `directory` 为相对 `game/` 的路径，也可用 `.`。需要构建工具时用 `{"mode":"command","commands":[["node","build.mjs"]]}` 这一格式。每条命令使用 argv，工作目录是 `game/`，把本次生成的 `index.html` 和依赖文件写到环境变量 `GAME_WORKFLOW_WEB_OUTPUT` 指定的目录。构建脚本来自本轮实现。若策划选用 Godot，可用 `{"mode":"godot"}` 复用下文的导出要求。

用策划文档描述的规则、数据和验收预期独立实现。原项目源码仅供前置策划读取。需要文档澄清时写 `development/code_request.json`，含 `problem`、`runtime_version` 及已有尝试，并将交接状态设为 `code_reference_needed`。下方 Godot 项目格式用于沿用内置 Godot 导出时。

## Godot 游戏

读取 PRD、GDD、验收、浏览器计划、美术和音频说明及素材成品清单。先实现能体验核心机制、画风和操作反馈的代表性场景，再接上教学、后段难度和取舍、剧情、胜败结算及重玩。以 GDD 的规则和原创数据实现波次、预警、碰撞和评分。让主菜单、HUD、暂停和结算按钮接入真实状态机。把胜败底图与血量、分数、进度、评级和评语分层，动态信息读取本局状态。

## 实现与交付

1. 在 `game/` 实现 Godot 4 GDScript 工程。用 Compatibility 渲染器和 `res://` 入口场景，首个导出预设命名为 Web，并设置 `variant/thread_support=false`、`variant/extensions_support=false`。
2. 根据当前真实玩法状态更新 HTML 根节点的 `data-game-state`。覆盖五条主路径及从同一局面选择两种打法的准备状态和不同结果。状态应来自实际操作、资源或场景变化，复测因果可观察。
3. 初次开发遇到具体实现障碍时，写 `development/code_request.json`，包含 `problem`、`godot_version`、已有尝试，且将 `development/handoff.json` 的 `status` 设为 `code_reference_needed`。调度负责请求检索。完整交接时设为 `ready`，记录入口、操作、主要验收场景和依据文件。调度导出 Web 后，把构建报告和实机入口证据交给 QA。
4. 写与 `game/` 同级的 `README.md`，并在 `development/code_sources.json` 用 `sources` 列表记录 `repository`、`revision`、`file`、`license`、`problem` 和 `adaptation`。直接复用代码时写 `reused: true` 及许可文件的 `notice` 路径。无外部参考时用空列表并说明 `reason`。交接前确保 README、工程和所有清单引用的文件已落盘。

开发阶段按素材清单接入已有文件。将 Web 自定义模板等源码放入 `game/`，`web/` 由调度生成。工程符合交接条件后即提交，由调度执行正式 Web 导出及浏览器试玩。

## 修复与复测

读取 `qa/report.json`、对应构建或浏览器证据，以及策划、美术已经更新的文件。修复工程问题并落实上游调整。写 `development/repair.md`，记录原因、改动文件、实际验证结果和复测步骤。调度负责导出到 `web/`、运行冻结的浏览器计划；修复交接时提供完整且可重新导出的工程。
