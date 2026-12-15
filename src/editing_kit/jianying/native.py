"""Self-contained native materials and segments."""

import copy
import json
import math
import re
import shutil
from pathlib import Path

from ..paths import DEFAULT_EFFECT_CACHE, effect_cache
from ._primitives import _digest, _finite, _roots, uid, us
from .keyframes import make_audio_volume_keyframes

CACHE_ROOT = DEFAULT_EFFECT_CACHE.expanduser()
REGISTRY = json.loads(
    (Path(__file__).parent / "protocols/macos-11x/animations-registry.json").read_text()
)
NATIVE_ANIM_PRESETS = {
    row["key"]: {
        **next(iter(row["profiles"].values())),
        **row,
        "recommended_duration": next(iter(row["profiles"].values())).get(
            "recommended_duration", 0.25
        ),
    }
    for row in REGISTRY
}


def resolve_native_anim_cache(resource_id, cache_root=None):
    if not re.fullmatch(r"\d+", str(resource_id)):
        raise ValueError("resource_id must be numeric")
    root = effect_cache(cache_root) / str(resource_id)
    if not root.is_dir():
        raise FileNotFoundError(root)
    # Actual payload directories contain both config.json and content.json.
    candidates = [
        p
        for p in root.iterdir()
        if p.is_dir()
        and not p.is_symlink()
        and (p / "config.json").is_file()
        and (p / "content.json").is_file()
    ]
    if len(candidates) != 1:
        raise ValueError(
            f"{root}: expected one complete payload, found {len(candidates)}; select cache_root explicitly"
        )
    return candidates[0]


def bundle_native_anim(preset_key, stage_dir, final_draft_dir, cache_root=None):
    preset = NATIVE_ANIM_PRESETS[preset_key]
    stage, final = _roots(stage_dir, final_draft_dir)
    src = resolve_native_anim_cache(preset["resource_id"], cache_root)
    rel = Path("effects") / preset_key / src.name
    dst = stage / rel
    if dst.exists():
        a = {str(p.relative_to(src)): _digest(p) for p in src.rglob("*") if p.is_file()}
        b = {str(p.relative_to(dst)): _digest(p) for p in dst.rglob("*") if p.is_file()}
        if a != b:
            raise FileExistsError(f"Conflicting animation bundle: {dst}")
    else:
        if any(p.is_symlink() for p in src.rglob("*")):
            raise ValueError("Animation cache contains symlinks")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst)
    return str(final / rel)


def animation_key(key, direction):
    if key not in NATIVE_ANIM_PRESETS:
        matches = [
            r["key"] for r in REGISTRY if r["type"] == direction and key in r["aliases"]
        ]
        if len(matches) != 1:
            raise ValueError(f"Unknown or ambiguous preset: {key}")
        key = matches[0]
    if NATIVE_ANIM_PRESETS[key]["type"] != direction:
        raise ValueError(f"{key} is not {direction}")
    return key


def make_native_animation_material(
    in_preset=None,
    in_dur=None,
    out_preset=None,
    out_dur=None,
    seg_dur_sec=None,
    fps=25.0,
    stage_dir=None,
    final_draft_dir=None,
    cache_root=None,
    profile="commercial-montage",
):
    if not in_preset and not out_preset:
        raise ValueError("at least one native preset required")
    if (stage_dir is None) != (final_draft_dir is None):
        raise ValueError("provide both stage and final, or neither")
    specs = []
    for key, dur, typ in ((in_preset, in_dur, "in"), (out_preset, out_dur, "out")):
        if key is None:
            continue
        key = animation_key(key, typ)
        p = NATIVE_ANIM_PRESETS[key]
        variant = p["profiles"].get(profile, {})
        p = {**p, **variant}
        if dur is None:
            dur = variant.get("default_duration_s", p["recommended_duration"])
        dur = _finite(dur, "animation duration")
        if dur <= 0:
            raise ValueError("animation duration must be positive")
        specs.append((key, dur, p))
    fps = _finite(fps, "fps")
    if fps <= 0:
        raise ValueError("positive fps required")
    frames = [max(1, math.floor(d * fps + 0.5)) for _, d, _ in specs]
    if seg_dur_sec is not None:
        seg_us = us(seg_dur_sec, fps)
        limit = math.floor(0.8 * seg_us)
        if sum(us(1 / fps, fps) for _ in frames) > limit:
            raise ValueError("segment too short for requested animations")
        if sum(frames) * 1e6 / fps > limit:
            factor = limit / (sum(frames) * 1e6 / fps)
            frames = [max(1, math.floor(f * factor)) for f in frames]
        while sum(us(f / fps, fps) for f in frames) > limit:
            i = max(range(len(frames)), key=frames.__getitem__)
            if frames[i] <= 1:
                raise ValueError("no frame-aligned animation budget")
            frames[i] -= 1
    animations = []
    for (key, _, p), f in zip(specs, frames):
        path = (
            bundle_native_anim(key, stage_dir, final_draft_dir, cache_root)
            if stage_dir is not None
            else str(resolve_native_anim_cache(p["resource_id"], cache_root))
        )
        rid = p["resource_id"]
        animations.append(
            {
                "anim_adjust_params": None,
                "category_id": p["category_id"],
                "category_name": p["category_name"],
                "duration": us(f / fps, fps),
                "id": p.get("id", rid),
                "material_type": "sticker",
                "name": p["name"],
                "panel": "",
                "path": path,
                "platform": "all",
                "request_id": "",
                "resource_id": rid,
                "source_platform": p.get("source_platform", 1),
                "start": 0,
                "third_resource_id": p.get("third_resource_id", rid),
                "type": p["type"],
            }
        )
    return {
        "animations": animations,
        "id": uid(),
        "multi_language_current": "none",
        "type": "sticker_animation",
    }


def make_text_segment(
    material_id,
    start,
    end,
    *,
    x=0.0,
    y=-0.72,
    scale=1.0,
    alpha=1.0,
    render_index=17,
    visible=True,
    animations=(),
    keyframes=(),
    fps=25.0,
):
    a, b = us(start, fps), us(end, fps)
    if b <= a:
        raise ValueError("segment must span at least one frame")
    if not 0 <= alpha <= 1 or scale <= 0:
        raise ValueError("invalid clip state")
    return {
        "id": uid(),
        "material_id": material_id,
        "target_timerange": {"start": a, "duration": b - a},
        "source_timerange": None,
        "common_keyframes": copy.deepcopy(list(keyframes)),
        "keyframe_refs": [],
        "extra_material_refs": [
            m["id"] if isinstance(m, dict) else m for m in animations
        ],
        "clip": {
            "alpha": alpha,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": scale, "y": scale},
            "transform": {"x": x, "y": y},
        },
        "uniform_scale": {"on": True, "value": 1.0},
        "speed": 1.0,
        "volume": 0.0,
        "last_nonzero_volume": 1.0,
        "visible": visible,
        "render_index": render_index,
        "track_attribute": 0,
        "track_render_index": 0,
        "reverse": False,
        "is_tone_modify": False,
        "hdr_settings": None,
        "enable_adjust": True,
        "enable_lut": True,
        "enable_color_curves": True,
        "enable_color_wheels": True,
    }


def make_media_segment(
    material_id,
    start,
    end,
    src_in,
    src_out,
    *,
    speed=1.0,
    geometry=None,
    fps=30.0,
    render_index=0,
):
    if not math.isfinite(speed) or speed <= 0 or src_in < 0 or src_out <= src_in:
        raise ValueError("invalid source/rate")
    s = make_text_segment(material_id, start, end, render_index=render_index, fps=fps)
    target_dur = s["target_timerange"]["duration"]
    source_dur = target_dur if abs(speed - 1.0) < 1e-9 else round(target_dur * speed)
    s.update(
        source_timerange={"start": round(src_in * 1e6), "duration": source_dur},
        speed=speed,
    )
    if geometry:
        s["clip"].update(
            scale={"x": geometry["scale"], "y": geometry["scale"]},
            transform={"x": geometry["x"], "y": geometry["y"]},
        )
    return s


def make_photo_material(path, dur_us=10_800_000_000, width=1920, height=1080):
    if dur_us <= 0 or width <= 0 or height <= 0:
        raise ValueError("positive duration and dimensions required")
    mid = uid()
    return {
        "id": mid,
        "local_material_id": uid(),
        "material_id": mid,
        "material_name": Path(path).name,
        "type": "photo",
        "path": str(path),
        "media_path": "",
        "duration": dur_us,
        "height": height,
        "width": width,
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "audio_fade": None,
        "crop": {
            "upper_left_x": 0,
            "upper_left_y": 0,
            "upper_right_x": 1,
            "upper_right_y": 0,
            "lower_left_x": 0,
            "lower_left_y": 1,
            "lower_right_x": 1,
            "lower_right_y": 1,
        },
        "crop_ratio": "free",
        "crop_scale": 1,
    }


def make_speed_material(speed=1.0):
    """Constant time speed for silent visual media. Never retime spoken footage."""
    speed = _finite(speed)
    if speed <= 0:
        raise ValueError("speed must be positive")
    return {
        "id": uid(),
        "type": "speed",
        "mode": 0,
        "speed": speed,
        "curve_speed": None,
    }


def make_audio_material(path, dur_us, *, kind="music", name=None):
    if type(dur_us) is not int or dur_us <= 0 or kind not in ("music", "extract_music"):
        raise ValueError(
            "positive integer microseconds and a supported audio kind required"
        )
    return {
        "id": uid(),
        "local_material_id": uid(),
        "path": str(path),
        "name": name or Path(path).stem,
        "type": kind,
        "duration": dur_us,
        "wave_points": [],
    }


def make_audio_fade_material(fade_in_sec, fade_out_sec, fps=25.0):
    fade = {"id": uid(), "type": "audio_fade"}
    for key, seconds in (
        ("fade_in_duration", fade_in_sec),
        ("fade_out_duration", fade_out_sec),
    ):
        duration = us(seconds, fps)
        if duration:
            fade[key] = duration
    if len(fade) == 2:
        raise ValueError("fade must span at least one frame")
    return fade


def make_audio_segment(
    material, start, end, *, src_in=0.0, volume=1.0, fade=None, points=(), fps=25.0
):
    seg = make_media_segment(
        material["id"], start, end, src_in, src_in + end - start, fps=fps
    )
    length = seg["target_timerange"]["duration"]
    if seg["source_timerange"]["start"] + length > material["duration"]:
        raise ValueError("音频源区间超出素材，请缩短或更换音频")
    volume = _finite(volume)
    if not 0 <= volume <= 16:
        raise ValueError("音量范围为 0–16")
    seg.update(clip=None, volume=volume)
    if fade:
        durations = [fade.get(k, 0) for k in ("fade_in_duration", "fade_out_duration")]
        if (
            fade.get("type") != "audio_fade"
            or not fade.get("id")
            or not all(type(v) is int and v >= 0 for v in durations)
            or not 0 < sum(durations) <= length
        ):
            raise ValueError("请将淡入和淡出限制在片段时长内")
        seg["extra_material_refs"].append(fade["id"])
    if points:
        seg["common_keyframes"] = make_audio_volume_keyframes(length / 1e6, points, fps)
        seg["volume"] = seg["common_keyframes"][0]["keyframe_list"][0]["values"][0]
    return seg


def pack_non_overlapping_tracks(segments, base_render_index=17):
    tracks = []
    ends = []
    for original in sorted(
        segments, key=lambda s: (s["target_timerange"]["start"], s["id"])
    ):
        s = copy.deepcopy(original)
        a = s["target_timerange"]["start"]
        d = s["target_timerange"]["duration"]
        if a < 0 or d <= 0:
            raise ValueError("invalid segment interval")
        row = next((i for i, e in enumerate(ends) if e <= a), len(ends))
        if row == len(ends):
            ends.append(0)
            tracks.append(
                {
                    "id": uid(),
                    "type": "text",
                    "name": f"flower|花字 {chr(65 + row)}",
                    "flag": 0,
                    "attribute": 0,
                    "is_default_name": False,
                    "segments": [],
                }
            )
        s["render_index"] = base_render_index + row
        tracks[row]["segments"].append(s)
        ends[row] = a + d
    return tracks


def cover_geometry(sw, sh, width, height, anchor_x=0.5, anchor_y=0.5):
    sw, sh, width, height = map(float, (sw, sh, width, height))
    if min(sw, sh, width, height) <= 0 or not all(
        0 <= a <= 1 for a in (anchor_x, anchor_y)
    ):
        raise ValueError("invalid dimensions/anchor")
    contain = min(width / sw, height / sh)
    cover = max(width / sw, height / sh)
    # Even pixel dimensions used by yuv420p preview; scale native conservatively.
    rw = math.ceil(sw * cover / 2) * 2
    rh = math.ceil(sh * cover / 2) * 2
    cover = max(rw / sw, rh / sh)
    rw = sw * cover
    rh = sh * cover
    tx = (rw - width) * (1 - 2 * anchor_x) / width
    ty = -(rh - height) * (1 - 2 * anchor_y) / height
    return {
        "scale": cover / contain,
        "x": tx,
        "y": ty,
        "render_width": rw,
        "render_height": rh,
        "crop_x": (rw - width) * anchor_x,
        "crop_y": (rh - height) * anchor_y,
    }
