# CutLoom

CutLoom 是面向商业口播的模块化 AI 剪辑交付底座，从词级或画面证据生成可回改的剪映 macOS 11.x 明文草稿。主镜头、原声、包装贴层和可改文字分轨保存。所有包装时码使用成片微秒，起点包含、终点排除。

## 试用者 3 分钟上手

准备 macOS 版剪映 Pro 11.x、Python 3.10+ 和 Pillow，并确认终端能运行 FFmpeg 与 FFprobe。解压后在终端进入 `CutLoom/`，用已安装 Pillow 的解释器运行两条命令。

```sh
PYTHONPATH=src python3 -B -m editing_kit.cli doctor --json
PYTHONPATH=src python3 -B -m editing_kit.cli plan-check tests/fixtures/plan-valid.json --json
```

两条命令返回 `"ok": true` 即完成体检。制作自己的草稿时，在 `plan.json` 旁的 `plan.assets.json` 中按角色绑定有权使用的字体。下面是可合入已有清单的字段，将文件名替换为本机字体。相对路径以清单目录为起点，可通过 `base_dir` 更改。

```json
{
  "fonts": {
    "subtitle": "~/Library/Fonts/Body.otf",
    "emphasis": "~/Library/Fonts/Title.ttf"
  },
  "effect_cache": "~/Movies/JianyingPro/User Data/Cache/effect"
}
```

也可设置 `EDITING_KIT_JIANYING_CACHE` 指向含资源 ID 子目录的 `effect` 目录，设置 `EDITING_KIT_FONT_DIR` 指向存放样式同名字体文件的目录。清单中的角色绑定和 `effect_cache` 优先。商业混剪样式会在字体目录、所选剪映缓存中依次查找默认字体。字体与缓存路径均支持 `~` 和 `$变量名`。

运行核心回归可用 `python3 -B -m unittest discover -s tests/unit -v`。如需历史双跑对照，将 `EDITING_KIT_LEGACY_SKILLS_DIR` 指向含 `talking-head-ai-editing/`、`editorial-ai-editing/` 和 `montage-ai-editing/` 的本地历史脚本目录。

## 目录与职责

| 层 | 目录 | 用途 |
| --- | --- | --- |
| 交付流程 | `skills/editing-delivery/`、`aesthetics/` | 剪口审定、句组判断、风格与交付检查 |
| 客户配置 | `profiles/<客户>/` | 客户 Profile、已定稿样式、案例与引擎白名单 |
| 编译与验收 | `src/editing_kit/` | 方案契约、初剪、路由、剪映写入和媒体验收 |
| 外部引擎 | `engines/{hyperframes,remotion,openfilm}/` | 各引擎的适配器入口、制作约定与许可说明 |

[通用剪辑审美母版](aesthetics/README.md)按五步决策链索引全套文档。新方案先填顶层可选字段 `editorial_tone`：emotion、density、pacing 和 rationale 分别记录情绪、密度、节奏及依据，可附 emphasis_budget_ratio（0–1）。旧方案可省略整个字段。

- 审稿定调：[气质与预算](aesthetics/tone-and-budget.md)、[内容取舍](aesthetics/content-triage.md)、[气口与视听节奏](aesthetics/pacing-and-breathing.md)。
- 落版试样：[风格设计](aesthetics/style-design.md)、[句间关系](aesthetics/discourse-to-layout.md)、[构图与文字体量](aesthetics/composition-and-scale.md)。
- 交付与复盘：[双层拦截清单](aesthetics/negative-rules.md)、[审片对照与品味蒸馏](aesthetics/taste-calibration.md)。

## 安装与 CLI

使用 Python 3.10 以上、Pillow、FFmpeg 和 FFprobe。在已具备项目依赖的环境中，进入仓库即可运行 `PYTHONPATH=src python -B -m editing_kit.cli doctor --json`。要安装命令行入口，可在已有构建后端和 Pillow 的虚拟环境中执行：

```sh
python -m pip install --no-index --no-build-isolation --no-deps .
editing-kit doctor --json
editing-kit align-audio --audio voice.wav --transcript rough_cut_transcript.json --fps 25 --out aligned_transcript.json --json
editing-kit plan-check tests/fixtures/plan-valid.json --json
```

`doctor.engines` 展示实际版本命令结果；native 的版本来自内置剪映草稿协议。doctor 仅确认本机外部 CLI 及版本。可改文字是否已烘焙进渲染件，仍需抽帧做视觉审看。新渲染按 Profile 白名单与本机探测选择引擎。已有渲染件支持异机交付，回贴时在本机重新解码验证。

主轨缓推拉用 `editing_kit.jianying.keyframes.make_slow_camera_drift_keyframes`，直接传 `duration_us=seg["target_timerange"]["duration"]` 可精确落到片尾。静态景别用 `editing_kit.jianying.apply_camera_framing(seg, scale=1.20)`；人物右移、左侧排字用同模块的 `apply_camera_framing(seg, **make_side_shift_framing(side="right"))`。

将方案保存为 `plan.json`，资产清单保存为同目录的 `plan.assets.json`。清单按 `source_id` 绑定原片，并提供字体、音轨和官方动画缓存。导演模式使用 `plan_fingerprint(plan, assets)` 计算确认指纹；导演确认后把该值写入清单的 `approved_plan_sha256`。CLI 退出码 0 表示通过，1 表示错误，3 表示等待导演确认。[清单字段与原生协议](src/editing_kit/jianying/protocols/macos-11x/protocol-dictionary.md)

```sh
editing-kit plan-check plan.json --json
editing-kit build plan.json --policy profile --out ./新草稿 --dry-run --json
editing-kit build plan.json --policy profile --out ./新草稿 --json
editing-kit verify ./新草稿 --policy profile --json
```

声学校准读取同一时间轴的音频和含 `segments[].words[]` 的秒级词稿。输出保留 ASR 时码，词的 `start/end` 为包络边界，句段的 `start/end` 为上屏帧时间。静音和邻隙候选在 `review_word_ids` 留档。

使用 `build --policy profile` 和 `verify --policy profile` 启用客户配置中的恢复、字号与动效余量要求。横屏深度口播贴层默认预留 3.0 秒，验收下限为 2.0 秒。原有 `strict` 入口继续验收零余量旧项目。

## 外部贴层如何回贴

1. 包装节点的 `engine` 可显式指定，或填 `auto`。常规文字、原生入出场、推近与淡化优先 native，`fine_typography` 和 `measured_flower` 优先 HyperFrames，`chart`、`connector` 和 `complex_card` 优先 Remotion，`mg_intro` 和 `concept_film` 优先 OpenFilm。画面需叠在人像上时填写 `over_person: true` 或人物保护区。
2. 按成片画布和 fps 编写局部工程，分别将起止时刻就近量化为全局帧，两者之差填入 `frame_count`。源码只绘制图形。可改文字写入 `text_slots` 的 `slot_id`、`text`，由原生文字轨承载。具体 JSON 字段见 [MotionSpec 与 RenderResult](src/editing_kit/schemas/motion_spec.schema.json)。
3. 用适配器渲染到新目录。将 Spec 和完整结果放入资产清单的 `motion["0"]`，其中 `"0"` 是包装数组下标。每个槽的位置、字号、动画及测量数据可通过 `slot_styles[slot_id]` 覆盖该包装节点的文字样式。源码入口、渲染件和原始工程随项目归档。

```python
from pathlib import Path
from editing_kit.editorial.validation import load_json
from editing_kit.motion.router import ADAPTERS

spec = load_json("chart.spec.json")
adapter = ADAPTERS[spec["engine"]]
result = adapter.render(spec, Path("renders/chart"))
assets = load_json("plan.assets.json")
assets.setdefault("motion", {})["0"] = {
    "spec": spec, "result": result,
    "slot_styles": {"caption": {"px": 48, "y": -0.5}},
}
import json
Path("plan.assets.json").write_text(json.dumps(assets, ensure_ascii=False, indent=2))
```

编译和严格验收会核对实际帧数、尺寸与帧率，在纯黑底和纯白底上逐帧合成整段贴层，记录 alpha 极值与底色差。透明贴层按无声 SDR ProRes 4444 独立入轨。没有可验证透明路线的叠加节点返回 `unresolved` 并停止安装。帧检查保存在草稿的 `draft_meta_info.json → editing_kit.motion`。视觉判断、实际听审与剪映重开验收由交付人员分别记录。

## 10 分钟新增客户 Profile

1. **前 2 分钟**　从画幅和工作方式最接近的已有 Profile 复制整目录到新客户 ID，例如 `profiles/demo-client/`。在 `profile.json` 中把 `profile_id` 改为目录名。
2. **第 3–6 分钟**　复制客户样式 JSON 和说明，统一文件名、样式内的 `id` 与 Profile 的 `client_style`。沿用匹配的字号标定策略，按已确认样板填写画幅、字体、颜色、字号与安全区。将参考案例记录到 `cases/`。
3. **第 7–8 分钟**　设置 `allowed_engines`、音频约定和 `project_override_fields`。在资产清单中绑定该客户有权使用的本地字体与动画资源。
4. **最后 2 分钟**　从源码目录运行下列检查。将现有小样方案的 `profile` 改为新 ID，再用上面的 `build --policy profile --dry-run` 完成样片验收。安装版通过重新安装本地包带入新配置。

```sh
PYTHONPATH=src python -B -c 'from editing_kit.editorial.profiles import load_profile; print(load_profile("demo-client")["client_style"])'
```


## 按内容设计新风格

新账号、新客户或需要换视觉方向时，从口播稿和关键帧提取证据，按[风格设计指南](aesthetics/style-design.md)填写 2–3 套候选，用同一画面和文案审样。以下示例从仓库根目录运行：

```sh
editing-kit style-preview tests/fixtures/style-candidates-sample.json --out 样帧 --json
# 审看 样帧/style-board.html，拍板后在 selected.json 记录选择
editing-kit profile-init selected.json --out-dir profiles --json
editing-kit profile-check tea-class --json
```

示例 selected.json 内容为 `{"candidates_file":"tests/fixtures/style-candidates-sample.json","candidate_id":"field-notes","profile_id":"tea-class"}`。候选文件路径相对于 selected.json。预览可加 `--frame 原片.mp4 --time 1.5` 或 `--frame 关键帧.jpg`。成功返回 0，数据校验失败返回 1；重做样帧用新目录。通过校验后在 EditPlan 的 profile 填入新 ID，进入收证据。

## 口播图解母版与词级调试

`template-list` 列出 15 类母版，包括概念、双栏对照、并列累积、步骤连线、前提与结论、数值和结构标注。`--json` 同时列出必填项、字段类型与条目上限。Studio 接受内置 Profile ID、Profile 目录或 JSON 文件。省略 `--props` 时使用示例文案。

```sh
editing-kit template-list --json
editing-kit template-studio parallel_stack --profile talking-head-vertical --out review/film.html
editing-kit template-studio premise_conclusion --profile editorial-landscape --props props.json --cues cues.json --out review-cues/film.html
editing-kit template-regress --profile all --template all --out review-regress --json
```

例如，前提与结论的 `props.json` 为 `{"premise":"剪口改变了时间","conclusion":"按成片时间绑定"}`。下面的 `cues.json` 把两个文字槽分别绑定到词的起音。窗口与 `start_us/end_us` 使用精剪后时间线的整数微秒，也可用 `start/end` 输入秒。全稿词下标从 0 开始，关键词在窗口内按完整词精确匹配，出现次数从 1 开始。

```json
{
  "fps": 25, "clip_start_us": 1000000, "clip_end_us": 6000000,
  "words": [
    {"word": "剪口", "start_us": 1200000, "end_us": 1420000},
    {"word": "成片", "start": 2.4, "end": 2.62}
  ],
  "bindings": [
    {"element_id": "premise", "word_index": 0},
    {"element_id": "conclusion", "anchor_word": "成片", "occurrence": 1}
  ]
}
```

首个未绑定元素默认从第 0 帧开始，其余未绑定元素跟随前项错峰。绑定起音取第一个不早于起音的本地帧。退暗与入场结束后须留足 Profile 的稳定阅读时间，再开始出场。默认预览按 30 fps 生成示例节奏。实际词稿的窗口由调用方提供。

直接打开生成的 HTML 可调整弹簧、错峰、文案和安全区。`?render=1` 或调用 `window.film.frame(seconds)`、`seek(seconds)`、`renderFrame(frame)` 可获得透明背景的干净画面。字号、换行和卡片高度在导出前确定，最小字号仍溢出会返回字段路径。字体使用本机已装字形，交付时核对目标机的字体替换。SVG 中每个可改槽使用 `data-slot-id`，图形与文字分别使用 `data-layer="graphics"` 与 `data-layer="text"`。装配原生槽时，图形渲染副本可用 CSS 隐藏文字层，配套的完整槽文案见 `text_slots`。

Python 可从 `editing_kit.templates` 调用 `remotion_props(template_id, props, profile, cues=None)`。返回值可直接 JSON 序列化作 Remotion 的 `inputProps`，包含画幅、fps、`durationInFrames`、像素几何、槽、逐元素帧表和 Motion Tokens。弹簧工具位于 `editing_kit.motion.tokens`，`spring_javascript()` 返回可内联的同曲线函数。旧 Profile 省略 `motion_tokens` 时使用内置默认值。

`template-regress` 在离线环境执行三套示例配置 × 15 类母版 × 三组极端文案的 135 项检查。可单独指定一个账号或母版。带 `--out` 会写入逐例 HTML、可点击的 `index.html` 和 `regression-report.json`。通过返回 0，校验或写入失败返回 1，重复验收请使用新的输出路径。
