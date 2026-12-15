"""Decode the artifact, check its frame clock and composite every RGBA frame."""

import json
import subprocess
from fractions import Fraction
from pathlib import Path

from .contracts import physical_frame_count_ok


def _read(command):
    result = subprocess.run(command, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[-1600:])
    return result.stdout


def verify_alpha(path, spec, *, ffprobe="ffprobe", ffmpeg="ffmpeg"):
    from PIL import Image, ImageChops

    path = Path(path).resolve(strict=True)
    info = json.loads(
        _read(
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
    videos = [s for s in info["streams"] if s["codec_type"] == "video"]
    if len(videos) != 1 or len(info["streams"]) != 1:
        raise ValueError("动效渲染件须为单路无声视频")
    stream = videos[0]
    size = stream["width"], stream["height"]
    fps = Fraction(str(spec["fps"]))
    count = int(spec["frame_count"])
    if size != (spec["canvas"]["width"], spec["canvas"]["height"]):
        raise ValueError("动效尺寸与 MotionSpec 不符")
    if abs(Fraction(stream["avg_frame_rate"]) - fps) > Fraction(1, 10000):
        raise ValueError("动效帧率与 MotionSpec 不符")
    if stream.get("color_transfer") in ("smpte2084", "arib-std-b67") or any(
        row.get("rotation", 0) or "dovi" in row.get("side_data_type", "").lower()
        for row in stream.get("side_data_list", [])
    ):
        raise ValueError("请使用正向 SDR 动效渲染件")
    frames = json.loads(
        _read(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_frames",
                "-show_entries",
                "frame=pts,best_effort_timestamp,duration",
                "-of",
                "json",
                path,
            ]
        )
    )["frames"]
    hold = spec.get("tail_hold_sec", 0)
    if not physical_frame_count_ok(len(frames), count, fps, hold):
        raise ValueError(
            f"动效实际帧数 {len(frames)}，目标 {count} 帧、尾帧余量 {hold}s"
        )
    tick = Fraction(stream["time_base"])
    origin = int(frames[0]["best_effort_timestamp"])
    if "start_time" not in stream or "pts" not in frames[0]:
        raise ValueError("缺少视频流起点或首帧 PTS，无法确认动效源时钟零点")
    starts = (
        Fraction(stream["start_time"]),
        int(frames[0]["pts"]) * tick,
        origin * tick,
    )
    if any(abs(start) > 1 / (2 * fps) for start in starts):
        raise ValueError("动效源时钟零点偏移超过半帧")
    for i, frame in enumerate(frames):
        timestamp = (int(frame["best_effort_timestamp"]) - origin) * tick
        if abs(timestamp - i / fps) > tick / 2:
            raise ValueError(f"动效第 {i} 帧偏离恒定帧率")
    if hold:
        last = frames[-1]
        end = (
            int(last["best_effort_timestamp"]) - origin + int(last.get("duration", 0))
        ) * tick
        if end < count / fps + Fraction(str(hold)):
            raise ValueError("动效实体时长不足目标切点加尾帧余量")
    decoder = []
    if (
        stream["codec_name"] in ("vp8", "vp9")
        and stream.get("tags", {}).get("alpha_mode") == "1"
    ):
        decoder = ["-c:v", "libvpx-vp9" if stream["codec_name"] == "vp9" else "libvpx"]
    command = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        *decoder,
        "-i",
        path,
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "pipe:1",
    ]
    stride = size[0] * size[1] * 4
    black = Image.new("RGBA", size, "black")
    white = Image.new("RGBA", size, "white")
    samples = []
    required = spec.get("requires_alpha", True)
    cut_has_picture = False
    # Read one frame at a time. Stop the decoder if verification fails mid-stream.
    with subprocess.Popen(command, stdout=subprocess.PIPE) as decoder_process:
        try:
            for index in range(len(frames)):
                pixels = decoder_process.stdout.read(stride)
                if len(pixels) != stride:
                    raise ValueError(f"动效第 {index} 帧解码不完整")
                image = Image.frombytes("RGBA", size, pixels)
                lo, hi = image.getchannel("A").getextrema()
                if hold and index >= count and hi == 0:
                    raise ValueError(f"动效余量第 {index} 帧完全透明")
                if required and lo == 255:
                    raise ValueError(
                        f"unresolved：第 {index} 帧完全不透明，明暗底合成一致"
                    )
                dark = Image.alpha_composite(black, image).convert("RGB")
                if hold and index >= count - 1:
                    if index == count - 1:
                        cut_has_picture = dark.getbbox() is not None
                    elif cut_has_picture and dark.getbbox() is None and lo == 255:
                        raise ValueError(f"动效余量第 {index} 帧变为纯黑")
                light = Image.alpha_composite(white, image).convert("RGB")
                difference = max(
                    top for _, top in ImageChops.difference(light, dark).getextrema()
                )
                if required and difference == 0:
                    raise ValueError(f"unresolved：第 {index} 帧明暗底合成一致")
                samples.append(
                    dict(
                        frame=index,
                        alpha_min=lo,
                        alpha_max=hi,
                        background_difference=difference,
                    )
                )
            if decoder_process.stdout.read(1) or decoder_process.wait():
                raise ValueError("动效解码失败或实际帧数与 MotionSpec 不符")
        finally:
            if decoder_process.poll() is None:
                decoder_process.kill()
    if not any(s["alpha_max"] > 0 for s in samples):
        raise ValueError("unresolved：全部帧均完全透明，无法确认有效图形")
    status = "pass" if required else "not_applicable"
    boundary = dict(first_frame_ok=True, last_frame_ok=True)
    return dict(
        actual_frames=len(frames),
        **boundary,
        boundary_check=boundary,
        alpha_check=dict(
            required=required,
            dark_background=status,
            light_background=status,
            samples=samples,
        ),
    )
