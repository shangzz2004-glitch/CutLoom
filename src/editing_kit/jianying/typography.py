"""Font coverage, editable rich text and profile-specific calibration."""

import json
import math
import re
import shutil
import struct
from functools import lru_cache
from pathlib import Path

from ._primitives import _digest, _finite, _roots, uid


def hex_to_rgb01(hex_str):
    if not isinstance(hex_str, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", hex_str):
        raise ValueError("expected #RRGGBB")
    h = hex_str.lstrip("#")
    return [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]


@lru_cache(maxsize=32)
def _unicode_glyphs(path, mtime_ns, size):
    """Read Unicode SFNT cmap 4/12 directly; no fontTools installation required.
    TTC defaults to face 0, matching Pillow's default. Unknown formats fail closed.
    """
    b = Path(path).read_bytes()

    def u16(o):
        return struct.unpack_from(">H", b, o)[0]

    def u32(o):
        return struct.unpack_from(">I", b, o)[0]

    off = u32(12) if b[:4] == b"ttcf" else 0
    tables = {
        b[o : o + 4]: u32(o + 8)
        for o in range(off + 12, off + 12 + 16 * u16(off + 4), 16)
    }
    if b"cmap" not in tables:
        raise ValueError(f"No cmap in font: {path}")
    c = tables[b"cmap"]
    out = set()
    supported = False
    for i in range(u16(c + 2)):
        r = c + 4 + 8 * i
        platform, enc = u16(r), u16(r + 2)
        if not (platform == 0 or (platform == 3 and enc in (1, 10))):
            continue
        p = c + u32(r + 4)
        fmt = u16(p)
        if fmt == 12:
            supported = True
            for j in range(u32(p + 12)):
                a, z, g = struct.unpack_from(">III", b, p + 16 + j * 12)
                if z > 0x10FFFF or z < a:
                    raise ValueError("Invalid cmap group")
                out.update(range(a + (g == 0), z + 1))
        elif fmt == 4:
            supported = True
            n = u16(p + 6) // 2
            ends = p + 14
            starts = ends + 2 * n + 2
            deltas = starts + 2 * n
            ros = deltas + 2 * n
            for j in range(n):
                a, z = u16(starts + 2 * j), u16(ends + 2 * j)
                delta = u16(deltas + 2 * j)
                ro = u16(ros + 2 * j)
                for cp in range(a, min(z, 0xFFFE) + 1):
                    g = (
                        u16(ros + 2 * j + ro + 2 * (cp - a))
                        if ro
                        else (cp + delta) & 0xFFFF
                    )
                    if ro and g:
                        g = (g + delta) & 0xFFFF
                    if g:
                        out.add(cp)
    if not supported:
        raise ValueError(f"Unsupported Unicode cmap: {path}")
    return frozenset(out)


def verify_font_glyphs(font_path, texts):
    """Return sorted missing characters. Empty list means cmap coverage, not visual proof."""
    p = Path(font_path).resolve(strict=True)
    s = p.stat()
    try:
        cps = _unicode_glyphs(str(p), s.st_mtime_ns, s.st_size)
    except struct.error as exc:
        raise ValueError(f"字体 cmap 损坏 {p}") from exc
    if isinstance(texts, str):
        texts = [texts]
    return sorted(
        {c for text in texts for c in text if not c.isspace() and ord(c) not in cps}
    )


def bundle_font(src_path, stage_dir, final_draft_dir):
    src = Path(src_path).resolve(strict=True)
    if not src.is_file():
        raise ValueError("font must be a file")
    stage, final = _roots(stage_dir, final_draft_dir)
    rel = Path("fonts") / (_digest(src)[:12] + "_" + src.name)
    dst = stage / rel
    dst.parent.mkdir(exist_ok=True)
    if dst.exists() and _digest(dst) != _digest(src):
        raise FileExistsError(dst)
    if not dst.exists():
        shutil.copyfile(src, dst)
    return str(final / rel)


def default_px_per_unit(width, height):
    """Jianying 11.x screenshot calibration: visible px per native font unit."""
    if width <= 0 or height <= 0:
        raise ValueError("positive canvas dimensions required")
    return 5.04 if width < height else 11.5


def canvas_px_per_unit(style, width, height):
    for key, fmt in style["formats"].items():
        w, h = map(int, key.split("x"))
        u = _finite(fmt.get("font_px_per_jy_unit", default_px_per_unit(w, h)))
        if u <= 0 or (w < h and u >= 9.0):
            raise ValueError("invalid portrait/landscape font calibration: " + key)
    return float(
        style["formats"][f"{width}x{height}"].get(
            "font_px_per_jy_unit", default_px_per_unit(width, height)
        )
    )


@lru_cache(maxsize=256)
def _font(path, em):
    from PIL import ImageFont

    return ImageFont.truetype(path, em)


def measure_runs_exact(runs):
    """runs: [{text, px (visible size), font (local path), color?, bold?}]."""
    width, height = 0.0, 0.0
    if not runs:
        raise ValueError("nonempty runs required")
    for r in runs:
        if "\n" in r["text"] or "\r" in r["text"]:
            raise ValueError("one text box per line")
        px = _finite(r["px"])
        if px <= 0:
            raise ValueError("positive size required")
        f = _font(str(r["font"]), max(1, math.floor(px / 0.84 + 0.5)))
        box = f.getbbox(r["text"])
        advance = f.getlength(r["text"])
        width += max(advance, box[2] - box[0])
        height = max(height, (box[3] - box[1]) * 1.12)
    return width, height


def left_x_to_jy(x_left_px, runs, width=1920):
    if width <= 0:
        raise ValueError("positive canvas width required")
    w, _ = measure_runs_exact(runs)
    return (float(x_left_px) + w / 2 - width / 2) / (width / 2)


JY_REF_GLYPH_RATIO = 0.912
JY_EM_PX_PER_UNIT = 11.5 / JY_REF_GLYPH_RATIO


@lru_cache(maxsize=128)
def font_glyph_ratio(font_path):
    from PIL import ImageFont

    p = Path(font_path)
    f = ImageFont.truetype(str(p), 1000)
    values = [f.getbbox(c)[3] - f.getbbox(c)[1] for c in "中国人说话分寸道师国永"]
    return min(1.05, max(0.80, sum(values) / len(values) / 1000))


def visible_px_to_em(px, font_path=None):
    px = _finite(px)
    if px <= 0:
        raise ValueError("positive visible size required")
    return px / (font_glyph_ratio(str(font_path)) if font_path else JY_REF_GLYPH_RATIO)


def make_rich_text_material(
    runs,
    *,
    alignment=1,
    subtitle=False,
    shadow_alpha=0.40,
    strategy="montage_canvas",
    width=1920,
    height=1080,
    px_per_unit=None,
    font_name=None,
    font_resource_id="",
    recognize_task_id="",
    group_id="",
):
    if alignment not in (0, 1, 2):
        raise ValueError("alignment: 0 left, 1 center, 2 right")
    if not runs or not all(r["text"] for r in runs):
        raise ValueError("nonempty runs required")
    text = "".join(r["text"] for r in runs)
    if "\n" in text or "\r" in text:
        raise ValueError("multiline must use separate segments/tracks")
    if not 0 <= shadow_alpha <= 1:
        raise ValueError("shadow alpha outside 0..1")
    styles = []
    offset = 0
    for r in runs:
        a = offset
        offset += utf16_length(r["text"])
        st = {
            "range": [a, offset],
            "size": native_size(
                strategy,
                r["px"],
                width,
                height,
                font=r.get("source_font", r["font"]),
                px_per_unit=px_per_unit,
            ),
            "useLetterColor": True,
            "font": {"path": str(r["font"]), "id": font_resource_id},
            "fill": {
                "content": {
                    "render_type": "solid",
                    "solid": {"color": hex_to_rgb01(r.get("color", "#FFFFFF"))},
                }
            },
            "bold": r.get("bold", False),
            "italic": False,
            "underline": False,
            "strokes": [],
        }
        if shadow_alpha:
            st["shadows"] = [
                {
                    "alpha": shadow_alpha,
                    "diffuse": 0.012,
                    "distance": 4.0,
                    "angle": -51.34,
                    "content": {
                        "solid": {"color": [0.0, 0.0, 0.0]},
                        "render_type": "solid",
                    },
                }
            ]
        styles.append(st)
    m = {
        "id": uid(),
        "type": "subtitle" if subtitle else "text",
        "content": json.dumps({"text": text, "styles": styles}, ensure_ascii=False),
        "words": {},
        "current_words": {},
        "combo_info": {},
        "alignment": alignment,
        "typesetting": 0,
        "line_spacing": 0.02,
        "letter_spacing": 0.0,
        "line_feed": 1,
        "line_max_width": 1.0,
        "force_apply_line_max_width": False,
        "font_size": styles[0]["size"],
        "font_path": str(runs[0]["font"]),
        "font_name": font_name or Path(runs[0]["font"]).stem,
        "font_resource_id": font_resource_id,
        "font_source_platform": 1,
        "font_source": 1,
        "initial_scale": 1.0,
        "global_alpha": 1.0,
        "text_alpha": 1.0,
        "text_color": runs[0].get("color", "#FFFFFF"),
        "is_rich_text": True,
        "check_flag": 39,
        "border_width": 0.0,
        "border_alpha": 0.0,
        "has_shadow": bool(shadow_alpha),
        "shadow_color": "#000000",
        "shadow_alpha": shadow_alpha,
        "shadow_distance": 4.0 if shadow_alpha else 0.0,
        "shadow_angle": -51.34,
        "shadow_smoothing": 0.012 if shadow_alpha else 0.0,
        "background_alpha": 0.0,
        "background_style": 0,
        "caption_template_info": {"resource_id": "", "path": ""},
        "lyrics_template": {"resource_id": "", "path": ""},
    }
    if subtitle:
        m.update(
            add_type=1,
            recognize_task_id=recognize_task_id,
            recognize_text=text,
            language="zh-CN",
            group_id=group_id,
            subtitle_keywords={"range": []},
        )
    return m


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def rich_runs(content):
    """Yield each style and its text, rejecting gaps or split surrogate pairs."""
    text = content["text"]
    if not text or any(c in text for c in "\r\n"):
        raise ValueError("需要单行非空文字")
    encoded = text.encode("utf-16-le")
    cursor = 0
    for style in content["styles"]:
        start, end = style["range"]
        if (
            type(start) != int
            or type(end) != int
            or not cursor == start < end <= len(encoded) // 2
        ):
            raise ValueError("UTF-16 range 不连续或越界")
        yield style, encoded[2 * start : 2 * end].decode("utf-16-le")
        cursor = end
    if cursor * 2 != len(encoded):
        raise ValueError("UTF-16 range 未覆盖全文")


def native_text_extent(content, strategy, width, height, px_per_unit, resolve_font):
    """Conservative unscaled text box for both row placement and frame verification."""
    factor = {
        "editorial_em": JY_EM_PX_PER_UNIT,
        "montage_canvas": px_per_unit / 0.84,
        "talking_head_measured": min(width, height) / 144,
    }[strategy]
    w, h = 0.0, 0.0
    for style, text in rich_runs(content):
        em = max(1, math.floor(style["size"] * factor + 0.5))
        font = _font(str(resolve_font(style["font"]["path"])), em)
        left, top, right, bottom = font.getbbox(text)
        w += max(font.getlength(text), right - left) * 1.05
        h = max(h, (bottom - top) * 1.12)
    return w, h


def native_size(strategy, px, width, height, *, font=None, px_per_unit=None):
    px = _finite(px)
    if min(px, width, height) <= 0:
        raise ValueError("画幅和字号须为正值")
    if strategy == "editorial_em":
        if not font:
            raise ValueError("可见字高标定需要真实字体")
        return visible_px_to_em(px, font) / JY_EM_PX_PER_UNIT
    if strategy == "talking_head_measured":
        return px / min(width, height) * 144
    if strategy != "montage_canvas":
        raise ValueError(f"未知字号策略 {strategy}")
    unit = (
        default_px_per_unit(width, height)
        if px_per_unit is None
        else _finite(px_per_unit)
    )
    if unit <= 0 or (width < height and unit >= 9):
        raise ValueError("竖屏字号标定必须小于 9.0，所有标定值须为正值")
    return px / unit


def measured_position(geometry, width, height):
    """Map the browser baseline and actual ink ascent/descent to a native center."""
    runs = geometry["runs"]
    ascent = max(_finite(r["ascent"]) for r in runs)
    descent = max(_finite(r["descent"]) for r in runs)
    center_y = _finite(geometry["baseline"]) + (descent - ascent) / 2
    return 2 * _finite(geometry["cx"]) / width - 1, 1 - 2 * center_y / height
