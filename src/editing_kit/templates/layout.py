"""Measure editable text and geometry together, in canvas pixels, before rendering."""

import math
import unicodedata
from functools import lru_cache

from ..editorial.validation import load_schema, schema_errors
from ..motion.tokens import motion_tokens
from .spatial import SPATIAL, spatial_elements


def _curve_bound(progress, controls, upper):
    """Bound a clamped studio.js easing curve up to / after this progress."""
    if progress >= 1 and not upper:
        return 1
    if progress <= 0 and upper:
        return 0
    x1, y1, x2, y2 = controls
    if not 0 <= y1 <= y2 <= 1:
        return int(upper)
    if progress >= 1:
        return 1
    if progress <= 0:
        return 0

    def cubic(t, a, b):
        return 3 * (1-t)**2 * t * a + 3 * (1-t) * t*t * b + t**3

    lo, hi = 0, 1
    for _ in range(18):  # Same inversion precision as studio.js.
        mid = (lo + hi) / 2
        if cubic(mid, x1, x2) < progress:
            lo = mid
        else:
            hi = mid
    return cubic(hi if upper else lo, y1, y2)


def _entrance_can_overlap(gap, bottom_travel, tokens):
    # Both slides are clamped to ±12 px and vanish as entrance opacity reaches 1.
    # The premise is at least as old as the conclusion for every legal cue schedule.
    travel = max(0, bottom_travel)
    if gap >= travel + 24:
        return False
    enter = tokens["enter_frames"]
    duration = tokens["dim_transition"]["duration_frames"]
    easing = tokens["easing"]
    # Bound whole intervals, including subframes, independently of fps and spring.
    for i in range(32):
        age = enter * (i / 32)
        fade = _curve_bound((age + 1) / enter, easing["enter"], False)
        focus = _curve_bound(enter * ((i + 1) / 32) / duration, easing["emphasis"], True)
        if travel * focus + 24 * (1 - fade) > gap:
            return True
    return False


@lru_cache(maxsize=1)
def _catalog():
    return load_schema("diagram_template")["definitions"]


def template_list():
    return [
        {
            "template_id": key,
            "title": schema["title"],
            "required": schema["properties"]["template_props"]["required"],
            "fields": schema["properties"]["template_props"]["properties"],
        }
        for key, schema in _catalog().items()
    ]


def _wrap(text, size, width):
    lines = [""]
    used = 0
    for char in text.replace("\r\n", "\n").replace("\r", "\n"):
        if char == "\n":
            lines.append("")
            used = 0
            continue
        em = (
            1.05
            if unicodedata.east_asian_width(char) in "WFA" or ord(char) > 127
            else 0.74
        )
        if unicodedata.combining(char):
            em = 0
        if em * size > width:
            return None
        if used + em * size > width and lines[-1]:
            lines.append("")
            used = 0
        lines[-1] += char
        used += em * size
    return lines


def _rows(kind, props, wide):
    def cell(key, *, index=None, role="body", element=None, field=None, **style):
        source = key if index is None else f"{key}[{index}]"
        text = props[key] if index is None else props[key][index]
        if field is not None:
            source += f".{field}"
            text = text[field]
        return {"id": element or key, "source": source, "text": text, "role": role, **style}

    if kind == "evidence_cutaway":
        keyword = props.get("highlight")
        excerpt = cell("excerpt")
        if keyword and keyword in props["excerpt"]:
            excerpt["highlight_term"] = keyword
        rows = [[cell("source_title", role="accent", inset=26, source_dot=True)], [excerpt]]
        if keyword and "highlight_term" not in excerpt:
            rows.append([cell("highlight", role="accent", highlight_bar=True)])
        if "footnote" in props:
            rows.append([cell("footnote")])
        return rows
    if kind == "kinetic_subtitle":
        return [[cell(key, role="metric" if key == "focus_word" else "body", centered=True,
                      highlight_bar=key == "focus_word")] for key in ("lead", "focus_word", "tail")
                if key in props]
    if kind == "insight_takeaway":
        rows = [[cell("badge", role="accent")]] if "badge" in props else []
        return rows + [[cell("headline", role="title")]] + [
            [cell("actions", index=i, element=f"action-{i}", inset=36, action_arrow=True)]
            for i in range(len(props["actions"]))]
    if kind == "timeline_strip":
        pairs = [
            [cell("milestones", index=i, field="time", element=f"time-{i}", role="accent"),
             cell("milestones", index=i, field="label", element=f"event-{i}")]
            for i in range(len(props["milestones"]))
        ]
        return [[cell("title", role="title")]] + (list(zip(*pairs)) if wide else pairs)
    if kind == "quote_spotlight":
        return [[cell(key, role=role, centered=True)] for key, role in
                (("quote", "metric"), ("highlight", "accent"), ("source", "body")) if key in props]
    if kind == "quadrant_matrix":
        boxes = [cell("quadrants", index=i, element=f"quadrant-{i}", focused=i == props.get("focus"))
                 for i in range(4)]
        return [[cell("title", role="title")], [cell("y_axis", role="accent")],
                boxes[:2], boxes[2:], [cell("x_axis", role="accent", centered=True)]]
    if kind == "checklist_verdict":
        return [[cell("title", role="title")]] + [
            [cell("items", index=i, field="text", element=f"item-{i}", inset=52, verdict=item["verdict"])]
            for i, item in enumerate(props["items"])
        ]
    if kind == "chapter_bumper":
        return [[cell(key, role=role, centered=True)] for key, role in
                (("chapter_num", "accent"), ("title", "metric"), ("subtitle", "body")) if key in props]
    if kind == "concept_card":
        rows = [[cell("title", role="title")], [cell("definition")]]
        return rows + ([[cell("tag", role="accent")]] if "tag" in props else [])
    if kind == "dual_compare":
        return [[cell("title", role="title")], [cell("left"), cell("right")]]
    if kind in ("causal_flow", "parallel_stack"):
        key = "nodes" if kind == "causal_flow" else "items"
        prefix = "node" if key == "nodes" else "item"
        cells = [
            cell(key, index=i, element=f"{prefix}-{i}") for i in range(len(props[key]))
        ]
        rows = [cells] if wide and key == "nodes" else [[c] for c in cells]
        return [[cell("title", role="title")]] + rows
    if kind == "premise_conclusion":
        return [[cell("premise")], [cell("conclusion", role="title")]]
    if kind == "metric_callout":
        return [
            [cell("value", role="metric"), cell("unit", role="accent")],
            [cell("scope")],
        ]
    # Each pair flanks the central structure. Empty grid positions carry no content.
    labels = [
        cell("labels", index=i, element=f"label-{i}")
        for i in range(len(props["labels"]))
    ]
    return [[cell("object", role="title")]] + [
        [labels[i], None, labels[i + 1] if i + 1 < len(labels) else None]
        for i in range(0, len(labels), 2)
    ]


def _fit(rows, width, height, gap, pad):
    """Reduce a common type scale so equal-role cells keep equal weight."""
    nominal = {"title": 62, "body": 44, "accent": 38, "metric": 100}
    for percent in range(100, 49, -2):
        laid = []
        y = 0
        for row in rows:
            cell_width = (width - (len(row) - 1) * gap) / len(row)
            cells = []
            for i, c in enumerate(row):
                if c is None:
                    continue
                size = round(nominal[c["role"]] * percent / 100)
                lines = _wrap(c["text"], size, cell_width - 2 * pad - c.get("inset", 0))
                if lines is None:
                    break
                cells.append(
                    dict(
                        c,
                        x=i * (cell_width + gap),
                        y=y,
                        w=cell_width,
                        h=math.ceil(len(lines) * size * 1.32 + 2 * pad),
                        lines=lines,
                        size=size,
                        pad=pad,
                    )
                )
            if len(cells) != sum(c is not None for c in row):
                break
            row_height = max(c["h"] for c in cells)
            for c in cells:
                c["h"] = row_height
            laid.extend(cells)
            y += row_height + gap
        else:
            if y - gap <= height:
                return laid, y - gap
    worst = max((c for row in rows for c in row if c), key=lambda c: len(c["text"]))
    raise ValueError(
        f"$.template_props.{worst['source']} 最小字号下排版仍超出安全区，请减字或拆卡。"
    )


def _geometry(kind, cells, props, wide, gap):
    elements = []
    previous = None
    for c in cells:
        if kind == "causal_flow" and c["id"].startswith("node-"):
            if previous:
                if wide:
                    x, y = (
                        previous["x"] + previous["w"],
                        previous["y"] + previous["h"] / 2,
                    )
                    points = [[x, y], [c["x"], y]]
                else:
                    x, y = (
                        previous["x"] + previous["w"] / 2,
                        previous["y"] + previous["h"],
                    )
                    points = [[x, y], [x, c["y"]]]
                number = c["id"].split("-")[1]
                elements.append({"id": f"arrow-{number}", "arrow": points})
            previous = c
        elements.append(c)
    if kind == "timeline_strip":
        times = [c for c in cells if c["id"].startswith("time-")]
        previous = None
        for c in times:
            point = ([c["x"] + c["w"] / 2, c["y"] - gap / 2] if wide else
                     [c["x"] + c["w"] + gap / 2, c["y"] + c["h"] / 2])
            c["milestone_dot"] = point
            c["last_node"] = c is times[-1]
            if previous:
                c["timeline_connector"] = [previous, point]
            previous = point
    elif kind == "quote_spotlight":
        cells[0]["quote_mark"] = True
        for c in cells:
            c["highlight_bar"] = c["id"] == "highlight"
    elif kind == "quadrant_matrix":
        a, b, _, d = cells[2:6]
        x = b["x"] - gap / 2
        y = d["y"] - gap / 2
        a["axis_lines"] = [[[x, a["y"]], [x, d["y"] + d["h"]]],
                           [[a["x"], y], [d["x"] + d["w"], y]]]
    elif kind == "chapter_bumper":
        c = cells[0]
        c["chapter_bar"] = [[c["x"], c["y"] - gap / 2], [c["x"] + c["w"], c["y"] - gap / 2]]
    if kind == "metric_callout" and "ratio" in props:
        cells[-1]["ratio"] = props["ratio"]
    if kind == "vector_callout":
        first = cells[1]
        center_x = first["x"] + 1.5 * first["w"] + gap
        center_y = (first["y"] + cells[-1]["y"] + cells[-1]["h"]) / 2
        radius = min(0.29 * first["w"], first["h"] * 0.42)
        cells[0]["structure"] = [center_x, center_y, radius]
        for i, c in enumerate(cells[1:]):
            side = 1 if i % 2 else -1
            tip = c["x"] if side > 0 else c["x"] + c["w"]
            mid = c["y"] + c["h"] / 2
            c["leader"] = [
                [center_x + side * radius, center_y],
                [tip + (-side) * gap, mid],
                [tip, mid],
            ]
    return elements


def build_plan(template_id, props, profile):
    schema = _catalog().get(template_id)
    if schema is None:
        raise ValueError(
            f"$.template_id 未知母版 {template_id}，请用 template-list 查看。"
        )
    errors = schema_errors(
        {"template_id": template_id, "template_props": props}, schema
    )
    if errors:
        raise ValueError("\n".join(errors))
    tokens = motion_tokens(profile)
    canvas = profile["canvas"]
    w, h = canvas["width"], canvas["height"]
    wide = w > h
    safe = {
        "x": round(w * 0.06),
        "y": round(h * (0.08 if wide else 0.12)),
        "w": round(w * 0.88),
        "h": round(h * (0.74 if wide else 0.67)),
    }
    if template_id in SPATIAL:
        elements = spatial_elements(template_id, props)
        scale = min(w / 1920, h / 1080)
        safe = dict(x=(w-1920*scale)/2 + 96*scale, y=(h-1080*scale)/2 + 54*scale,
                    w=1728*scale, h=972*scale)
        return dict(template_id=template_id, template_props=props, canvas=canvas,
                    safe_area=safe, motion_tokens=tokens, font_roles=profile["font_roles"],
                    shadow=profile["shadow"], palette=profile["palette"], elements=elements,
                    element_ids=[e["id"] for e in elements],
                    text_slots=[dict(slot_id=e["id"], text=e["text"]) for e in elements])
    gap, pad = 28, 18
    # Reserve motion travel, strokes and the shadow before any line is measured.
    margin = math.ceil(18 + profile["shadow"]["distance_px"])
    rig = tokens["camera_rig"]
    if rig["enabled"]:
        zoom_travel = max(w, h) * rig["drift_scale"] / 2
        margin += math.ceil(zoom_travel + rig["idle_float_px"] * (1 + rig["parallax_depth"]))
    rows = _rows(template_id, props, wide)
    cells, height = _fit(rows, safe["w"] - 2 * margin, safe["h"] - 2 * margin, gap, pad)
    for c in cells:
        c["x"] += safe["x"] + margin
        c["y"] += safe["y"] + (safe["h"] - height) / 2
    if template_id == "insight_takeaway" and "badge" in props:
        badge = cells[0]
        badge["w"] = min(badge["w"], 2 * pad + max(map(len, badge["lines"])) * badge["size"] * 1.05)
    if template_id == "premise_conclusion":
        premise, conclusion = cells
        dim = tokens["dim_transition"]
        scale = dim["scale"]
        x = premise["x"] + premise["w"] * (1 - scale) / 2
        y = premise["y"] + premise["h"] * (1 - scale) / 2 + dim["shift_y_px"]
        right, bottom = x + premise["w"] * scale, y + premise["h"] * scale
        outside = (
            x < safe["x"] + margin
            or y < safe["y"] + margin
            or right > safe["x"] + safe["w"] - margin
            or bottom > safe["y"] + safe["h"] - margin
        )
        # The two centered cards must retain their vertical order throughout the move.
        base_bottom = premise["y"] + premise["h"]
        if outside or bottom > conclusion["y"] or _entrance_can_overlap(
            conclusion["y"] - base_bottom, bottom - base_bottom, tokens
        ):
            reason = "超出安全区" if outside else "与结论卡重叠"
            raise ValueError(
                f"$.motion_tokens.dim_transition.shift_y_px 前提在过渡期间可能{reason}，"
                "请减小位移幅度、调整上移距离或缩小 scale。"
            )
        premise["dim_bounds"] = {"x": x, "y": y, "w": right - x, "h": bottom - y}
    elements = _geometry(template_id, cells, props, wide, gap)
    return {
        "template_id": template_id,
        "template_props": props,
        "canvas": canvas,
        "safe_area": safe,
        "motion_tokens": tokens,
        "font_roles": profile["font_roles"],
        "shadow": profile["shadow"],
        "palette": profile["palette"],
        "elements": elements,
        "element_ids": [e["id"] for e in elements],
        "text_slots": [{"slot_id": c["id"], "text": c["text"]} for c in cells],
    }
