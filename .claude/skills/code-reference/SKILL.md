---
name: code-reference
description: 由开发的具体实现请求触发，给出适配本轮技术栈的做法、出处与许可。
---

# 代码参考

仅在开发写出 `development/code_request.json` 时执行。请求含 `problem`、已有尝试和版本字段，仓库复建使用 `runtime_version`，Godot 原创流程使用 `godot_version`。自有仓库复建依据交接的 GDD、源码规格和 `design/implementation.json` 给出独立实现思路与验证步骤。原项目快照和外部代码不属于该入口的参考范围。Godot 原创流程可读取策划笔记和 `references/code_index.json` 查阅工具文档。

1. 把障碍缩到一个可验证的问题，例如用同一状态驱动预警和碰撞、用关卡数据调度波次、绑定 HUD 和结算，或处理 Web 输入焦点。选直接对应的文档或实现。
2. 查证实际代码、固定版本标识、文件路径及许可。区分代码、图片、字体和音频各自的许可。
3. 输出 `development/code_reference.md`，写明可借鉴的 API 或代码片段、集成步骤、限制、验证办法和完整出处。说明直接复用时应保留的许可声明。资料不足时记录查证结果及独立实现路径。

从本轮设计文件理解使用场景，所给实现服务于当前角色、关卡和玩法。
