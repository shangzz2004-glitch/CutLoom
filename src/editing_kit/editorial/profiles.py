"""Resolve a shipped profile, client style and explicitly permitted project overrides."""

import re
import sysconfig
from pathlib import Path

from .validation import load_json, load_schema, schema_errors


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", value
    ):
        raise ValueError(f"无效的 Profile / Style 标识 {value!r}")
    return value


def load_profile(profile_id, style=None, overrides=None, *, root=None):
    profile_id = _identifier(profile_id)
    if root is None:
        root = Path(__file__).resolve().parents[3] / "profiles"
        if not root.is_dir():
            root = Path(sysconfig.get_path("data"))
    directory = Path(root) / profile_id
    profile = load_json(directory / "profile.json")
    schema = load_schema("profile")
    errors = schema_errors(profile, schema)
    if errors or profile.get("profile_id") != profile_id:
        raise ValueError(f"Profile {profile_id}: {errors or '标识与目录不一致'}")
    overrides = {} if overrides is None else overrides
    if not isinstance(overrides, dict) or set(overrides) - set(
        profile["project_override_fields"]
    ):
        raise ValueError("项目含未授权覆盖字段")
    style_id = _identifier(style if style is not None else profile["client_style"])
    settings = load_json(directory / "styles" / (style_id + ".json"))
    if not isinstance(settings, dict):
        raise TypeError("风格文件必须是对象")
    errors = schema_errors(settings, load_schema("style"))
    if errors or settings.get("id") != style_id:
        raise ValueError(f"Style {style_id}: {errors or '标识与文件名不一致'}")
    if settings["strategy"] == "montage_canvas":
        from ..jianying.typography import canvas_px_per_unit

        for key in settings["formats"]:
            canvas_px_per_unit(settings, *map(int, key.split("x")))
        profile["font_roles"] = {
            role: Path(settings[key]).name
            for role, key in (("subtitle", "body_font"), ("emphasis", "headline_font"))
        }
        profile["palette"] = [settings["body_color"], settings["accent_color"]]
        profile["shadow"]["opacity"] = settings["shadow_alpha"]
    profile.update(overrides)
    errors = schema_errors(profile, schema)
    if errors:
        raise ValueError("\n".join(errors))
    motion = profile.get("motion_defaults", {})
    if motion:
        default = motion.get("default_tail_hold_sec", motion.get("tail_hold_sec"))
        if default < motion.get("min_tail_hold_sec", 0):
            raise ValueError("Profile 默认尾帧余量小于下限")
        # Retain the pre-existing loaded Profile accessor for older callers.
        motion["tail_hold_sec"] = default
    return {**profile, "client_style": style_id, "style": settings}
