"""Compile one offline HTML page or serializable Remotion inputProps."""

import html
import json
import os
import tempfile
from pathlib import Path

from ..editorial.safe_zones import PLATFORMS, platform_targets
from ..editorial.profiles import load_profile
from ..editorial.validation import load_json, load_schema, schema_errors
from ..motion.cue_driver import bind_cues, frame_schedule, reading_frames
from ..motion.tokens import spring_javascript
from .cases import CASES, EXAMPLES, stress_props
from .layout import build_plan
from .spatial import SPATIAL

HERE = Path(__file__).parent
DEFAULT_THEME = "cinema-enterprise"
THEMES = {
    DEFAULT_THEME: "影视暗黑玻璃",
    "editorial-terracotta": "暖陶杂志",
    "poster-impeccable": "高张力海报",
    "bento-modern": "现代科技 Bento",
    "classic": "经典",
}


def read_profile(identifier):
    path = Path(identifier)
    if not path.exists():
        return load_profile(str(identifier))
    profile = load_json(path / "profile.json" if path.is_dir() else path)
    errors = schema_errors(profile, load_schema("profile"))
    if errors:
        raise ValueError("\n".join(errors))
    return profile


def remotion_props(template_id, props, profile, cues=None, *, theme=DEFAULT_THEME):
    if theme not in THEMES:
        raise ValueError(f"未知主题 {theme}，可选主题为 {', '.join(THEMES)}。")
    plan = build_plan(template_id, props, profile)
    tokens = plan["motion_tokens"]
    if cues is None:
        fps = 30
        # Example timing is synthetic. For a real transcript the supplied clip is immutable.
        last = (len(plan["elements"]) - 1) * tokens["stagger_frames"]
        hold = max(2, tokens["min_read_sec"])
        frames = last + max(
            tokens["enter_frames"], tokens["dim_transition"]["duration_frames"]
        )
        frames += reading_frames(hold, fps) + tokens["exit_frames"]
        bindings = []
        schedule = frame_schedule(
            plan["element_ids"], {}, frames, fps, tokens, "默认预览"
        )
    else:
        required = {"clip_start_us", "clip_end_us", "words", "bindings"}
        if not isinstance(cues, dict) or required - cues.keys():
            raise ValueError(
                "$.cues 请提供 clip_start_us、clip_end_us、words 和 bindings。"
            )
        bindings = cues["bindings"]
        schedule = bind_cues(
            plan,
            cues["words"],
            cues["clip_start_us"],
            cues["clip_end_us"],
            cues.get("fps", 30),
            tokens,
            bindings,
        )
    return {
        **plan,
        **schedule,
        "theme": theme,
        "word_cues": bindings,
        "width": plan["canvas"]["width"],
        "height": plan["canvas"]["height"],
        "durationInFrames": schedule["frame_count"],
    }


def studio_html(template_id, props, profile, cues=None, *, theme=DEFAULT_THEME, platform=None):
    initial = remotion_props(template_id, props, profile, cues, theme=theme)
    variants = {}
    for name in CASES:
        try:
            variants[name] = remotion_props(
                template_id, stress_props(template_id, name, props), profile, cues, theme=theme
            )
        except ValueError as exc:
            variants[name] = {"error": str(exc)}
    payload = json.dumps(
        {"initial": initial, **variants},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    page = (HERE / "studio.html").read_text(encoding="utf-8")
    targets = platform_targets(platform, profile.get("editorial_rules", {}))
    default = targets[0] if targets else ""
    options = "".join(
        f'<option value="{key}"{" selected" if key == default else ""}>{config["label"]}</option>'
        for key, config in PLATFORMS.items()
    )
    spatial_script = (HERE / "spatial.js").read_text() if template_id in SPATIAL else ""
    script = (
        f"const platformGuides = {json.dumps(PLATFORMS)};\n" + spring_javascript() + "\n" + spatial_script + "\n" + (HERE / "studio.js").read_text(encoding="utf-8")
    )
    return (
        page.replace("{{TITLE}}", html.escape(template_id))
        .replace("{{PLATFORM_OPTIONS}}", options)
        .replace("{{THEMES}}", "".join(
            f'<option value="{key}">{label} · {key}</option>' for key, label in THEMES.items()
        ))
        .replace("{{SCRIPT}}", script)
        .replace("{{PLANS}}", payload)
    )


def publish_files(directory, files):
    """Stage a whole report before exposing its index. Existing outputs are exclusive."""
    directory.mkdir(parents=True, exist_ok=True)
    published = []
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        stage = Path(tmp)
        for name, content in files.items():
            (stage / name).write_text(content, encoding="utf-8")
        try:
            for name in files:
                target = directory / name
                os.link(stage / name, target)
                published.append(target)
        except OSError:
            for target in published:
                if target.exists() and target.samefile(stage / target.name):
                    target.unlink()
            raise


def write_studio(template_id, identifier, out, props_file=None, cues_file=None, *, theme=DEFAULT_THEME, platform=None):
    props = (
        load_json(props_file) if props_file is not None else EXAMPLES.get(template_id)
    )
    cues = load_json(cues_file) if cues_file is not None else None
    page = studio_html(template_id, props, read_profile(identifier), cues, theme=theme, platform=platform)
    out = Path(out)
    publish_files(out.parent, {out.name: page})
    return {"ok": True, "template_id": template_id, "output": str(out.resolve())}
