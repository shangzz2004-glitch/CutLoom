"""Editable, front-facing text boxes in the projected scenes' anchor coordinates."""

import math
import unicodedata

SPATIAL = ("iso_glass_stack", "spatial_metric_pillars", "spatial_hub_compass")


def spatial_elements(kind, props):
    elements = []

    def slot(key, text, anchor, x, y, size, width, color="#F8FAFC", weight=500,
             centered=False, mono=False):
        units = sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.62
                    for c in text if not unicodedata.combining(c))
        fitted = min(size, math.floor(width / max(units, 1)))
        if fitted < min(18, size) or len(text.splitlines()) != 1:
            raise ValueError(f"$.template_props.{key} 文字超出投影区域，请减字或拆卡。")
        elements.append(dict(id=key, text=text, anchor=anchor, dx=x, dy=y, size=fitted,
                             width=width, color=color, weight=weight, centered=centered, mono=mono))

    ice = "#BAE6FD"
    slot("kicker", props["kicker"], None, 120, 104, 22, 880, ice, 600, mono=True)
    slot("title", props["title"], None, 120, 146, 68, 1650, weight=700)
    slot("subtitle", props["subtitle"], None, 120, 236, 28, 1500, "#A9B6C8", 400)
    stamp = f"CL·0{SPATIAL.index(kind) + 1} {kind.upper()}"
    slot("template-mark", stamp, None, 1410, 110, 17, 390, "#8293A9", mono=True)
    if kind in ("iso_glass_stack", "spatial_hub_compass"):
        stack = kind == SPATIAL[0]
        if not stack:
            slot("core-label", "CORE", "CORE", 0, 0, 16, 180, ice, 600, True, True)
            slot("core", props["core"], "CORE", 0, 28, 34, 330, weight=650, centered=True)
        key = "layers" if stack else "nodes"
        for i, item in enumerate(props[key]):
            anchor = ("L" if stack else "M") + str(i + 1)
            width = 500 if stack else 345
            slot(f"{key}-{i}-number", item["number"], anchor, 0, 0, 18, width, ice, 600, mono=True)
            slot(f"{key}-{i}-title", item["title"], anchor, 0, 30 if stack else 36,
                 40 if stack else 50, width, weight=650)
            slot(f"{key}-{i}-description", item["description"], anchor, 0, 82 if stack else 102,
                 23 if stack else 26, width, "#9AAABE", 400)
    else:
        pillars = props["pillars"]
        if sum(p.get("highlight", False) for p in pillars) != 1:
            raise ValueError("$.template_props.pillars 必须恰有一根高亮主柱。")
        kpi = props["kpi"]
        slot("kpi-label", kpi["label"], "KPI", 0, 0, 24, 470, "#A9B6C8")
        slot("kpi-value", kpi["value"], "KPI", 0, 38, 138, 470, weight=700)
        for i, pair in enumerate(kpi["secondary"]):
            x = 260 * i
            slot(f"kpi-{i}-label", pair["label"], "KPI", x, 216, 20, 220, "#92A3B9")
            slot(f"kpi-{i}-value", pair["value"], "KPI", x, 251, 30, 220, weight=600)
        for i, pillar in enumerate(pillars):
            hot = pillar.get("highlight")
            width = 590 / (len(pillars)-1)
            amount = pillar["value"]
            number = str(amount) if len(str(amount)) <= 7 else format(amount, ".3g")
            value = number + props.get("unit", "")
            slot(f"pillar-{i}-value", value, f"V{i+1}", 0, 0, 54 if hot else 40,
                 width, "#FFFFFF" if hot else "#CBD5E1", 650, True)
            slot(f"pillar-{i}-label", pillar["label"], f"C{i+1}", 0, 0, 24,
                 width, ice if hot else "#8CA0B8", centered=True)
    return elements
