# 剪映 Pro · macOS 11.x 协议字典

以下路径从当前时间线根对象读取。复合工程先进入 `materials.drafts[i].draft`。动画容器可能位于子时间线。三个基准 JSON 均保留原来的 `platform.app_version="5.9.0"` 和 `new_version="110.0.0"`。11.x 兼容证据来自旧工程、手改样本和脚本验证。模板头沿用原值。

## 字体与可编辑文字

下表的 `text` 指 `materials.texts[i]`，`rich = json.loads(text["content"])`。回写时将 rich 序列化为 JSON 字符串。基础字体和第一 run 同时持久化，后续 run 各自存字体。交付工程内字体文件须具备相应授权。

|业务效果|JSON 路径|单位与值域|实测版本或证据范围|最小代码样例|
|---|---|---|---|---|
|同一字体在重开后可定位|text.font_path、rich.styles[i].font.path；模板若含 fonts[]，同步 path|最终工程内可读字体路径；按成稿验证字形覆盖|横屏深度口播与混剪 bundle_font| `text["font_path"] = rich["styles"][0]["font"]["path"] = bundled` |
|竖屏口播字宽与基线|rich.styles[i].size、text.font_size、segment.clip.transform|CSS px 经短边比例换算；基线与字形宽度用加载后的真实字体测量|竖屏口播 1080×1920/30fps，字体测量与原生写入| `size = css_px / min(width,height) * 144` |
|横屏深度口播可见字高|rich.styles[i].size、text.font_size|可见字高 px → 字体 em → 剪映 size；横屏参考字形比 .912|横屏深度口播字号标定、字号对齐测试| `size = visible_px_to_em(px, font_path) / (11.5 / .912)` |
|混剪双画幅字号与左缘|rich.styles[i].size、segment.clip.transform.x|竖屏基准 5.04、横屏 11.5 px/单位；允许样式显式标定。真实进宽换算半画布坐标|商业混剪双画幅标定| `size = px / (5.04 if W < H else 11.5)`；`x = (left_px + measured_width/2 - W/2)/(W/2)` |
|单句多种字重、大小、填色|rich.styles[i].range / size / fill；text.alignment|UTF-16 code unit 半开区间，顺次覆盖全文；对齐 0 左 / 1 中 / 2 右|横屏深度口播、混剪富文本写入器；竖屏口播旧实现对非 BMP 存在偏移| `end = start + len(run.encode("utf-16-le")) // 2`；`style["range"] = [start,end]` |

例如“甲😀乙”按三个 run 划分为 `[0,1]`、`[1,3]`、`[3,4]`。迁移竖屏口播写入器时应覆盖表情和扩展汉字。字号换算保留三条路径，人物保护区以最终画布上的实际字形和全程运动范围核对。

## 原生动效、轨道与声音

以下示例使用 `from editing_kit.jianying import native, keyframes`，其中 `seg` 指当前轨道片段。辅助函数接收秒和项目 fps，落盘为整数微秒。区间统一为左闭右开。

|业务效果|JSON 路径|单位与值域|实测版本或证据范围|最小代码样例|
|---|---|---|---|---|
|文字入场、出场及同段组合|materials.material_animations[].type / animations[]，seg.extra_material_refs[]|容器 sticker_animation，子项 type 为 in/out，start=0；duration 为帧对齐微秒。出场示例为 500000 µs，同一容器可含入和出|剪映 11.x 子草稿，横屏深度口播原生动画构造器| `a = native.make_native_animation_material("reveal_up", .2, "fade_out", .2, seg_dur_sec=2, fps=25, stage_dir=stage, final_draft_dir=final)`；`materials["material_animations"].append(a)`；`seg["extra_material_refs"].append(a["id"])` |
|动画资源随草稿重开|animations[].path、resource_id、id、third_resource_id|最终 effects/预设/payload 目录；保留原资源 ID；源目录包含 config.json 和 content.json，完整复制子树，冲突比文件哈希|横屏深度口播、混剪 bundle_native_anim；渐隐 ID 6724919382104871427| `path = native.bundle_native_anim("fade_out", stage, final)` |
|位置与镜头等比推近|seg.common_keyframes[].property_type / keyframe_list[]|KFTypePositionX/Y 为半画布归一化偏移；KFTypeScaleX/Y 为比例，1 为原尺寸；每点 values=[v]，time_offset 为段内 µs，按帧对齐且严格递增。所有 common_keyframes 只写稀疏端点，由剪映原生插值，禁止逐帧采样|11.x 横屏协议参考、竖屏口播人物推近脚本| `seg["common_keyframes"] = keyframes.make_camera_zoom_keyframes(6, start=1, end=5, zoom=1.2, x=.08, fps=25)` |
|句中退暗|同上，property_type=KFTypeGlobalAlpha|透明度 0–1；仅写段首、过渡开始、过渡结束和段尾|退暗关键帧验收| `seg["common_keyframes"] = keyframes.make_mid_dim_keyframes(3, 1.2, dim_alpha=.45, fps=25)` |
|音乐闪避或音量包络|音频 seg.clip=null、volume、common_keyframes 中 KFTypeVolume|values=[线性增益]；0 为静音，1 为原增益；time_offset 为段内 µs|音轨写入与结构校验；11.x 两点以上 GUI 明文样本待实证| `seg["common_keyframes"] = keyframes.make_audio_volume_keyframes(2, [(0,1),(2,.4)], fps=25)` |
|同时出现的文字分轨|tracks[].segments、seg.target_timerange、seg.render_index|同轨无重叠，前段末端等于后段起点可复用；并行段另开轨。备用字幕轨 attribute=1 且 seg.visible=false|横屏深度口播与混剪 pack_non_overlapping_tracks| `draft["tracks"].extend(native.pack_non_overlapping_tracks(segments, base_render_index=17))` |
|音乐原生淡入/淡出|materials.audio_fades[].fade_in_duration / fade_out_duration，seg.extra_material_refs[]|微秒；11.2.0 有单向出场 500000；11.1.0 两方向 9733333 / 3200000|剪映 11.2.0 和 11.1.0 明文草稿| `fade=native.make_audio_fade_material(0,.5,fps=30)`；`materials["audio_fades"].append(fade)`；`seg=native.make_audio_segment(m,0,2,fade=fade,fps=30)` |

包络和原生淡化同时作用会重复衰减。仅在有对应原生明文证据时写入曲线字段。已记录的速度素材为 `materials.speeds[]` 中的 `mode=0`、标量 `speed`、`curve_speed=null`。**11.x 的 mode=1 曲线变速待实证，禁止直写。** 仅有的两个明文样本来自 10.9.0-beta5、10.7.7-beta1。

## 四条导出防崩铁律

|业务效果|JSON / 文件路径|单位与值域|实测版本或证据范围|最小代码样例|
|---|---|---|---|---|
|每镜独立视觉素材|视频轨段 material_id → materials.videos[].id|UUID 一段一个；允许复用物理路径和 local_material_id|三套 macOS 交付脚本与共享故障回归| `mid=str(uuid.uuid4()).upper()`；`videos.append(dict(material,id=mid,material_id=mid))`；`seg["material_id"]=mid` |
|生成可导出的兼容流|materials.videos[].path 对应的实体视频|8-bit H.264、yuv420p、兼容 profile、旋转归零、BT.709/tv、短 GOP、MP4 faststart；保持显示尺寸、帧率和帧数，时长差小于 20ms|三套媒体回归；横屏深度口播增加逐包 PTS、HDR 与物理静音检查| `info=normalize_video(src,dst,require_silent=True)` |
|源与成片时长零漂移|seg.source_timerange / target_timerange，material.duration|正整数 µs。原速两段 duration 完全相等；定速为 round(target_duration × speed)；源起点加时长不超过素材长度|三套共享 1 µs 故障与源越界回归| `src["duration"]=round(target["duration"]*speed)` |
|独立组装、排他安装|staging/.locked、Timelines/、draft_info.json、draft_content.json；meta 中记录最终目录|新目录组装；两个工程入口与待验数据一致，draft_meta_info.json 可解析，含匹配的草稿 ID 与时长、有效名称及素材清单。锁、残留、加密入口或目标已存在均中止；保持全局草稿索引只读|三套交付与故障回归，macOS 排他 rename| `assert_new_stage(stage)` → 写入 → `require_export_safe(stage,draft,final_draft_dir=final)` → `rename_exclusive(stage,final)` |

本包的媒体入口位于 `editing_kit.media.safety`。默认 `STRICT` 逐包检查 PTS、拒绝 VFR/HDR、临时转码并硬链接发布。兼容竖屏口播与混剪的 `LEGACY` 保留其源片接纳策略并使用排他重命名。STRICT 收到缺少包级 PTS 结果的元数据时重新探测实体文件。两套策略均在 require_export_safe 中检查交付流、源区间、媒体库路径、视频/图片/音频路径、字体路径及动画 payload。指定最终目录时，持久化的绝对资源路径必须位于最终目录下；验收将其映射到 staging 读取实体文件。相对路径从草稿根目录解析。发布前逐级检查路径和整个交付目录中的符号链接：相对链接须在草稿内解析；绝对链接须指向最终目录内可映射的实体。指向 staging 的绝对路径或链接、越界、断链及循环均拒绝发布。动画目录必须含 config.json、content.json，树内拒绝符号链接。`require_silent=True` 核对物理音轨数量。`transcode_incompatible=False` 将不兼容流报告为错误并保留原片。

### 仓库内对应实现

字号换算见 `editing_kit.jianying.typography`，轨道与资源装配见 `editing_kit.jianying.writer`。导出兼容性检查见 `editing_kit.media.safety` 和 `tests/unit/test_export_safety.py`。

## Phase 2 编译与验收入口

`editing-kit build plan.json --out /path/to/NewDraft` 从同目录的 `plan.assets.json` 读取资产。相对路径从清单所在目录起算。输出的父目录须存在。`--dry-run` 会实际编译并执行验收，临时目录随命令退出清理。方案、素材、目标冲突或验收失败返回 1，导演确认缺失返回 3，通过返回 0。导演确认覆盖规范化方案、实际资产清单、本地媒体与字体及所用动画文件的 SHA-256，以及生效的 Profile/Style。请审阅后将提示的联合指纹填入清单的 `approved_plan_sha256`。自动模式直接进入编译。

资产清单的最小结构如下。示例中的源 ID 须与方案的 `decisions[].source_id` 一致。

```json
{
  "sources": {"A": {"path": "media/source.mp4"}},
  "fonts": {"subtitle": "fonts/Body.otf", "emphasis": "fonts/Title.otf"}
}
```

`style` 可选择 Profile 内的风格，`overrides` 仅接收该 Profile 明列的字段。`effect_cache` 可指向已有的授权动画缓存。音轨列在 `audio` 数组，每项提供 `path`，可附 `name`、`start_us`、`end_us`、`src_in_us`、`volume`、`fade_in_s`、`fade_out_s`。音量包络 `points` 使用段内秒与线性增益。镜头的 `camera` 接受 `start_scale/end_scale` 和 `start_x/end_x/start_y/end_y`。

`text` 对象用包装数组下标的十进制字符串作键。每项可绑定 `role`、`px`、`x/y`、`x_left_px`、`runs` 或 `animation`。每个 run 使用 `text/font/px/color`，font 引用清单中的字体键。竖屏口播文字同时提供原 `text-geometry.json` 对应组件的 `geometry`，含实测中心、基线、各 run 的字体加载、字号及升降部。独立备用字号可由 `backup_px` 指定。已获授权的字体与效果在编译时复制到草稿。

Python 调用采用 `compile_draft(plan, assets, "macos-11x", stage_dir, final_draft_dir)`。staging 可为新路径或空目录。`verify_draft(stage_dir, "strict", final_draft_dir)` 返回各层断言，`install_draft(stage_dir, final_draft_dir, "strict")` 在排他发布前复验。已安装草稿使用 `editing-kit verify /path/to/NewDraft --policy strict --json`。检查嵌套或加密入口时用 `inspect_draft`；嵌套时间线单独验收。

独立人声在资产清单中用 `role="voice"` 标识。默认按源时间轴处理，`source_id` 指向主画面的素材；仅一个源时可省略。每个保留镜头均复制相同的源区间与成片区间，源音量包络随之切分。已经剪齐的整条人声使用 `timeline="output"`，从零开始覆盖全片。裁切口播中的其他独立音轨可用 `role="music"` 或 `role="sfx"` 标识。

非口播包装使用 `text` 和 `non_speech_evidence`，后者记录 `kind`（beat 或 visual）、`reference` 及区间内的 `output_us`。计划内的 `evidence_catalog` 按唯一 reference 登记类型、保留镜头 source_id 和成片区间 start_us/end_us。拍点占一个微秒，画面依据可覆盖该镜头的显示区间。口播须绑定真实词；独立非口播题卡使用 title_card 布局和已登记依据。旧口播方案转换时需要真实词表。V4 纯句表另传已精剪母版的源 ID、实际时长及帧率。


## 声音、压缩流与贴层源余量

主轨策略 `stream_copy` 逐包拷贝第一路视频，分别计算原件与 MP4 的 `video_stream_hash`，同步比对显示和编码宽高、像素格式、帧率和 extradata 摘要，在草稿审计中记录预期压缩包 SHA-256。原流与草稿规范冲突时返回错误。独立人声检查单路 48kHz / 16-bit PCM、流起点、首包时间戳与跳样。独立人声轨与片段须启用且音量大于零，对应画面段静音。

`writer.standard_audio_tracks(voice=…, narrative_bgm=…, finale_bgm=…, sfx=…)` 返回清单 `audio` 数组。四个参数各为含 `path` 的音频项，沿用上述时段、音量和原生淡化字段。叙事和升华曲按各自切点填写，默认淡出、淡入均为 3 秒，短段应显式指定适合的时长。双曲启用时，叙事曲末段须引用原生淡出或使用降至零的音量包络。对响度已匹配的素材，两段配乐默认衰减 13dB，点缀衰减 19dB。可用 volume 或 points 按源素材听审结果调整。

MotionSpec 的 `frame_count` 是切点内帧数。`tail_hold_sec` 默认 0，此时仍要求物理帧数精确相等。有余量时，`actual_frames` 至少为目标帧数加向上取整的余量帧数。素材 duration 记录实体全长，源和目标段只占原切点内的等长区间。严格复验从实体重新解码，包括余量各帧。视频流起点与首帧 PTS 距源时间轴零点至多半帧。横屏深度口播 Profile 默认留 3.0 秒，下限为 2.0 秒。

## 可配置结构验收

`--policy profile` 从工程 Profile 读取策略。Python 可向 `verify_draft` 传入配置了同名字段的 `MediaPolicy`。原有检查编号保持稳定。

- `backup_track_recoverable` 在内存副本中关闭活跃文字，打开 `backup|` 轨并将每段设为可见。复验正文非空、轨内时段、文字等比和画面安全边，逐帧核对同时恢复的所有文字框是否相交。
- `flower_size_distribution` 按文字轨语义角色识别活跃花字，读取各段实际字体、原生字号及最小纵向缩放。`min_max_px` 限全片最大值，`min_median_px` 限各段最长 run 代表字号的中位数，`min_segment_px` 限每段每个 run 的最小值。

开篇渐隐空镜、实拍 B-roll 与 HTML 无字底片平铺在 `overlay_visual|全屏视觉覆盖轨`，位于 ATM 之上、抠像和小窗之下；HTML 逐段与独立小窗、双金框同起同止（`overlay_protocol`）。

`flower_mid|中景背后主标` 用单行等大的宋体字框，可左右分框；文字完全落在抠像时段，轨序和 `render_index` 均为背后空镜 < 中景主标 < 前景人物，允许人物挡字，字框仍须在画布安全边内（`verify_sandwich_tracks`）。

同级全屏素材平铺一轨（`no_staircase_tracks`）；覆盖段之间、与主轨构图或衬底材质切点以及连续轨内部须帧精确贴齐，拦截大于 0 且小于 800 毫秒的微缝或错位（`no_handoff_flash_gap`）。

## 实拍镜头清单与跨端标定

在方案的资产清单中，`shot_catalog` 接受 Gemini 按 `shot_catalog.schema.json` 返回的对象，或相对资产目录的 JSON 文件名。清单中的 `source_path` 是完整原片绝对路径，`source_duration_us` 是视频流时长。所有时间均为整数微秒，出点为开区间。`lead_handle_us`、`tail_handle_us` 表示从所选入出点还可向两侧使用的时长，可以小于原片的物理余量。发布后的草稿携带纳入剪辑的完整画面及候选素材，验收直接读取工程内媒体。

主轨在 `keep` 决策上填入 `shot_id`，同项的来源和入出点须匹配清单。插镜写在资产清单的 `broll` 中，例如 `[{"start_us":0,"end_us":1000000,"shot_id":"street-wide","candidate_id":"street-close"}]`。省略 `candidate_id` 即使用主选。候选 ID 可以跨原片，所有入选镜头和备选均须有正的双向余量。插镜成片区间须贴帧，源入点保留微秒精度。等长候选可直接切换，使用不等长镜头时同步调整插镜出点。剪映素材库包含候选完整媒体，精确选段及标签保存在草稿元信息的 `editing_kit.shot_catalog` 和 `shot_bindings`。带清单的草稿自动验收这些绑定；使用 `verify --require-shot-handles` 可要求交付物必须包含绑定。派生动效贴层写入 `editable_boundary="derived_fixed"`，如有额外尾帧，继续用 `tail_hold_sec` 和真实帧数验收。

外部渲染的中心点使用左上原点归一化坐标。资产文字项可用 `render_center=[u,v]`；竖屏口播策略继续使用实测基线与升降部。标定模块的 `native_center`、`render_center` 互为逆换算。`native_size`、`render_font_px` 保留各策略的 px 口径，商业策略也接受已有的 `montage_canvas` 名称。文字项的 `render_scale=[sx,sy]` 为最终轴向比例。工具包生成的统一缩放默认值为 1；启用非单位 `uniform_scale.value` 时，用 `native_scale` 将渲染比例换为轴值。缩放关键帧覆盖对应轴的静态值，统一系数只计一次。`read_segment_bounds` 按段内微秒回读未旋转文字安全框或包含完整源画面的矩形，坐标单位为画布像素。
