"""Offline candidate selection and validated Profile publication."""

import json
import re
import shutil
import sysconfig
import tempfile
from pathlib import Path

from .profiles import _identifier, load_profile
from .validation import load_json, load_schema, schema_errors

ROOT = Path(__file__).resolve().parents[3] / "profiles"
if not ROOT.is_dir():
    ROOT = Path(sysconfig.get_path("data"))
BUILTINS = {"commercial-montage", "editorial-landscape", "talking-head-vertical"}
MACHINE = re.compile(r"/(?:Users|home|Volumes)/|[a-z]:[\\/]+users[\\/]+", re.I)
INVALID = (ValueError, OSError, TypeError, KeyError, IndexError)


def profile_check(directory):
    directory = Path(directory)
    if not directory.exists() and len(directory.parts) == 1:
        directory = ROOT / directory
    errors = []
    pid = directory.name
    try:
        profile = load_json(directory / "profile.json")
        errors.extend(schema_errors(profile, load_schema("profile"), "profile.json"))
        if not errors:
            pid = _identifier(profile["profile_id"])
            sid = _identifier(profile["client_style"])
            if not (directory / "styles" / (sid + ".md")).is_file():
                errors.append(f"缺少 styles/{sid}.md")
            style_path = directory / "styles" / (sid + ".json")
            style = load_json(style_path)
            errors.extend(
                schema_errors(style, load_schema("style"), f"styles/{sid}.json")
            )
            if isinstance(style, dict) and style.get("id") != sid:
                errors.append(f"styles/{sid}.json 的标识须与 client_style 一致")
    except INVALID as exc:
        errors.append(str(exc))
    for path in directory.rglob("*"):
        if path.is_file() and path.suffix.lower() in {".json", ".md"}:
            try:
                data = path.read_text(encoding="utf-8")
                if MACHINE.search(data):
                    errors.append(f"{path.relative_to(directory)} 含本机路径")
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
    return dict(ok=not errors, profile_id=pid, errors=errors, warnings=[])


def candidates(path):
    data = load_json(path)
    rows = data["candidates"]
    if not isinstance(rows, list) or len(rows) not in (2, 3):
        raise ValueError("需要 2–3 套候选方案")
    props = load_schema("profile")["properties"]
    seen = {"comparison"}
    for row in rows:
        sid = _identifier(row["id"])
        if sid in seen:
            raise ValueError(f"重复或保留的样帧名 {sid}")
        seen.add(sid)
        for key in ("name", "rationale"):
            if not isinstance(row[key], str) or not row[key].strip():
                raise ValueError(f"{sid}.{key} 需要文本")
        for key in (
            "palette",
            "shadow",
            "font_roles",
            "packaging_density",
            "allowed_engines",
            "canvas",
        ):
            value = data[key] if key == "canvas" else row[key]
            errors = schema_errors(value, props[key], key)
            if errors:
                raise ValueError("\n".join(errors))
        if len(row["palette"]) < 2:
            raise ValueError("请分别指定主色与强调色")
    return data


def selected_spec(path):
    spec = load_json(path)
    if "candidates_file" not in spec:
        return spec
    data = candidates(path.parent / spec["candidates_file"])
    row = next((r for r in data["candidates"] if r["id"] == spec["candidate_id"]), None)
    if row is None:
        raise ValueError("未找到选定的候选方案")
    profile = {
        k: row[k]
        for k in (
            "palette",
            "shadow",
            "font_roles",
            "allowed_engines",
            "packaging_density",
            "audio_policy",
        )
    }
    profile.update(
        profile_id=spec["profile_id"],
        client_style=row["id"],
        sector=data["sector"],
        canvas=data["canvas"],
        project_override_fields=[],
    )
    style = dict(
        row["style"],
        id=row["id"],
        body_color=row["palette"][0],
        accent_color=row["palette"][1],
        shadow_alpha=row["shadow"]["opacity"],
        body_font=row["font_roles"]["subtitle"],
        headline_font=row["font_roles"]["emphasis"],
    )
    return dict(
        profile=profile, style=style, rationale=row["rationale"], name=row["name"]
    )


def profile_init(path, root, force=False):
    spec = selected_spec(path)
    profile, style = spec["profile"], spec["style"]
    pid, sid = _identifier(profile["profile_id"]), _identifier(profile["client_style"])
    target = root / pid
    if root.resolve() == ROOT.resolve() and pid in BUILTINS:
        raise ValueError("内置 Profile 只读")
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ("." + pid + ".lock")
    lock.mkdir()
    try:
        if target.is_symlink() or (target.exists() and not force):
            raise ValueError(f"目标已存在 {target}")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp) / pid
            if target.exists():
                if any(p.is_symlink() for p in target.rglob("*")):
                    raise ValueError("目标含符号链接")
                shutil.copytree(target, stage)
            styles, cases = stage / "styles", stage / "cases"
            styles.mkdir(parents=True, exist_ok=True)
            cases.mkdir(exist_ok=True)
            for dest, obj in (
                (stage / "profile.json", profile),
                (styles / (sid + ".json"), style),
            ):
                dest.write_text(
                    json.dumps(obj, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
            notes = [
                f"# {spec.get('name', sid)}",
                spec.get("rationale", ""),
                f"## 字号标定\n\n{style['strategy']}",
            ]
            for label, key in (
                ("字体", "font_roles"),
                ("色板", "palette"),
                ("阴影", "shadow"),
                ("包装密度", "packaging_density"),
                ("引擎", "allowed_engines"),
                ("声音", "audio_policy"),
            ):
                notes.append(
                    f"## {label}\n\n" + json.dumps(profile[key], ensure_ascii=False)
                )
            (styles / (sid + ".md")).write_text(
                "\n\n".join(notes) + "\n", encoding="utf-8"
            )
            template = cases / "examples.md"
            if not template.exists():
                template.write_text(
                    "# 案例记录\n\n| 项目 | 样帧与时间码 | 导演意见 | 实测结果 |\n|---|---|---|---|\n",
                    encoding="utf-8",
                )
            report = profile_check(stage)
            if not report["ok"]:
                return report
            load_profile(pid, root=stage.parent)
            backup = Path(tmp) / ".previous"
            if target.exists():
                target.rename(backup)
            try:
                stage.rename(target)
            except OSError:
                if backup.exists():
                    backup.rename(target)
                raise
            return dict(report, output=str(target))
    finally:
        lock.rmdir()
