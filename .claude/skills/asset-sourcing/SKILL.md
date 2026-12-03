---
name: asset-sourcing
description: 按 PRD 和 GDD 建立统一的 2D 美术方向，生成或取得素材并记录实际来源。
---

# 美术与素材获取

仓库复建时以 `design/source_spec.md` 标注的自有设计和素材用途为准。Flash 负责选择并组合生成品，Seedream 根据清单生成所需的自有图像，按策划选定技术栈的素材规格交接，登记原用途、实际提示词、模型、请求 ID、成品路径和改动。外部素材遵循各项已有的来源与许可约定。

读取 `design/prd.md`、`design/gdd.md`、`design/asset_brief.json`、`design/audio.md` 和 `references/asset_sources.json`。先做最能定调的角色和背景，按实际显示比例合成检查主角、目标、危险和 HUD 留白，再补齐状态及其他素材。按音频说明执行引擎合成、程序制作或有许可的获取，核对预警和关键操作的声音区分。

## 交付

- `design/art_direction.md` 交代视角、轮廓、主色、材质、光向、分层，以及素材在场景或游戏状态中的摆放、缩放与搭配。写清类似复电前后、可用与危险时的视觉差异。
- `game/assets/` 保存实际可导入的文件，核对格式、尺寸、比例、透明底和方向。动效和声音按需要用引擎、程序化制作或许可明确的素材。
- `assets/asset_manifest.json` 的 `assets` 中，每项写出 `source`、`license`、`path`、`purpose` 和 `sha256`。`purpose` 说清实际用途、摆放位置和适用状态。外部来源核对单项许可与获取入口，记录作者、URL 和署名要求。仅由脚本绘制时可用空列表并说明 `reason`。

## Seedream

当阶段提示 Seedream 可用时，根据 PRD 按需生成主角、关键道具、场景或图标。以运行目录根为工作目录，把实际提示词保存到 `assets/prompts/`，用 `python -B workflow/image_assets.py --prompt-file assets/prompts/item.txt --output assets/seedream/item.png` 生成透明 PNG。无字底图或整幅插画可传 `--background opaque`。把最终导入图放到 `game/assets/`，该目录内每个文件都须登记。生成条目填写策划清单 `brief_id`、服务条款 `license`、`generator: "seedream"`、发送的 `prompt`、实际请求 `model` 和回执 `request_id`，哈希取最终导入图。音频附具体触发、制作方式和许可。未取得需求写入 `failures`，逐项记录关联素材、失败原因和实际影响，登记采用的替代方案。

收到 `qa/report.json` 中归属于美术的缺陷时，按对应截图更新素材、画面位置与状态说明，同时重新核对文件和清单哈希。
