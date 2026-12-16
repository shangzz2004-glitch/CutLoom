"""Shared editorial UI guides. Regions are normalized (left, top, width, height)."""

from .validation import SCHEMAS, load_json


PLATFORMS = load_json(SCHEMAS / "platform_safe_zones.json")
AVOID = ("top_avoid", "right_avoid", "bottom_avoid")


def platform_targets(platform, rules):
    names = [platform] if platform else rules.get("platform_targets", [])
    targets = ["landscape_standard" if name == "bilibili" else name for name in names]
    for name in targets:
        if name not in PLATFORMS:
            raise ValueError(f"未知安全区平台 {name}")
    return targets


def aspect_issue(target, canvas):
    w, h = PLATFORMS[target]["aspect"]
    if canvas and canvas["width"] * h != canvas["height"] * w:
        return f"{target} 安全区适用于 {w}:{h}，请核对平台与画幅。"


def collisions(target, bounds):
    """Intersect normalized text edges with positive-area UI regions; touching is safe."""
    left, top, right, bottom = bounds
    for key in AVOID:
        x, y, w, h = PLATFORMS[target]["regions"][key]
        if (min(right, x+w) - max(left, x) > 1e-12 and
                min(bottom, y+h) - max(top, y) > 1e-12):
            yield key


def collision_message(target, region):
    return f"{PLATFORMS[target]['label']}（{target}）文字压入 {region}，请将文字框移出遮挡区，可移入推荐字幕带。"


def _has_visible_text(pack, motion):
    # A word/sentence anchor can time a purely visual cutaway. Native output,
    # measured_native hyperframes typography, and actual text slots create text segments.
    engine = pack.get("engine", "auto")
    native_copy = engine in ("native", "auto") and pack.get("sentence_id")
    measured_native = engine == "hyperframes" and pack.get("sentence_id") and not motion.get("result")
    return (engine == "native" or pack.get("editable") or native_copy or measured_native
            or any(slot.get("text", "").strip() for slot in motion.get("spec", {}).get("text_slots", []))
            or pack.get("text", "").strip()
            or pack["layout"].lower() in ("subtitle", "caption", "字幕", "普通字幕", "kinetic_subtitle"))


def plan_safe_zone_issues(plan, targets, motions=None):
    issues = []
    motions = motions or {}
    for target in targets:
        error = aspect_issue(target, plan.get("canvas"))
        if error:
            issues.append(dict(code="platform_aspect", severity="error", platform=target, reason=error))
            continue
        for i, pack in enumerate(plan["packaging"]):
            if not pack.get("visible", True):
                continue
            box = pack.get("text_box")
            if box is None:
                if _has_visible_text(pack, motions.get(str(i), {})):
                    issues.append(dict(code="platform_text_box_missing", platform=target, severity="error",
                                       index=i, reason=f"{target} 请为可见文字补齐归一化 text_box 后校验。"))
                continue
            x, y, w, h = (box[k] for k in ("x", "y", "width", "height"))
            if (not all(type(v) in (int, float) for v in (x, y, w, h)) or
                    not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1)):
                issues.append(dict(code="platform_text_box_invalid", platform=target, severity="error",
                                   index=i, reason=f"{target} 请将 text_box 的有效文字边界放在 0..1 画布内。"))
                continue
            for region in collisions(target, (x, y, x+w, y+h)):
                issues.append(dict(code="platform_safe_zone", severity="error", index=i, platform=target,
                                   region=region, reason=collision_message(target, region)))
    return issues
