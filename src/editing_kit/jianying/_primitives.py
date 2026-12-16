"""Shared native units, identifiers and publication paths."""

import math
import os
import uuid
from pathlib import Path

from ..media.safety import file_sha256
from ..media.timing import frame_time as us


def uid():
    return str(uuid.uuid4()).upper()


def _finite(x, name="value"):
    x = float(x)
    if not math.isfinite(x):
        raise ValueError(f"{name} must be finite")
    return x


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
