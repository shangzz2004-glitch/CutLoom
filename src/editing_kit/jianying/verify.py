from __future__ import annotations

import copy
import json
import math
import re
import struct
from dataclasses import replace
from decimal import Decimal
from functools import lru_cache
from itertools import groupby
from statistics import median
from pathlib import Path

from ..editorial import hard_cuts, safe_zones
from ..editorial.profiles import load_profile, profile_rules
from ..editorial.validation import load_json, load_schema, schema_errors
from ..media.shot_handles import check_shot_bindings
from ..media.opacity import fully_opaque
from ..media.timing import last_frame_offset, source_endpoints
from ..media.safety import (
    LEGACY,
    STRICT,
    MediaPolicy,
    _resource_path,
    export_checks,
    export_report,
    file_sha256,
    probe_voice_audio,
    video_stream_hash,
)
from ..media import visual_timeline as visual
from ..media.safety import media_errors
from ..media.person_matting import (BG_TRACK, FG_TRACK, verify_foreground_segment, verify_sandwich_tracks)
from subprocess import SubprocessError
from ..motion.contracts import physical_frame_count_ok
from .keyframes import CAMERA_PROPERTIES, check_camera_coverage
from .calibration import render_bounds, render_font_px, segment_state as _state
from .native import REGISTRY
from .typography import (
    default_px_per_unit,
    rich_runs,
    native_text_extent,
    verify_font_glyphs,
)

NAMES = [
    "track_non_overlap",
    "single_line_text",
    "keyframes_valid",
    "uniform_text_scale",
    "broll_flower_exclusive",
    "ordinary_flower_exclusive",
    "text_safe_area",
    "text_boxes_non_overlap",
    "all_asset_paths_exist",
    "hidden_backup_valid",
    "native_animation_integrity",
    "voice_edl_alignment",
]
ALLOWED = CAMERA_PROPERTIES | {"KFTypeGlobalAlpha"}


def _dense_camera_window(keys, prop, duration):
    count = len(keys)
    if count <= 2:
        return False
    span = keys[-1]["time_offset"] - keys[0]["time_offset"]
    # Inspect every four-point window so a long hold cannot dilute a local burst.
    local_burst = any(
        last["time_offset"] - first["time_offset"] < 1_500_000
        for first, last in zip(keys, keys[3:])
    )
    if span >= 500_000 * (count - 1) and not local_burst:
        return False

    # A native zoom window has one excursion and return, with optional
    # two-point holds at the base, at the peak, and after the return.
    base = 1.0 if prop.startswith("KFTypeScale") else 0.0
    if keys[0]["time_offset"] == 0 and 0 <= duration - keys[-1]["time_offset"] <= 1:
        holds = [(value, len(list(group))) for value, group in
                 groupby(k["values"][0] for k in keys)]
        if (len(holds) == 3 and holds[0][0] == holds[-1][0] == base
                and all(length <= 2 for _, length in holds)):
            return False
    return True


def _stepwise_or_dense_volume(keys):
    if len(keys) > 6 or any(
        last["time_offset"] - first["time_offset"] < 1_500_000
        for first, last in zip(keys, keys[3:])
    ):
        return True

    # Compare decimal gains so a written 0.08 step stays on the inclusive boundary.
    limit = Decimal("0.08")
    gains = [Decimal(str(float(key["values"][0]))) for key in keys]
    previous_small = False
    for left, right in zip(gains, gains[1:]):
        small = 0 < abs(right - left) <= limit
        if previous_small and small:
            return True
        previous_small = small
    return False


def _read(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as e:
        raise ValueError(
            f"{p}: not plaintext JSON; do not decrypt. Use plaintext subdraft or exported MP4. {e}"
        ) from e


def _interval(s):
    r = s["target_timerange"]
    return r["start"], r["start"] + r["duration"]


def _overlap(a, b):
    return max(a[0], b[0]) < min(a[1], b[1])


def _has_visible_alpha(segment, minimum=0):
    channels = [
        ch
        for ch in segment.get("common_keyframes", [])
        if ch.get("property_type") == "KFTypeGlobalAlpha"
    ]
    if not channels:
        return (segment.get("clip") or {}).get("alpha", 1) > minimum
    return any(
        isinstance(value, (int, float)) and value > minimum
        for channel in channels
        for key in channel.get("keyframe_list", [])
        for value in key.get("values", [])
    )


def _role(t):
    n = t.get("name", "")
    prefix = n.split("|", 1)[0]
    if prefix in ("backup", "broll", "ordinary", "flower", "diagram_label"):
        return prefix
    if t.get("attribute") == 1 and ("备用" in n or "隐藏" in n):
        return "backup"
    if n == "broll_bg|人物背后空镜" and t.get("type") == "video":
        return "other"
    if "空镜" in n:
        return "broll"
    if "普通字幕" in n or "极宋普通" in n:
        return "ordinary"
    return "flower" if t.get("type") == "text" else "other"


def read_segment_bounds(segment, material, canvas, time_us, *, strategy=None, px_per_unit=None,
                        resolve_font=Path):
    """Read the unrotated text safety box or contained video rectangle at local time_us."""
    width, height = canvas["width"], canvas["height"]
    if "content" in material:
        extent = native_text_extent(json.loads(material["content"]), strategy, width, height,
                                    px_per_unit, resolve_font)
    else:
        fit = min(width / material["width"], height / material["height"])
        extent = material["width"] * fit, material["height"] * fit
    return render_bounds(_state(segment, time_us), width, height, extent)


def _draft_cut_issues(draft, main, resolve):
    """Inspect the two displayed shots and the compositing state at their shared cut."""
    mats = draft["materials"]
    videos = {m["id"]: m for m in mats["videos"]}
    shots = visual.active(main)
    paths = {mid: resolve(videos[mid]["path"]) for mid in {s["material_id"] for s in shots}}
    transitions = {m["id"] for m in mats.get("transitions", []) if m.get("duration", 0) > 0}
    masks = {m["id"] for m in mats.get("masks", [])}
    canvas = draft["canvas_config"]
    width, height = canvas["width"], canvas["height"]
    overlays = []
    free_order = draft.get("free_render_index_mode_on", False)
    tracks = draft["tracks"] if free_order else draft["tracks"][draft["tracks"].index(main)+1:]
    opaque = lru_cache(maxsize=None)(fully_opaque)
    for track in tracks:
        if track is main:
            continue
        name = track.get("name", "")
        if track["type"] != "video" or name in (visual.ATM, visual.PIP, visual.RIM, FG_TRACK, BG_TRACK, "古金托线"):
            continue
        for seg in visual.active(track):
            material = videos[seg["material_id"]]
            if (masks.intersection(seg.get("extra_material_refs", []))
                    or (seg.get("clip") or {}).get("rotation", 0)):
                continue
            sw, sh = material.get("width", 0), material.get("height", 0)
            if sw <= 0 or sh <= 0:
                continue
            fit = min(width / sw, height / sh)
            overlays.append((*_interval(seg), seg, fit*sw/width, fit*sh/height))

    def covered(cut, incoming):
        for start, stop, seg, w, h in overlays:
            if free_order and seg.get("render_index", 0) <= incoming.get("render_index", 0):
                continue
            if start <= cut < stop:
                x, y, sx, sy, alpha = _state(seg, cut-start)
                if (alpha >= 1 and w*sx >= 1+abs(x)-1e-9 and h*sy >= 1+abs(y)-1e-9
                        and opaque(resolve(videos[seg["material_id"]]["path"]))):
                    return True
        return False

    for prev, nxt in zip(shots, shots[1:]):
        cut = _interval(nxt)[0]
        if cut != _interval(prev)[1] or paths[prev["material_id"]] != paths[nxt["material_id"]]:
            continue
        # A native transition attached to the outgoing segment covers its end only.
        if transitions.intersection(prev.get("extra_material_refs", [])):
            continue
        _, exit_ = source_endpoints(prev["source_timerange"], prev.get("reverse", False))
        entry, _ = source_endpoints(nxt["source_timerange"], nxt.get("reverse", False))
        jump = entry - exit_
        before = _state(prev, last_frame_offset(prev["target_timerange"]["duration"], draft.get("fps", 25)))
        after = _state(nxt, 0)
        issue = hard_cuts.cut_issue(cut, jump, before[:4], after[:4])
        if issue and not covered(cut, nxt):
            yield issue


def _has_opening_hook(tracks, main, fps):
    """Inspect displayed frames in [0, 10s), using the same motion threshold as strict V4."""
    times = [math.floor(frame * 1e6 / fps + 0.5) for frame in range(math.ceil(10 * fps))]
    camera = []
    for track in tracks:
        if track.get("attribute", 0) & 1:
            continue
        name = track.get("name", "")
        overlay = (
            track["type"] == "text" and name.startswith(("flower|", visual.MID))
            or track["type"] == "video" and (
                name in ("broll_video|空镜画面", BG_TRACK, visual.OVERLAY)
                or name.startswith("motion|")
                or re.fullmatch(r"HTML[^\s·]+ · 代码解说底片（纯图无字）", name)
            )
        )
        if track is not main and not overlay:
            continue
        for seg in track.get("segments", []):
            start, end = _interval(seg)
            if start >= 10_000_000 or not seg.get("visible", True):
                continue
            for tm in times:
                if start <= tm < min(end, 10_000_000):
                    state = _state(seg, tm - start)
                    if state[-1] > .05:
                        if overlay:
                            return True
                        camera.append(state[:4])
    return any(max(axis) - min(axis) >= .02 - 1e-8 for axis in zip(*camera))


def read_timeline(root):
    # Never substitute a sibling for an encrypted primary timeline.
    primary = root / "draft_info.json"
    data = _read(primary if primary.exists() else root / "draft_content.json")
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("tracks"), list)
        or not isinstance(data.get("materials"), dict)
    ):
        raise TypeError(
            "Expected one plaintext timeline; nested drafts must be verified separately"
        )
    return data


def spoken_speed_error(seg, speeds):
    refs = [speeds[r] for r in seg.get("extra_material_refs", []) if r in speeds]
    if (
        seg.get("speed", 1) != 1
        or seg.get("reverse")
        or any(
            m.get("mode") != 0
            or m.get("speed") != 1
            or m.get("curve_speed") not in (None, {})
            for m in refs
        )
    ):
        return (
            "口播主轨请恢复正放 1.0 倍并移除时间变速曲线；推拉用等比缩放和位置关键帧。"
        )


def voice_playback_error(track, segment):
    gain = segment.get("volume", 1)
    if (
        track.get("attribute", 0) != 0
        or not segment.get("visible", True)
        or type(gain) not in (int, float)
        or not math.isfinite(gain)
        or gain <= 0
    ):
        return "独立人声必须启用轨道和片段，音量须大于零"
    for channel in segment.get("common_keyframes", []):
        if channel.get("property_type") == "KFTypeVolume" and not any(
            k["values"][0] > 0 for k in channel["keyframe_list"]
        ):
            return "独立人声音量关键帧全段静音"
    return None


def narrative_fade_errors(tracks, materials, expected_tracks=()):
    audio = {t["id"]: t for t in tracks if t["type"] == "audio"}
    narrative = set(expected_tracks)
    if any(t.get("name", "").startswith("bgm|升华") for t in audio.values()):
        narrative.update(
            i for i, t in audio.items() if t.get("name", "").startswith("bgm|叙事")
        )
    fades = {
        m["id"]: m
        for m in materials.get("audio_fades", [])
        if m.get("type") == "audio_fade"
    }
    errors = []
    for ident in narrative:
        segments = audio.get(ident, {}).get("segments", [])
        if not segments:
            errors.append("两段式配乐缺少叙事淡出片段")
            continue
        last = max(segments, key=lambda s: _interval(s)[1])
        duration = last["target_timerange"]["duration"]
        if any(
            0 < fades[r].get("fade_out_duration", 0) <= duration
            for r in last.get("extra_material_refs", [])
            if r in fades
        ):
            continue
        for channel in last.get("common_keyframes", []):
            if channel.get("property_type") != "KFTypeVolume":
                continue
            keys = channel.get("keyframe_list", [])
            if (
                len(keys) >= 2
                and keys[-1]["values"] == [0]
                and any(
                    k["values"][0] > 0
                    and 0 <= k["time_offset"] < keys[-1]["time_offset"] <= duration
                    for k in keys[:-1]
                )
            ):
                break
        else:
            errors.append("叙事 BGM 末段缺少有效的原生淡出引用或音量淡出关键帧")
    return errors


def _voice_alignment(tracks, main, materials, audit, duration):
    bindings = audit.get("voice_tracks", {})
    tracks_by_id = {t["id"]: t for t in tracks}
    errors = []
    if bindings.keys() - tracks_by_id.keys():
        errors.append("草稿缺少已绑定的独立人声轨")
    audio_ids = {
        m["id"] for m in materials.get("audios", []) if m.get("type") == "extract_music"
    }
    pictures = sorted(main.get("segments", []), key=lambda s: _interval(s)[0])
    sources = audit.get("picture_sources", {})
    for track in tracks:
        binding = bindings.get(track["id"], {})
        if track.get("type") != "audio":
            if binding:
                errors.append("人声绑定未引用音轨")
            continue
        segments = sorted(track.get("segments", []), key=lambda s: _interval(s)[0])
        name = track.get("name", "").lower()
        if not (
            binding
            or "人声" in name
            or "voice" in name
            or "旁白" in name
            or any(s["material_id"] in audio_ids for s in segments)
        ):
            continue
        for segment in segments:
            issue = voice_playback_error(track, segment)
            if issue:
                errors.append(f"{segment['id']}: {issue}")
        if binding.get("timeline") == "output":
            expected = [(0, duration, 0, duration)]
        else:
            selected = pictures
            if binding:
                sid = binding.get("source_id")
                if (
                    binding.get("timeline") != "source"
                    or sid is None
                    or any(s["id"] not in sources for s in pictures)
                ):
                    errors.append("人声的源时间轴绑定不完整")
                selected = [s for s in pictures if sources.get(s["id"]) == sid]
            expected = [
                (
                    s["target_timerange"]["start"],
                    s["target_timerange"]["duration"],
                    s["source_timerange"]["start"],
                    s["source_timerange"]["duration"],
                )
                for s in selected
            ]
        actual = [
            (
                s["target_timerange"]["start"],
                s["target_timerange"]["duration"],
                s["source_timerange"]["start"],
                s["source_timerange"]["duration"],
            )
            for s in segments
        ]
        if (
            not expected
            or actual != expected
            or any(s.get("speed", 1) != 1 or s.get("reverse") for s in segments)
        ):
            errors.append(f"{track['name']}: 独立人声与画面 EDL 的源或成片边界不一致")
    return errors


def _verify_motion(tracks, bindings, materials, fps, actual):
    segments = {}
    text = {}
    errors = []
    for track in tracks:
        is_motion = track.get("name", "").startswith("motion|")
        for seg in track["segments"]:
            if is_motion:
                segments[seg["id"]] = seg
                if (
                    track["type"] != "video"
                    or track.get("attribute", 0)
                    or not seg.get("visible", True)
                    or not _has_visible_alpha(seg)
                ):
                    errors.append("动效贴层须为独立可见视频轨")
            elif (
                track["type"] == "text"
                and not track.get("attribute", 0)
                and seg.get("visible", True)
                and _has_visible_alpha(seg)
            ):
                text[seg["id"]] = seg
    if set(segments) != set(bindings):
        return errors + ["动效轨与回贴记录不一致"]
    for sid, seg in segments.items():
        row = bindings[sid]
        first, stop = row["frames"]
        expected = tuple(math.floor(i * 1e6 / fps + 0.5) for i in (first, stop))
        mat = materials[seg["material_id"]]
        if (
            _interval(seg) != expected
            or not physical_frame_count_ok(
                row["actual_frames"], stop - first, fps, row.get("tail_hold_sec", 0)
            )
            or row.get("tail_hold_sec", 0) != mat.get("tail_hold_sec", 0)
            or abs(mat["duration"] - row["actual_frames"] * 1e6 / fps) > 1
            or seg.get("source_timerange", {}).get("start") != 0
            or seg.get("speed") != 1
            or actual(row["artifact_path"]) != actual(mat["path"])
            or mat.get("type") != "video"
            or mat.get("editable_boundary", "derived_fixed") != "derived_fixed"
            or mat.get("motion_alpha") != row["alpha_check"]["required"]
        ):
            errors.append(f"{sid}: 动效素材、全局帧或源区间与回贴记录不一致")
        for slot, text_id in row["slots"].items():
            if text_id not in text or _interval(text[text_id]) != expected:
                errors.append(f"{slot}: 原生文字槽缺失、隐藏、全透明或与贴层不同帧")
    return errors


def _restored_backup(tracks, duration, errors):
    # Exercise the same two visibility controls an editor would toggle.
    text_tracks = copy.deepcopy([t for t in tracks if t["type"] == "text"])
    for track in text_tracks:
        restore = track.get("name", "").startswith("backup|")
        track["attribute"] = 0 if restore else 1
        for seg in track["segments"]:
            seg["visible"] = restore
    restored = []
    for track in text_tracks:
        if track["attribute"]:
            continue
        previous_end = 0
        for seg in sorted(track["segments"], key=lambda s: _interval(s)[0]):
            a, b = _interval(seg)
            if not previous_end <= a < b <= duration:
                errors.append(f"{seg['id']}: 恢复的字幕轨内重叠或越界")
            if not _has_visible_alpha(seg, 0.05):
                errors.append(f"{seg['id']}: 恢复后的字幕完全透明")
            previous_end = max(b, previous_end)
            if seg["visible"]:
                restored.append((seg, "restored_backup"))
    if not restored:
        errors.append("缺少可恢复的 backup| 全字幕段")
    return restored


def _flower_sizes(
    tracks, contents, actual, strategy, px_per_unit, width, height, limits
):
    schema = load_schema("profile")["properties"]["verification"]["properties"][
        "flower_size_distribution"
    ]
    errors = schema_errors(limits, schema)
    if errors:
        return errors
    all_sizes, representatives = [], []
    for track in tracks:
        if (
            track["type"] != "text"
            or track.get("attribute", 0) & 1
            or _role(track) != "flower"
        ):
            continue
        for seg in track["segments"]:
            if not seg.get("visible", True):
                continue
            if not _has_visible_alpha(seg, 0.05):
                errors.append(f"{seg['id']}: 活跃花字完全透明")
                continue
            styles = [
                style
                for style, text in rich_runs(contents[seg["material_id"]])
                if text.strip() and style.get("fill", {}).get("alpha", 1) > 0.05
            ]
            if not styles:
                errors.append(f"{seg['id']}: 活跃花字缺少可见文字")
                continue
            times = {0} | {
                key["time_offset"]
                for ch in seg.get("common_keyframes", [])
                if ch["property_type"] == "KFTypeScaleY"
                for key in ch["keyframe_list"]
            }
            scale = min(_state(seg, t)[3] for t in times)
            sizes = []
            for st in styles:
                sizes.append(render_font_px(strategy, st["size"], width, height,
                                            font=actual(st["font"]["path"]), px_per_unit=px_per_unit) * scale)
            main = max(
                range(len(styles)),
                key=lambda i: styles[i]["range"][1] - styles[i]["range"][0],
            )
            representatives.append(sizes[main])
            all_sizes.extend(sizes)
    if all_sizes:
        measured = dict(
            min_max_px=max(all_sizes),
            min_median_px=median(representatives),
            min_segment_px=min(all_sizes),
        )
        for key, value in measured.items():
            if value + 1e-6 < limits[key]:
                errors.append(
                    f"活跃花字 {key} 实测 {value:.2f}px，要求 ≥{limits[key]}px"
                )
    return errors


def _verify(root, data, final_draft_dir, policy, use_profile, platform=None):
    if (root / "Timelines").exists() or (root / ".locked").exists():
        raise ValueError("草稿含运行锁或嵌套时间线，请选择独立明文草稿")
    d = data
    if d["materials"].get("drafts"):
        raise ValueError("请单独验收嵌套时间线")
    meta = load_json(root / "draft_meta_info.json")
    audit = meta.get("editing_kit", {})
    cutaway_ids = visual.standalone_cutaways(d['tracks'])
    strict_opening = use_profile or policy == STRICT
    profile = None
    if use_profile or (
        policy == STRICT and audit.get("verification_policy") == "profile"
    ):
        profile = load_profile(audit["profile"])
        policy = replace(policy, **profile.get("verification", {}))
    rules = profile.get("editorial_rules", {}) if profile else profile_rules(audit.get("profile"))
    targets = safe_zones.platform_targets(platform, rules)
    strategy = audit.get("strategy", "montage_canvas")
    margin = audit.get("margin_px", 36.0)
    final = Path(final_draft_dir).resolve() if final_draft_dir else root
    errs = {k: [] for k in NAMES}
    if (
        final_draft_dir
        and meta.get("draft_fold_path")
        and Path(meta["draft_fold_path"]).resolve() != final
    ):
        errs["all_asset_paths_exist"].append("元信息中的最终目录不匹配")

    def err(i, message):
        bucket = errs[NAMES[i - 1]]
        if len(bucket) < 100:
            bucket.append(str(message))

    def actual(path, directory=False):
        return _resource_path(root, path, final, directory=directory)

    mats = d["materials"]
    texts = {}
    allids = {}
    anims = {}
    valid_channels = {}
    for key, values in mats.items():
        if not isinstance(values, list):
            continue
        for m in values:
            if not isinstance(m, dict):
                continue
            mid = m.get("id")
            if mid in allids:
                err(11, f"duplicate material ID: {mid}")
            if mid:
                allids[mid] = m
            if key == "texts":
                texts[mid] = m
            if key == "material_animations":
                anims[mid] = m
    ids_by_kind = {
        key: {m.get("id") for m in mats.get(key, [])}
        for key in ("videos", "audios", "texts")
    }
    contents = {}
    for mid, m in texts.items():
        try:
            c = json.loads(m["content"])
            text = c["text"]
            styles = c["styles"]
            if not isinstance(text, str) or not styles:
                raise ValueError("empty styles/text schema")
            if "\n" in text or "\r" in text:
                err(2, f"{mid}: single-box newline")
            for style, run_text in rich_runs(c):
                if not math.isfinite(style["size"]) or style["size"] <= 0:
                    raise ValueError("invalid text size")
                missing = verify_font_glyphs(actual(style["font"]["path"]), run_text)
                if missing:
                    err(2, f"{mid}: 字体缺字 {missing}")
            contents[mid] = c
        except (ValueError, KeyError, TypeError, OSError) as e:
            err(2, f"{mid}: invalid rich text: {e}")
    # Paths include every run and secondary font, not only first font_path.
    for key, values in mats.items():
        if not isinstance(values, list):
            continue
        for m in values:
            if not isinstance(m, dict):
                continue
            paths = []
            if key in ("videos", "audios", "images"):
                if not m.get("path"):
                    err(9, f"{key}:{m.get('id')}: missing media path")
                paths += [m.get("path", ""), m.get("media_path", "")]
            if key == "fonts":
                if not m.get("path"):
                    err(9, f"{m.get('id')}: empty font path")
                paths += [m.get("path", "")]
            if key == "texts":
                paths += [m.get("font_path", "")] + [
                    f.get("path", "") for f in m.get("fonts", [])
                ]
                paths += [
                    st.get("font", {}).get("path", "")
                    for st in contents.get(m.get("id"), {}).get("styles", [])
                ]
                if not m.get("font_path"):
                    err(9, f"{m.get('id')}: no persisted font_path")
            for path in paths:
                if path and not actual(path).is_file():
                    err(9, f"missing file: {path}")
    duration = d.get("duration", 0)
    fps = d.get("fps", 25.0)
    if (
        not isinstance(duration, int)
        or duration <= 0
        or not isinstance(fps, (int, float))
        or not math.isfinite(fps)
        or fps <= 0
    ):
        raise ValueError("positive integer duration and finite fps required")
    width = d.get("canvas_config", {}).get("width", 0)
    height = d.get("canvas_config", {}).get("height", 0)
    if width <= 0 or height <= 0:
        raise ValueError(
            "Explicit canvas width/height required for calibrated geometry"
        )
    px_per_unit = audit.get("px_per_unit", default_px_per_unit(width, height))
    if strategy in ("commercial_px", "montage_canvas") and width < height and px_per_unit >= 9:
        raise ValueError("竖屏字号标定须小于 9.0")
    if not (0 <= margin < min(width, height) / 2 and px_per_unit > 0):
        raise ValueError("invalid geometry calibration")
    mx, my = audit.get("margin_x_px", margin), audit.get("margin_y_px", margin)
    if not (0 <= mx < width / 2 and 0 <= my < height / 2):
        raise ValueError("样式安全区越界")
    active = []
    ivs = {"broll": [], "ordinary": [], "flower": []}
    backup = []
    eligible = 0
    in_count = 0
    out_count = 0
    used_native = set()
    track_order = d["tracks"]
    if d.get("free_render_index_mode_on"):
        # In free-layer mode a named main track can follow an insert in the track list.
        track_order = sorted(track_order, key=lambda t: t.get("name") not in ("主画面", "混剪镜头"))
    first_video = next(
        (
            t
            for t in track_order
            if t.get("type") == "video"
            and t.get("attribute", 0) == 0
            and not t.get("name", "").startswith("motion|")
            and any(
                s.get("visible", True)
                and s.get("material_id") in ids_by_kind["videos"]
                and s.get("target_timerange", {}).get("duration", 0) > 0
                for s in t.get("segments", [])
            )
        ),
        None,
    )
    has_voice = any(
        t.get("type") == "audio" and "人声" in t.get("name", "") for t in d["tracks"]
    )
    speeds = {m["id"]: m for m in mats.get("speeds", [])}
    for issue in narrative_fade_errors(
        d["tracks"], mats, audit.get("narrative_bgm_tracks", [])
    ):
        err(11, issue)
    if not first_video:
        err(1, "缺少活跃可见的主画面")
    if first_video:
        errs["voice_edl_alignment"].extend(
            _voice_alignment(d["tracks"], first_video, mats, audit, duration)
        )
        cursor = 0
        for seg in sorted(first_video["segments"], key=lambda s: _interval(s)[0]):
            start, end = _interval(seg)
            if seg.get("visible", True) is False:
                err(1, "主画面存在隐藏片段")
            if not _has_visible_alpha(seg):
                err(1, f"{seg['id']}: 缺少活跃可见的主画面，片段全透明")
            if start != cursor:
                err(1, "主画面区间不连续")
            cursor = end
        if cursor != duration:
            err(1, "主画面未覆盖至片尾")
    for speed in speeds.values():
        if speed.get("mode") != 0 or speed.get("curve_speed") not in (None, {}):
            err(3, "11.x 不支持直写曲线变速")
    seen_segments = set()
    for ti, t in enumerate(d["tracks"]):
        role = _role(t)
        mid_title = t.get('name', '').startswith(visual.MID)
        segments = t.get("segments", [])
        end = -1
        if role == "backup":
            backup.append(t)
        for s in sorted(segments, key=lambda s: s["target_timerange"]["start"]):
            sid = s.get("id", f"track {ti}")
            a, b = _interval(s)
            dur = b - a
            if not s.get("id") or sid in seen_segments:
                err(1, f"{sid}: 片段标识为空或重复")
            seen_segments.add(sid)
            kind = t.get("type")
            bucket = {"video": "videos", "audio": "audios", "text": "texts"}.get(kind)
            if bucket and s.get("material_id") not in ids_by_kind[bucket]:
                err(9, f"{sid}: material_id 未引用 {bucket}")
            if (
                not (isinstance(a, int) and isinstance(b, int))
                or a < 0
                or dur <= 0
                or b > duration
            ):
                err(1, f"{sid}: invalid/out-of-timeline interval {a},{b}")
            if a < end:
                err(1, f"{sid}: track {ti} overlaps previous interval")
            end = max(end, b)
            if s.get("material_id") not in allids:
                err(9, f"{sid}: unresolved primary material ID")
            name = t.get("name", "")
            source_path = allids.get(s.get("material_id"), {}).get("path", "")
            visual_only = any(
                word in name
                for word in ("空镜", "转场", "小窗", "底片", "氛围", "托线", "画框")
            )
            spoken = (
                "口播" in name
                or "原片" in name
                or "主画面" in name
                or Path(source_path or "").name == "source_copy.mp4"
                or (t is first_video and has_voice)
            )
            if t.get("type") == "video" and (name == FG_TRACK or (spoken and not visual_only)):
                issue = spoken_speed_error(s, speeds)
                if issue:
                    err(3, f"{sid}: {issue}")
            good = True
            props = set()
            if s.get("keyframe_refs"):
                err(
                    3,
                    f"{sid}: keyframe_refs require an explicit adapter; common_keyframes only",
                )
                good = False
            for ch in s.get("common_keyframes", []):
                prop = ch.get("property_type")
                ks = ch.get("keyframe_list", [])
                valid_points = True
                prev = -1
                short_intervals = 0
                if (
                    (
                        prop not in ALLOWED
                        and not (prop == "KFTypeVolume" and t.get("type") == "audio")
                    )
                    or prop in props
                    or not ks
                    or (t.get("type") == "audio" and prop != "KFTypeVolume")
                ):
                    err(3, f"{sid}: unsupported/duplicate/empty channel {prop}")
                    good = False
                props.add(prop)
                for k in ks:
                    tm = k.get("time_offset")
                    vs = k.get("values", [])
                    if not isinstance(tm, int) or not prev < tm <= dur or tm < 0:
                        err(3, f"{sid}: timestamps must strictly increase in 0..{dur}")
                        good = False
                        valid_points = False
                    if (
                        not isinstance(vs, list)
                        or len(vs) != 1
                        or not isinstance(vs[0], (int, float))
                        or not math.isfinite(vs[0])
                    ):
                        err(3, f"{sid}: invalid keyframe values")
                        good = False
                        valid_points = False
                    elif (
                        prop == "KFTypeGlobalAlpha"
                        and not 0 <= vs[0] <= 1
                        or prop in ("KFTypeScaleX", "KFTypeScaleY")
                        and vs[0] <= 0
                    ):
                        err(3, f"{sid}: 透明度或缩放关键帧越界")
                        good = False
                    elif prop == "KFTypeVolume" and not 0 <= vs[0] <= 16:
                        err(3, f"{sid}: 音量增益须在 0–16 之间")
                        good = False
                    if isinstance(tm, int):
                        if prev >= 0 and 0 < tm - prev <= round(1.5e6 / fps):
                            short_intervals += 1
                            if short_intervals == 3:
                                err(3, f"{sid} {prop}: 禁止逐帧采样写密集关键帧，请改用稀疏端点关键帧交由剪映原生插值")
                                good = False
                        else:
                            short_intervals = 0
                        prev = tm
                if (t.get("type") == "audio" and prop == "KFTypeVolume"
                        and valid_points and _stepwise_or_dense_volume(ks)):
                    err(3, f"{sid} {prop}: 禁止对声音做一点点碎步微调或密集音量打点；"
                           "请改为分段固定音量，或仅在明确淡入淡出/避让处使用 2–4 个稀疏端点")
                    good = False
                if t is first_video and prop in CAMERA_PROPERTIES and (
                    len(ks) > 6 or (valid_points and _dense_camera_window(ks, prop, dur))
                ):
                    err(3, f"{sid} {prop}: 主轨相机关键帧过密（疑似逐帧/高频打点会导致视觉抖动）；"
                           "请改用首尾 2 端点缓推拉（如 1.00→1.10/1.20）或直接硬切景别（1.00↔1.20）")
                    good = False
            valid_channels[sid] = good
            if good and t is first_video:
                for offset in {0, dur} | {
                    k["time_offset"]
                    for ch in s.get("common_keyframes", [])
                    for k in ch["keyframe_list"]
                }:
                    x, y, sx, sy, _ = _state(s, offset)
                    try:
                        check_camera_coverage(sx, sy, x, y)
                    except ValueError as exc:
                        err(3, f"{sid}: {exc}")
                        break
            istext = s.get("material_id") in texts
            visible = s.get("visible", True) and not (t.get("attribute", 0) & 1)
            if visible and (role == "broll" or sid in cutaway_ids):
                ivs["broll"].append((a, b))
            if mid_title and istext:
                issue = visual.mid_text_error(contents[s["material_id"]])
                if issue:
                    err(2, issue)
            if istext:
                c = s.get("clip") or {}
                sc = c.get("scale", {})
                if abs(sc.get("x", 1) - sc.get("y", 1)) > 1e-4:
                    err(4, f"{sid}: static nonuniform scale")
                if good:
                    times = {0, dur} | {
                        k["time_offset"]
                        for ch in s.get("common_keyframes", [])
                        for k in ch["keyframe_list"]
                    }
                    for tm in times:
                        _, _, sx, sy, _ = _state(s, tm)
                        if sx <= 0 or sy <= 0 or abs(sx - sy) > 1e-4:
                            err(4, f"{sid}: animated nonuniform/invalid scale at {tm}")
                            break
                if role == "diagram_label":
                    material = texts.get(s["material_id"], {})
                    paths = [material.get("font_path", "")] + [
                        style.get("font", {}).get("path", "")
                        for style in contents.get(s["material_id"], {}).get(
                            "styles", []
                        )
                    ]
                    paths.extend(
                        font.get("path", "") for font in material.get("fonts", [])
                    )
                    if any(
                        not path
                        or not actual(path).resolve().is_relative_to(root.resolve())
                        for path in paths
                    ):
                        err(9, f"{sid}: diagram font must be bundled in draft")
                if visible:
                    active.append((s, role))
                    if role in ("ordinary", "flower"):
                        ivs[role].append((a, b))
            dirs = []
            native_duration = 0
            for ref in s.get("extra_material_refs", []):
                if ref not in allids:
                    err(11, f"{sid}: unresolved extra_material_ref {ref}")
                    continue
                m = anims.get(ref)
                if m is None:
                    if allids[ref].get("type") == "audio_fade":
                        fade = allids[ref]
                        times = [
                            fade.get(k, 0)
                            for k in ("fade_in_duration", "fade_out_duration")
                        ]
                        if (
                            kind != "audio"
                            or any(type(v) != int or v < 0 for v in times)
                            or not 0 < sum(times) <= dur
                        ):
                            err(11, f"{sid}: audio_fade 越界或引用轨道错误")
                    if allids[ref].get("type") == "sticker_animation":
                        err(11, f"{sid}: animation absent from material_animations")
                    continue
                used_native.add(ref)
                if m.get("type") != "sticker_animation" or not m.get("animations"):
                    err(11, f"{ref}: invalid animation container")
                for anim in m.get("animations", []):
                    typ = anim.get("type")
                    ad = anim.get("duration", 0)
                    if typ not in ("in", "out") or typ in dirs:
                        err(
                            11,
                            f"{sid}: duplicate/unsupported animation direction {typ}",
                        )
                    dirs.append(typ)
                    if not isinstance(ad, int) or ad <= 0:
                        err(11, f"{ref}: invalid duration")
                    else:
                        native_duration += ad
                    if anim.get("start") != 0 or anim.get("material_type") != "sticker":
                        err(11, f"{ref}: expected start=0, material_type=sticker")
                    rid = anim.get("resource_id")
                    entries = [
                        r
                        for r in REGISTRY
                        if r["resource_id"] == rid and r["type"] == typ
                    ]
                    variants = [v for row in entries for v in row["profiles"].values()]
                    if not any(
                        anim.get("id") == v.get("id", rid)
                        and anim.get("third_resource_id")
                        == v.get("third_resource_id", rid)
                        and anim.get("category_id") == v.get("category_id")
                        for v in variants
                    ):
                        err(11, f"{ref}: unknown or inconsistent animation identity")
                    path = anim.get("path", "")
                    if not path or not actual(path, True).is_dir():
                        err(11, f"{ref}: animation path directory missing: {path}")
                    elif (
                        not (actual(path, True) / "config.json").is_file()
                        or not (actual(path, True) / "content.json").is_file()
                    ):
                        err(11, f"{ref}: incomplete effect payload")
                    elif final_draft_dir is None:
                        try:
                            actual(path, True).resolve().relative_to(
                                (root / "effects").resolve()
                            )
                        except ValueError:
                            err(
                                11,
                                f"{ref}: effect must be self-contained under draft/effects",
                            )
                    else:
                        try:
                            actual(path, True).resolve().relative_to(
                                (root / "effects").resolve()
                            )
                        except ValueError:
                            err(11, f"{ref}: effect outside staging/effects")
            if native_duration > dur:
                err(
                    11,
                    f"{sid}: in+out duration {native_duration} exceeds segment {dur}",
                )
            if istext and visible and role in ("ordinary", "flower", "diagram_label"):
                eligible += 1
                in_count += "in" in dirs
                out_count += "out" in dirs
                expected = ["in", "out"]
                if strategy == "talking_head_measured":
                    expected = (
                        audit.get("text_segments", {})
                        .get(sid, {})
                        .get("directions", [])
                    )
                if any(direction not in dirs for direction in expected):
                    err(11, f"{sid}: missing required native animation {expected}")
                if sum(ref in anims for ref in s.get("extra_material_refs", [])) > 1:
                    err(11, f"{sid}: 入出场必须同一容器")
                for ch in s.get("common_keyframes", []):
                    if ch.get("property_type") == "KFTypeGlobalAlpha" and good:
                        ks = ch["keyframe_list"]
                        if ks[0]["values"][0] <= 0.05 or ks[-1]["values"][0] <= 0.05:
                            err(
                                11,
                                f"{sid}: alpha keyframes appear to implement entry/exit",
                            )
    for aa in ivs["broll"]:
        for bb in ivs["flower"]:
            if _overlap(aa, bb):
                err(5, f"broll {aa} overlaps flower {bb}")
    for aa in ivs["ordinary"]:
        for bb in ivs["flower"]:
            if _overlap(aa, bb):
                err(6, f"ordinary {aa} overlaps flower {bb}")
    if texts and not backup:
        err(10, "missing named hidden backup subtitle track")
    for tr in backup:
        if tr.get("attribute") != 1 or not tr.get("segments"):
            err(10, "backup requires attribute==1 and nonempty segments")
        for s in tr.get("segments", []):
            m = texts.get(s.get("material_id"), {})
            c = contents.get(m.get("id"), {})
            if s.get("visible") is not False or m.get("type") != "subtitle":
                err(10, "backup requires visible=False and type=subtitle")
            if m.get("border_width", 0) or m.get("border_alpha", 0):
                err(10, "备用字幕禁止描边")
    if "backup" in audit:
        expected = {row["material_id"]: row["timerange"] for row in audit["backup"]}
        actual_backup = {
            s["material_id"]: s["target_timerange"]
            for tr in backup
            for s in tr["segments"]
        }
        if expected != actual_backup:
            err(10, "备用全字幕的条数或时间与方案不符")
    if "text_segments" in audit and set(audit["text_segments"]) != {
        seg["id"] for seg, role in active
    }:
        err(11, "计划内活跃文字丢失或已隐藏")
    # Precompute text dimensions using every rich run and actual persisted font.
    metrics = {}
    for mid, c in contents.items():
        try:
            metrics[mid] = native_text_extent(
                c, strategy, width, height, px_per_unit, actual
            )
        except (ValueError, KeyError, OSError, ImportError) as e:
            err(7, f"{mid}: cannot measure text: {e}")
    if policy.flower_size_distribution is not None:
        errs["flower_size_distribution"] = _flower_sizes(
            d["tracks"],
            contents,
            actual,
            strategy,
            px_per_unit,
            width,
            height,
            policy.flower_size_distribution,
        )
    if policy.backup_track_recoverable:
        issues = errs["backup_track_recoverable"] = []
        restored = _restored_backup(d["tracks"], duration, issues)
        for s, _ in restored:
            if not contents.get(s["material_id"], {}).get("text", "").strip():
                issues.append(f"{s['id']}: 备用字幕正文为空白")
            if s["material_id"] not in metrics or not valid_channels.get(s["id"]):
                issues.append(f"{s['id']}: 备用字幕缺少可验证的字体或关键帧")
        active = active + restored
    # Every output frame plus all segment/keyframe boundary times; not a coarse .25s scan.
    times = {
        math.floor(i * 1e6 / fps + 0.5) for i in range(math.ceil(duration * fps / 1e6))
    }
    for s, _ in active:
        a, b = _interval(s)
        times.update((a, max(a, b - 1)))
        if valid_channels[s.get("id")]:
            times.update(
                a + k["time_offset"]
                for ch in s.get("common_keyframes", [])
                for k in ch["keyframe_list"]
            )
    mid_ids = {s["id"] for t in d["tracks"] if t.get("name", "").startswith(visual.MID) for s in t["segments"]}
    platform_seen = set()
    if targets:
        errs["platform_safe_zone"] = []
        for target in targets:
            message = safe_zones.aspect_issue(target, d["canvas_config"])
            if message:
                errs["platform_safe_zone"].append(message)
        targets = [t for t in targets if not safe_zones.aspect_issue(t, d["canvas_config"])]
    safe_seen = set()
    overlap_seen = set()
    frames = 0
    for tm in sorted(times):
        if not 0 <= tm < duration:
            continue
        boxes = []
        backup_boxes = []
        frames += 1
        for s, role in active:
            a, b = _interval(s)
            sid = s.get("id")
            mid = s["material_id"]
            if not (a <= tm < b) or mid not in metrics or not valid_channels.get(sid):
                continue
            try:
                x, y, sx, sy, alpha = _state(s, tm - a)
                if role == "restored_backup" and (
                    min(sx, sy) <= 0 or abs(sx - sy) > 1e-4
                ):
                    errs["backup_track_recoverable"].append(
                        f"{sid}: 恢复后文字缩放不等比"
                    )
                    continue
                if not all(math.isfinite(v) for v in (x, y, sx, sy, alpha)):
                    raise ValueError("nonfinite clip state")
                if alpha <= 0.05:
                    continue
                box = render_bounds((x, y, sx, sy, alpha), width, height, metrics[mid])
                if targets and role != "restored_backup":
                    bounds = (box[0]/width, box[1]/height, box[2]/width, box[3]/height)
                    for target in targets:
                        for region in safe_zones.collisions(target, bounds):
                            key = sid, target, region
                            if key not in platform_seen:
                                platform_seen.add(key)
                                errs["platform_safe_zone"].append(
                                    f"{sid} @ {tm}µs {safe_zones.collision_message(target, region)}")
                if (
                    box[0] < mx
                    or box[1] < my
                    or box[2] > width - mx
                    or box[3] > height - my
                ) and sid not in safe_seen:
                    message = f"{sid} at {tm}: box={box} outside margins {mx},{my}px"
                    if role == "restored_backup":
                        errs["backup_track_recoverable"].append(message)
                    else:
                        err(7, message)
                    safe_seen.add(sid)
                # Rotation not modeled; fail closed rather than report a false green.
                if abs((s.get("clip") or {}).get("rotation", 0)) > 1e-8:
                    bucket = (
                        "backup_track_recoverable"
                        if role == "restored_backup"
                        else "text_safe_area"
                    )
                    errs[bucket].append(
                        f"{sid}: rotated text requires a rotation-aware verifier"
                    )
                for region in (() if sid in mid_ids else
                    audit.get("text_segments", {})
                    .get(sid, {})
                    .get("person_protection", [])
                ):
                    left, top = region["x"] * width, region["y"] * height
                    if _overlap(
                        (left, left + region["width"] * width), (box[0], box[2])
                    ) and _overlap(
                        (top, top + region["height"] * height), (box[1], box[3])
                    ):
                        err(7, f"{sid}: {tm}us 文字覆盖人物保护区")
                        break
                layer = backup_boxes if role == "restored_backup" else boxes
                for other, other_box in layer:
                    pair = tuple(sorted((sid, other)))
                    if (
                        pair not in overlap_seen
                        and _overlap(box[::2], other_box[::2])
                        and _overlap(box[1::2], other_box[1::2])
                    ):
                        message = f"{sid} vs {other} at {tm}: 文字框相交"
                        if role == "restored_backup":
                            errs["backup_track_recoverable"].append(message)
                        else:
                            err(8, message)
                        overlap_seen.add(pair)
                layer.append((sid, box))
            except (TypeError, ValueError, KeyError) as e:
                if role == "restored_backup":
                    errs["backup_track_recoverable"].append(f"{sid}: {e}")
                else:
                    err(7, f"{sid}: {e}")
    defaults = (profile or {}).get("motion_defaults", {})
    profile_tail = defaults.get("min_tail_hold_sec", defaults.get("tail_hold_sec", 0))
    if profile_tail:
        for row in audit.get("motion", {}).values():
            if row.get("tail_hold_sec", 0) < profile_tail:
                err(1, f"{row['spec_id']}: Profile 要求至少 {profile_tail}s 尾帧余量")
    for issue in _verify_motion(
        d["tracks"], audit.get("motion", {}), allids, fps, actual
    ):
        err(1, issue)
    if profile and profile.get("main_video_policy") == "stream_copy" and first_video:
        registered = {actual(p) for p in audit.get("source_stream_hashes", {})}
        for seg in first_video["segments"]:
            mat = allids[seg["material_id"]]
            if mat.get("type") == "video" and actual(mat["path"]) not in registered:
                err(9, f"{seg['id']}: 主轨缺少原始压缩流指纹")
    voice_paths = {actual(p) for p in audit.get("pcm_voice_paths", [])}
    if profile and profile["audio_policy"].get("voice_format") == "pcm_s16_48000":
        for track in d["tracks"]:
            if track["type"] != "audio":
                continue
            for seg in track["segments"]:
                mat = allids[seg["material_id"]]
                if (
                    track["id"] in audit.get("voice_tracks", {})
                    or mat.get("type") == "extract_music"
                ):
                    voice_paths.add(actual(mat["path"]))
                    if first_video and any(
                        pic.get("volume", 1) != 0
                        and _overlap(_interval(pic), _interval(seg))
                        for pic in first_video["segments"]
                    ):
                        errs["voice_edl_alignment"].append("独立人声覆盖的主轨未静音")
    for path in voice_paths:
        if not probe_voice_audio(path)["ok"]:
            errs["voice_edl_alignment"].append(f"{path}: 独立人声格式或零点不符")
    for relative, expected in audit.get("source_stream_hashes", {}).items():
        if video_stream_hash(actual(relative)) != expected:
            err(9, f"主轨视频压缩流 SHA-256 不符 {relative}")
    for relative, expected in audit.get("sha256", {}).items():
        if file_sha256(actual(relative)) != expected:
            err(9, f"资源哈希不符 {relative}")
    cut_issues = []
    if first_video and hard_cuts.enabled(audit.get("editorial_tone", d.get("editorial_tone", {})), rules):
        cut_issues = list(_draft_cut_issues(d, first_video, actual))
        errs[hard_cuts.CODE] = [issue["reason"] for issue in cut_issues]
    if strict_opening and first_video is not None:
        layers = visual.coverage_tracks(d["tracks"], first_video)
        errs["no_staircase_tracks"] = visual.no_staircase_tracks(layers)
        errs["no_handoff_flash_gap"] = visual.no_handoff_flash_gap(d, layers, first_video, _state)
        if duration >= 30_000_000 and (not use_profile or rules.get("opening_density_gate")):
            spans = visual.visible_packaging(d, layers, first_video, _state)
            errs["opening_15s_beats"] = []
            if duration >= 60_000_000:
                errs["opening_45s_gap"] = []
            for code, _, _, message in visual.opening_density(duration, spans):
                errs[code].append(message)
    if strict_opening and duration >= 10_000_000:
        errs["opening_hook"] = [] if _has_opening_hook(d["tracks"], first_video, fps) else [
            "请补齐前 10 秒视觉钩子：添加可见花字、空镜、图解贴层、景别硬切或人物侧移"
        ]
    checks = [
        {"number": i + 1, "name": k, "passed": not errs[k], "errors": errs[k]}
        for i, k in enumerate(errs)
    ]
    return {
        "passed": all(c["passed"] for c in checks),
        "passed_count": sum(c["passed"] for c in checks),
        "total_checks": len(checks),
        "draft": str(root),
        "checks": checks,
        **({"issues": cut_issues} if cut_issues else {}),
        "core_11_passed_count": sum(c["passed"] for c in checks[:11]),
        "native_animation_coverage": {
            "eligible_segments": eligible,
            "in_segments": in_count,
            "out_segments": out_count,
            "in_ratio": in_count / eligible if eligible else 0.0,
            "out_ratio": out_count / eligible if eligible else 0.0,
            "referenced_materials": len(used_native),
        },
        "geometry": {
            "width": width,
            "height": height,
            "fps": fps,
            "px_per_unit": px_per_unit,
            "margin_x_px": mx,
            "margin_y_px": my,
            "sampled_times": frames,
            "scope": "all output frames + boundaries; base/common-keyframe boxes; native effect shader motion needs GUI review",
        },
        "inspection": {
            "file_check": True,
            "frame_extraction": False,
            "full_listening": False,
            "jianying_gui": False,
        },
    }


INPUT_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    RuntimeError,
    OverflowError,
    ImportError,
    struct.error,
)


def _native_export_report(root, data, final, policy):
    checks = export_report(root, data, final_draft_dir=final, policy=policy)
    tracks = data["tracks"]
    if not any(t.get("name") in (BG_TRACK, FG_TRACK, visual.OVERLAY, visual.PIP, visual.RIM)
               or t.get("name", "").startswith(visual.MID) for t in tracks):
        return checks
    # Identity, actual bundle paths, source/target ranges and entry consistency use
    # the full, original timeline. Dispatch only the media-codec check by role.
    ordinary = dict(data, tracks=[t for t in tracks if t.get("name") != FG_TRACK])
    codec_name = "macos_8bit_h264_media"
    ordinary_checks = export_checks(root, ordinary, final_draft_dir=final, policy=policy)
    errors = next(c["errors"] for c in ordinary_checks if c["name"] == codec_name)
    materials = {m["id"]: m for m in data["materials"].get("videos", [])}
    try:
        backgrounds = verify_sandwich_tracks(tracks)
        visual.overlay_protocol(data, next(t for t in tracks if t["type"] == "video"),
                                lambda p: _resource_path(root, p, final).resolve())
        for track in tracks:
            if track.get("name") not in (BG_TRACK, FG_TRACK, visual.OVERLAY):
                continue
            for seg in track["segments"]:
                material = materials[seg["material_id"]]
                path = _resource_path(root, material["path"], final)
                if track["name"] == FG_TRACK:
                    verify_foreground_segment(path, seg, data["fps"], material)
                elif seg in backgrounds and (material.get("type") != "video" or seg.get("volume", 0)
                                             or media_errors(path, require_silent=True)):
                    raise ValueError("背后空镜须为静音兼容视频")
    except (OSError, ValueError, TypeError, IndexError, KeyError, SubprocessError) as exc:
        errors.append(str(exc))
    check = next(c for c in checks if c["name"] == codec_name)
    check.update(errors=errors, passed=not errors)
    return checks


def verify_draft(stage, policy=STRICT, final_draft_dir=None, *, platform=None, require_shot_handles=False):
    """Return independent protocol and export checks, including on malformed input."""
    checks = []
    report = {}
    root = Path(stage).absolute()
    try:
        use_profile = policy == "profile"
        if isinstance(policy, str):
            policy = {"strict": STRICT, "legacy": LEGACY, "profile": STRICT}[policy]
        if not isinstance(policy, MediaPolicy):
            raise TypeError("unknown media policy")
        root = root.resolve()
        data = read_timeline(root)
    except INPUT_ERRORS as exc:
        checks.append({"name": "draft_input", "passed": False, "errors": [str(exc)]})
    else:
        try:
            report = _verify(root.resolve(), data, final_draft_dir, policy, use_profile, platform)
            checks.extend(report["checks"])
        except INPUT_ERRORS as exc:
            checks.append(
                {"name": "native_structure", "passed": False, "errors": [str(exc)]}
            )
        try:
            checks.extend(
                _native_export_report(root, data, Path(final_draft_dir or root).resolve(), policy)
            )
        except INPUT_ERRORS as exc:
            checks.append(
                {"name": "export_safety", "passed": False, "errors": [str(exc)]}
            )
        try:
            meta = load_json(root / "draft_meta_info.json")
            audit = meta.get("editing_kit", {})
            if require_shot_handles and not audit.get("shot_bindings"):
                raise ValueError("草稿缺少实拍镜头余量绑定")
            if ("shot_catalog" in audit or "shot_bindings" in audit or any(
                m.get("editable_boundary") == "full_source" for m in data["materials"]["videos"]
            )):
                final = Path(final_draft_dir or root).resolve()
                check_shot_bindings(data, meta, lambda path: _resource_path(root, path, final))
                checks.append({"name": "shot_handles", "passed": True, "errors": []})
        except INPUT_ERRORS as exc:
            checks.append({"name": "shot_handles", "passed": False, "errors": [str(exc)]})
    # Preserve the numbering of every pre-existing protocol/export assertion.
    optional = {"shot_handles", hard_cuts.CODE, "platform_safe_zone", "backup_track_recoverable", "flower_size_distribution", "opening_hook",
                "no_staircase_tracks", "no_handoff_flash_gap", "opening_15s_beats", "opening_45s_gap"}
    checks.sort(key=lambda c: c["name"] in optional)
    for i, check in enumerate(checks, 1):
        check["number"] = i
    errors = [e for c in checks for e in c["errors"]]
    return {
        **report,
        "draft": str(root),
        "ok": not errors,
        "passed": not errors,
        "checks": checks,
        "passed_count": sum(c["passed"] for c in checks),
        "total_checks": len(checks),
        "errors": errors,
    }
