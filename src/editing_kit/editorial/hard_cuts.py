"""Joint editorial cut gate. Source times and the output cut are in microseconds."""

from itertools import pairwise
from math import hypot

from ..jianying.keyframes import camera_curve_handles, sample_keyframe_span, shot_camera_parameters, source_camera_parameters
from ..jianying.native import cover_geometry
from ..media.safety import LEGACY, video_info
from ..media.timing import frame_time, last_frame_offset, shot_stop, source_endpoints, source_range
from ..paths import local_path
from .transitions import transition_material

CODE = "slow_pace_same_frame_hard_cut"


def pacing(tone, rules):
    mode = rules.get("pacing_mode", "auto")
    return (tone or {}).get("pacing", None if mode == "auto" else mode)


def enabled(tone, rules):
    return (tone or {}).get("pacing") == "breathing" or rules.get("forbid_same_frame_hard_cut", False)


def cut_issue(cut, jump, before, after):
    """Compare native endpoint states (position x/y, scale x/y)."""
    if abs(jump) <= 120_000:
        return None
    dx, dy, dsx, dsy = (a-b for a, b in zip(after, before))
    if max(abs(dsx), abs(dsy)) >= .08 - 1e-12 or hypot(dx, dy) >= .04 - 1e-12:
        return None
    return dict(code=CODE, severity="error", cut_us=cut, jump_us=jump,
                reason=f"切点 {cut / 1e6:.6f}s（{cut}µs）同源同构图，源时码跳变 {jump / 1e6:+.6f}s。"
                       "请插入空镜/B-roll遮挡、拉开景别幅度 ≥ 0.08，或加转场过渡。")


def _source_geometry(source, canvas, base_dir):
    # Plans remain queryable before their media is available.
    path = local_path(source["path"], base_dir) if base_dir is not None and source.get("path") else None
    if not canvas or path is None or not path.is_file():
        return {"scale": 1., "x": 0., "y": 0.}
    if source.get("type") == "photo":
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
    else:
        info = video_info(path, policy=LEGACY)
        width, height = info["width"], info["height"]
    return cover_geometry(width, height, canvas["width"], canvas["height"],
                          source.get("anchor_x", .5), source.get("anchor_y", .5))


def _plan_shots(plan, sources, base_dir=None):
    geometry = {}
    fps = plan.get("fps")
    cursor = 0.0
    for decision in plan.get("decisions", []):
        if decision["action"] != "keep":
            continue
        start, end = decision["start_us"], decision["end_us"]
        # Accumulate in seconds just as the compiler does; round the two output boundaries independently.
        sid = decision["source_id"]
        source = sources.get(sid)
        if not isinstance(source, dict):
            source = {"path": source}
        speed = source.get("speed", 1)
        stop = shot_stop(cursor, start, end, speed)
        a, b = (frame_time(t, fps) if fps else round(t * 1e6) for t in (cursor, stop))
        source_span = source_range(start, b-a, speed)
        entry, exit_ = source_endpoints(source_span, decision.get("reverse", False))
        drift = None
        if "camera" in decision:
            drift = shot_camera_parameters(decision["camera"])
        elif "framing" in decision:
            frame = decision["framing"]
        else:
            if sid not in geometry:
                geometry[sid] = _source_geometry(source, plan.get("canvas"), base_dir)
            frame = geometry[sid]
            if "camera" in source:
                drift = source_camera_parameters(source["camera"], frame)
        if drift is None:
            scale = frame.get("scale", 1)
            first = last = (frame.get("x", 0), frame.get("y", 0), scale, scale)
        else:
            first, endpoint = ((drift[k+"_x"], drift[k+"_y"], drift[k+"_scale"], drift[k+"_scale"])
                               for k in ("start", "end"))
            duration = b - a
            curve = camera_curve_handles(duration, drift.get("easing", "linear"), drift.get("bezier", (.42, 0, .58, 1)))
            progress = sample_keyframe_span(last_frame_offset(duration, fps or 25), duration, 0., 1., curve)
            last = tuple(v + (w - v) * progress for v, w in zip(first, endpoint))
        yield decision, a, entry, exit_, first, last
        cursor = stop


def plan_cut_issues(plan, sources=None, *, base_dir=None):
    covers = []
    non_cover = {"transition", "转场", "flower", "花字", "subtitle", "caption", "字幕", "普通字幕", "title", "text"}
    for pack in plan["packaging"]:
        layout = pack["layout"].strip().lower()
        if (pack.get("full_screen") is True and pack.get("visible", True)
                and not pack.get("person_protection") and not pack.get("over_person")
                and pack.get("engine") != "native" and layout not in non_cover):
            start, end = pack["start_us"], pack["end_us"]
            if "fps" in plan:
                start, end = (frame_time(t / 1e6, plan["fps"]) for t in (start, end))
            covers.append((start, end))

    for previous, following in pairwise(_plan_shots(plan, sources or {}, base_dir)):
        prev, _, _, exit_, _, before = previous
        nxt, cut, entry, _, after, _ = following
        if prev["source_id"] != nxt["source_id"] or transition_material(prev.get("native_transition"), plan.get("fps")):
            continue
        issue = cut_issue(cut, entry-exit_, before, after)
        if issue and not any(start <= cut < end for start, end in covers):
            yield issue
