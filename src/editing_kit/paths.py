"""Resolve project assets and machine-local Jianying resources at use time."""

import os
from pathlib import Path


DEFAULT_EFFECT_CACHE = Path("~/Movies/JianyingPro/User Data/Cache/effect")


def local_path(value, base=".", *, strict=False):
    path = Path(os.path.expandvars(os.fspath(value))).expanduser()
    return (Path(base) / path).resolve(strict=strict)


def effect_cache(value=None, base="."):
    if value is None:
        value = os.environ.get("EDITING_KIT_JIANYING_CACHE") or DEFAULT_EFFECT_CACHE
    return local_path(value, base)


def font_bindings(assets, profile, base):
    """Explicit bindings take priority over the font directory and style cache."""
    fonts = dict(assets.get("fonts", {}))
    directory = os.environ.get("EDITING_KIT_FONT_DIR")
    font_dir = local_path(directory, base) if directory else None
    for role, value in fonts.items():
        path = local_path(value, base)
        if font_dir and Path(value).name == value and not path.is_file():
            path = font_dir / value
        fonts[role] = str(path)
    cache = effect_cache(assets.get("effect_cache"), base)
    style = profile["style"]
    roles = dict(profile["font_roles"])
    fields = {
        "subtitle": "body_font",
        "emphasis": "headline_font",
        "display": "display_font",
        "sub": "sub_font",
    }
    for role in ("display", "sub"):
        if fields[role] in style:
            roles[role] = Path(style[fields[role]]).name
    for role, alias in roles.items():
        if role in fonts:
            continue
        if alias in fonts:
            fonts[role] = fonts[alias]
            continue
        if font_dir and Path(alias).name == alias and (font_dir / alias).is_file():
            fonts[role] = str(font_dir / alias)
            continue
        value = style.get(fields[role])
        if value and Path(value).name == alias:
            candidate = local_path(value, cache)
            if candidate.is_file():
                fonts[role] = str(candidate)
    return fonts
