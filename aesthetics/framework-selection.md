# 按内容选择框架

从上到下取首个命中项。先记录理想框架，再沿该行的链检查 Profile 的 allowed_engines。加 `--check-availability` 会逐个探测本机引擎。全部跳过时标为 unresolved。

|规则 ID|内容依据|推荐与降级顺序|
|---|---|---|
|explicit_engine|已指定具体引擎|从指定引擎开始，沿下列对应链选择|
|fullscreen_visual|MG 片头、概念短片、独立章节或全屏代码画面。非语音驱动的普通字幕、推拉和淡化保留常规处理|openfilm → remotion → hyperframes → native|
|structured_graphic|结构母版、图表、指标、连线或多元素词级联动|remotion → hyperframes → native|
|emphasized_relation|有结构关系，且为重点或金句、分析或高密内容、或至少两个锚点|remotion → hyperframes → native|
|local_typography|局部精排、混排测量、单概念卡或非克制留白的金句|hyperframes → native|
|native_default|普通字幕、花字、推近、淡化及其余常规叙述|native|

|口播图解母版|内容与理想引擎|
|---|---|
|concept_card|单概念排版用 hyperframes，多元素联动用 remotion|
|dual_compare|对比用 remotion|
|parallel_stack|并列、递进用 remotion|
|causal_flow|因果用 remotion|
|premise_conclusion|转折用 remotion|
|metric_callout|指标高亮用 remotion|
|vector_callout|总分结构、主体拆解标注用 remotion|
|timeline_strip|时间轴演进用 remotion|
|quote_spotlight|金句聚焦用 hyperframes，多元素联动用 remotion|
|quadrant_matrix|四象限定位用 remotion|
|checklist_verdict|逐项通过或警示用 remotion|
|evidence_cutaway|来源、摘录与出处分层呈现，用 remotion|
|kinetic_subtitle|单个重读词用 hyperframes，多元素联动用 remotion|
|insight_takeaway|结论与一至三条行动逐项呈现，用 remotion|
|chapter_bumper|独立章节转场用 openfilm|

人物保护区与叠人像标记均要求外部贴层走透明通道（OpenFilm 使用 `--alpha`），回贴前实测明暗底。叠人像时，仅明确的 MG 片头或概念短片保留全屏规则优先级。可改文字保留剪映原生文字槽，测量后写回用 measured_native。使用 Remotion 前核对项目商业许可。原生保底同样受 Profile 限制。选择器给出规划建议，装配路由仍核验素材、文字槽与透明路线。

```sh
editing-kit select-framework --relation 对比 --level point --anchor-count 3 --profile talking-head-vertical
editing-kit select-framework --input brief.json --check-availability --json
editing-kit select-framework --plan tests/fixtures/plan-valid.json --json
```
