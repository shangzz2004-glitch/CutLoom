"""Offline export safety shared by protocol, never by visual style. stdlib only."""

import ctypes
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


@dataclass(frozen=True)
class MediaPolicy:
    check_packet_pts: bool = True
    reject_vfr: bool = True
    reject_hdr: bool = True
    hardlink_publish: bool = True
    transcode_incompatible: bool = True
    backup_track_recoverable: bool = False
    flower_size_distribution: dict | None = None

    def __post_init__(self):
        if self.reject_vfr and not self.check_packet_pts:
            raise ValueError("Refusing VFR requires packet PTS inspection")


STRICT = MediaPolicy()
LEGACY = MediaPolicy(
    check_packet_pts=False, reject_vfr=False, reject_hdr=False, hardlink_publish=False
)

EXPORT_NAMES = (
    "unique_visual_material_ids",
    "macos_8bit_h264_media",
    "exact_source_target_microseconds",
    "clean_independent_draft",
)


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _run(cmd):
    r = subprocess.run(
        [str(x) for x in cmd], check=False, capture_output=True, text=True
    )
    if r.returncode:
        raise ValueError(str(cmd[0]) + ": " + r.stderr[-2000:])
    return r.stdout


def video_stream_hash(path):
    """Hash compressed packets of the first video stream, excluding audio and mux metadata."""
    line = _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:v:0",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        ]
    ).strip()
    match = re.fullmatch(r"0,v,SHA256=([0-9a-fA-F]{64})", line)
    if not match:
        raise ValueError(f"无法读取视频流 SHA-256 {path}")
    return match[1].lower()


def _video_decode_parameters(path):
    fields = (
        "width",
        "height",
        "coded_width",
        "coded_height",
        "pix_fmt",
        "r_frame_rate",
    )
    info = json.loads(
        _run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_streams",
                "-show_entries",
                "stream=" + ",".join((*fields, "extradata_size", "extradata_hash")),
                "-show_data_hash",
                "sha256",
                "-of",
                "json",
                path,
            ]
        )
    )
    stream = info["streams"][0]
    parameters = {name: stream[name] for name in fields}
    parameters["r_frame_rate"] = Fraction(parameters["r_frame_rate"])
    digest = stream.get("extradata_hash")
    if stream.get("extradata_size", 0) and not digest:
        raise ValueError(f"无法确认解码参数 extradata 摘要 {path}")
    parameters["extradata_hash"] = digest
    return parameters


def verify_video_stream_copy(source, copy):
    digest = video_stream_hash(source)
    if video_stream_hash(copy) != digest:
        raise ValueError(f"视频压缩流 SHA-256 不一致 {copy}")
    original, copied = _video_decode_parameters(source), _video_decode_parameters(copy)
    changed = [field for field in original if original[field] != copied[field]]
    if changed:
        raise ValueError(f"视频解码参数不一致 {', '.join(changed)}：{copy}")
    return digest


def stage_stream_copy(source, destination, *, silent=False):
    """Remux into a new compatible MP4. Refuse any change to compressed pictures."""
    args = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-i", source, "-map", "0:v:0"]
    if not silent:
        args += ["-map", "0:a:0?"]
    _run([*args, "-c", "copy", "-movflags", "+faststart", destination])
    digest = verify_video_stream_copy(source, destination)
    info = video_info(destination)
    errors = media_errors(destination, info, require_silent=silent)
    if errors:
        raise ValueError("主轨原流与交付规格冲突：" + "，".join(errors))
    return info, digest


def probe_voice_audio(path, ffprobe="ffprobe"):
    """Check the stream and first packet, including priming and WAVs without start_time."""
    info = json.loads(
        _run(
            [
                ffprobe,
                "-v",
                "error",
                "-read_intervals",
                "%+#1",
                "-show_streams",
                "-show_packets",
                "-of",
                "json",
                path,
            ]
        )
    )
    streams = info["streams"]
    if len(streams) != 1 or streams[0]["codec_type"] != "audio":
        raise ValueError("独立人声需要单路音频")
    stream = streams[0]
    packet = next(iter(info.get("packets", [])), {})
    first_pts = packet.get("pts_time")
    origin = stream.get("start_time", first_pts)
    zero_start = (
        origin is not None
        and first_pts is not None
        and float(origin) == float(first_pts) == 0
        and not any(
            int(side.get("skip_samples", 0))
            for row in (packet, stream)
            for side in row.get("side_data_list", [])
        )
    )
    pcm = (
        stream["codec_name"] in ("pcm_s16le", "pcm_s16be")
        and int(stream["sample_rate"]) == 48000
        and stream.get("bits_per_sample") == 16
    )
    return dict(
        codec=stream["codec_name"],
        sample_rate=int(stream["sample_rate"]),
        bits_per_sample=stream.get("bits_per_sample"),
        start_time=origin,
        zero_start=zero_start,
        pcm_48k_s16=pcm,
        ok=pcm and zero_start,
    )


def audio_duration_us(path, ffprobe="ffprobe"):
    """Measure the selected audio stream independently of the video/container duration."""
    args = [ffprobe, "-v", "error", "-select_streams", "a:0"]
    result = json.loads(
        _run(
            [
                *args,
                "-show_entries",
                "stream=codec_name,sample_rate,channels,duration",
                "-of",
                "json",
                path,
            ]
        )
    )
    streams = result.get("streams", [])
    if (
        not streams
        or streams[0].get("codec_name") in (None, "unknown")
        or int(streams[0].get("channels", 0)) <= 0
        or int(streams[0].get("sample_rate", 0)) <= 0
    ):
        raise ValueError(f"缺少有效音频流 {path}")
    seconds = streams[0].get("duration")
    if seconds in (None, "N/A"):
        packets = json.loads(
            _run(
                [
                    *args,
                    "-show_packets",
                    "-show_entries",
                    "packet=pts_time,duration_time",
                    "-of",
                    "json",
                    path,
                ]
            )
        ).get("packets", [])
        intervals = [
            (float(row["pts_time"]), float(row["duration_time"]))
            for row in packets
            if row.get("pts_time") not in (None, "N/A")
            and row.get("duration_time") not in (None, "N/A")
        ]
        seconds = max((a + b for a, b in intervals), default=0) - min(
            (a for a, b in intervals), default=0
        )
    seconds = float(seconds)
    if not math.isfinite(seconds) or seconds <= 0 or round(seconds * 1e6) <= 0:
        raise ValueError(f"音频流时长无效 {path}")
    return round(seconds * 1e6)


def variable_frame_timing(path, stream, ffprobe="ffprobe"):
    """Check presentation timestamps in stream ticks, allowing rational-fps rounding."""
    raw = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_packets",
            "-show_entries",
            "packet=pts",
            "-of",
            "csv=p=0",
            path,
        ]
    )
    ticks = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        field = line.split(",", 1)[0]
        if not field.lstrip("-").isdigit():
            raise ValueError(f"Missing packet PTS: {path}")
        ticks.append(int(field))
    if not ticks:
        raise ValueError(f"No packet PTS: {path}")
    ticks.sort()
    if len(ticks) < 2:
        return False
    steps = [b - a for a, b in itertools.pairwise(ticks)]
    return min(steps) <= 0 or max(steps) - min(steps) > 1


def video_info(path, ffprobe="ffprobe", *, policy=STRICT):
    d = json.loads(
        _run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                path,
            ]
        )
    )
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise ValueError("No video stream: " + str(path))
    rot = float(v.get("tags", {}).get("rotate", 0))
    for side in v.get("side_data_list", []):
        rot = float(side.get("rotation", rot))
    w, h = v["width"], v["height"]
    dw, dh = (h, w) if round(abs(rot)) % 180 == 90 else (w, h)
    hdr = v.get("color_transfer") in ("smpte2084", "arib-std-b67") or any(
        "dovi" in str(x.get("side_data_type", "")).lower()
        for x in v.get("side_data_list", [])
    )
    return {
        "is_vfr": variable_frame_timing(path, v, ffprobe)
        if policy.check_packet_pts
        else None,
        "is_hdr": hdr,
        "codec_name": v["codec_name"],
        "profile": v.get("profile", ""),
        "pix_fmt": v.get("pix_fmt", ""),
        "rotation": rot,
        "width": dw,
        "height": dh,
        "coded_width": w,
        "coded_height": h,
        "r_frame_rate": v.get("r_frame_rate", "0/1"),
        "avg_frame_rate": v.get("avg_frame_rate", "0/1"),
        "duration": float(v.get("duration") or d.get("format", {}).get("duration", 0)),
        "container_duration": float(d.get("format", {}).get("duration", 0)),
        "nb_frames": v.get("nb_frames"),
        "color_range": v.get("color_range"),
        "color_space": v.get("color_space"),
        "color_transfer": v.get("color_transfer"),
        "color_primaries": v.get("color_primaries"),
        "has_audio": any(s["codec_type"] == "audio" for s in d["streams"]),
    }


def codec_errors(info, *, require_silent=False, policy=STRICT):
    errs = []
    profile = info.get("profile", "")
    if require_silent and info.get("has_audio") is not False:
        errs.append("audio stream present or silence unverified")
    if policy.reject_vfr and info.get("is_vfr"):
        errs.append("VFR presentation timestamps")
    if policy.reject_hdr and (
        info.get("is_hdr")
        or info.get("color_transfer") in ("smpte2084", "arib-std-b67")
    ):
        errs.append("HDR transfer requires explicit SDR conversion")
    if info.get("codec_name") != "h264":
        errs.append("codec must be h264")
    if info.get("pix_fmt") != "yuv420p":
        errs.append("pixel format must be 8-bit yuv420p")
    if profile not in ("High", "Main", "Baseline", "Constrained Baseline"):
        errs.append("unsupported H.264 profile " + profile)
    if abs(info.get("rotation", 0)) > 1e-8:
        errs.append("display rotation must be normalized")
    return errs


def faststart(path):
    # Parse top-level MP4 boxes; no decoding or entire-file byte read.
    moov = mdat = None
    with Path(path).open("rb") as f:
        size = Path(path).stat().st_size
        pos = 0
        while pos + 8 <= size:
            f.seek(pos)
            header = f.read(8)
            length, kind = struct.unpack(">I4s", header)
            if length == 1:
                more = f.read(8)
                if len(more) != 8:
                    return False
                length = struct.unpack(">Q", more)[0]
            elif length == 0:
                length = size - pos
            if length < 8 or pos + length > size:
                return False
            if kind == b"moov":
                moov = pos
            if kind == b"mdat":
                mdat = pos
            if moov is not None and mdat is not None:
                return moov < mdat
            pos += length
    return False


def max_gop_seconds(path, info, ffprobe="ffprobe"):
    text = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_packets",
            "-show_entries",
            "packet=pts_time,flags",
            "-of",
            "csv=p=0",
            path,
        ]
    )
    keys = []
    for line in text.splitlines():
        fields = line.split(",")
        if len(fields) >= 2 and "K" in fields[-1]:
            try:
                keys.append(float(fields[0]))
            except ValueError:
                pass
    if not keys:
        raise ValueError("no keyframe packets")
    keys = sorted(set(keys))
    return max(
        [b - a for a, b in itertools.pairwise(keys)]
        + [max(0, info["duration"] - keys[-1])]
    )


def media_errors(
    path, info=None, ffprobe="ffprobe", *, require_silent=False, policy=STRICT
):
    if require_silent and info is not None:
        # Audio presence is a physical stream property, independent of caller metadata or track volume.
        streams = _run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                path,
            ]
        )
        info = dict(info, has_audio=bool(streams.strip()))
    if info is None or (
        policy.check_packet_pts and type(info.get("is_vfr")) is not bool
    ):
        info = video_info(path, ffprobe, policy=policy)
    errs = codec_errors(info, require_silent=require_silent, policy=policy)
    if not faststart(path):
        errs.append("MP4 requires +faststart (moov before mdat)")
    for k, val in (
        ("color_range", "tv"),
        ("color_space", "bt709"),
        ("color_transfer", "bt709"),
        ("color_primaries", "bt709"),
    ):
        if info.get(k) != val:
            errs.append(k + " must be " + val)
    if not errs and max_gop_seconds(path, info, ffprobe) > 1.5 + 1e-6:
        errs.append("GOP exceeds approximately one second (1.5s limit)")
    return errs


def normalize_video(
    src,
    dst,
    *,
    preserve_audio=False,
    require_silent=False,
    policy=STRICT,
    ffmpeg="ffmpeg",
    ffprobe="ffprobe",
):
    """Normalize unsafe input to new media; never overwrite src/dst. Preserve rational fps."""
    src, dst = Path(src), Path(dst)
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(dst)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        info = _normalize_new_video(
            src, staged, preserve_audio, require_silent, ffmpeg, ffprobe, policy
        )
        if policy.hardlink_publish:
            os.link(staged, dst)
        else:
            rename_exclusive(staged, dst)
    return info


def _normalize_new_video(
    src, dst, preserve_audio, require_silent, ffmpeg, ffprobe, policy
):
    if require_silent and preserve_audio:
        raise ValueError("conflicting audio requirements")
    before = video_info(src, ffprobe, policy=policy)
    if (policy.reject_vfr and before["is_vfr"]) or (
        policy.reject_hdr and before["is_hdr"]
    ):
        raise ValueError("VFR/HDR input requires explicit conform or tone mapping")
    errors = media_errors(
        src, before, ffprobe, require_silent=require_silent, policy=policy
    )
    if not errors:
        shutil.copy2(src, dst)
    else:
        if not policy.transcode_incompatible:
            raise ValueError("Incompatible input: " + ", ".join(errors))
        fps = float(Fraction(before["r_frame_rate"]))
        g = max(1, math.floor(fps + 0.5))
        cmd = [ffmpeg, "-v", "error", "-n", "-i", src, "-map", "0:v:0"]
        if preserve_audio:
            cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-an"]
        cmd += [
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-g",
            g,
            "-keyint_min",
            max(1, math.floor(fps / 2 + 0.5)),
            "-fps_mode",
            "passthrough",
            "-movflags",
            "+faststart",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            "-x264-params",
            "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-metadata:s:v:0",
            "rotate=0",
            dst,
        ]
        _run(cmd)
    after = video_info(dst, ffprobe, policy=policy)
    issues = media_errors(
        dst, after, ffprobe, require_silent=require_silent, policy=policy
    )
    if (after["width"], after["height"]) != (before["width"], before["height"]):
        issues.append("display dimensions changed")
    if Fraction(after["r_frame_rate"]) != Fraction(before["r_frame_rate"]):
        issues.append("r_frame_rate changed")
    if abs(after["duration"] - before["duration"]) >= 0.02:
        issues.append("video duration drift >=20ms")
    if before["nb_frames"] and after["nb_frames"] != before["nb_frames"]:
        issues.append("frame count changed")
    if issues:
        raise ValueError("Normalized media failed: " + str(issues))
    return after


def _relative_to_publication(path, final):
    """Resolve aliases of the publication parent, never of the staged payload."""
    if path.is_relative_to(final):
        return path.relative_to(final)
    for prefix in (path, *path.parents):
        if prefix.name == final.name and prefix.parent.resolve() == final.parent:
            return path.relative_to(prefix)
    return None


def _published_target(root, path, final):
    """Walk the published namespace, inspecting each component in the staged tree."""
    current = root
    pending = list(reversed(path.parts))
    followed = 0
    while pending:
        part = pending.pop()
        if not current.is_dir():
            raise ValueError(f"missing resource: {path} (invalid parent {current})")
        if part == "..":
            if current == root:
                raise ValueError(f"outside draft: {path}")
            current = current.parent
            continue
        entry = current / part
        if not entry.is_symlink():
            current = entry
            continue
        followed += 1
        if followed > 32:  # Darwin's limit on symlinks in a single pathname lookup.
            raise ValueError(f"too many symbolic links: {path}")
        target = entry.readlink()
        if target.is_absolute():
            relative = _relative_to_publication(target, final)
            if relative is None:
                raise ValueError(
                    f"symlink outside draft after publication: {entry} -> {target}"
                )
            current = root
            target = relative
        pending.extend(reversed(target.parts))
    return current


def _resource_path(root, value, final=None, *, directory=False):
    """Read the staged bytes through a reference that survives publication."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing resource path: {value!r}")
    root = Path(root).resolve()
    path = Path(value)
    if final is not None:
        final = Path(final).resolve()
        if path.is_absolute():
            relative = _relative_to_publication(path, final)
            if relative is None:
                raise ValueError(
                    f"absolute path outside draft publication directory: {value}"
                )
            path = relative
        path = _published_target(root, path, final)
    else:
        path = (root / path).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"outside draft: {value}")
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"missing resource: {value}")
    return path


def _check_material_paths(root, materials, final):
    def check(value):
        return _resource_path(root, value, final)

    for kind in ("videos", "images", "photos", "audios", "fonts"):
        for material in materials.get(kind, []):
            check(material.get("path"))
    for text in materials.get("texts", []):
        if text.get("font_path"):
            check(text["font_path"])
        for font in text.get("fonts", []):
            check(font.get("path"))
        rich = json.loads(text["content"])
        for style in rich.get("styles", []):
            if "font" in style:
                check(style["font"].get("path"))
    for animation in materials.get("material_animations", []):
        for entry in animation.get("animations", []):
            payload = _resource_path(root, entry.get("path"), final, directory=True)
            for name in ("config.json", "content.json"):
                check(str(payload.relative_to(root) / name))
            for item in payload.rglob("*"):
                if item.is_symlink():
                    raise ValueError(f"linked animation payload: {item}")
    for nested in materials.get("drafts", []):
        if nested.get("path"):
            check(nested["path"])
        if "draft" in nested:
            _check_material_paths(root, nested["draft"]["materials"], final)


def _check_bundle(root, data, final):
    for name in ("draft_info.json", "draft_content.json"):
        _resource_path(root, name, final)
    meta_path = _resource_path(root, "draft_meta_info.json", final)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get("draft_id"), str)
        or not meta["draft_id"]
        or meta["draft_id"] != data.get("id")
    ):
        raise ValueError("draft_meta_info.json: missing or inconsistent draft_id")
    if (
        not isinstance(meta.get("draft_name"), str)
        or not meta["draft_name"]
        or type(meta.get("tm_duration")) is not int
        or meta["tm_duration"] != data.get("duration")
    ):
        raise ValueError("draft_meta_info.json: invalid draft_name or tm_duration")
    if meta.get("draft_cover"):
        _resource_path(root, meta["draft_cover"], final)
    library = meta.get("draft_materials")
    if not isinstance(library, list):
        raise ValueError("draft_meta_info.json: invalid draft_materials")
    for group in library:
        if not isinstance(group, dict) or not isinstance(group.get("value"), list):
            raise ValueError("draft_meta_info.json: invalid draft_materials group")
        for item in group["value"]:
            if not isinstance(item, dict):
                raise ValueError("draft_meta_info.json: invalid draft material")
            if "file_Path" in item:
                _resource_path(root, item["file_Path"], final)
    _check_material_paths(root, data["materials"], final)
    if final is not None and final.resolve() != root:
        # Publication moves the entire tree, including links outside the material tables.
        for entry in root.rglob("*"):
            if entry.is_symlink():
                target = _published_target(root, entry.relative_to(root), final)
                if not target.exists():
                    raise ValueError(
                        f"missing symlink target after publication: {entry}"
                    )


def directory_errors(root, *, data=None, final=None):
    root = Path(root)
    errs = []
    for name in (".locked", "Timelines"):
        if os.path.lexists(root / name):
            errs.append("runtime residue / mixed draft: " + name)
    # Never read an encrypted primary and silently switch to a sibling.
    for name in ("draft_info.json", "draft_content.json"):
        path = root / name
        if os.path.lexists(path):
            try:
                entry = _resource_path(root.resolve(), name, final)
                other = json.loads(entry.read_text(encoding="utf-8"))
            except (OSError, ValueError, RuntimeError):
                errs.append("encrypted or invalid draft entry: " + name)
                continue
            if data is not None and other != data:
                errs.append("conflicting plaintext draft entry: " + name)
    return errs


def assert_new_stage(stage):
    stage = Path(stage)
    for name in (
        ".locked",
        "Timelines",
        "draft_info.json",
        "draft_content.json",
        "draft_meta_info.json",
    ):
        if os.path.lexists(stage / name):
            raise ValueError(
                "Refuse mixed/existing staging entry: " + str(stage / name)
            )


def export_checks(
    root,
    data,
    *,
    final_draft_dir=None,
    require_silent=False,
    policy=STRICT,
    ffprobe="ffprobe",
):
    root = Path(root)
    final = Path(final_draft_dir).resolve() if final_draft_dir else None
    errs = [[], [], [], directory_errors(root, data=data, final=final)]
    videos = {m["id"]: m for m in data["materials"].get("videos", [])}
    audios = {m["id"]: m for m in data["materials"].get("audios", [])}
    seen = set()
    cached = {}

    stage = root.resolve()

    audio_lengths = {}
    for mid, material in audios.items():
        try:
            path = _resource_path(stage, material.get("path"), final)
        except (ValueError, RuntimeError, OSError) as exc:
            errs[3].append(str(exc))
            continue
        try:
            if path not in cached:
                cached[path] = audio_duration_us(path, ffprobe)
            audio_lengths[mid] = cached[path]
        except (ValueError, OSError, TypeError) as exc:
            errs[1].append(str(exc))

    for track in data["tracks"]:
        for s in track.get("segments", []):
            mid = s["material_id"]
            m = videos.get(mid) or audios.get(mid)
            if mid in videos:
                if mid in seen:
                    errs[0].append("shared visual material_id: " + mid)
                seen.add(mid)
            if not m:
                if track.get("type") in ("video", "audio"):
                    errs[0].append("missing media material: " + mid)
                continue
            if mid in videos and m.get("type") != "photo":
                try:
                    path = _resource_path(stage, m.get("path"), final)
                except (ValueError, RuntimeError, OSError) as exc:
                    errs[3].append(str(exc))
                    continue
                silence = require_silent or m.get("require_silent") is True
                alpha_overlay = (
                    track.get("name", "").startswith("motion|")
                    and m.get("motion_alpha") is True
                )
                motion = track.get("name", "").startswith("motion|")
                hold = m.get("tail_hold_sec", 0)
                target_frames = (
                    round(s["target_timerange"]["duration"] * data["fps"] / 1e6)
                    if motion
                    else 0
                )
                key = (
                    str(path),
                    silence,
                    alpha_overlay,
                    motion,
                    target_frames,
                    hold,
                    m["duration"],
                )
                if key not in cached:
                    try:
                        if motion:
                            from ..motion.alpha_verify import verify_alpha

                            inspection = verify_alpha(
                                path,
                                dict(
                                    canvas=data["canvas_config"],
                                    fps=data["fps"],
                                    frame_count=target_frames,
                                    tail_hold_sec=hold,
                                    requires_alpha=alpha_overlay,
                                ),
                                ffprobe=ffprobe,
                            )
                            if (
                                abs(
                                    m["duration"]
                                    - inspection["actual_frames"] * 1e6 / data["fps"]
                                )
                                > 1
                            ):
                                raise ValueError("动效实体时长与素材登记不符")
                        if alpha_overlay:
                            from ..motion.overlay import prores_alpha

                            if not prores_alpha(video_info(path, ffprobe)):
                                raise ValueError(
                                    "透明动效轨须为无声 CFR SDR ProRes 4444"
                                )
                            cached[key] = []
                        else:
                            cached[key] = media_errors(
                                path,
                                require_silent=silence,
                                policy=policy,
                                ffprobe=ffprobe,
                            )
                    except (OSError, ValueError, KeyError) as e:
                        cached[key] = [str(e)]
                errs[1].extend(
                    str(path) + ": " + e
                    for e in cached[key]
                    if str(path) + ": " + e not in errs[1]
                )
            r = s.get("source_timerange") or {}
            target = s.get("target_timerange") or {}
            speed = s.get("speed", 1)
            try:
                targetdur = target["duration"]
                srcdur = r["duration"]
                start = r["start"]
                if (
                    type(targetdur) is not int
                    or type(target.get("start")) is not int
                    or target["start"] < 0
                    or targetdur <= 0
                    or type(srcdur) is not int
                    or type(start) is not int
                    or not math.isfinite(speed)
                    or speed <= 0
                ):
                    raise ValueError("invalid media time fields")
                expected = (
                    targetdur if abs(speed - 1) < 1e-9 else round(targetdur * speed)
                )
                if srcdur != expected:
                    errs[2].append(
                        f"{s['id']}: source duration {srcdur} != expected {expected}us"
                    )
                capacity = min(m["duration"], audio_lengths.get(mid, m["duration"]))
                if start < 0 or srcdur <= 0 or start + srcdur > capacity:
                    errs[2].append(f"{s['id']}: source range exceeds material duration")
            except (KeyError, TypeError, ValueError) as e:
                errs[2].append(f"{s.get('id')}: {e}")
    return [
        {"name": n, "passed": not e, "errors": e} for n, e in zip(EXPORT_NAMES, errs)
    ]


def export_report(
    root,
    data,
    *,
    final_draft_dir=None,
    require_silent=False,
    policy=STRICT,
    ffprobe="ffprobe",
):
    checks = export_checks(
        root,
        data,
        final_draft_dir=final_draft_dir,
        require_silent=require_silent,
        policy=policy,
        ffprobe=ffprobe,
    )
    try:
        final = Path(final_draft_dir).resolve() if final_draft_dir else None
        _check_bundle(Path(root).resolve(), data, final)
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        checks[3]["errors"].append(str(exc))
        checks[3]["passed"] = False
    return checks


def require_export_safe(
    root,
    data,
    *,
    final_draft_dir=None,
    require_silent=False,
    policy=STRICT,
    ffprobe="ffprobe",
):
    root = Path(root).resolve()
    checks = export_report(
        root,
        data,
        final_draft_dir=final_draft_dir or root,
        require_silent=require_silent,
        policy=policy,
        ffprobe=ffprobe,
    )
    if not all(c["passed"] for c in checks):
        raise ValueError(
            "Export safety failed: " + json.dumps(checks, ensure_ascii=False)
        )
    return checks


def rename_exclusive(src, dst):
    import sys

    lib = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        fn = lib.renamex_np
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        args = (os.fsencode(src), os.fsencode(dst), 4)
    elif sys.platform.startswith("linux"):
        fn = lib.renameat2
        fn.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        args = (-100, os.fsencode(src), -100, os.fsencode(dst), 1)
    else:
        raise RuntimeError("exclusive rename unsupported")
    if fn(*args):
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), str(dst))
