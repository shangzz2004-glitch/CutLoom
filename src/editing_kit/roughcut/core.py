"""Frame-based, reversible rough cuts from a word transcript and reviewed decisions."""

from __future__ import annotations

import copy
import csv
import html
import json
import math
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from editing_kit.media.safety import (
    LEGACY,
    STRICT,
    MediaPolicy,
    assert_new_stage,
    file_sha256,
    normalize_video,
    rename_exclusive,
    require_export_safe,
)

PROTOCOL = Path(__file__).resolve().parents[1] / "jianying/protocols/macos-11x"


@dataclass(frozen=True)
class RoughCutSettings:
    fps: float
    preview_width: int
    canvas: tuple[int, int] | None  # None follows the displayed source dimensions.
    project_name: str
    html_title: str
    transcript_filename: str
    template: str
    media_policy: MediaPolicy = STRICT

    def __post_init__(self):
        if self.preview_width < 2 or (
            self.canvas is not None and (len(self.canvas) != 2 or min(self.canvas) < 1)
        ):
            raise ValueError("无效的画布或预览宽度。")
        if Path(
            self.transcript_filename
        ).name != self.transcript_filename or not self.transcript_filename.endswith(
            ".md"
        ):
            raise ValueError("文稿文件名必须是单个 Markdown 文件名。")
        if self.template not in (
            "jianying-base-talking-head.json",
            "jianying-base-1080x1920.json",
            "jianying-base-1920x1080.json",
        ):
            raise ValueError("请选择包内的剪映画布模板。")


TALKING_HEAD = RoughCutSettings(
    30,
    720,
    None,
    "口播自动初剪",
    "口播自动初剪",
    "初剪后口播稿.md",
    "jianying-base-talking-head.json",
    LEGACY,
)
EDITORIAL = RoughCutSettings(
    25,
    1280,
    (1920, 1080),
    "传统文化自动初剪",
    "传统文化自动初剪",
    "初剪后文稿.md",
    "jianying-base-1920x1080.json",
)
MONTAGE = RoughCutSettings(
    25,
    1280,
    (1920, 1080),
    "商业混剪自动初剪",
    "商业混剪自动初剪",
    "初剪后文稿.md",
    "jianying-base-1920x1080.json",
    LEGACY,
)


def validate_transcript(transcript):
    if transcript.get("complete", True) is not True:
        raise ValueError("转写尚未完成。")
    source = transcript.get("source", {})
    duration = source.get("duration")
    if (
        not isinstance(duration, (float, int))
        or not math.isfinite(duration)
        or duration <= 0
        or not source.get("sha256")
    ):
        raise ValueError("缺少有效源时长或指纹。")
    if not isinstance(transcript.get("segments"), list):
        raise TypeError("缺少词级转写 segments。")
    word_ids = set()
    sentence_ids = set()
    for segment in transcript["segments"]:
        sid = segment.get("id")
        if not sid or sid in sentence_ids or not isinstance(segment.get("words"), list):
            raise ValueError("句 ID 重复、缺失或缺少 words。")
        sentence_ids.add(sid)
        for word in segment["words"]:
            wid = word.get("id")
            start, end = word.get("start"), word.get("end")
            if (
                not wid
                or wid in word_ids
                or not isinstance(word.get("word"), str)
                or not word["word"].strip()
            ):
                raise ValueError("词 ID 重复、缺失或词文本为空。")
            if (
                not all(
                    type(t) in (float, int) and math.isfinite(t) for t in (start, end)
                )
                or not 0 <= start <= end <= duration + 0.001
            ):
                raise ValueError(f"{wid} 的词级源时码越界。")
            word_ids.add(wid)


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def dump(p, d):
    Path(p).write_text(
        json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def run(cmd, **kw):
    p = subprocess.run(
        [str(x) for x in cmd],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        **kw,
    )
    if p.returncode:
        raise RuntimeError("命令失败：" + str(cmd[0]) + "\n" + p.stderr[-5000:])
    return p.stdout


def probe(source, ffprobe):
    d = json.loads(
        run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                source,
            ]
        )
    )
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    if not v or not a:
        raise ValueError("初剪需要同时包含视频与原声的素材。")
    rotation = float(v.get("tags", {}).get("rotate", 0))
    for side in v.get("side_data_list", []):
        rotation = float(side.get("rotation", rotation))
    w, h = int(v["width"]), int(v["height"])
    dw, dh = (h, w) if round(abs(rotation)) % 180 == 90 else (w, h)
    return {
        "duration": float(d["format"]["duration"]),
        "width": dw,
        "height": dh,
        "coded_width": w,
        "coded_height": h,
        "rotation": rotation,
        "codec": v["codec_name"],
        "source_frame_rate": v["r_frame_rate"],
        "audio_start_time": a.get("start_time", "0"),
        "video_start_time": v.get("start_time", "0"),
    }


def words_of(transcript):
    return [w for s in transcript["segments"] for w in s["words"]]


def transcript_text(transcript):
    return "\n".join(
        f"[{s['start']:.3f}–{s['end']:.3f}] {s['text']}\n"
        + " ".join(
            f"{w['id']}:{w['start']:.3f}–{w['end']:.3f}:{w['word']}" for w in s["words"]
        )
        for s in transcript["segments"]
    )


def compile_edl(transcript, decisions, fps):
    if not math.isfinite(fps) or fps < 1 or fps > 120:
        raise ValueError("帧率需为1–120。")
    validate_transcript(transcript)
    transcript = copy.deepcopy(transcript)
    source = transcript["source"]
    duration = source["duration"]
    frames = math.floor(duration * fps + 1e-6)
    end = frames / fps
    corrections = decisions.get("timing_corrections", [])
    index = {w["id"]: w for w in words_of(transcript)}
    for c in corrections:
        if (
            c.get("word_id") not in index
            or not c.get("reason")
            or not c.get("evidence")
        ):
            raise ValueError("时码校准缺少词ID或证据。")
        start, stop = float(c["start"]), float(c["end"])
        if not math.isfinite(start + stop) or not 0 <= start < stop <= duration:
            raise ValueError("校准时码无效。")
        w = index[c["word_id"]]
        w["asr_start"], w["asr_end"] = w["start"], w["end"]
        w["start"], w["end"] = start, stop
    if any(
        a["start"] > b["start"] + 0.025
        for a, b in zip(words_of(transcript), words_of(transcript)[1:])
    ):
        raise ValueError("校准破坏了原词顺序。")
    if decisions.get("source_sha256") != source["sha256"]:
        raise ValueError("删减决定与源文件指纹不符。")
    if decisions.get("analysis_complete") is not True or not decisions.get(
        "reviewed_by"
    ):
        raise ValueError("尚未完成语义分析，不能把空模板当成已判断。")
    words = words_of(transcript)
    known = {w["id"] for w in words}
    cuts = []
    reviews = []
    seen = set()
    for row in decisions["decisions"]:
        ident = row.get("id")
        action = row.get("action")
        if not ident or ident in seen:
            raise ValueError("每条决定需要唯一id。")
        seen.add(ident)
        start, stop = float(row["start"]), float(row["end"])
        if not math.isfinite(start + stop) or not 0 <= start < stop <= duration + 0.001:
            raise ValueError("无效删除/保留区间：" + ident)
        if action not in ["delete", "keep", "review"] or not row.get("reason"):
            raise ValueError("动作或理由缺失：" + ident)
        if action == "review":
            reviews.append(row)
        if action != "delete":
            continue
        if row.get("certainty") != "clear" or not row.get("evidence"):
            raise ValueError("疑点不能自动删除：" + ident)
        lo = max(0, round(start * fps))
        hi = min(frames, round(stop * fps))
        if hi <= lo:
            raise ValueError("删除短于有效帧：" + ident)
        declared = set(row.get("word_ids", []))
        if not declared <= known:
            raise ValueError("未知词ID：" + ident)
        for w in words:
            overlap = min(hi / fps, w["end"]) - max(lo / fps, w["start"])
            if overlap > 0.025 and w["id"] not in declared:
                raise ValueError("删口触碰了未声明删除的词 " + w["id"] + "：" + ident)
            if (w["start"] + 0.025 < lo / fps < w["end"] - 0.025) or (
                w["start"] + 0.025 < hi / fps < w["end"] - 0.025
            ):
                raise ValueError("删口位于词中间：" + ident)
        cuts.append((lo, hi))
    # A review interval always wins over a proposed deletion.
    for r in [r for r in decisions["decisions"] if r["action"] in ["review", "keep"]]:
        if any(
            min(hi / fps, float(r["end"])) - max(lo / fps, float(r["start"])) > 0.001
            for lo, hi in cuts
        ):
            raise ValueError("删除覆盖明确保留或待复核内容；请先收窄删口。")
    merged = []
    for lo, hi in sorted(cuts):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(hi, merged[-1][1])
        else:
            merged.append([lo, hi])
    keep = []
    cursor = output = 0
    for lo, hi in [*merged, [frames, frames]]:
        if lo > cursor:
            keep.append(
                {
                    "id": f"K{len(keep) + 1:03}",
                    "source_start_frame": cursor,
                    "source_end_frame": lo,
                    "source_start": cursor / fps,
                    "source_end": lo / fps,
                    "output_start": output / fps,
                    "output_end": (output + lo - cursor) / fps,
                    "speed": 1,
                }
            )
            output += lo - cursor
        cursor = hi
    if output < max(1, math.ceil(fps * 0.25)):
        raise ValueError("有效保留不足0.25秒；请复查决定。")
    remapped = []
    for seg in transcript["segments"]:
        for k in keep:
            selected = []
            for w in seg["words"]:
                if (
                    w["start"] >= k["source_start"] - 0.025
                    and w["end"] <= k["source_end"] + 0.025
                    and min(w["end"], k["source_end"])
                    > max(w["start"], k["source_start"])
                ):
                    x = copy.deepcopy(w)
                    x["source_start"] = x["start"]
                    x["source_end"] = x["end"]
                    x["start"] = max(
                        k["output_start"],
                        k["output_start"] + w["start"] - k["source_start"],
                    )
                    x["end"] = min(
                        k["output_end"],
                        k["output_start"] + w["end"] - k["source_start"],
                    )
                    selected.append(x)
            if selected:
                remapped.append(
                    {
                        "source_segment_id": seg["id"],
                        "keep_id": k["id"],
                        "start": selected[0]["start"],
                        "end": selected[-1]["end"],
                        "text": "".join(x["word"] for x in selected),
                        "words": selected,
                    }
                )
    mapping = {
        "schema": 1,
        "source": source,
        "fps": fps,
        "source_duration": duration,
        "output_frames": output,
        "output_duration": output / fps,
        "removed_duration": end - output / fps,
        "frame_tail_omitted": duration - end,
        "keep": keep,
        "delete_frame_ranges": merged,
        "timing_corrections": corrections,
        "review_items": reviews,
        "editor_ui_verified": False,
    }
    return mapping, {
        "schema": 1,
        "source_sha256": source["sha256"],
        "time_basis": "rough-cut output seconds",
        "duration": output / fps,
        "segments": sorted(remapped, key=lambda s: s["start"]),
    }


def native_draft(
    out, mapping, asset, *, settings, final_out=None, ffmpeg="ffmpeg", ffprobe="ffprobe"
):
    """Publish a complete independent draft, including when called without apply()."""
    out = Path(out)
    target = out / "jianying_draft"
    final_out = Path(final_out or out).resolve()
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        draft = Path(tmp) / "jianying_draft"
        draft.mkdir()
        _write_draft(draft, final_out, mapping, Path(asset), settings, ffmpeg, ffprobe)
        rename_exclusive(draft, target)
    return target


def _write_draft(draft, final_out, mapping, asset, settings, ffmpeg, ffprobe):
    final_draft = final_out / "jianying_draft"
    base = load(PROTOCOL / settings.template)

    def uid():
        return str(uuid.uuid4()).upper()

    source = mapping["source"]
    fps = mapping["fps"]

    def us(seconds):
        return round(seconds * 1e6)

    assert_new_stage(draft)
    (draft / "media").mkdir()
    safe = draft / "media/source.mp4"
    info = normalize_video(
        asset,
        safe,
        preserve_audio=True,
        policy=settings.media_policy,
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
    )
    # Source ranges refer to the multiplexed asset, including its initial stream offset.
    # Exclude any AAC encoder padding added during normalization.
    media_duration = us(min(mapping["source_duration"], info["container_duration"]))
    material = {
        "type": "video",
        "material_name": asset.name,
        "path": str(final_draft / "media/source.mp4"),
        "duration": media_duration,
        "width": info["coded_width"],
        "height": info["coded_height"],
        "has_audio": info["has_audio"],
        "local_material_id": uid(),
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
    base["materials"]["videos"] = []
    segments = []
    for k in mapping["keep"]:
        mid = uid()
        instance = copy.deepcopy(material)
        instance.update(id=mid, material_id=mid)
        base["materials"]["videos"].append(instance)
        dur = us(k["output_end"]) - us(k["output_start"])
        segments.append(
            {
                "id": uid(),
                "material_id": mid,
                "source_timerange": {"start": us(k["source_start"]), "duration": dur},
                "target_timerange": {"start": us(k["output_start"]), "duration": dur},
                "speed": 1,
                "volume": 1,
                "last_nonzero_volume": 1,
                "visible": True,
                "reverse": False,
                "common_keyframes": [],
                "extra_material_refs": [],
                "keyframe_refs": [],
                "uniform_scale": {"on": False, "value": 1},
                "clip": {
                    "alpha": 1,
                    "flip": {"horizontal": False, "vertical": False},
                    "rotation": 0,
                    "scale": {"x": 1, "y": 1},
                    "transform": {"x": 0, "y": 0},
                },
                "track_attribute": 0,
                "track_render_index": 0,
                "render_index": 0,
            }
        )
    canvas_width, canvas_height = settings.canvas or (source["width"], source["height"])
    base.update(
        {
            "id": uid(),
            "name": settings.project_name,
            "fps": fps,
            "duration": us(mapping["output_duration"]),
            "canvas_config": {
                "width": canvas_width,
                "height": canvas_height,
                "ratio": "original",
            },
            "tracks": [
                {
                    "id": uid(),
                    "type": "video",
                    "name": "可回改原片切点",
                    "segments": segments,
                    "flag": 0,
                    "attribute": 0,
                    "is_default_name": False,
                }
            ],
        }
    )
    dump(draft / "draft_content.json", base)
    dump(draft / "draft_info.json", base)
    now = round(time.time() * 1e6)
    dump(
        draft / "draft_meta_info.json",
        {
            "draft_id": base["id"],
            "draft_name": base["name"],
            "draft_fold_path": str(final_draft),
            "draft_root_path": str(final_out),
            "draft_cover": "",
            "draft_is_invisible": False,
            "draft_type": "",
            "draft_materials": [
                {
                    "type": 0,
                    "value": [
                        {
                            "id": material["local_material_id"],
                            "file_Path": material["path"],
                            "extra_info": asset.name,
                            "width": info["coded_width"],
                            "height": info["coded_height"],
                            "duration": media_duration,
                            "metetype": "video",
                            "type": 0,
                        }
                    ],
                }
            ],
            "tm_draft_create": now,
            "tm_draft_modified": now,
            "tm_duration": base["duration"],
        },
    )
    checks = require_export_safe(
        draft,
        base,
        policy=settings.media_policy,
        ffprobe=ffprobe,
        final_draft_dir=final_draft,
    )
    dump(
        draft / "后台核验.json",
        {
            "export_safety_checks": checks,
            "unique_visual_material_ids": len({s["material_id"] for s in segments})
            == len(segments),
            "source_segments": len(segments),
            "linked_media_exists": asset.is_file(),
            "speed_is_one": all(s["speed"] == 1 for s in segments),
            "editor_ui_verified": False,
            "note": "这是初剪分段草稿，没有包装文字；草稿media自包含标准化完整原片；原始素材另存OpenFilm assets，剪映实显由用户验收。",
        },
    )


def apply(
    project,
    *,
    settings,
    decisions_path=None,
    ffmpeg="ffmpeg",
    ffprobe="ffprobe",
    skip_preview=False,
):
    project = Path(project).resolve()
    t = load(project / "source_transcript.json")
    decisions = load(decisions_path or project / "rough_cut_decisions.json")
    source = Path(t["source"]["path"])
    if file_sha256(source) != t["source"]["sha256"]:
        raise ValueError("源视频已变化，拒绝使用旧转写。")
    mapping, script = compile_edl(t, decisions, settings.fps)
    final_out = project / "edit"
    if final_out.exists() or final_out.is_symlink():
        raise FileExistsError(final_out)
    with tempfile.TemporaryDirectory(dir=project) as tmp:
        out = Path(tmp) / "edit"
        out.mkdir()
        _assemble(
            project,
            settings,
            out,
            final_out,
            t,
            decisions,
            source,
            mapping,
            script,
            ffmpeg,
            ffprobe,
            skip_preview,
        )
        rename_exclusive(out, final_out)
    return final_out


def _assemble(
    project,
    settings,
    out,
    final_out,
    t,
    decisions,
    source,
    mapping,
    script,
    ffmpeg,
    ffprobe,
    skip_preview,
):
    assets = out / "assets"
    assets.mkdir()
    raw = assets / ("original" + source.suffix.lower())
    shutil.copy2(source, raw)
    # Full-length H.264 proxy only for browser codec portability. All source cuts remain in film.html.
    print("制作完整浏览器兼容代理，原片与源切点保留。", flush=True)
    proxy = assets / "source.mp4"
    w = t["source"]["width"]
    h = t["source"]["height"]
    pw = min(settings.preview_width, w)
    pw -= pw % 2
    ph = round(h * pw / w / 2) * 2
    # FFmpeg normalizes input PTS against container start. Use that same origin
    # for both streams, including source transcripts produced by older versions.
    timing = json.loads(
        run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=start_time:format=start_time",
                "-of",
                "json",
                raw,
            ]
        )
    )
    first_video = float(timing["streams"][0].get("start_time", 0)) - float(
        timing["format"].get("start_time", 0)
    )
    video_clock = f"fps={settings.fps}:start_time=0"
    if first_video > 0:
        # The fps filter repeats the first decoded image before its PTS. Display black in that gap.
        video_clock += f",drawbox=color=black:t=fill:enable='lt(t,{first_video:.9f})'"

    run(
        [
            ffmpeg,
            "-v",
            "error",
            "-n",
            "-i",
            raw,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-vf",
            f"scale={pw}:{ph},{video_clock}",
            "-af",
            "aresample=48000:async=1:first_pts=0",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-g",
            max(1, round(settings.fps)),
            "-keyint_min",
            max(1, round(settings.fps / 2)),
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
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            proxy,
        ],
        timeout=3600,
    )
    clips = "\n".join(
        f'<video id="{k["id"]}" src="assets/source.mp4#t={k["source_start"]:.9f},{k["source_end"]:.9f}" at="{k["output_start"]:.9f}" volume="1"></video>'
        for k in mapping["keep"]
    )
    (out / "film.html").write_text(
        f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width={w},height={h}"><title>{html.escape(settings.html_title)}</title></head><body><section title="原声与画面同步初剪">{clips}</section></body></html>',
        encoding="utf8",
    )
    dump(out / "source_timeline_map.json", mapping)
    dump(out / "rough_cut_transcript.json", script)
    dump(out / "rough_cut_decisions.json", decisions)
    shutil.copy2(project / "source_transcript.json", out / "source_transcript.json")
    with (out / "删减清单.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "源开始秒", "源结束秒", "动作", "类型", "理由", "证据"])
        for d in decisions["decisions"]:
            writer.writerow(
                [
                    d["id"],
                    d["start"],
                    d["end"],
                    d["action"],
                    d.get("kind", ""),
                    d["reason"],
                    json.dumps(d.get("evidence", ""), ensure_ascii=False),
                ]
            )
    (out / settings.transcript_filename).write_text(
        transcript_text(script), encoding="utf8"
    )

    # Word-index subtitles are explicit evidence, not a rephrased script. Remove split/deleted words.
    def stamp(x):
        ms = round(x * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    (out / "初剪字幕.srt").write_text(
        "\n\n".join(
            f"{i}\n{stamp(s['start'])} --> {stamp(s['end'])}\n{s['text']}"
            for i, s in enumerate(script["segments"], 1)
        )
        + "\n",
        encoding="utf8",
    )
    native_draft(
        out,
        mapping,
        raw,
        settings=settings,
        final_out=final_out,
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
    )
    if not skip_preview:
        print(
            f"按同一剪辑表同步剪接{len(mapping['keep'])}段音画并生成预览。", flush=True
        )
        # Use one source and the identical frame edit list for both streams.
        chains = []
        labels = []
        for i, k in enumerate(mapping["keep"]):
            window = f"start={k['source_start']:.9f}:end={k['source_end']:.9f}"
            chains.append(
                f"[0:v:0]{video_clock},tpad=stop=-1:stop_mode=clone,trim={window},setpts=PTS-STARTPTS,scale={pw}:{ph},setsar=1[v{i}]"
            )
            chains.append(
                f"[0:a:0]aresample=48000:async=1:first_pts=0,apad,atrim={window},asetpts=PTS-STARTPTS[a{i}]"
            )
            labels.append(f"[v{i}][a{i}]")
        chains.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=1[v][a]")
        filterfile = out / "preview_filter.txt"
        filterfile.write_text(";\n".join(chains), encoding="utf8")
        preview = out / "rough_cut_preview.mp4"
        run(
            [
                ffmpeg,
                "-v",
                "error",
                "-n",
                "-i",
                raw,
                "-filter_complex_script",
                filterfile,
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-r",
                settings.fps,
                "-frames:v",
                mapping["output_frames"],
                "-t",
                f"{mapping['output_duration']:.9f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "21",
                "-pix_fmt",
                "yuv420p",
                "-profile:v",
                "high",
                "-g",
                max(1, round(settings.fps)),
                "-keyint_min",
                max(1, round(settings.fps / 2)),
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
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                preview,
            ],
            timeout=3600,
        )
        result = probe(preview, ffprobe)
        if abs(result["duration"] - mapping["output_duration"]) > 0.12:
            raise RuntimeError("预览长度与剪辑表不一致。")
    # Boundary windows for listening/checking; these are evidence, not an assertion that a human listened.
    seams = []
    if not skip_preview:
        windows = out / "切点复核"
        windows.mkdir()
        for i, k in enumerate(mapping["keep"][1:], 1):
            at = k["output_start"]
            start = max(0, at - 0.6)
            length = min(mapping["output_duration"], at + 0.6) - start
            name = f"cut-{i:03}.wav"
            run(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-n",
                    "-ss",
                    f"{start:.9f}",
                    "-i",
                    preview,
                    "-t",
                    f"{length:.9f}",
                    "-vn",
                    "-c:a",
                    "pcm_s16le",
                    windows / name,
                ],
                timeout=120,
            )
            seams.append(
                {
                    "file": name,
                    "cut_output_time": at,
                    "window_start": start,
                    "window_duration": length,
                }
            )
    dump(
        out / "切点复核.json",
        {
            "windows": seams,
            "listened": False,
            "note": "提供逐切点前后原声窗口；程序完成不代表已经听核。",
        },
    )
    report = {
        "backend_verified": True,
        "source_duration": mapping["source_duration"],
        "output_duration": mapping["output_duration"],
        "removed_duration": mapping["removed_duration"],
        "source_segments": len(mapping["keep"]),
        "delete_decisions": sum(
            d["action"] == "delete" for d in decisions["decisions"]
        ),
        "review_items": mapping["review_items"],
        "same_audio_video_edl": True,
        "kept_speed": 1,
        "source_fingerprint_verified": True,
        "openfilm_source_cuts_preserved": True,
        "native_draft_segments": len(mapping["keep"]),
        "preview_generated": not skip_preview,
        "source_media_preserved": True,
        "listening_verified": False,
        "editor_ui_verified": False,
    }
    dump(out / "rough_cut_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
