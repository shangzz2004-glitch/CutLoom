# CutLoom

[中文](../README.md) | [English](../README_EN.md)

**面向商业口播批量交付的开放式 AI 剪辑底座。**

把团队验证过的视觉规范、包装模块和审片经验沉淀成可复用配置，按内容调度多引擎生产，最终输出**结构干净、图形与可改文字分轨的剪映（macOS 11.x）原生工程文件**，供剪辑师打开微调与交付。

---

## 为什么做 CutLoom

市面上大多数 AI 剪辑工具面向个人内容创作，强调开放与自由发挥，往往直接吐出一个无法修改的成片 MP4。但真实的企业口播、知识 IP 和代运营矩阵交付面临完全不同的需求：

- **市场要的是模板化与模块化**：一旦某套字体、版式、安全区和节奏跑通，后续核心工作是按同一套标准稳定复刻，换人接手也不走样。
- **细微改稿交给鼠标更省时间**：面对挪动一行字、放宽两帧气口这类小改动，让 AI 反复理解、找代码再重跑可能要五分钟，打开原生工程动两下鼠标两分钟就能改完。
- **主流可编辑工程的真实体验**：目前多数支持可编辑工程的开源剪辑器，整体剪辑体验仍远不如剪映顺手。既然最后 10% 的微调终究要交给剪辑师，直接落盘为原生可编辑工程最务实。
- **裸喂工程给 AI 难以稳定接单**：剪辑工程 JSON 动辄几万行，靠大模型直接裸改极易触发导出闪退、词音错位、字多爆版挡脸以及提示词失忆。CutLoom 把 80% 容错率为零的机械活交给确定性代码和离线质检，只让 AI 做它最擅长的语义判断。

---

## 核心机制：一套需要“校准养成”的生产底座

CutLoom 属于**配置与反馈驱动型底座（Profile-driven & Calibrated）**，不主打“上传素材一键盲盒出片”。正确的落地方式分三步：

1. **定规矩（建 Profile 档案）**：针对新账号或新客户，先用 `style-preview` 在原片关键帧上叠出 2–3 套风格样帧拍板，把画幅、字体、安全区、动效手感和引擎白名单固化成独立 `Profile`。
2. **跑产线（批量出工程）**：新素材进来后，底座按词级时间轴完成初剪、声学校准、按内容路由动效引擎、离线质检（`qa-check`）与透明通道校验，输出完成度 80%–90% 的原生工程草稿（图形归独立渲染轨，可改文字全部留在原生文字槽）。
3. **喂反馈（越用越稳）**：每次审片被打回的问题不靠嘴提醒，能机械判断的沉淀进检查脚本，审美偏好记进对应 Profile 的 `cases/` 案例库。跑得越多，这套底座越贴合团队的交付标准。

---

## 三层架构

```mermaid
flowchart TB
    A["上层：统一方案与规范<br/>Profile 账号配置 + EditPlan 词级时间轴与包装计划 + 审美母版"]
    B["中层：按内容自动路由（select-framework）<br/>Native 常规字幕与动效 | HyperFrames 精细排版 | Remotion 数据图解 | OpenFilm 代码片头"]
    C["下层：离线质检与原生落盘<br/>词级起音绑定 + 162 项极端文案回归 + qa-check + 透明通道核验 → 剪映原生分轨草稿"]
    A --> B --> C
```

### 目录与职责

| 层 | 目录 | 用途 |
| --- | --- | --- |
| 交付流程 | `skills/editing-delivery/`、`aesthetics/` | 剪口审定、句组判断、风格与交付检查 |
| 账号配置 | `profiles/<profile_id>/` | 内置 3 套通用脱敏示例（`talking-head-vertical`、`editorial-landscape`、`commercial-montage`） |
| 编译与验收 | `src/editing_kit/` | 方案契约、初剪、声学校准、框架路由、剪映写入与媒体验收 |
| 外部引擎 | `engines/{hyperframes,remotion,openfilm}/` | 各引擎适配器入口、制作约定与许可说明 |

[通用剪辑审美母版](../aesthetics/README.md)按五步决策链索引全套文档：
- 审稿定调：[气质与预算](../aesthetics/tone-and-budget.md)、[内容取舍](../aesthetics/content-triage.md)、[气口与视听节奏](../aesthetics/pacing-and-breathing.md)
- 落版试样：[风格设计](../aesthetics/style-design.md)、[句间关系](../aesthetics/discourse-to-layout.md)、[构图与文字体量](../aesthetics/composition-and-scale.md)
- 交付与复盘：[双层拦截清单](../aesthetics/negative-rules.md)、[审片对照与品味蒸馏](../aesthetics/taste-calibration.md)

---

## 3 分钟快速体检（Quick Start）

准备 **macOS 版剪映 Pro 11.x**、**Python 3.10+**、**Pillow**，并确认终端能运行 **FFmpeg** 与 **FFprobe**。

```sh
git clone https://github.com/shangzz2004-glitch/CutLoom.git
cd CutLoom

# 1. 环境与引擎体检
PYTHONPATH=src python3 -B -m editing_kit.cli doctor --json

# 2. 方案契约校验
PYTHONPATH=src python3 -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json

# 3. 运行核心单元测试
python3 -B -m unittest discover -s tests/unit -v
```

两条 CLI 命令返回 `"ok": true` 即完成体检。如需安装命令行入口 `editing-kit`：

```sh
python3 -m pip install --no-index --no-build-isolation --no-deps .
```

### 绑定本机字体与资源缓存

制作自己的草稿时，在 `plan.json` 同目录的 `plan.assets.json` 中按角色绑定有权使用的本机字体（相对路径以清单目录为起点，可通过 `base_dir` 更改，支持 `~` 与 `$变量名`）：

```json
{
  "fonts": {
    "subtitle": "~/Library/Fonts/Body.otf",
    "emphasis": "~/Library/Fonts/Title.ttf"
  },
  "effect_cache": "~/Movies/JianyingPro/User Data/Cache/effect"
}
```

也可通过环境变量 `EDITING_KIT_FONT_DIR` 和 `EDITING_KIT_JIANYING_CACHE` 统一指定目录；清单内配置优先级更高。

---

## 核心工作流命令

```sh
# 1. 声学校准（结合人声 WAV 与词级转写对齐起音帧）
editing-kit align-audio --audio voice.wav --transcript rough_cut_transcript.json --fps 25 --out aligned_transcript.json --json

# 2. 按内容与 Profile 自动选择动效引擎
editing-kit select-framework --plan plan.json

# 3. 离线质检（连续无包装过长、静止超标、伴奏盖人声）
editing-kit qa-check --plan plan.json --voice voice.wav --bg bg.wav --json

# 4. 预演编译与正式排他落盘（永远写新目录，不覆盖原稿）
editing-kit build plan.json --policy profile --out ./output-draft --dry-run --json
editing-kit build plan.json --policy profile --out ./output-draft --json

# 5. 复验已生成草稿
editing-kit verify ./output-draft --policy profile --json
```

> CLI 退出码约定：`0` 通过，`1` 校验或执行错误，`3` 等待导演确认。导演模式下，使用 `plan_fingerprint(plan, assets)` 计算确认指纹并写入清单 `approved_plan_sha256`。完整字段见 [原生协议字典](../src/editing_kit/jianying/protocols/macos-11x/protocol-dictionary.md)。

---

## 按内容设计新风格与新增 Profile

### 方式一：基于原片关键帧试样（推荐）

新账号或新客户进场时，按[风格设计指南](../aesthetics/style-design.md)填写 2–3 套候选，在原片画面上出样帧审定后一键生成 Profile：

```sh
editing-kit style-preview tests/fixtures/style-candidates-sample.json --out preview-samples --json
# 打开 preview-samples/style-board.html 审样拍板，在 selected.json 记录选择
editing-kit profile-init selected.json --out-dir profiles --json
editing-kit profile-check tea-class --json
```

`selected.json` 示例：`{"candidates_file":"tests/fixtures/style-candidates-sample.json","candidate_id":"field-notes","profile_id":"tea-class"}`。预览可附加 `--frame source.mp4 --time 1.5` 或 `--frame keyframe.jpg`。

### 方式二：10 分钟复制定制新 Profile

1. 从画幅最接近的内置目录复制整套配置（如 `profiles/talking-head-vertical/` → `profiles/demo-client/`），修改 `profile.json` 中的 `profile_id`。
2. 复制并修改 `styles/` 下的样式 JSON 与说明，统一 `client_style` 字段，按样板填写字体、配色、字号与安全区，并将参考案例记入 `cases/`。
3. 配置 `allowed_engines`、音频约定与 `project_override_fields`，在资产清单中绑定本机合法字体。
4. 运行检查验证加载正常：

```sh
PYTHONPATH=src python3 -B -c 'from editing_kit.editorial.profiles import load_profile; print(load_profile("demo-client")["client_style"])'
```

---

## 口播图解母版与词级调试

内置 **18 类口播与片头图解母版**（概念卡、双栏对照、并列累积、步骤连线、前提退暗→结论突出、定量数值、结构标注、时间轴演进、金句聚焦、四象限矩阵、避坑判定清单、全屏章节转场、证据摘录卡、动态重点词大字卡、结论行动卡，以及玻璃架构栈、光影柱阵和核心罗盘三套 3D 空间信息图解），均自带防字多爆版、反 PPT 呼吸相机与安全区保护。

```sh
editing-kit template-list --json
editing-kit template-studio parallel_stack --profile talking-head-vertical --out review/film.html
editing-kit template-studio premise_conclusion --profile editorial-landscape --props props.json --cues cues.json --out review-cues/film.html
editing-kit template-studio iso_glass_stack --profile editorial-landscape --theme cinema-enterprise --out glass/film.html
editing-kit template-regress --profile all --template all --out review-regress --json
```

四套皮肤可用 `--theme`、Studio 主题菜单或 URL 的 `theme` 参数选择。默认 `cinema-enterprise` 使用冰蓝暗色玻璃。其余为 `editorial-terracotta`、`poster-impeccable`、`bento-modern`，另有 `classic` 兼容外观。空间母版沿用定案材质与相机，皮肤作用于排印和标注。

| 空间母版 | 输入 |
| --- | --- |
| `iso_glass_stack` | `layers` 从底到顶排列 3–5 层，每层含 `number`、`title`、`description`。 |
| `spatial_metric_pillars` | `pillars` 含 3–7 组 `label` 与正数 `value`，恰好一组设置 `highlight: true`。可设 `unit`。左侧 `kpi` 含 `label`、`value` 与两组 `secondary` 标签值。 |
| `spatial_hub_compass` | `core` 指定中心名。`nodes` 按左后、右后、右前、左前排列 4 个节点，每个含 `number`、`title`、`description`。 |

三套母版均使用 `kicker`、`title` 和 `subtitle`。省略 `--props` 会采用[内置示例](../src/editing_kit/templates/cases.py)。空间舞台按 1920×1080 设计，其他画幅等比居中。完整材质与投影参数见[3D 图解设计规格](3D_DESIGN_SPEC.md)。

- **按词起音绑定**：在 `cues.json` 中使用精剪后时间轴的微秒（`start_us`/`end_us`）或秒（`start`/`end`）将图解元素精确绑定到词下标或关键词出现次数。
- **浏览器实时调试**：直接打开生成的 `film.html` 可逐帧拖拽、切换抖音/小红书安全区遮挡层、调整弹簧手感与极端文案；加 `?render=1` 或调用 `window.film.frame(seconds)` 可输出无控件干净帧。空间母版保留电影背景板。加 `&view=graphics` 可仅渲图形，`&view=text` 可单看文字。
- **图形与文字分离**：SVG 中图形与文字分属 `data-layer="graphics"` 与 `data-layer="text"`，回贴原生工程时图形独立渲染、文字进入剪映原生可改槽。
- **离线批量回归**：`template-regress` 自动执行 3 套示例配置 × 18 类母版 × 3 组极端文案的 **162 项检查**，其中 3D 回归使用本地 Node.js 执行相机投影并检查图形层与文字边界。命令输出可点击总览页 `index.html` 与 `regression-report.json`。

Python 可直接调用 `editing_kit.templates.remotion_props(template_id, props, profile, cues=None)` 输出可 JSON 序列化的 Remotion `inputProps`。

---

## 外部贴层回贴机制

所有包装时码统一使用**成片微秒（起点包含、终点排除）**。

1. 包装节点 `engine` 支持显式指定或填 `auto`：常规字幕与基础动效优先 `native`，精细排版优先 `HyperFrames`，图表连线与复杂卡片优先 `Remotion`，纯代码 MG 片头优先 `OpenFilm`。叠在人像上时标记 `over_person: true` 或配置人物保护区。
2. 局部工程源码只绘制图形，可改文字写入 `text_slots`，字段定义见 [motion_spec.schema.json](../src/editing_kit/schemas/motion_spec.schema.json)。
3. 适配器渲染完成后，将 `spec`、`result` 和逐槽样式 `slot_styles` 写入资产清单的 `motion["<下标>"]`。编译与严格验收会逐帧在纯黑/纯白底合成检验透明通道（无声 SDR ProRes 4444），未通过透明验证即返回 `unresolved` 并停止安装。

```python
import json
from pathlib import Path
from editing_kit.editorial.validation import load_json
from editing_kit.motion.router import ADAPTERS

spec = load_json("chart.spec.json")
result = ADAPTERS[spec["engine"]].render(spec, Path("renders/chart"))
assets = load_json("plan.assets.json")
assets.setdefault("motion", {})["0"] = {
    "spec": spec,
    "result": result,
    "slot_styles": {"caption": {"px": 48, "y": -0.5}},
}
Path("plan.assets.json").write_text(json.dumps(assets, ensure_ascii=False, indent=2))
```

主轨常用镜头工具：缓推拉使用 `editing_kit.jianying.keyframes.make_slow_camera_drift_keyframes`，静态景别与人物侧移留白使用 `editing_kit.jianying.apply_camera_framing` 与 `make_side_shift_framing`。

---

## 适用边界与合规声明

**适合场景：**
- 有稳定更新频率的企业口播、知识 IP、机构矩阵号批量交付；
- 希望把剪辑 SOP、视觉规范和质检经验工程化沉淀的剪辑团队或开发者。

**不适合场景：**
- 强剧情、电影感艺术创作，或期待零门槛点鼠标直接出片的普通小白软件用户。

**合规与免责说明：**
- 本仓库仅基于 **macOS 剪映 Pro 11.x 明文草稿格式**做本地读写与结构校验，不包含任何客户端反编译、加密破解、进程注入或绕过付费会员限制的代码。
- 本仓库**不打包、不分发**任何第三方版权字体、剪映官方缓存特效或受版权保护的音视频素材；所有字体与资源均须由使用者在本机合法授权提供。
- 生产环境建议锁定剪映稳定版本并关闭自动更新；上游 `EditPlan` 时间轴与协议层已解耦，后续可扩展至 FCPXML / OpenTimelineIO 等开放工业标准导出。
- 外部可选引擎（如 **Remotion**）均有各自独立许可协议，商业团队使用前请自行核对其官方商用授权条款。

---

## 致谢与依赖（Credits）

CutLoom 的工程实现与设计思路依赖或受益于以下优秀的开源工具与社区生态：

- [FFmpeg / FFprobe](https://ffmpeg.org/)：音视频编解码、声学分析与透明通道抽帧校验
- [Pillow](https://python-pillow.org/)：样帧叠加预览与图像像素级核验
- [Remotion](https://www.remotion.dev/)：可选参数化图表与复杂动效渲染引擎
- [OpenFilm](https://github.com/) / [HyperFrames](https://github.com/)：可选网页化动效与精细排版渲染路线

## 开源协议

本项目基于 [MIT License](../LICENSE) 开源。
