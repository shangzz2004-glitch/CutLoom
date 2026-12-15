"""Read Jianying plaintext observations into a local, incremental resource catalogue."""
import hashlib
import json
import math
import os
import tempfile
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

PROTOCOL = Path(__file__).parent / "protocols" / "macos-11x"
DEFAULT_KB = PROTOCOL / "metadata-kb"
FILES = {
    "animations": "animations.json", "transitions": "transitions.json",
    "effects": "effects.json", "text_styles": "text_styles.json",
    "keyframes": "keyframes_and_curves.json", "audio": "audio_fades_and_mix.json",
    "drafts": "draft_fingerprints.json",
}
ENTRIES = ("draft_info.json", "draft_content.json", "draft_meta_info.json")
ANIM_FIELDS = "name resource_id id third_resource_id type category_id category_name material_type"


def _fields(data, names):
    return {k: data[k] for k in names.split() if k in data}


def _objects(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _seed():
    seeds = {}
    for item in json.loads((PROTOCOL / "animations-registry.json").read_bytes()):
        fields = {}
        for profile in item["profiles"].values():
            fields.update(_fields(profile, ANIM_FIELDS))
        fields.update(_fields(item, ANIM_FIELDS))
        key = _canonical([item["resource_id"], item["type"]])
        seeds[key] = {**dict.fromkeys(ANIM_FIELDS.split()), **fields,
                      "aliases": sorted(set(item["aliases"] + [item["key"]])),
                      "sources": ["builtin:animations-registry"], "observed_durations_us": []}
    return seeds


def _load(directory):
    tables = {}
    for kind, filename in FILES.items():
        path = directory / filename
        if path.exists():
            table = json.loads(path.read_bytes())
            if not isinstance(table, dict) or not all(isinstance(r, dict) for r in table.values()):
                raise ValueError(f"知识库格式错误：{path}")
        else:
            table = _seed() if kind == "animations" else {}
        tables[kind] = table
    return tables


def _atomic(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        try:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


@contextmanager
def _lock(directory, write=False):
    import fcntl  # macOS protocol directory lock, shared by CLI readers and writers

    if write:
        directory.mkdir(parents=True, exist_ok=True)
    if not directory.exists():
        yield
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def query_kb(kind="all", q=None, kb_dir=None):
    """Return all table counts and matching records, grouped by kind."""
    if kind != "all" and kind not in FILES:
        raise ValueError(f"未知品类：{kind}")
    directory = Path(kb_dir or DEFAULT_KB)
    with _lock(directory):
        tables = _load(directory)
    query = (q or "").casefold()
    items = {k: [row for _, row in sorted(rows.items()) if query in _canonical(row).casefold()]
             for k, rows in tables.items() if kind in ("all", k)}
    return {"ok": True, "stats": {k: len(v) for k, v in tables.items()}, "items": items}


def kb_stats(kb_dir=None):
    return query_kb(kb_dir=kb_dir)["stats"]


def _union(row, key, values):
    row[key] = sorted(set(row.get(key, [])).union(values))


def _range(row, key, values):
    numbers = [v for v in values if type(v) in (int, float)]
    if numbers:
        numbers.extend(row.get(key, []))
        row[key] = [min(numbers), max(numbers)]


def _observe(table, key, fields, source):
    row = table.setdefault(key, {})
    for k, v in fields.items():
        if row.get(k) in (None, ""):
            row[k] = v
        elif k == "name" and v and row[k] != v:
            _union(row, "aliases", [v])
    _union(row, "sources", [source])
    return row


def _resources(tables, m, source):
    for group in _objects(m.get("material_animations")):
        for anim in _objects(group.get("animations")):
            if not anim.get("resource_id") or not anim.get("type"):
                continue
            key = _canonical([str(anim["resource_id"]), anim["type"]])
            row = _observe(tables["animations"], key, _fields(anim, ANIM_FIELDS), source)
            _union(row, "observed_durations_us", [anim["duration"]] if type(anim.get("duration")) is int else [])
    for t in _objects(m.get("transitions")):
        effect_id, resource_id = t.get("effect_id"), t.get("resource_id")
        key = effect_id or resource_id
        if key:
            if resource_id and str(key) not in tables["transitions"]:
                key = next((k for k, row in tables["transitions"].items()
                            if row.get("resource_id") == resource_id
                            and (not effect_id or not row.get("effect_id"))), key)
            fields = _fields(t, "name type effect_id resource_id category_id category_name is_overlap")
            row = _observe(tables["transitions"], str(key), fields, source)
            _union(row, "observed_durations_us", [t["duration"]] if type(t.get("duration")) is int else [])
    for kind in ("effects", "video_effects", "lut_effects", "filters", "adjusts"):
        for effect in _objects(m.get(kind)):
            rid = effect.get("resource_id") or effect.get("effect_id")
            if not rid:
                continue
            fields = _fields(effect, "name type effect_id resource_id category_id category_name value")
            key = _canonical([kind, str(rid)])
            existing_type = tables["effects"].get(key, {}).get("type")
            if existing_type and effect.get("type") and existing_type != effect["type"]:
                key = _canonical([kind, str(rid), effect["type"]])
            row = _observe(tables["effects"], key, dict(fields, kind=kind), source)
            if type(effect.get("value")) in (float, int):
                _union(row, "observed_values", [effect["value"]])
            params = effect.get("adjust_params", [])
            if isinstance(params, dict):
                params = [{"name": k, "value": v} for k, v in params.items()]
            samples = row.setdefault("adjust_params", {})
            if isinstance(effect.get("bloom_params"), dict) and effect["bloom_params"]:
                params = _objects(params) + [{"name": "bloom_params", "value": effect["bloom_params"]}]
            for p in _objects(params):
                name = p.get("name") or p.get("key") or p.get("parameter")
                if name and "value" in p:
                    values = samples.setdefault(str(name), [])
                    if p["value"] not in values:
                        values.append(p["value"])
                        values.sort(key=_canonical)


def _style_data(value):
    if isinstance(value, list):
        return [_style_data(v) for v in value]
    if isinstance(value, dict):
        return {k: _style_data(v) for k, v in value.items()
                if k not in ("text", "words", "recognize_text", "range")}
    if isinstance(value, str):
        name = value.replace("\\", "/").split("/")[-1]
        return "" if name.startswith("##_material_placeholder_") and name.endswith("_##") else name
    return value


def _styles(table, materials, segments, canvas, source):
    for material in _objects(materials.get("texts")):
        rich = material.get("content")
        if isinstance(rich, str):
            try:
                rich = json.loads(rich)
            except ValueError:
                rich = {"text": rich}
        if not isinstance(rich, dict):
            continue
        layout = _fields(material, "font_path font_name font_size alignment text_color effect_style has_shadow")
        layout.update({k: v for k, v in material.items() if k.startswith(("border_", "shadow_", "background_"))})
        layout["styles"] = [_fields(run, "font size fill color strokes shadows background effect_style effectStyle bold italic underline")
                            for run in _objects(rich.get("styles"))]
        layout = _style_data(layout)
        layout["canvas"] = _fields(canvas, "width height")
        fingerprint = _digest(_canonical(layout).encode())
        row = _observe(table, fingerprint, dict(layout, fingerprint=fingerprint), source)
        if isinstance(rich.get("text"), str):
            _range(row, "length_range", [len(rich["text"])])
        for seg in segments.get(material.get("id"), []):
            clip = seg.get("clip") or {}
            for field in ("transform", "scale"):
                for axis in ("x", "y"):
                    _range(row, f"{field}_{axis}", [(clip.get(field) or {}).get(axis)])


def _sparse(points, prop, fps):
    if not isinstance(points, list) or not 1 <= len(points) <= 6:
        return False
    if type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0:
        fps = 30
    times = []
    small_steps = short_intervals = 0
    previous_gain = None
    for point in points:
        if not isinstance(point, dict):
            return False
        time = point.get("time_offset")
        values = point.get("values")
        if type(time) is not int or time < 0 or (times and time <= times[-1]):
            return False
        if not isinstance(values, list) or not values or not all(
                type(v) in (int, float) and math.isfinite(v) for v in values):
            return False
        if times:
            short_intervals = short_intervals + 1 if time - times[-1] <= 1.5e6 / fps else 0
        if short_intervals >= 3 or (len(times) >= 3 and time - times[-3] < 1_500_000):
            return False
        if prop == "KFTypeVolume":
            gain = Decimal(str(values[0]))
            small = previous_gain is not None and 0 < abs(gain - previous_gain) <= Decimal("0.08")
            small_steps = small_steps + 1 if small else 0
            if small_steps >= 2:
                return False
            previous_gain = gain
        times.append(time)
    return True


def _tracks(tables, draft, source, timeline_id):
    segments = defaultdict(list)
    for index, track in enumerate(_objects(draft.get("tracks"))):
        parts = _objects(track.get("segments"))
        if track.get("type") == "audio":
            volumes = Counter(str(s["volume"]) for s in parts if type(s.get("volume")) in (float, int))
            _observe(tables["audio"], _canonical([timeline_id, index]), {
                "kind": "audio_track", "track_index": index, "segment_count": len(parts),
                "volume_histogram": dict(volumes)}, source)
        for seg in parts:
            segments[seg.get("material_id")].append(seg)
            for ch in _objects(seg.get("common_keyframes")):
                prop = ch.get("property_type")
                points = ch.get("keyframe_list")
                if prop and _sparse(points, prop, draft.get("fps")):
                    row = _observe(tables["keyframes"], f"keyframe:{prop}", {
                        "kind": "keyframe", "property_type": prop,
                        "example": {"property_type": prop, "keyframe_list": [
                            _fields(p, "time_offset values curveType left_control right_control")
                            for p in points]}}, source)
                    _range(row, "endpoint_count_range", [len(points)])
                    _range(row, "value_range", [v for p in points for v in (p.get("values") or [])])
    return segments


def _extract(tables, draft, source, timeline_id):
    m = draft["materials"]
    _resources(tables, m, source)
    segments = _tracks(tables, draft, source, timeline_id)
    _styles(tables["text_styles"], m, segments, draft.get("canvas_config") or {}, source)
    for speed in _objects(m.get("speeds")):
        mode = speed.get("mode")
        if mode is not None:
            row = _observe(tables["keyframes"], f"speed:{mode}", {"kind": "speed", "mode": mode}, source)
            example = _fields(speed, "mode speed curve_speed")
            if "example" not in row or (mode == 1 and not row["example"].get("curve_speed")):
                row["example"] = example
            row["plaintext_curve_observed"] = mode == 1 and bool(row["example"].get("curve_speed"))
    for fade in _objects(m.get("audio_fades")):
        row = _observe(tables["audio"], "fades", {"kind": "audio_fade"}, source)
        for key in ("fade_in_duration", "fade_out_duration"):
            if type(fade.get(key)) is int:
                _union(row, key + "_us", [fade[key]])


def _decode(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _plaintext(data):
    return isinstance(data.get("materials"), dict) and isinstance(data.get("tracks"), list)


def _meta_summary(meta):
    files = []
    for group in _objects(meta.get("draft_materials")):
        for item in _objects(group.get("value")):
            name = item.get("file_Path") or item.get("file_path") or item.get("extra_info") or ""
            files.append({"name": _style_data(name), "type": item.get("metetype", group.get("type"))})
    return {"duration_us": meta.get("tm_duration", meta.get("duration")), "materials": files,
            "message": "草稿正文加密或不可解析，未能抽取轨道与特效。"}


def _roots(path):
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise FileNotFoundError(path)
    roots = []
    for base, dirs, files in os.walk(path):
        dirs.sort()
        if set(files).intersection(ENTRIES):
            roots.append(Path(base))
            dirs.clear()
    if not roots:
        raise ValueError(f"目录内未找到剪映草稿：{path}")
    return roots


def _harvest_subdrafts(folder, tables, source, skipped, encrypted, subdrafts):
    directory = folder / "subdraft"
    if directory.is_symlink():
        return
    for entry in sorted(directory.glob("*/draft_content.json")):
        if entry.is_symlink() or entry.parent.is_symlink() or not entry.is_file():
            continue
        raw = entry.read_bytes()
        if _plaintext(_decode(raw)):
            sha = _digest(raw)
            already_seen = sha in tables["drafts"]
            _harvest_root(entry, tables, source, skipped, encrypted, subdrafts,
                          nested=True, standalone=True)
            if not already_seen and sha in tables["drafts"]:
                subdrafts.append(sha)


def _harvest_root(root, tables, label, skipped, encrypted, subdrafts, nested=False, standalone=False):
    folder = root if root.is_dir() else root.parent
    meta_file = folder / ENTRIES[-1]
    meta_raw = meta_file.read_bytes() if meta_file.is_file() else b""
    meta = _decode(meta_raw)
    entries = [folder / n for n in ENTRIES[:2] if (folder / n).is_file()]
    project = not standalone and (root.is_dir() or root.name in ENTRIES)
    files = entries if project else [root]
    primary = files[0].read_bytes() if files else meta_raw
    sha = _digest(primary)
    draft = _decode(primary) if files else {}
    name = meta.get("draft_name") or draft.get("name") or (folder.name if project else root.stem)
    source = label or name
    disk = sorted(p for p in (folder / "Timelines").glob("*") if p.is_dir()
                  and any((p / n).is_file() for n in ENTRIES)) if project else []
    ledger = tables["drafts"]
    if sha in ledger:
        skipped.append({"sha256": sha, "source_label": source, "reason": "已收割"})
        if ledger[sha]["status"] == "encrypted_meta_only":
            encrypted.append(ledger[sha])
            if project:
                _harvest_subdrafts(folder, tables, source, skipped, encrypted, subdrafts)
            return
    else:
        alternatives = [_decode(p.read_bytes()) for p in files[1:]]
        if any(not _plaintext(d) for d in alternatives):
            draft = {}
        if _plaintext(draft) and any(d != draft for d in alternatives):
            skipped.append({"sha256": sha, "source_label": source, "reason": "多个正文入口内容冲突"})
            return
        record = {"sha256": sha, "source_label": source, "draft_name": name,
                  "harvested_at": datetime.now(timezone.utc).isoformat(),
                  "app_version": (draft.get("last_modified_platform") or draft.get("platform") or {}).get("app_version") or draft.get("app_version"),
                  "new_version": draft.get("new_version"), "canvas": {}, "track_summary": {}}
        ledger[sha] = record
        if not _plaintext(draft):
            record.update(status="encrypted_meta_only", meta_summary=_meta_summary(meta))
            encrypted.append(record)
            if project:
                _harvest_subdrafts(folder, tables, source, skipped, encrypted, subdrafts)
            return
        stack = [draft]
        seen = set()
        summary = Counter()
        while stack:
            timeline = stack.pop()
            tid = _digest(_canonical(timeline).encode())
            if tid in seen:
                continue
            seen.add(tid)
            summary.update(str(t.get("type", "unknown")) for t in _objects(timeline["tracks"]))
            _extract(tables, timeline, source, tid)
            stack.extend(item["draft"] for item in _objects(timeline["materials"].get("drafts"))
                         if isinstance(item.get("draft"), dict) and _plaintext(item["draft"]))
        record.update(status="nested" if nested or disk or len(seen) > 1 else "plaintext",
                      track_summary=dict(summary),
                      canvas=dict(_fields(draft.get("canvas_config") or {}, "width height"), fps=draft.get("fps")))
    for child in disk:
        if not child.is_symlink():
            _harvest_root(child, tables, source, skipped, encrypted, subdrafts, nested=True)


def harvest_path(path, label=None, kb_dir=None, dry_run=False):
    """Harvest one file, project or project collection. Commit the ledger last."""
    path = Path(path).resolve()
    directory = Path(kb_dir or DEFAULT_KB).resolve()
    roots = _roots(path)
    protected = [root for root in roots if root.is_dir()]
    if path.is_file() and any((path.parent / n).exists() for n in ENTRIES):
        protected.append(path.parent)
    if any(directory.is_relative_to(root) for root in protected):
        raise ValueError("知识库须位于输入草稿目录之外")
    if any((directory / f).resolve() == path for f in FILES.values()):
        raise ValueError("输入文件与知识库重叠")
    skipped, encrypted, subdrafts = [], [], []
    with _lock(directory, write=not dry_run):
        tables = _load(directory)
        before = {k: {key: _canonical(v) for key, v in rows.items()} for k, rows in tables.items()}
        for root in roots:
            _harvest_root(root, tables, label, skipped, encrypted, subdrafts)
        added, updated = {}, {}
        for k, rows in tables.items():
            added[k] = len(rows.keys() - before[k].keys())
            updated[k] = sum(_canonical(rows[key]) != old for key, old in before[k].items())
            target = directory / FILES[k]
            if not dry_run and (added[k] or updated[k] or not target.exists()):
                _atomic(target, rows)
        stats = {k: len(v) for k, v in tables.items()}
        return {"ok": True, "dry_run": dry_run, "added": added, "updated": updated,
                "skipped": skipped, "encrypted": encrypted, "subdrafts_harvested": len(subdrafts),
                "stats": {k: len(v) for k, v in before.items()} if dry_run else stats,
                **({"projected_stats": stats} if dry_run else {})}
