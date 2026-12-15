"""Choose a packaging engine before assembling or probing render assets."""

from collections import Counter
from pathlib import Path

from ..editorial.profiles import load_profile
from ..editorial.validation import load_json

RELATIONS = {"因果": "causal_flow", "对比": "dual_compare", "并列": "parallel_stack",
             "递进": "parallel_stack", "转折": "premise_conclusion", "总分": "vector_callout"}
STRUCTURAL = set(RELATIONS.values()) | {"metric_callout", "structure_annotation",
                                       "timeline_strip", "quadrant_matrix", "checklist_verdict",
                                       "evidence_cutaway", "insight_takeaway", "iso_glass_stack",
                                       "spatial_metric_pillars", "spatial_hub_compass"}
FILMS = {"mg_intro", "concept_film", "MG片头", "概念短片"}
NATIVE = {"subtitle", "flower", "push_in", "volume_fade", "字幕", "花字", "推近", "淡化"}
LEGACY_LAYOUTS = {
    "native": {"subtitle", "flower", "push_in", "volume_fade"},
    "hyperframes": {"fine_typography", "measured_flower", "局部精细排版", "快反花字测量"},
    "remotion": {"chart", "diagram", "connector", "complex_card", "参数化图表", "连线", "复杂卡片"},
    "openfilm": FILMS,
}
LAYOUTS = {
    "native": NATIVE,
    "hyperframes": LEGACY_LAYOUTS["hyperframes"] | {"typography_card", "quote_card", "concept_card", "quote_spotlight", "kinetic_subtitle"},
    "remotion": LEGACY_LAYOUTS["remotion"] | STRUCTURAL,
    "openfilm": FILMS | {"chapter_bumper"},
}
ORDER = ("openfilm", "remotion", "hyperframes", "native")
CONTEXT = {"content_type", "relation_to_prev", "level", "density", "emotion", "multi_element",
           "anchor_count", "has_data_metrics", "needs_typography_measure", "measured_native",
           "non_speech_driven", "non_speech_evidence", "standalone_fullscreen"}


def _classify(c, over):
    layout = c.get("layout")
    kind = c.get("content_type")
    relation = RELATIONS.get(c.get("relation_to_prev"))
    template = layout if layout in STRUCTURAL or layout in ("concept_card", "quote_spotlight", "kinetic_subtitle") else None
    chapter = "chapter_bumper" in (layout, kind)
    if chapter:
        template = "chapter_bumper"
    emphasis = (c.get("level") in ("point", "quote") or c.get("density") in ("analytical", "high_density")
                or c.get("anchor_count", 0) >= 2)
    explicit = c.get("engine")
    if explicit and explicit != "auto":
        if explicit not in ORDER:
            raise ValueError(f"未知引擎 {explicit}")
        return explicit, "explicit_engine", f"包装指定使用 {explicit}", template
    film = layout in FILMS or kind in FILMS
    non_speech = bool(c.get("non_speech_driven") or c.get("non_speech_evidence"))
    standalone = (chapter or c.get("standalone_fullscreen")
                  or (non_speech and layout not in NATIVE - {"flower", "花字"}))
    if film or (standalone and not over):
        return "openfilm", "fullscreen_visual", "独立片头、章节或纯视效画面适合代码合成", "chapter_bumper" if chapter else None
    if layout in LAYOUTS["remotion"] or c.get("multi_element") or kind == "data_explainer" or c.get("has_data_metrics"):
        if template is None:
            template = "metric_callout" if c.get("has_data_metrics") else relation
        return "remotion", "structured_graphic", "图解、指标或多元素联动需要参数化编排", template
    if emphasis and relation and layout not in ("concept_card", "quote_spotlight", "kinetic_subtitle"):
        return "remotion", "emphasized_relation", f"重点句的{c['relation_to_prev']}关系适合结构图解", relation
    if (layout in LAYOUTS["hyperframes"] or kind == "typography_quote" or c.get("needs_typography_measure")
            or c.get("measured_native") or (c.get("level") == "quote" and c.get("emotion") != "restrained")):
        return "hyperframes", "local_typography", "局部排版需要控制字宽、基线或金句层级", template
    return "native", "native_default", "常规包装或缺少复杂动效依据，使用原生轨道", None


def _profile(value):
    if value is None or isinstance(value, dict):
        return value
    path = Path(value)
    return load_json(path) if path.is_file() else load_profile(str(value))


def select_framework(content, profile=None, *, adapters=None, check_availability=False):
    """Return the content preference and the first permitted engine in its chain."""
    profile = _profile(profile)
    over = bool(content.get("over_person") or content.get("person_protection"))
    ideal, rule, reason, template = _classify(content, over)
    chain = ORDER[ORDER.index(ideal):]
    constraints, warnings, skipped = [], [], []
    if content.get("editable", True):
        constraints.append("可改文字须保留为剪映原生文字槽")
    if over:
        constraints.append("叠于人像之上的外部素材须通过透明通道明暗底校验")
        warnings.append("叠加人像须走透明路线（--alpha + 明暗底校验）")
    if check_availability and adapters is None:
        from .router import ADAPTERS
        adapters = ADAPTERS
    selected = None
    for name in chain:
        if profile is not None and name not in profile["allowed_engines"]:
            skipped.append(f"Profile 未允许 {name}")
        elif check_availability and (name not in adapters or not adapters[name].probe()["available"]):
            skipped.append(f"本机 {name} 不可用")
        else:
            selected = name
            break
    warnings.extend(skipped)
    if "remotion" in (ideal, selected):
        warnings.append("商用前须核对项目适用的 Remotion 许可")
    mode = {None: "unresolved", "native": "native"}.get(selected, "render")
    if selected == "hyperframes" and content.get("measured_native"):
        mode = "measured_native"
    return dict(ideal_engine=ideal, selected_engine=selected, fallback_used=selected != ideal,
                fallback_reason="；".join(skipped) or None, fallback_chain=list(chain),
                recommended_template=template, mode=mode, matched_rules=[rule], reasons=[reason],
                constraints=constraints, warnings=warnings)


def recommend_for_plan(plan, profile=None, *, adapters=None, check_availability=False):
    identifier = plan.get("profile")
    if profile is None and identifier:
        try:
            profile = _profile(identifier)
        except FileNotFoundError:
            pass
    else:
        profile = _profile(profile)
    sentences = {s["sentence_id"]: s for s in plan.get("sentences", [])}
    items = []
    ideal, selected = Counter(), Counter()
    for index, pack in enumerate(plan.get("packaging", [])):
        sentence = sentences.get(pack.get("sentence_id"), {})
        content = {**plan.get("editorial_tone", {}), **sentence, "anchor_count": len(pack.get("anchors", [])), **pack}
        result = select_framework(content, profile, adapters=adapters, check_availability=check_availability)
        ideal[result["ideal_engine"]] += 1
        selected[result["selected_engine"] or "unresolved"] += 1
        items.append(dict(index=index, start_us=pack.get("start_us"), end_us=pack.get("end_us"),
                          layout=pack.get("layout"), **result))
    return dict(profile=profile.get("profile_id") if profile is not None else identifier,
                summary=dict(total=len(items), ideal_engine=dict(ideal), selected_engine=dict(selected),
                             fallback_count=sum(row["fallback_used"] for row in items)), items=items)
