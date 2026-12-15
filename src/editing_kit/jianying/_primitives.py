"""Shared native units, identifiers and publication paths."""

import math
import os
import uuid
from pathlib import Path

from ..media.safety import file_sha256


def uid():
    return str(uuid.uuid4()).upper()


def _finite(x, name="value"):
    x = float(x)
    if not math.isfinite(x):
        raise ValueError(f"{name} must be finite")
    return x


def us(sec, fps=25.0):
    """Nearest video frame, half-up (not banker's rounding), then integer µs."""
    sec, fps = _finite(sec, "sec"), _finite(fps, "fps")
    if sec < 0 or fps <= 0:
        raise ValueError("sec >= 0 and fps > 0 required")
    return math.floor(math.floor(sec * fps + 0.5) * 1_000_000 / fps + 0.5)


def _roots(stage_dir, final_draft_dir):
    stage, final = Path(stage_dir).absolute(), Path(final_draft_dir).absolute()
    if stage.is_symlink() or not stage.is_dir():
        raise ValueError("staging must be an existing real directory")
    if (
        stage.resolve() == final.resolve()
        or stage.resolve() in final.resolve().parents
        or final.resolve() in stage.resolve().parents
    ):
        raise ValueError("stage and final must be separate, non-nested directories")
    if os.path.lexists(final):
        raise FileExistsError(f"Refuse overwrite: {final}")
    return stage.resolve(), final.resolve()


def _digest(p):
    return file_sha256(p)
