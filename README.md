<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/logo-lockup-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/logo-lockup-light.svg">
  <img alt="CutLoom" src="./assets/brand/logo-lockup-light.svg" width="320">
</picture>

<p><strong>面向商业口播与模块化的 AI 剪辑交付底座——直接输出随时能改细节的剪映原生工程</strong></p>

**简体中文** | [English](README_EN.md) | [技术规格与协议文档](docs/TECHNICAL.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-0284C7.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Jianying Pro](https://img.shields.io/badge/Jianying%20Pro-macOS%2011.x-0F172A.svg)](docs/TECHNICAL.md)
[![Claude Code & Codex](https://img.shields.io/badge/AI%20Agent-Skill%20Ready-38BDF8.svg)](SKILL.md)

</div>

---

## 它能帮你干什么？

把口播原片和文稿交给 AI（Claude Code / Codex），它按照你定好的账号模板，自动跑完**精剪、词级对齐、图文包装和基础质检**，最后直接吐出一个**剪映 Pro（macOS 11.x）原生可编辑草稿**。

- **不是盲盒式 AI 生视频**：它不靠抽卡拼创意，而是把企业号、口播矩阵跑通的字体、排版、安全区、动效手感和图解母版全部固化成配置，来一条新素材就稳稳按同一套规矩出片。
- **必须能随时动鼠标微调**：主镜头、原声、包装贴层、可改文字全部分轨保存，**所有要改的字都留在剪映原生文字层**。甲方半夜发来三条修改意见，打开剪映动两下鼠标，5 分钟改完睡觉。
- **原生做不了的，自动调外部引擎补位**：常规字幕与动效直接走剪映原生；遇到原生不好做的复杂图表、排版和片头，自动按内容路由给 **HyperFrames / Remotion / OpenFilm** 渲染透明贴层，再严丝合缝回贴进同一个剪映工程。
- **踩过的坑写死成自动拦截**：不用靠提示词反复提醒 AI“别挡住人脸”“别把字烤死在图里”“别连讲十几秒没画面”——底座内置词级时间对齐、导出防崩校验、安全区与听觉遮蔽质检，问题在打开剪映前就会被拦住。

![CutLoom 工作流与剪映多轨原生工程示意](assets/readme/workflow-and-tracks.png)

---

## 怎么安装（发给 AI 一句话就行）

CutLoom 内置了完整的 AI Agent Skill，最省事的用法是直接把仓库链接发给 **Claude Code** 或 **Codex**：

```text
帮我安装这个剪辑 Skill：https://github.com/shangzz2004-glitch/CutLoom
```

也可以手动克隆并链接到你的 Agent 目录：

```bash
git clone https://github.com/shangzz2004-glitch/CutLoom.git
cd CutLoom
ln -s "$(pwd)/skills/editing-delivery" ~/.codex/skills/editing-delivery     # Codex
ln -s "$(pwd)/skills/editing-delivery" ~/.claude/skills/editing-delivery    # Claude Code
```

---

## 怎么用（直接说人话，不用先背命令）

装好 Skill 后，直接把你的口播素材和需求告诉 AI 即可：

| 你这样跟 AI 说 | CutLoom 会帮你做什么 |
| --- | --- |
| `给这个新账号定一套视觉风格，先出 3 版样稿让我挑` | 读取口播稿与原片关键帧，避开人物和平台按钮区域，生成 3 套离线可对比的样帧风格板；你拍板后自动固化成可复用的账号 Profile |
| `按竖屏口播模板帮我剪这条原片，输出可编辑的剪映草稿` | 完成词级精剪、气口保留、节奏拆句、原生字幕与模块化包装，经防崩与安全区校验后直接生成剪映工程 |
| `把这一段对比观点做成双栏图解卡，按词起音触发` | 调用内置图解母版，按精剪后的真实词级起音精准卡点，并生成可在浏览器里逐帧微调的离线预览页 |
| `帮我查一下这条成片方案有没有挡脸、干讲太久或伴奏盖人声` | 运行自动质检，逐项标出连续直视过长、阅读时长不足或音轨遮蔽的具体时间点 |

---

## 开箱自带的模块

### 1. 3 套通用起步模板（`profiles/`）
你不需要从零配参数，直接基于最接近的赛道复制改造即可：
- **`talking-head-vertical`**：9:16 紧凑竖屏口播（适配抖音 / 视频号 / 小红书，内置底部与右侧平台 UI 避让安全区）
- **`editorial-landscape`**：16:9 横屏深度口播 / 策展解说（适合 B 站 / YouTube，保留更从容的阅读余量与卡片布局）
- **`commercial-montage`**：商业混剪与宣传节奏模板

### 2. 18 类口播图解母版与离线 Studio

18 类口播图解母版包含 3 套 3D 立体空间信息图，支持 4 套美学皮肤。用玻璃架构栈讲清业务层级，用柱阵比较各阶段的产能，用核心罗盘拆解系统能力。

以下三张均由 CutLoom CLI 生成，全由纯代码渲染，图形层与剪映原生文字层彻底分离。离线 Studio 可以逐帧查看词级入场，调整弹簧、错峰与阅读时间。

<table>
  <tr><td colspan="2"><img src="assets/readme/template-iso-glass-stack.png" alt="四层业务架构的悬浮光学玻璃栈" width="100%"></td></tr>
  <tr>
    <td width="50%"><img src="assets/readme/template-spatial-pillars.png" alt="五个产能阶段与悬浮 KPI 卡片" width="100%"></td>
    <td width="50%"><img src="assets/readme/template-spatial-compass.png" alt="增长引擎与四个能力节点" width="100%"></td>
  </tr>
</table>

### 3. 交付前自动质检
- **草稿防崩拦截**：拦截时间戳错位、关键帧过密、素材引用缺失、透明贴层编码异常等剪映导出 99% 闪退雷区；
- **视听与版面质检**：检查连续直视镜头的句数、无包装空白段、卡片阅读余量与伴奏压人声问题；
- **零破坏边界**：原素材、历史草稿与剪映全局索引保持只读，所有编译产物先在独立暂存区验完再排他落盘。

---

### 从参考草稿复用参数

用 `harvest` 从参考草稿提取动画、转场、特效、文字样式、关键帧曲线与音频混合参数，用 `kb-query` 检索。创建 Profile 时可重复传入 `--reference-draft`，也可在规格中填写 `reference_drafts`。知识库默认随 Profile 保存，`--kb-dir` 可指定共享目录；批量收割失败会回滚。草稿质检会拦截音轨上连续小幅或过密的 `KFTypeVolume` 关键帧。

## 3 分钟本地环境体检

运行环境要求：**macOS 版剪映 Pro 11.x**、**Python 3.10+**、**Pillow**、**FFmpeg / FFprobe**。

```bash
PYTHONPATH=src python3 -B -m editing_kit.cli doctor --json
PYTHONPATH=src python3 -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json
```

两条命令都返回 `"ok": true` 即表示底座环境已就绪。

---

## 目录一览

| 目录 | 负责什么 |
| --- | --- |
| `SKILL.md` / `skills/editing-delivery/` | 给 Claude Code / Codex 使用的剪辑交付总控流程 |
| `aesthetics/` | 剪辑审美与节奏方法论（定调、内容取舍、气口、版式与负向拦截清单） |
| `profiles/` | 可复用的账号视觉配置、样式参数与安全区定义 |
| `src/editing_kit/` | 核心编译与质检引擎（初剪、声学校准、多引擎路由、剪映协议写入、图解母版与回归验收） |
| `engines/` | 外部渲染引擎适配器（HyperFrames / Remotion / OpenFilm） |
| `tests/` | 185+ 项离线自动化回归测试与防机密/路径便携性检查 |
| `docs/TECHNICAL.md` | 完整 CLI 命令、微秒协议、字体/缓存绑定、MotionSpec 与开发者指南 |

---

## 深入阅读与开源协议

- 完整命令参数、资产清单格式、外部引擎回贴规范与 10 分钟新增客户 Profile 教程，见 **[技术规格与协议文档（docs/TECHNICAL.md）](docs/TECHNICAL.md)**。
- [3D 图解设计规格（docs/3D_DESIGN_SPEC.md）](docs/3D_DESIGN_SPEC.md)
- 后续演进计划见 **[ROADMAP.md](ROADMAP.md)**。
- 本项目基于 **[MIT License](LICENSE)** 开源。
