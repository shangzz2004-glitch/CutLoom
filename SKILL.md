---
name: cutloom
description: CutLoom AI剪辑交付底座总控入口：按内容定风格、词级精剪与声学校准、多引擎模块化包装、自动质检并输出可回改的剪映 Pro（macOS 11.x）原生草稿。
---

# CutLoom Skill Entry

本仓库的完整剪辑交付总控规范位于 [skills/editing-delivery/SKILL.md](skills/editing-delivery/SKILL.md)。

使用本 Skill 执行任何风格设计、精剪、图解包装、质检或剪映草稿编译任务前，请先完整阅读并遵循：

1. [交付总控流程（skills/editing-delivery/SKILL.md）](skills/editing-delivery/SKILL.md)
2. [通用剪辑审美母版（aesthetics/README.md）](aesthetics/README.md)
3. [技术规格与 CLI 协议（docs/TECHNICAL.md）](docs/TECHNICAL.md)

用 `harvest` 从参考草稿提取动画、转场、特效、文字样式、关键帧曲线与音频混合参数，用 `kb-query` 检索。创建 Profile 时可重复传入 `--reference-draft`，也可在规格中填写 `reference_drafts`。知识库默认随 Profile 保存，`--kb-dir` 可指定共享目录；批量收割失败会回滚。草稿质检会拦截音轨上连续小幅或过密的 `KFTypeVolume` 关键帧。
