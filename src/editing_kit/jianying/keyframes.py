"""Frame-quantized 11.x keyframes. Camera motion is spatial only."""

import itertools
import math

from ._primitives import _finite, uid, us


def _channel(prop, points, fps):
    pts = {us(t, fps): _finite(v) for t, v in points}
    if len(pts) < 2:
        raise ValueError("motion needs at least two distinct frames")
    return make_keyframe_channel(prop, sorted(pts.items()), max(pts))


CAMERA_PROPERTIES = frozenset({
    "KFTypePositionX",
    "KFTypePositionY",
    "KFTypeScaleX",
    "KFTypeScaleY",
})
CHANNELS = CAMERA_PROPERTIES | {"KFTypeGlobalAlpha", "KFTypeVolume"}


def make_keyframe_channel(prop, points_us, duration_us):
    """Construct one native channel from strictly increasing local microseconds."""
    if prop not in CHANNELS or type(duration_us) != int or duration_us <= 0:
        raise ValueError("关键帧通道或片段时长无效")
    keys = []
    previous = -1
    for offset, value in points_us:
        value = _finite(value)
        if type(offset) != int or not previous < offset <= duration_us:
            raise ValueError("关键帧须在段内按微秒严格递增")
        if (
            prop.startswith("KFTypeScale")
            and value <= 0
            or prop == "KFTypeGlobalAlpha"
            and not 0 <= value <= 1
            or prop == "KFTypeVolume"
            and not 0 <= value <= 16
        ):
            raise ValueError("关键帧数值越界")
        keys.append(
            {
                "id": uid(),
                "time_offset": offset,
                "values": [value],
                "left_control": {"x": 0.0, "y": 0.0},
                "right_control": {"x": 0.0, "y": 0.0},
            }
        )
        previous = offset
    if len(keys) < 2:
        raise ValueError("关键帧通道至少需要两个点")
    return {
        "id": uid(),
        "material_id": "",
        "property_type": prop,
        "keyframe_list": keys,
    }


def make_mid_dim_keyframes(
    seg_dur_sec,
    dim_at,
    transition=0.28,
    dim_alpha=0.45,
    dim_scale=1.0,
    base_alpha=1.0,
    base_scale=1.0,
    y_from=None,
    y_to=None,
    fps=25.0,
):
    """Interior dim/scale/relay only. Does not generate entry or exit fading."""
    dur, at, tr = map(_finite, (seg_dur_sec, dim_at, transition))
    if not (0 < at < at + tr < dur):
        raise ValueError("dim transition must be strictly inside segment")
    if not (0 < dim_alpha <= base_alpha <= 1 and dim_scale > 0 and base_scale > 0):
        raise ValueError("invalid dim state")

    begin, finish, duration = (us(t, fps) for t in (at, at + tr, dur))

    def ch(prop, a, b):
        points = [(0, a), (begin, a), (finish, b), (duration, b)]
        return make_keyframe_channel(prop, points, duration)

    result = [ch("KFTypeGlobalAlpha", base_alpha, dim_alpha)]
    if dim_scale != base_scale:
        result += [
            ch("KFTypeScaleX", base_scale, dim_scale),
            ch("KFTypeScaleY", base_scale, dim_scale),
        ]
    if (y_from is None) != (y_to is None):
        raise ValueError("provide both y_from and y_to")
    if y_from is not None:
        result.append(ch("KFTypePositionY", y_from, y_to))
    return result


def check_camera_coverage(sx, sy, x, y, *, fit_x=1., fit_y=1.):
    if not (
        all(math.isfinite(v) for v in (sx, sy, x, y))
        and abs(sx - sy) <= 1e-8
        and min(sx, sy) + 1e-8 >= 1 + max(abs(x), abs(y))
        and sx * fit_x + 1e-8 >= 1 + abs(x)
        and sy * fit_y + 1e-8 >= 1 + abs(y)
    ):
        raise ValueError(
            "主轨请增大等比 scale 或减小 transform 的 X/Y 偏移，以免露出黑边"
        )


def make_camera_zoom_keyframes(
    seg_dur_sec, start=0.0, end=None, zoom=1.2, ramp=0.32, x=0.0, fps=25.0
):
    """Video-only smooth zoom window with optional horizontal room-making shift."""
    dur = _finite(seg_dur_sec)
    end = dur if end is None else _finite(end)
    start, ramp, zoom, x = map(_finite, (start, ramp, zoom, x))
    if not (0 <= start < start + ramp <= end - ramp < end <= dur and zoom > 0):
        raise ValueError("invalid camera window")
    check_camera_coverage(zoom, zoom, x, 0.0)

    def ch(prop, a, b):
        pts = [(0, a), (start, a), (start + ramp, b), (end - ramp, b), (end, a), (dur, a)]
        return _channel(prop, pts, fps)

    out = [ch("KFTypeScaleX", 1.0, zoom), ch("KFTypeScaleY", 1.0, zoom)]
    if x:
        out.append(ch("KFTypePositionX", 0.0, x))
    return out



def make_bg_fade_out_keyframes(seg_dur_sec=None, *, start_alpha=.90, mid_alpha=.55,
                               end_alpha=0., mid_ratio=.55, fps=25., duration_us=None):
    """Sparse native opacity envelope with an optional frame-quantized middle point."""
    if (seg_dur_sec is None) == (duration_us is None) or _finite(fps) <= 0:
        raise ValueError("请指定一个时长和有效帧率")
    duration = us(seg_dur_sec, fps) if duration_us is None else duration_us
    if type(duration) != int or duration <= 0 or not 0 <= end_alpha < start_alpha <= 1:
        raise ValueError("请核对时长及由实变浅的透明度端点")
    points = {0: start_alpha}
    if mid_alpha is not None:
        if not end_alpha <= mid_alpha <= start_alpha or not 0 < mid_ratio < 1:
            raise ValueError("透明度中点越界")
        middle = us(duration / 1e6 * mid_ratio, fps)
        if not 0 < middle < duration:
            raise ValueError("中点与首尾重合，短片段请使用两个端点")
        points[middle] = mid_alpha
    points[duration] = end_alpha
    return [make_keyframe_channel("KFTypeGlobalAlpha", points.items(), duration)]


def camera_curve_handles(duration_us, easing="linear", bezier=(.42, 0., .58, 1.)):
    """Native relative handles: horizontal offsets in µs, vertical offsets per unit change."""
    curves = {
        "linear": None,
        "ease_in": (.42, 0, 1, 1),
        "ease_out": (0, 0, .58, 1),
        "ease_in_out": (.42, 0, .58, 1),
        "sine": (.37, 0, .63, 1),
    }
    if easing == "cubic_bezier":
        x1, y1, x2, y2 = map(_finite, bezier)
        if not all(0 <= v <= 1 for v in (x1, y1, x2, y2)):
            raise ValueError("Bezier controls must be within the unit square")
        controls = x1, y1, x2, y2
    elif easing in curves:
        controls = curves[easing]
    else:
        raise ValueError("unsupported camera easing")

    if controls is None:
        return None
    x1, y1, x2, y2 = controls
    return round(duration_us * x1), y1, round(duration_us * (x2 - 1)), y2 - 1


def sample_keyframe_span(elapsed, duration, start, end, handles=None):
    """Sample one native interval; both handle offsets are relative to their own key."""
    if elapsed <= 0:
        return start
    if elapsed >= duration:
        return end
    if handles is None:
        return start + (end - start) * (elapsed / duration)

    right_x, right_y, left_x, left_y = handles

    def cubic(t, a, b, c, d):
        u = 1 - t
        return u**3 * a + 3*u*u*t * b + 3*u*t*t * c + t**3 * d

    # Native time and value share a Bézier parameter. Invert time before reading value.
    low, high = 0., 1.
    for _ in range(48):
        t = (low + high) * .5
        if cubic(t, 0, right_x, duration + left_x, duration) < elapsed:
            low = t
        else:
            high = t
    return cubic((low + high) * .5, start, start + right_y, end + left_y, end)


def make_slow_camera_drift_keyframes(
    seg_dur_sec=None,
    start_scale=1.0,
    end_scale=1.10,
    start_x=0.0,
    end_x=0.0,
    easing="linear",
    bezier=(0.42, 0.0, 0.58, 1.0),
    fps=25.0,
    *,
    start_y=0.0,
    end_y=0.0,
    duration_us=None,
):
    """Native two-endpoint motion, using handles relative to each local endpoint."""
    if (seg_dur_sec is None) == (duration_us is None):
        raise ValueError("provide exactly one of seg_dur_sec or duration_us")
    if duration_us is None:
        duration_us = us(seg_dur_sec, fps)
    elif _finite(fps) <= 0:
        raise ValueError("fps must be positive")
    start_scale, end_scale, start_x, end_x = map(
        _finite, (start_scale, end_scale, start_x, end_x)
    )
    start_y, end_y = map(_finite, (start_y, end_y))
    check_camera_coverage(start_scale, start_scale, start_x, start_y)
    check_camera_coverage(end_scale, end_scale, end_x, end_y)
    controls = camera_curve_handles(duration_us, easing, bezier)

    def endpoints(prop, start, end):
        channel = make_keyframe_channel(prop, [(0, start), (duration_us, end)], duration_us)
        if controls is not None:
            right_x, right_y, left_x, left_y = controls
            a, b = channel["keyframe_list"]
            a["curveType"] = b["curveType"] = "FreeCurveInOut"
            a["right_control"] = {"x": right_x, "y": (end - start) * right_y}
            b["left_control"] = {"x": left_x, "y": (end - start) * left_y}
        return channel

    result = [endpoints(prop, start_scale, end_scale) for prop in ("KFTypeScaleX", "KFTypeScaleY")]
    if start_x or end_x:
        result.append(endpoints("KFTypePositionX", start_x, end_x))
    if start_y or end_y:
        result.append(endpoints("KFTypePositionY", start_y, end_y))
    return result


def shot_camera_parameters(camera, *, fit_x=1., fit_y=1.):
    """Resolve absolute start/end states once for plan validation, cuts and writing."""
    mode = camera["mode"]
    defaults = {"static": (1., 1.), "cut_in": (1.12, 1.12), "push_in": (1., 1.08),
                "pull_out": (1.10, 1.), "side_shift": (1.24, 1.24)}
    default_start, default_end = defaults[mode]
    if "scale" in camera and ("start_scale" in camera or "end_scale" in camera):
        raise ValueError("scale 与 start_scale/end_scale 只能选一种写法")
    if mode in ("static", "cut_in", "side_shift"):
        scale = camera.get("scale", camera.get("start_scale", camera.get("end_scale", default_start)))
        default_start = default_end = scale
    start = camera.get("start_scale", camera.get("scale", default_start))
    end = camera.get("end_scale", camera.get("scale", default_end))
    sx, sy = camera.get("start_x", 0.), camera.get("start_y", 0.)
    default_x = .20 if mode == "side_shift" and "end_y" not in camera else sx
    ex, ey = camera.get("end_x", default_x), camera.get("end_y", sy)
    check_camera_coverage(start, start, sx, sy, fit_x=fit_x, fit_y=fit_y)
    check_camera_coverage(end, end, ex, ey, fit_x=fit_x, fit_y=fit_y)
    if mode in ("static", "cut_in") and (start, sx, sy) != (end, ex, ey):
        raise ValueError("static/cut_in 须保持恒定构图")
    if (mode == "push_in" and end <= start) or (mode == "pull_out" and end >= start):
        raise ValueError("缓推须放大，缓拉须缩小")
    if mode == "side_shift" and (sx, sy) == (ex, ey):
        raise ValueError("side_shift 须有位置变化")
    return dict(start_scale=start, end_scale=end, start_x=sx, end_x=ex,
                start_y=sy, end_y=ey, easing=camera.get("curve", "linear"))


def source_camera_parameters(camera, geometry):
    """Apply the original source-camera defaults relative to the cover geometry."""
    return dict(start_scale=geometry["scale"], end_scale=1.1 * geometry["scale"],
                start_x=geometry["x"], end_x=geometry["x"],
                start_y=geometry["y"], end_y=geometry["y"]) | camera


def apply_camera_framing(seg, *, scale=1.0, x=0.0, y=0.0):
    """Set a static shot and retain unrelated animation."""
    scale, x, y = map(_finite, (scale, x, y))
    check_camera_coverage(scale, scale, x, y)
    seg["clip"].update(scale={"x": scale, "y": scale}, transform={"x": x, "y": y}, rotation=0.0)
    seg["common_keyframes"] = [
        ch for ch in seg.get("common_keyframes", [])
        if ch["property_type"] not in CAMERA_PROPERTIES and ch["property_type"] != "KFTypeRotation"
    ]
    return seg


def make_side_shift_framing(scale=1.24, *, side="right", shift_x=0.20, shift_y=0.0):
    """Place the subject toward side, leaving room for text opposite it."""
    scale, shift_x, shift_y = map(_finite, (scale, shift_x, shift_y))
    if side not in ("left", "right") or shift_x <= 0:
        raise ValueError("side must be 'left' or 'right' and shift_x must be positive")
    x = shift_x if side == "right" else -shift_x
    check_camera_coverage(scale, scale, x, shift_y)
    return {"scale": scale, "x": x, "y": shift_y}


def make_audio_volume_keyframes(seg_dur_sec, points, fps=25.0):
    duration = us(seg_dur_sec, fps)
    points = [(_finite(t), _finite(v)) for t, v in points]
    offsets = [us(t, fps) for t, _ in points]
    if (
        len(points) < 2
        or offsets[-1] > duration
        or any(a >= b for a, b in itertools.pairwise(offsets))
        or any(not 0 <= v <= 16 for _, v in points)
    ):
        raise ValueError("音量点须在片段内按帧严格递增，线性增益范围为 0–16")
    return [_channel("KFTypeVolume", points, fps)]


def slice_volume_channel(channel, start_us, duration_us):
    """Clip a source-timed linear envelope, including interpolated cut boundaries."""
    points = [(p["time_offset"], p["values"][0]) for p in channel["keyframe_list"]]

    def at(time_us):
        if time_us <= points[0][0]:
            return points[0][1]
        for (left, a), (right, b) in itertools.pairwise(points):
            if time_us <= right:
                return a + (b - a) * (time_us - left) / (right - left)
        return points[-1][1]

    end_us = start_us + duration_us
    local = [(0, at(start_us))]
    local.extend((t - start_us, v) for t, v in points if start_us < t < end_us)
    local.append((duration_us, at(end_us)))
    return make_keyframe_channel("KFTypeVolume", local, duration_us)
