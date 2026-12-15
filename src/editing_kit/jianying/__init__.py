"""Native macOS 11.x draft entry points."""

from .keyframes import apply_camera_framing, make_bg_fade_out_keyframes, make_side_shift_framing
from .writer import compile_draft, inspect_draft, install_draft, verify_draft

__all__ = [
    "apply_camera_framing",
    "compile_draft",
    "inspect_draft",
    "install_draft",
    "make_bg_fade_out_keyframes",
    "make_side_shift_framing",
    "verify_draft",
]
