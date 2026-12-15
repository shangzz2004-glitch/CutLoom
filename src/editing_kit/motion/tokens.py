"""Motion defaults and unit-step response from rest, in seconds."""

import math
from copy import deepcopy
from pathlib import Path

from ..editorial.validation import load_schema, schema_errors

DEFAULT_TOKENS = {
    "token_set_id": "default-v1",
    "spring": {"mass": 1, "damping": 24, "stiffness": 200, "overshoot_clamping": True},
    "easing": {
        "enter": [0.2, 0.8, 0.3, 1],
        "exit": [0.4, 0, 0.8, 1],
        "emphasis": [0.2, 0.7, 0.3, 1],
    },
    "enter_frames": 14,
    "exit_frames": 8,
    "stagger_frames": 5,
    "dim_transition": {
        "opacity": 0.5,
        "scale": 0.96,
        "shift_y_px": -12,
        "duration_frames": 8,
    },
    "min_read_sec": 1,
    "camera_rig": {"enabled": True, "drift_scale": 0.015, "idle_float_px": 2.5,
                   "idle_period_sec": 4.2, "parallax_depth": 0.35},
}


def motion_tokens(profile):
    tokens = profile.get("motion_tokens", DEFAULT_TOKENS)
    if isinstance(tokens, dict) and "camera_rig" not in tokens:
        tokens = dict(tokens, camera_rig=DEFAULT_TOKENS["camera_rig"])
    errors = schema_errors(tokens, load_schema("motion_tokens"), "$.motion_tokens")
    if errors:
        raise ValueError("\n".join(errors))
    return deepcopy(tokens)


def spring_value(frame, fps, spring_cfg):
    """Solve m*x'' + c*x' + k*(x-1) = 0. Clamp at the first crossing if requested."""
    errors = schema_errors(
        spring_cfg, load_schema("motion_tokens")["properties"]["spring"], "$.spring"
    )
    if errors:
        raise ValueError("\n".join(errors))
    if not math.isfinite(fps) or fps <= 0 or not math.isfinite(frame):
        raise ValueError("frame 须为有限帧，fps 须为正数")
    t = max(0, frame / fps)
    if t == 0:
        return 0.0
    decay = spring_cfg["damping"] / (2 * spring_cfg["mass"])
    omega2 = spring_cfg["stiffness"] / spring_cfg["mass"]
    delta = decay * decay - omega2
    # At 50 decay constants even the near-critical residual is below one ULP.
    if delta <= 1e-10 * omega2 and decay > 0 and decay * t > 50:
        return 1.0
    if abs(delta) <= 1e-10 * omega2:
        return 1 - math.exp(-decay * t) * (1 + decay * t)
    rate = math.sqrt(abs(delta))
    if delta < 0:
        if spring_cfg["overshoot_clamping"] and rate * t >= math.pi / 2 + math.atan(
            decay / rate
        ):
            return 1
        angle = rate * t
        if not math.isfinite(angle):
            # Reduce the phase without taking sin/cos of an infinite product.
            halvings = 0
            while not math.isfinite(angle):
                frame *= 0.5
                halvings += 1
                angle = rate * (frame / fps)
            angle %= math.tau
            for _ in range(halvings):
                angle = (2 * angle) % math.tau
        residual = math.cos(angle) + decay / rate * math.sin(angle)
        envelope = math.exp(-decay * t) if decay else 1.0
        return 1 - envelope * residual
    slow = -omega2 / (decay + rate)
    fast = -decay - rate
    return 1 - (slow * math.exp(fast * t) - fast * math.exp(slow * t)) / (2 * rate)


def spring_javascript():
    """Standalone JS source defining springValue(frame, fps, spring)."""
    return Path(__file__).with_name("spring.js").read_text(encoding="utf-8")
