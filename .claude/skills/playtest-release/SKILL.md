---
name: playtest-release
description: 用真实 Web 操作、分支选择截图和日志核对 PRD，并将可复现问题回交对应角色。
---

# 浏览器玩测与交付

## Godot 自动交付

调度先用 Godot 导出 Web，再用 Playwright 对冻结的核心路径发送真实输入，检查游戏报告的实际状态，记录运行错误、预期、实际结果和截图。用例要求主体素材时，核对可见节点的 Seedream 贴图和实际动作切片。通过后写 `qa/report.json` 并进入交付。遇到失败，把对应的 Godot 日志或实机复现写入 `qa/attempt-NN/failure.json`，交给开发修复并复测同一计划。截图作为操作者可回看的证据。

中文界面用实际 Chromium 截图执行本地 OCR。按冻结的 `ui_text.checks` 核对标题、玩法 HUD 和其他指定场景的可见文字。缺少预期文字的用例交回开发，失败报告附截图和识别结果。`data-game-state` 负责玩法验证，中文显示使用独立的截图证据。

## 既有工作流的模型复核

仓库复建读取 `design/source_spec.md`、接受标准、冻结计划及实际运行结果。按每条源码行为的预期操作和观测结果验收。审核输出仍写 `qa/review.json`，根据真实步骤、截图与日志填 `behavior_match`、`ui_feedback_match`、`asset_coverage` 及下方所述的 `issues`。在证据里写明可观察到的偏差。下面六项新作审核字段供一句需求入口使用。

读取本轮 PRD、GDD、验收、开发交接、素材清单、构建报告、冻结的浏览器计划和 `qa/attempt-NN/browser.json`。调度用 Playwright 对本次 Web 构建实际操作并截图。按报告、输入步骤、截图和日志核对加载、战斗 HUD、典型通关、失败和重试，辨认两种结算的内容与数值。对比后段同一局面两种操作造成的不同结果，结合截图检查角色轮廓、界面层次、风格及危险反馈。

## 审核输出

写 `qa/review.json`。以下各项含 `status` 和 `evidence`，状态取 `passed`、`failed`、`not_run`。

| 字段 | 内容 |
| --- | --- |
| `onboarding` | 玩家在哪个操作中学会规则 |
| `readability` | 风格统一度、角色与危险的区分、HUD 信息层次 |
| `strategy_change` | 后段何时需要改变打法，旧打法的代价 |
| `failure_clarity` | 玩家从什么反馈理解失败原因 |
| `story_progression` | 哪次操作触发了任务、环境或结局的变化 |
| `choice_comparison` | 引用 `choice_a` 和 `choice_b` 的实际结果与截图，说明选择各自的代价与收益 |

`evidence` 写为非空字符串或非空字符串列表。用实际用例、画面位置、操作、截图或错误来支持判定。证据不足时保留 `not_run`，写清欠缺证据。

`issues` 为问题数组，每项含 `owner`、`problem`、`evidence`。按可复现原因派给 `design`（规则、教学、剧情）、`art`（素材、风格规范）或 `develop`（输入、状态、实现和资源接入）。有未通过或待验项时登记对应问题；全通过时填空数组。调度把审核与实机结果合为 `qa/report.json`，按分工修复，再对同一浏览器计划重新验证。

完整路径、比较分支及 PRD 体验目标均通过后，调度出包并保留素材来源、试玩证据、构建与脱敏轨迹。
