"""Jianying 11.x font units, canvas centers and absolute animation channels."""
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

from ._primitives import _finite
from .keyframes import sample_keyframe_span


def default_px_per_unit(width, height):
    """Jianying 11.x screenshot calibration: visible px per native font unit."""
    if width <= 0 or height <= 0:
        raise ValueError("positive canvas dimensions required")
    return 5.04 if width < height else 11.5


def canvas_px_per_unit(style, width, height):
    for key, fmt in style["formats"].items():
        w, h = map(int, key.split("x"))
        u = _finite(fmt.get("font_px_per_jy_unit", default_px_per_unit(w, h)))
        if u <= 0 or (w < h and u >= 9.0):
            raise ValueError("invalid portrait/landscape font calibration: " + key)
    return float(
        style["formats"][f"{width}x{height}"].get(
            "font_px_per_jy_unit", default_px_per_unit(width, height)
        )
    )


COMMERCIAL_GLYPH_RATIO = 0.84
JY_REF_GLYPH_RATIO = 0.912
JY_EM_PX_PER_UNIT = 11.5 / JY_REF_GLYPH_RATIO


@lru_cache(maxsize=128)
def font_glyph_ratio(font_path):
    from PIL import ImageFont

    p = Path(font_path)
    f = ImageFont.truetype(str(p), 1000)
    values = [f.getbbox(c)[3] - f.getbbox(c)[1] for c in "中国人说话分寸道师国永"]
    return min(1.05, max(0.80, sum(values) / len(values) / 1000))


def visible_px_to_em(px, font_path=None):
    px = _finite(px)
    if px <= 0:
        raise ValueError("positive visible size required")
    return px / (font_glyph_ratio(str(font_path)) if font_path else JY_REF_GLYPH_RATIO)


def _positive(value):
    value = _finite(value)
    if value <= 0:
        raise ValueError("字号、画幅及缩放须为正值")
    return value


def _em_factor(strategy, width, height, px_per_unit):
    _positive(width)
    _positive(height)
    if strategy == "talking_head_measured":
        return min(width, height) / 144
    if strategy == "editorial_em":
        return JY_EM_PX_PER_UNIT
    if strategy not in ("commercial_px", "montage_canvas"):
        raise ValueError(f"未知字号策略 {strategy}")
    unit = default_px_per_unit(width, height) if px_per_unit is None else _positive(px_per_unit)
    if width < height and unit >= 9:
        raise ValueError("竖屏字号标定必须小于 9.0")
    return unit / COMMERCIAL_GLYPH_RATIO


def em_pixels(size, strategy, width, height, px_per_unit=None):
    return _positive(size) * _em_factor(strategy, width, height, px_per_unit)


def _pixel_factor(strategy, width, height, font, px_per_unit):
    factor = _em_factor(strategy, width, height, px_per_unit)
    if strategy == "editorial_em":
        if not font:
            raise ValueError("可见字高标定需要真实字体")
        return factor * font_glyph_ratio(str(font))
    if strategy in ("commercial_px", "montage_canvas"):
        return factor * COMMERCIAL_GLYPH_RATIO
    return factor


def native_size(strategy, px, width, height, *, font=None, px_per_unit=None):
    return _positive(px) / _pixel_factor(strategy, width, height, font, px_per_unit)


def render_font_px(strategy, size, width, height, *, font=None, px_per_unit=None):
    return _positive(size) * _pixel_factor(strategy, width, height, font, px_per_unit)


def native_center(u, v):
    """Normalized top-left render space to half-canvas offsets (positive Y up)."""
    return 2 * _finite(u) - 1, 1 - 2 * _finite(v)


def render_center(x, y):
    return (1 + _finite(x)) / 2, (1 - _finite(y)) / 2


def _uniform_factor(uniform):
    if uniform is None:
        return 1.
    if type(uniform["on"]) is not bool:
        raise ValueError("uniform_scale.on 须为布尔值")
    return _positive(uniform["value"]) if uniform["on"] else 1.


def native_scale(sx, sy, uniform=None):
    """Encode absolute rendered axis scales into clip axes or absolute key values."""
    factor = _uniform_factor(uniform)
    return _positive(sx) / factor, _positive(sy) / factor


def render_scale(sx, sy, uniform=None):
    factor = _uniform_factor(uniform)
    return _positive(sx) * factor, _positive(sy) * factor


def render_bounds(state, width, height, extent):
    """Project the unscaled pixel extent about the segment center."""
    x, y, sx, sy, _ = state
    u, v = render_center(x, y)
    cx, cy = u * width, v * height
    dx, dy = extent[0] * sx / 2, extent[1] * sy / 2
    return cx - dx, cy - dy, cx + dx, cy + dy


def _value(ch, t, default):
    ks = ch.get("keyframe_list", [])
    if not ks:
        return default
    if t <= ks[0]["time_offset"]:
        return ks[0]["values"][0]
    right = bisect_right(ks, t, key=lambda row: row["time_offset"])
    if right == len(ks):
        return ks[-1]["values"][0]
    a, b = ks[right - 1 : right + 1]
    handles = None
    if a.get("curveType") == "FreeCurveInOut" or b.get("curveType") == "FreeCurveInOut":
        out = a.get("right_control", {})
        incoming = b.get("left_control", {})
        handles = (out.get("x", 0), out.get("y", 0), incoming.get("x", 0), incoming.get("y", 0))
    return sample_keyframe_span(t - a["time_offset"], b["time_offset"] - a["time_offset"],
                                a["values"][0], b["values"][0], handles)


def segment_state(s, t):
    c = s.get("clip") or {}
    sc = c.get("scale", {})
    tr = c.get("transform", {})
    state = {
        "KFTypePositionX": tr.get("x", 0),
        "KFTypePositionY": tr.get("y", 0),
        "KFTypeScaleX": sc.get("x", 1),
        "KFTypeScaleY": sc.get("y", 1),
        "KFTypeGlobalAlpha": c.get("alpha", 1),
    }
    for ch in s.get("common_keyframes", []):
        prop = ch.get("property_type")
        if prop in state:
            state[prop] = _value(ch, t, state[prop])
    state["KFTypeScaleX"], state["KFTypeScaleY"] = render_scale(
        state["KFTypeScaleX"], state["KFTypeScaleY"], s.get("uniform_scale")
    )
    return [
        state[k]
        for k in (
            "KFTypePositionX",
            "KFTypePositionY",
            "KFTypeScaleX",
            "KFTypeScaleY",
            "KFTypeGlobalAlpha",
        )
    ]
