---
name: editing-delivery
description: 【唯一母版】AI剪辑总控：按内容定风格、词级或音频精剪、多引擎包装并交付可回改剪映草稿（含竖屏口播/横屏深度口播/商业混剪及新客户定制）。
---

# 【唯一母版】AI剪辑总控

0. **定风格（按需前置）。** 新账号或新客户缺 Profile、老项目探索新方向时，读题材、受众、语态、信息密度与原片关键帧，标出底色及人物、商品保护区。按[风格设计指南](../../aesthetics/style-design.md)拟 2–3 套方案，用 style-preview 叠原片出样帧和离线风格板。导演或用户拍板后用 profile-init 固化、profile-check 校验，进入收证据。
1. **收证据。** 确认 Profile、画幅、帧率、原片指纹、词级转写与疑点。纯音乐项目记录节拍和素材边界。保存原始时间轴，素材只读。
2. **定剪口。** 为每个源区间写 keep、delete 或 review 以及词或音频依据。按同一剪辑表移动画面与原声，保留词段和气口，生成源到成片的映射。
3. **审方案。** 先按[气质与预算](../../aesthetics/tone-and-budget.md)填写 EditPlan 的 editorial_tone，确定全片气质、重包装预算与留白依据，再记录句组、句间关系、内容定级、必保词段和包装锚点。计划中的包装使用成片微秒；承托完整句意的独立空镜建议留 7–14 秒，与图解底片错开。默认 director，在此交导演快速批注并等待明确意见。auto 用于已选定的直通项目，仍须通过方案校验。
4. **装配。** 可改字幕、常规动效及淡化优先原生；复杂排版测量可分配 HyperFrames，局部参数化图解可分配 Remotion，独立 MG 片头可分配 OpenFilm。主轨按句意选首尾 2 端点缓推拉、硬切景别或人物侧移留白。路由时记录源码、可改文字槽和引擎依赖。
5. **核验。** 先查草稿结构、媒体实体与四条导出防崩规则，再看入场、稳定帧、最大尺度、交接和末帧。图解逐框核对可识别的物象与原生文字槽，拦截空框、框外飘字和抽象占位。逐剪口听原声，核对人脸、肩线和商品保护区。在 Studio 预览页分别切换安全区与平台 UI 遮挡层，检查字幕和图解的位置。后端校验、实际听审和剪映重开分别记录。
6. **交付。** 在新目录交付预览、可回改草稿、方案、时间映射和实测结果，标明仍需人工核验的项目。资产按授权归档，保留可重定位路径，排他安装。
7. **审片复盘与品味蒸馏。** 按[审片对照规范](../../aesthetics/taste-calibration.md)配对打回与通过片段，将可复现问题转入机械检查，品味判断记入 Profile 案例库，经异稿复验再合并进母版。

## 离线入口

已安装 CLI 时可运行：

```sh
editing-kit style-preview candidates.json --frame 原片.mp4 --time 1 --out 样帧 --json
editing-kit profile-init selected.json --out-dir profiles --json
editing-kit profile-check profiles/tea-class --json
```

从仓库根目录可直接离线运行：

```sh
PYTHONPATH=src python -B -m editing_kit.cli doctor --json
PYTHONPATH=src python -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json
```

安装本地包后的等价入口为 `editing-kit doctor [--json]` 和 `editing-kit plan-check <plan.json> [--json]`。doctor 检查四份基准资产指纹，并在 engines 中列出 native、HyperFrames、Remotion、OpenFilm 的真实可用性与版本。外部引擎的 doctor 结果只确认本机 CLI 及版本。渲染件是否烘焙了可改文字，须抽帧做视觉审看。plan-check 返回字段路径及修改提示，合法方案返回 0，校验失败返回 1。

初剪从 `editing_kit.roughcut.core.apply(project, settings=...)` 调用，输入为同源的 `source_transcript.json` 和已审 `rough_cut_decisions.json`。内置参数组为 TALKING_HEAD、EDITORIAL、MONTAGE；自定义用 RoughCutSettings。按[构图与文字体量](../../aesthetics/composition-and-scale.md)确定保护区、行宽与引号悬挂。方案、动效、Profile 与样式 Schema 见 `src/editing_kit/schemas/`，视觉判断见 `aesthetics/`。三套赛道与客户样式位于 `profiles/`。

原生草稿编译使用同目录的方案与资产清单。运行 `editing-kit build plan.json --policy profile --out ./新草稿 --dry-run --json` 可先做完整验收，去掉 `--dry-run` 后排他安装。运行 `editing-kit verify ./新草稿 --policy profile --json` 可复验已安装草稿。清单字段、导演确认与退出码见 [原生协议字典](../../src/editing_kit/jianying/protocols/macos-11x/protocol-dictionary.md)。

参考草稿可随 Profile 一起归档参数。例如：

```bash
editing-kit profile-init selected.json --out-dir profiles --reference-draft draft_info.json --kb-dir metadata-kb
editing-kit kb-query --kb-dir metadata-kb --kind audio --json
```

用 `harvest` 从参考草稿提取动画、转场、特效、文字样式、关键帧曲线与音频混合参数，用 `kb-query` 检索。创建 Profile 时可重复传入 `--reference-draft`，也可在规格中填写 `reference_drafts`。知识库默认随 Profile 保存，`--kb-dir` 可指定共享目录；批量收割失败会回滚。草稿质检会拦截音轨上连续小幅或过密的 `KFTypeVolume` 关键帧。

## 动效交付

装配前运行 `editing-kit select-framework --plan plan.json`，逐条查看理想框架、Profile 降级和图解母版。[按内容选择框架](../../aesthetics/framework-selection.md)

按 Profile 的 allowed_engines 定路线。常规字幕、原生入出场、推近和淡化优先 native，局部排版测量优先 HyperFrames，图表与连线优先 Remotion，纯代码片头优先 OpenFilm。可改字留给原生文字槽，图形留在外部源码工程。Remotion 商业使用按所属项目核对许可。

外部渲染按 MotionSpec 输出独立无声片段，把 spec、result 和逐槽文字样式写入同目录资产清单的 motion 对应包装下标。人物叠加须有真实透明通道；缺少已验证路线时保持 unresolved。回贴后核对独立视频轨、文字槽与全局帧区间，并在严格验收后安装新草稿。[使用与交付指南](../../docs/TECHNICAL.md)

## 零破坏边界

旧 Skill、原素材、历史草稿和用户已有交付只读。先在新 staging 校验，发布时排他落盘。遇到同名工程、锁文件、Timelines 运行残留或加密入口即停，保留现状。保持全局草稿索引只读。未得到项目授权的字体或官方缓存仅记录依赖。引擎下载安装、付费生成、外部发布和打开剪映均须已有对应授权。

## 口播图解

按原句关系用 `editing-kit template-list --json` 选择十八类母版（含 3 套 3D 空间信息图解）并查看必填字段。Profile 的 Motion Tokens 确定弹簧、错峰、退暗和稳定阅读时间。引用原文用 evidence_cutaway，强调重读词用 kinetic_subtitle，归纳结论与行动用 insight_takeaway。短句放入原生可改槽，保留图形与文字的独立分层。

使用 `editing-kit template-studio <template_id> --profile <id或路径> --props props.json --cues cues.json --out review/film.html` 审片。可用 `--theme` 选择默认的 `cinema-enterprise`、`editorial-terracotta`、`poster-impeccable` 或 `bento-modern`。架构层级、产能对比、核心能力分别对应玻璃栈、柱阵和罗盘，见[3D 图解设计规格](../../docs/3D_DESIGN_SPEC.md)。绑定精剪后的词下标或关键词出现次数，核对入场、退暗和末项阅读余量。紧凑竖屏口播按句复查连续直视镜头的句数，对照触发词检查人物让位与回场的交接帧。预览页支持逐帧、安全区和极端文案切换。OpenFilm 按秒跳时，Remotion 接收同一计划的 JSON 参数。参数文件格式与原生槽装配方法见 [使用指南](../../docs/TECHNICAL.md#口播图解母版与词级调试)。

交付前运行 `editing-kit template-regress --out review-regress --json`，打开总览页检查本次账号的长句和数字混排，并在目标字体环境复核样帧。

使用 `editing-kit qa-check --plan plan.json --voice 人声.wav --bg 伴奏.wav --json` 核对连续直视句数、无包装区间、阅读时长与音频遮蔽。方案和音轨可分开检查。两条音轨须从同一成片零点导出为 16-bit PCM WAV。

### 离线人物抠像与开篇钩子
在 macOS 上运行 `python -m editing_kit.media.person_matting --source 主轨.mp4 --start 8.04 --duration 6 --fps 25 --output 前景.mov --bg-video 空镜.mp4 --preview-composite 预览.mp4`。Vision accurate 逐帧软抠像，ProRes 4444 前景无声；预览带原声。

使用 `make_bg_fade_out_keyframes(6, start_alpha=.92, mid_alpha=.55, end_alpha=0.)` 写背后空镜透明度。省略中点用 `mid_alpha=None`。底层主轨保留原画面，依次叠背后空镜、同步的透明人物，再放托线与可改花字。除专用前景外，普通派生视频继续用静音画面所需的 H.264 8-bit yuv420p 规范。

满 10 秒的成片在半开区间 [0, 10 秒) 至少安排一处花字、空镜、图解或明确镜头变化。将对应手段写入 EditPlan 的 layout，运行 qa-check。

## 审方案时的双 Agent 制衡

1. 发散端把基准 EditPlan 和目标句写入 `context`。每个段落给出成片微秒区间、保留镜头下标、画面描述，以及覆盖候选运镜范围的人物保护框。镜头绑定了 `shot_id` 时附完整 `shot_catalog`。用 `generate_proposals(context)` 起草，或填写至少两个包装、字框位置或运镜确有差异的提案。全片比案用 `scope: film` 覆盖所有句子。
2. 将 `context` 与 `proposals` 存入同一份 JSON，运行 `editing-kit council-review proposals.json --profile 帐号ID --platform douyin --out record.json --json`。平台缺省时读取 Profile 的 `platform_targets`；Profile 未配置目标平台时，交付平台须显式传入。引擎越界需提案声明 `allow_native_fallback` 且账号允许 native 才能走原生替代。越过画布、压平台按钮或碰保护框会退回。
3. 从 `final_decision.adjusted_params` 取出完整的 `packaging` 与 `decisions`，替换本次记录中基准计划的同名字段。检查 `rulings` 对照词锚、阅读时长和剪口原因。全部退回时参数为 null，CLI 仍保存记录，退出码为 1。离线调用 `replay_record(record)` 可用记录内的 Profile 快照逐案复算。保留 record 与编辑后的计划供导演审片。[可运行输入](../../tests/fixtures/council-review.json) · [定案样例](../../docs/examples/council-record.json)
