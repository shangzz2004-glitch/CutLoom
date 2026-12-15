"""Prepare a silent editing master and validate it again at the publication boundary."""

import shutil
import subprocess
from pathlib import Path

from ..media.safety import file_sha256, normalize_video, video_info
from .alpha_verify import verify_alpha


def prores_alpha(info):
    return (
        info["codec_name"] == "prores"
        and info["profile"] in ("4444", "XQ")
        and info["pix_fmt"].startswith("yuva444")
        and not info["has_audio"]
        and not info["is_hdr"]
        and not info["is_vfr"]
        and not info["rotation"]
    )


def stage_artifact(src, directory, spec):
    alpha = spec.get("requires_alpha", True)
    name = "motion-" + file_sha256(src) + (".mov" if alpha else ".mp4")
    dst = Path(directory) / name
    if not dst.exists():
        if not alpha:
            normalize_video(src, dst, require_silent=True)
        elif src.suffix.lower() == ".mov" and prores_alpha(video_info(src)):
            shutil.copyfile(src, dst)
        else:
            decoder = []
            info = video_info(src)
            if info["codec_name"] in ("vp8", "vp9"):
                decoder = [
                    "-c:v",
                    "libvpx-vp9" if info["codec_name"] == "vp9" else "libvpx",
                ]
            run = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-n",
                    *decoder,
                    "-i",
                    str(src),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-c:v",
                    "prores_ks",
                    "-profile:v",
                    "4444",
                    "-pix_fmt",
                    "yuva444p10le",
                    "-fps_mode",
                    "passthrough",
                    str(dst),
                ],
                capture_output=True,
                text=True,
            )
            if run.returncode:
                raise ValueError("透明贴层转码失败：" + run.stderr[-1200:])
    return dst, verify_alpha(dst, spec)
