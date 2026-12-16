"""Gemini catalog times are half-open microseconds on the complete source video."""
from pathlib import Path

from ..editorial.validation import load_json, load_schema, schema_errors
from ..paths import local_path
from .safety import video_info


def load_catalog(value, base):
    """Accept Gemini's JSON object or the path to its unchanged response file."""
    return load_json(local_path(value, base, strict=True)) if isinstance(value, str) else value


class ShotCatalog:
    def __init__(self, catalog):
        errors = schema_errors(catalog, load_schema("shot_catalog"))
        if errors:
            raise ValueError("\n".join(errors))
        self.shots = {}
        self.sources = {}
        for source in catalog["sources"]:
            sid = source["source_id"]
            if sid in self.sources or not Path(source["source_path"]).is_absolute():
                raise ValueError(f"{sid}: 需要唯一素材标识与完整源片绝对路径")
            self.sources[sid] = source
            duration = source["source_duration_us"]
            for shot in source["shots"]:
                key = shot["shot_id"]
                start, end = shot["source_start_us"], shot["source_end_us"]
                if not (0 <= start < end <= duration and shot["lead_handle_us"] <= start
                        and shot["tail_handle_us"] <= duration - end):
                    raise ValueError(f"{key}: 源区间或前后余量越界")
                if key in self.shots:
                    raise ValueError(f"重复 shot_id: {key}")
                self.shots[key] = source, shot
        for key, (_, shot) in self.shots.items():
            if key in shot["candidates"] or any(c not in self.shots for c in shot["candidates"]):
                raise ValueError(f"{key}: 候选镜头引用无效")

    def choices(self, primary, selected):
        if primary not in self.shots:
            raise ValueError(f"缺少镜头 {primary}")
        choices = [primary, *self.shots[primary][1]["candidates"]]
        if selected not in choices:
            raise ValueError(f"{selected}: 不属于 {primary} 的候选")
        for key in choices:
            shot = self.shots[key][1]
            if min(shot["lead_handle_us"], shot["tail_handle_us"]) <= 0:
                raise ValueError(f"{key}: 实拍镜头须有双向余量")
        return choices


def check_shot_bindings(draft, meta, resolve):
    """Check the portable staged sources, including alternatives outside the timeline."""
    audit = meta.get("editing_kit", {})
    mats = {m["id"]: m for m in draft["materials"]["videos"]}
    segments = {s["id"]: s for t in draft["tracks"] for s in t["segments"]}
    marked = {k for k, s in segments.items()
              if mats.get(s["material_id"], {}).get("editable_boundary") == "full_source"}
    bindings = audit.get("shot_bindings", {})
    if marked != set(bindings):
        raise ValueError("完整源片段与镜头绑定不一致")
    catalog = ShotCatalog(audit["shot_catalog"])
    library = {m["id"]: m for group in meta["draft_materials"] for m in group["value"]}
    durations = {}
    for sid, binding in bindings.items():
        selected = binding["selected_shot_id"]
        choices = catalog.choices(binding["shot_id"], selected)
        refs = binding["materials"]
        if set(refs) != set(choices):
            raise ValueError(f"{sid}: 候选素材绑定不完整")
        for key in choices:
            source, shot = catalog.shots[key]
            mat = mats[refs[key]]
            item = library[mat["local_material_id"]]
            path = resolve(mat["path"])
            if path not in durations:
                durations[path] = round(video_info(path)["duration"] * 1e6)
            if (mat["type"] != "video" or mat.get("editable_boundary") != "full_source"
                    or mat["source_path"] != source["source_path"]
                    or item["file_Path"] != mat["path"]
                    or not (item["duration"] == mat["duration"] == durations[path] == source["source_duration_us"])):
                raise ValueError(f"{key}: 完整源片、素材库或时长不一致")
            if key == selected:
                seg = segments[sid]
                expected = {"start": shot["source_start_us"],
                            "duration": shot["source_end_us"] - shot["source_start_us"]}
                if seg["material_id"] != mat["id"] or seg["source_timerange"] != expected:
                    raise ValueError(f"{key}: 实际源区间与镜头清单不一致")
