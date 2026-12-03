# Godot 游戏生产工作流

从自有游戏源码提取策划文档，再用文档和本轮素材独立实现可玩的 Godot 项目。完成预检和模型配置后，一条命令完成策划、出图、开发、构建、实机测试、轨迹记录和 Git 交付。

## 安装和启动

环境需要 Python 3.11 或更新版本、Claude Code、Godot 4 及对应版本的 Web 导出模板、Git、Node.js 和 Playwright Chromium。按 [Godot Web 导出说明](https://docs.godotengine.org/en/stable/tutorials/export/exporting_for_web.html) 安装单线程 Web 模板。将本机工具路径、Playwright 包路径和浏览器路径填入 `workflow/config.local.json`，字段见 `workflow/config.example.json`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B workflow/run.py preflight --repository
.\.venv\Scripts\python.exe -B workflow/run.py run 'D:\work\my-game' --game-slug my-game
```

本地模型配置可参考 `workflow/models.example.json`。Opus 策划使用 `OPUS_GATEWAY_API_KEY`。开发与返修使用 DeepSeek 的 Claude Code 兼容端点。Seedream 凭据用于 P0 出图。密钥保存在本机模型配置或相应环境变量中。要自动推送，在 Git 克隆中准备有写权限的凭据，并将 `delivery_remote` 设为 `origin`。使用 `null` 时，验收通过即生成本地提交。

## 阶段与验收

| 阶段 | 处理 |
| --- | --- |
| 策划 | Opus 读取本轮冻结的原源码，从操作、主循环、胜败和反馈提取主要功能。交付规格、GDD、固定的 Godot 4 + GDScript 实现栈、素材需求和 2–6 条核心测试。 |
| 素材 | 策划从源码提取可见的核心玩法主体和姿态。Seedream 用 `seedream_workers` 个并发槽生成贴图及其余 P0 图片。调度解码每个贴图或动作格的 alpha，检查安全边和轮廓内是否残留实色底板，同时校验请求 ID 和 SHA-256。复用时发现失败的贴图，只重新出对应的素材。 |
| 开发 | DeepSeek 通过 Claude Code 读取策划文档和新生成素材，写独立的 Godot 工程及项目说明。原源码快照仅向前置策划开放。 |
| 构建与测试 | Godot 导出单线程 Web。Playwright 在 Chromium 中实际操作，检查游戏状态、运行错误、计划中的角色尺寸与可见区域，以及代表主体实际使用的贴图与动作切片，并保存截图。失败时把具体证据交给 DeepSeek 修复并复测同一计划。 |
| 交付 | 核对 claude-tap 记录，打包，再将项目、结构与使用说明、验证证据及交互摘要提交到 `games/<game-slug>/<run-id>/`。 |

复核以可复现的输入、状态和运行错误判断是否发布。截图可直接回看。旧版要求 Flash 在实机测试后再生成视觉报告，报告格式和主观判断曾阻断交付。Godot 流程把 Flash 调用集中在工程实现和有明确证据的修复。

已验收的运行可用 python -B workflow/run.py run --redevelop <运行编号> 新开一次开发。调度核对并复用该轮策划文档和已交付素材，重新生成工程、构建、复核和交付。

终端进度显示阶段、文件读写、图片名称、测试预期与实际结果、失败原因和 Git 状态。已通过的阶段保存文件校验值。图片和修复可在同一次运行中保留。遇到上游限流或暂时错误会有界等待与重试。恢复时使用同一编号。

```powershell
.\.venv\Scripts\python.exe -B workflow/run.py run --resume '<run-id>'
```

`model_attempts` 控制模型阶段和素材批次的尝试上限，`claude_max_retries` 控制 CLI 内部重试，`upstream_retry_delay` 控制临时故障后的间隔，`max_repairs` 控制自动返修轮数。独立 P0 图片可并行。开发依赖策划与素材，测试依赖构建。

## 画面验收与交付后返修

对于主角或单位需要完整显示的游戏，策划在核心用例的 `framing` 里写角色尺寸上限和允许的画面区域。其他游戏用 `framing_not_applicable` 说明画面需求。Playwright 在真实操作后读取引擎发布的实际绘制边界。越界、过大或缺少测量时，该用例失败，截图和实测结果随报告交给开发 agent。

策划在 `design/browser_plan.json` 的 `ui_text` 写界面语言及对应场景可见的原文。中文用例由 Chromium 实际操作并截图，本地 OCR 核对可见的标题、玩法文字及计划中的其他文案。报告记录识别内容和缺少的短语。中文工程携带思源黑体 CN 和 SIL OFL 许可证，开发把字体接入 Godot 的文本控件和自绘文字。字体固定为 2.005R。 [字体发行版](https://github.com/adobe-fonts/source-han-sans/releases/tag/2.005R) · [Godot 字体配置](https://docs.godotengine.org/en/stable/tutorials/ui/gui_using_fonts.html)

已交付的运行可以接收画面工单。工单写明问题、复现用例和验收范围，坐标使用游戏逻辑单位。

```json
{
  "problem": "进入战斗后主角全身被裁切",
  "case": "input",
  "framing": [{"id": "hero", "area": [0, 80, 960, 480], "max_size": [300, 260]}]
}
```

```powershell
.\.venv\Scripts\python.exe -B workflow/run.py run --repair '<已交付运行编号>' --issue-file issue.json
```

调度从原交付核对并复用策划、素材和工程，复制该用例的原实机截图，启动 DeepSeek 返修。修订版沿用同一子游戏名，以新运行编号独立复测、记录轨迹、出包并提交 Git。中断后用新编号 `--resume`。

中文显示工单使用相同命令，在 JSON 中写 `problem` 和 `ui_text`。例如 `"ui_text": {"locale":"zh-CN", "checks":{"load":["标题"], "input":["生命"]}}`。短语使用实机应显示的文本。调度先用同一规则检查原截图，再要求返修后导出通过。

## 交付目录

- `runs/<run-id>/delivery/final` 是可直接使用的本机交付。含工程、Web、说明、素材回执、技能、Git 证明和按来源组织的轨迹。运行断点和历史目录保留在外层。
- 在任一 `web` 导出目录运行 `python -B "<工作流仓库>/workflow/play.py"`，从本机 8000 端口试玩。先停止上一局服务再切换。交付根目录也可以直接运行 `python -B play.py`。
- 旧交付可用 `python -B workflow/local_delivery.py <运行编号>` 整理成本机交付。
- `runs/<run-id>/release.zip` 含 `game/project.godot`、可玩的 `web/index.html`、使用说明、代码结构、Skill 与验证证据。
- `qa/report.json` 和 `qa/screenshots/` 记录 Chromium 核心路径与截图。构建证据在 `build/report.json`。
- `trace/interactions.jsonl` 汇总实际模型请求、素材回执、构建、浏览器用例、返修及阶段状态。API 记录逐条保留HTTP 状态、模型与耗时，报告文本去掉终端控制符。Seedream 图像校验与重试登记在同一摘要中，成功素材的回执在 `assets/asset_manifest.json`。
- Git 交付完成后，本机运行目录和 `delivery/final` 会同步使用同一份完整时间线。Git 提交和 `release.zip` 包含交付前生成的轨迹摘要。
- `trace/seedream.json` 展示当轮出图次数、素材来源、回执以及原始记录所在的本机数据库。复用早期素材时，`receipts_only` 表示当时只留有生图回执。
- 生图由工作流素材阶段直接调用 Seedream。看板用接口回包的 `model` 显示实际模型，请求里的 `model` 字段保留原来的路由值，可以是 `ep-` 接入点。接口未报告模型时，看板显示相应状态。
- `delivery/final/trace/claude-tap.sqlite3` 保存本机原始 HTTP/SSE 和已捕获的 Seedream 请求、回包及图像校验结果。Git 与 ZIP 提供可读摘要。实时查看器单列 Seedream 会话，逐条的 JSON 可以查看回包。token 计数失败保留逐条状态，主消息均成功时会话仍显示通过。 [claude-tap 项目文档](https://github.com/liaohch3/claude-tap/blob/main/README.md)
- `delivery/git.json` 记录子游戏路径、提交 SHA 和远端推送状态。GitHub HTTPS 连接重置后会用现有 Git 凭据自动重试。推送仍失败时，本地提交和发布包可用，续跑会再次推进交付。

用 Godot 打开 `game/project.godot` 后运行主场景。试玩 ZIP 中的 Web 版时，先解压并进入它的 `web` 目录，再运行同一个 `play.py` 命令。各游戏的按键和场景结构见其 `README.md` 与 `STRUCTURE.md`。

`smoke --web` 用内置夹具验证本机 Godot 导出和浏览器。历史运行的断点仍由其原工作流版本处理，一句需求入口使用 `run --live --request`。
