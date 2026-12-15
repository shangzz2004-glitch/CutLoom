"""Render a contact sheet and a self-contained local review page."""

import io
import math
import subprocess
from html import escape
from pathlib import Path

from PIL import (
    Image,
    ImageColor,
    ImageDraw,
    ImageEnhance,
    ImageFont,
    ImageOps,
    UnidentifiedImageError,
)

from ..paths import local_path
from .style_design import candidates

FONTS = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
)


def background(frame, size, seconds):
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("--time 需要非负有限秒数")
    if frame is None:
        ramp = Image.linear_gradient("L").resize(size)
        return ImageOps.colorize(ramp, "#202020", "#494949")
    try:
        with Image.open(frame) as src:
            return ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), size)
    except UnidentifiedImageError:
        for t in dict.fromkeys((seconds, 0)):
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    str(t),
                    "-i",
                    str(frame),
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "png",
                    "-",
                ],
                capture_output=True,
            )
            if result.returncode == 0 and result.stdout:
                with Image.open(io.BytesIO(result.stdout)) as src:
                    return ImageOps.fit(src.convert("RGB"), size)
        raise ValueError("视频抽帧失败（已尝试首帧）")


def font_for(row, role, base, size):
    family = row["font_roles"][role]
    search = [row.get("font_path"), family]
    if Path(family).name == family:
        search.extend(
            str(Path(system_dir) / family)
            for system_dir in (
                "/System/Library/Fonts",
                "/System/Library/Fonts/Supplemental",
                "/usr/share/fonts/opentype/noto",
            )
        )
    for value in (*search, *FONTS):
        if value:
            try:
                font = ImageFont.truetype(str(local_path(value, base)), size)
                return font, str(font.path)
            except OSError:
                pass
    return ImageFont.load_default(), "Pillow default"


def linear(channel):
    x = channel / 255
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def contrast(base, box, color):
    tile = base.crop(box)
    weights = (0.2126, 0.7152, 0.0722)
    bg = sum(
        weight * sum(linear(i) * n for i, n in enumerate(band.histogram()))
        for weight, band in zip(weights, tile.split())
    ) / (tile.width * tile.height)
    fg = sum(w * linear(c) for w, c in zip(weights, ImageColor.getrgb(color)))
    return (max(bg, fg) + 0.05) / (min(bg, fg) + 0.05)


SCRIMS = {
    "classic": 0,
    "interview-magazine": 0.62,
    "explainer-card": 0.55,
    "hook-conversion": 0.70,
}


def directed_background(base, direction, layout):
    grade = direction.get("grade", "neutral")
    strength = direction.get("bottom_scrim", SCRIMS[layout])
    if not isinstance(strength, (int, float)) or not 0 <= strength <= 0.85:
        raise ValueError("bottom_scrim 需要 0 到 0.85 之间的数值")
    img = base.copy()
    if grade != "neutral":
        # Saturation, channel gains, black point, midtone exponent and edge falloff.
        settings = {
            "documentary-warm": (0.86, (0.95, 0.92, 0.88), 5, 1.02, 0.14),
            "editorial-cool": (0.92, (0.96, 1.01, 1.035), -3, 0.96, 0.07),
            "punchy-bright": (1.08, (1.08, 1.05, 1.01), -6, 0.88, 0),
        }
        saturation, gains, offset, gamma, edge = settings[grade]
        bands = ImageEnhance.Color(img).enhance(saturation).split()
        img = Image.merge(
            "RGB",
            [
                band.point(
                    [
                        round(offset + 255 * gain * (i / 255) ** gamma)
                        for i in range(256)
                    ]
                )
                for band, gain in zip(bands, gains)
            ],
        )
        if edge:
            mask = Image.radial_gradient("L").point(lambda n: n * edge).resize(img.size)
            img.paste((0, 0, 0), (0, 0, *img.size), mask)
    if strength:
        top = int(img.height * 0.68)
        mask = Image.linear_gradient("L").point(lambda n: n * strength)
        img.paste(
            (0, 0, 0), (0, top, *img.size), mask.resize((img.width, img.height - top))
        )
    return img


def directed_layout(img, row, sample, directory, direction, layout):
    w, h = img.size
    draw = ImageDraw.Draw(img, "RGBA")
    primary, accent = row["palette"][:2]
    ink = "#11151A"
    fonts, ratios = {}, {}

    def panel(
        left, top, right, bottom, fill=(15, 20, 26, 210), radius=0.014, outline=None
    ):
        draw.rounded_rectangle(
            (round(w * left), round(h * top), round(w * right), round(h * bottom)),
            radius=round(min(w, h) * radius),
            fill=fill,
            outline=outline,
            width=max(1, round(min(w, h) * 0.003)),
        )

    def label(
        key,
        value,
        left,
        right,
        y,
        scale,
        height,
        color=primary,
        role="subtitle",
        center=False,
        bold=False,
    ):
        if not isinstance(value, str) or not value.strip() or "\n" in value:
            raise ValueError(f"{key} 需要单行文本")
        size = max(1, round(min(w, h) * scale))
        stroke = max(1, round(size * 0.025)) if bold else 0
        while True:
            font, fonts[role] = font_for(row, role, directory, size)
            a, b, c, d = draw.textbbox((0, 0), value, font=font, stroke_width=stroke)
            factor = min(w * (right - left) / max(1, c - a), h * height / max(1, d - b))
            if factor >= 1:
                break
            if size == 1:
                raise ValueError(f"{key} 文案过长")
            size = max(1, min(size - 1, int(size * factor)))
        x = (
            round(left * w + ((right - left) * w - (c - a)) / 2)
            if center
            else round(left * w)
        )
        top = round(y * h)
        pos = (x - a, top - b)
        if bold:
            delta = max(1, round(size * 0.06))
            draw.text(
                (pos[0] + delta, pos[1] + delta),
                value,
                font=font,
                fill=(0, 0, 0, 225),
                stroke_width=stroke,
            )
        ratios[key] = contrast(img, (x, top, x + c - a, top + d - b), color)
        draw.text(pos, value, font=font, fill=color, stroke_width=stroke)

    if layout == "interview-magazine":
        person = direction.get("lower_third", {})
        panel(0.055, 0.627, 0.605, 0.724, (15, 16, 19, 178))
        panel(0.069, 0.644, 0.074, 0.705, accent, 0)
        label(
            "lower_third.name",
            person.get("name", row["name"]),
            0.094,
            0.58,
            0.643,
            0.049,
            0.035,
            role="emphasis",
        )
        label(
            "lower_third.role",
            person.get("role", sample["title"]),
            0.094,
            0.58,
            0.685,
            0.026,
            0.021,
            "#D2D3D3",
        )
        panel(0.054, 0.768, 0.91, 0.866, (13, 15, 18, 158))
        label(
            "emphasis",
            "“" + sample["emphasis"] + "”",
            0.075,
            0.88,
            0.782,
            0.029,
            0.023,
            accent,
            "emphasis",
        )
        label("subtitle", sample["subtitle"], 0.075, 0.88, 0.821, 0.036, 0.027)
    elif layout == "explainer-card":
        panel(0.06, 0.084, 0.56, 0.128, radius=0.04)
        label(
            "title",
            direction.get("eyebrow", sample["title"]),
            0.083,
            0.537,
            0.097,
            0.032,
            0.021,
        )
        card = direction.get("visual_card", {})
        items = card.get("items", [sample["emphasis"]])
        active = card.get("active_index", 0)
        if (
            not isinstance(items, list)
            or not items
            or not isinstance(active, int)
            or not 0 <= active < len(items)
        ):
            raise ValueError("visual_card 需要非空 items 和有效 active_index")
        panel(0.06, 0.576, 0.94, 0.733, (18, 28, 33, 201))
        label(
            "emphasis",
            card.get("caption", sample["emphasis"]),
            0.08,
            0.92,
            0.589,
            0.032,
            0.024,
            accent,
            "emphasis",
        )
        for i, item in enumerate(items):
            left = 0.08 + 0.85 * i / len(items)
            right = 0.08 + 0.85 * (i + 1) / len(items) - 0.01
            lines = item.splitlines() if isinstance(item, str) else []
            if right - left <= 0.016 or not lines or len(lines) > 2:
                raise ValueError("每张卡片需要足够空间与一至两行文案")
            panel(
                left,
                0.627,
                right,
                0.716,
                (30, 54, 54, 235) if i == active else (37, 45, 51, 215),
                outline=accent if i == active else None,
            )
            for j, line in enumerate(lines):
                checked = line.endswith("✓")
                line_top = 0.643 + 0.039 * j
                end = right - 0.008
                if checked:
                    line = line[:-1].rstrip()
                    mark = min(w * (right - left) * 0.10, h * 0.011)
                    x, y = end * w - mark * 1.4, line_top * h + mark * 0.6
                    draw.line(
                        [
                            (x, y),
                            (x + mark * 0.34, y + mark * 0.34),
                            (x + mark, y - mark * 0.5),
                        ],
                        fill=accent if i == active else primary,
                        width=max(1, round(mark * 0.13)),
                    )
                    end -= mark * 1.6 / w
                    if not line:
                        continue
                label(
                    f"item.{i}.{j}",
                    line,
                    left + 0.008,
                    end,
                    line_top,
                    0.034 if j == 0 else 0.026,
                    0.025,
                    accent if i == active else primary,
                    center=True,
                )
        panel(0.08, 0.804, 0.92, 0.861, (12, 18, 24, 160))
        label(
            "subtitle",
            sample["subtitle"],
            0.102,
            0.898,
            0.822,
            0.037,
            0.026,
            center=True,
        )
    else:
        panel(0.055, 0.077, 0.945, 0.143, (12, 14, 17, 237))
        panel(0.055, 0.077, 0.068, 0.143, accent, 0)
        label(
            "title",
            direction.get("hook_banner", sample["title"]),
            0.091,
            0.916,
            0.096,
            0.047,
            0.034,
            bold=True,
        )
        panel(0.055, 0.65, 0.945, 0.741, accent, 0.007)
        label(
            "emphasis",
            sample["emphasis"],
            0.08,
            0.92,
            0.665,
            0.087,
            0.059,
            ink,
            "emphasis",
            True,
        )
        panel(0.04, 0.805, 0.96, 0.88, (11, 12, 15, 228))
        label(
            "subtitle",
            sample["subtitle"],
            0.062,
            0.938,
            0.825,
            0.052,
            0.039,
            center=True,
            bold=True,
        )
    panel(0, 0.925, 1, 0.974, (12, 15, 19, 191), 0)
    label("name", row["name"], 0.06, 0.70, 0.939, 0.024, 0.023)
    for i, color in enumerate(row["palette"]):
        step = 0.17 / len(row["palette"])
        panel(0.77 + i * step, 0.946, 0.77 + (i + 1) * step, 0.951, color, 0)
    return img, dict(
        id=row["id"],
        resolved_font=fonts["subtitle"],
        resolved_fonts=fonts,
        contrast_ratio={k: round(v, 3) for k, v in ratios.items()},
        meets_4_5={k: v >= 4.5 for k, v in ratios.items()},
    )


def render(base, row, sample, directory):
    direction = row.get("visual_direction", {})
    if not isinstance(direction, dict):
        raise ValueError("visual_direction 需要对象")
    layout = direction.get("layout_archetype", "classic")
    if direction:
        base = directed_background(base, direction, layout)
    if layout != "classic":
        return directed_layout(base, row, sample, directory, direction, layout)
    img = base.copy()
    draw = ImageDraw.Draw(img, "RGBA")
    w, h = img.size
    palette = row["palette"]
    shadow = row["shadow"]
    angle = math.radians(shadow["angle_deg"])
    dx, dy = (round(shadow["distance_px"] * f(angle)) for f in (math.cos, math.sin))
    shade = (*ImageColor.getrgb(shadow["color"]), round(255 * shadow["opacity"]))
    ratios, passed, fonts = {}, {}, {}
    for key, y, scale, role in (
        ("title", 0.09, 0.045, "emphasis"),
        ("emphasis", 0.66, 0.07, "emphasis"),
        ("subtitle", 0.80, 0.045, "subtitle"),
        ("name", 0.93, 0.026, "subtitle"),
    ):
        text = row["name"] if key == "name" else sample[key]
        if not isinstance(text, str) or not text.strip() or "\n" in text:
            raise ValueError(f"{key} 需要单行样本文案")
        size = max(1, round(min(w, h) * scale))
        font, fonts[role] = font_for(row, role, directory, size)
        try:
            length = draw.textlength(text, font=font)
        except UnicodeEncodeError:
            text = text.encode("latin1", "replace").decode("latin1")
            length = draw.textlength(text, font=font)
        if length > w * 0.84:
            font, _ = font_for(
                row, role, directory, max(1, int(size * w * 0.84 / length))
            )
        box = draw.textbbox((0, 0), text, font=font)
        x = round(w * 0.06) if key == "name" else (w - box[2] + box[0]) // 2
        x -= box[0]
        top = round(h * y) - box[1]
        color = palette[int(key == "emphasis")]
        if key in ("subtitle", "emphasis"):
            left = min(w - 1, max(0, x + box[0]))
            upper = min(h - 1, max(0, top + box[1]))
            region = (
                left,
                upper,
                max(left + 1, min(w, x + box[2])),
                max(upper + 1, min(h, top + box[3])),
            )
            ratio = contrast(base, region, color)
            ratios[key], passed[key] = round(ratio, 3), ratio >= 4.5
        draw.text((x + dx, top + dy), text, font=font, fill=shade)
        draw.text((x, top), text, font=font, fill=color)
    for i, color in enumerate(palette):
        x = w * (0.94 - 0.19 * (len(palette) - i) / len(palette))
        draw.rectangle((x, h * 0.94, x + w * 0.19 / len(palette), h * 0.95), fill=color)
    return img, dict(
        id=row["id"],
        resolved_font=fonts["subtitle"],
        resolved_fonts=fonts,
        contrast_ratio=ratios,
        meets_4_5=passed,
    )


def style_preview(path, out, frame=None, seconds=1):
    data = candidates(path)
    w, h = (int(data["canvas"][k]) for k in ("width", "height"))
    base = background(frame, (w, h), seconds)
    rows = data["candidates"]
    comparison = Image.new("RGB", (w * len(rows), h))
    reports, cards, images = [], [], []
    for i, row in enumerate(rows):
        img, report = render(base, row, data["sample_text"], path.parent)
        reports.append(report)
        filename = row["id"] + ".png"
        images.append((filename, img))
        comparison.paste(img, (i * w, 0))
        swatches = " ".join(
            f'<span style="border-bottom:6px solid {c}">{c}</span>'
            for c in row["palette"]
        )
        evidence = " · ".join(
            f"{label} {report['contrast_ratio'][key]}∶1（"
            + ("达标" if report["meets_4_5"][key] else "低于建议值")
            + "）"
            for key in report["contrast_ratio"]
            for label in [
                {
                    "subtitle": "主字幕",
                    "emphasis": "重点",
                    "name": "方案名",
                    "title": "眉标／钩子",
                    "lower_third.name": "姓名",
                    "lower_third.role": "身份",
                }.get(key, key)
            ]
        )
        direction = row.get("visual_direction", {})
        details = [
            "画面底味 · " + direction.get("grade", "neutral"),
            "版式骨架 · " + direction.get("layout_archetype", "classic"),
            "剪辑节奏 · "
            + direction.get("pacing_note", row.get("pacing_note", "未指定")),
            "包装形态 · "
            + direction.get(
                "visual_note",
                row.get("visual_note", row["packaging_density"]["description"]),
            ),
            row["rationale"],
            evidence,
            "实绘字幕 / 强调字体："
            + " / ".join(
                Path(report["resolved_fonts"][k]).name for k in ("subtitle", "emphasis")
            ),
            "引擎：" + " / ".join(row["allowed_engines"]),
        ]
        cards.append(
            f'<article><h2>{escape(row["name"])}</h2><img src="{filename}" alt="候选样帧"><p>{swatches}</p>'
            + "".join(f"<p>{escape(s)}</p>" for s in details)
            + "</article>"
        )
    out.mkdir(parents=True, exist_ok=True)
    files = [*images, ("comparison.png", comparison)]
    if any(
        (out / name).exists() for name in [*(n for n, _ in files), "style-board.html"]
    ):
        raise ValueError("已有样帧或风格板，请选择新的输出目录")
    html = (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>风格评审</title>'
        "<style>body{font:16px system-ui;margin:3vw}main{display:flex;gap:2vw;flex-wrap:wrap}"
        "article{flex:1 1 240px}img{width:100%}</style><h1>风格评审</h1><main>"
        + "".join(cards)
        + "</main></html>"
    )
    created = []
    try:
        for name, img in files:
            path = out / name
            with path.open("xb") as stream:
                created.append(path)
                img.save(stream, "PNG")
        board = out / "style-board.html"
        with board.open("x", encoding="utf-8") as stream:
            created.append(board)
            stream.write(html)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return dict(ok=True, output=str(out), candidates=reports)
