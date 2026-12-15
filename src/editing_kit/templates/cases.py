"""Offline example copy and repeatable stress inputs; numeric bars always use supplied ratios."""

from copy import deepcopy

from .spatial import SPATIAL

EXAMPLES = {
    "iso_glass_stack": {
        "kicker": "增长系统 · 架构拆解", "title": "好生意，都建在四层底座上",
        "subtitle": "从流量到心智，每一层只解决一件事",
        "layers": [
            {"number": "01", "title": "内容流量", "description": "持续、稳定的入口"},
            {"number": "02", "title": "转化链路", "description": "把兴趣稳稳接成订单"},
            {"number": "03", "title": "复购体系", "description": "一次成交，变成长期关系"},
            {"number": "04", "title": "品牌心智", "description": "让用户主动想起你"},
        ],
    },
    "spatial_metric_pillars": {
        "kicker": "效率复盘 · 产能对比", "title": "同一支团队，产能变为原来的 3.4 倍",
        "subtitle": "每一步只改流程，不加人", "unit": "x",
        "pillars": [
            {"label": "传统流程", "value": 1.0}, {"label": "模板固化", "value": 1.4},
            {"label": "词级精剪", "value": 1.9}, {"label": "自动包装", "value": 2.6},
            {"label": "全链路", "value": 3.4, "highlight": True},
        ],
        "kpi": {"label": "单人周产能", "value": "↑ 3.4x", "secondary": [
            {"label": "交付周期", "value": "5 天 → 1.5 天"}, {"label": "返工率", "value": "−62%"},
        ]},
    },
    "spatial_hub_compass": {
        "kicker": "能力拆解 · 竞争定位", "title": "一个核心，撬动四种能力",
        "subtitle": "所有增长动作，都回到同一个底座", "core": "增长引擎",
        "nodes": [
            {"number": "01", "title": "内容力", "description": "持续产出好选题"},
            {"number": "02", "title": "产品力", "description": "卖点清晰可验证"},
            {"number": "03", "title": "渠道力", "description": "把流量接进来"},
            {"number": "04", "title": "组织力", "description": "让流程可复制"},
        ],
    },
    "evidence_cutaway": {"source_title": "审片记录", "excerpt": "转场要留出完整气口。",
                         "highlight": "完整气口", "footnote": "第一轮审片 · 12 月"},
    "kinetic_subtitle": {"lead": "剪口之前", "focus_word": "先听", "tail": "听清这句话的重音"},
    "insight_takeaway": {"badge": "行动建议", "headline": "保住原句的判断依据",
                         "actions": ["标出否定词", "回听剪口"]},
    "timeline_strip": {"title": "版本演进", "milestones": [
        {"time": "初稿", "label": "确认原句"}, {"time": "定稿", "label": "复核起音"}]},
    "quote_spotlight": {"quote": "让图解跟着原句出现", "highlight": "跟着原句", "source": "审片笔记"},
    "quadrant_matrix": {"title": "审片优先级", "x_axis": "影响范围", "y_axis": "修复成本",
                        "quadrants": ["安排重剪", "优先重剪", "集中微调", "立即修正"], "focus": 3},
    "checklist_verdict": {"title": "交付前核对", "items": [
        {"verdict": "pass", "text": "文字可改"}, {"verdict": "fail", "text": "起音偏迟"}]},
    "chapter_bumper": {"chapter_num": "01", "title": "进入精剪", "subtitle": "从原句到画面"},
    "concept_card": {
        "title": "语义锚点",
        "definition": "图解在对应词起音时出现。",
        "tag": "词级同步",
    },
    "dual_compare": {"title": "时间基准", "left": "原片时间", "right": "精剪后时间"},
    "parallel_stack": {
        "title": "审片顺序",
        "items": ["核对原词", "检查画面", "回听剪口"],
    },
    "causal_flow": {
        "title": "制作步骤",
        "nodes": ["确认原句", "绑定起音", "检查阅读时间"],
    },
    "premise_conclusion": {
        "premise": "剪口改变了词在成片中的位置",
        "conclusion": "图解应跟随精剪后的起音",
    },
    "metric_callout": {
        "value": "75",
        "unit": "%",
        "scope": "示例：四项检查已完成三项",
        "ratio": 0.75,
    },
    "vector_callout": {"object": "拾音组件", "labels": ["上部振膜", "下部接口"]},
}
CASES = {
    "ultra_short": "对照",
    "ultra_long": "逐项复核精剪后的原句与图中对应关系并确认每个要点在画面安全区域内留有足够的阅读时间",
    "mixed_dense": "20261214098765.4321毫秒 / SampleRate 48kHz",
}


def stress_props(template_id, case, source=None):
    if template_id in SPATIAL:
        result = deepcopy(source if source is not None else EXAMPLES[template_id])
        result["title"] = CASES[case]
        if result.get("layers") and source is None:
            count = {"ultra_short": 3, "mixed_dense": 4, "ultra_long": 5}[case]
            result["layers"] = (result["layers"] + [dict(number="05", title="口碑", description="新客转介绍")])[:count]
        if result.get("pillars") and case == "ultra_long":
            result["subtitle"] = CASES[case]
        if result.get("pillars") and source is None:
            count = {"ultra_short": 3, "mixed_dense": 5, "ultra_long": 7}[case]
            result["pillars"] = [dict(label=f"流程 {i + 1}", value=(i + 1) / count,
                                      highlight=i == count // 2) for i in range(count)]
            if case == "ultra_long":
                result["pillars"].reverse()
                for i, pillar in enumerate(result["pillars"]):
                    pillar["highlight"] = i == 0
        return result
    if source is None:
        source = dict(EXAMPLES[template_id])
        for key, limit in (("milestones", 5), ("items", 5), ("nodes", 4), ("labels", 4), ("actions", 3)):
            if key in source:
                source[key] = [None] * limit
    content = CASES[case]
    result = {}
    for key, value in source.items():
        if key == "value":
            result[key] = {
                "ultra_short": "12",
                "ultra_long": "123456789012345678901234567890",
                "mixed_dense": "9,876,543,210.05",
            }[case]
        elif key == "milestones":
            result[key] = [{"time": f"第{i + 1}期", "label": content} for i in range(len(value))]
        elif key == "items" and template_id == "checklist_verdict":
            result[key] = [{"verdict": "fail" if i % 2 else "pass", "text": content}
                           for i in range(len(value))]
        elif key == "chapter_num":
            result[key] = {"ultra_short": "01", "ultra_long": "CHAPTER 0123456789",
                           "mixed_dense": "第02章 / B"}[case]
        elif isinstance(value, list):
            result[key] = [content for _ in value]
        elif isinstance(value, str):
            result[key] = content
        else:
            result[key] = value
    return result
