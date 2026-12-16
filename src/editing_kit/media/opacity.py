"""Prove that an insert is opaque before it can hide a cut in the main picture."""

import json
import subprocess
from functools import lru_cache

from .safety import LEGACY, video_info


@lru_cache(maxsize=1)
def _alpha_formats():
    result = subprocess.run(["ffprobe", "-v", "error", "-show_pixel_formats", "-of", "json"],
                            capture_output=True, check=True)
    return {fmt["name"] for fmt in json.loads(result.stdout)["pixel_formats"]
            if fmt["flags"]["alpha"] and not fmt["flags"]["palette"]}


def fully_opaque(path):
    try:
        stream = video_info(path, policy=LEGACY)
        codec = stream["codec_name"]
        if codec == "h264" and stream["pix_fmt"] == "yuv420p":
            return True  # The supported native H.264 stream has no alpha plane.
        # libvpx decodes the additional alpha bitstream in WebM.
        decoder = {"vp8": "libvpx", "vp9": "libvpx-vp9"}.get(codec)
        args = ["-c:v", decoder] if decoder else []
        # Extract before color conversion to preserve a true maximum at 8, 10, 12 and 16 bits.
        # Palette transparency is 8-bit; unpack it before extraction. libvpx also exposes 8-bit alpha.
        extract = "alphaextract" if stream["pix_fmt"] in _alpha_formats() else "format=rgba,alphaextract"
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", *args, "-i", str(path),
               "-map", "0:v:0", "-vf", extract,
               "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray16le", "-"]
        # Decode at original resolution/precision: a transparent pixel or a later frame counts.
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            seen = False
            while block := proc.stdout.read(1 << 20):
                seen = True
                if block.count(255) != len(block):
                    proc.kill()
                    return False
            return proc.wait() == 0 and seen
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False
