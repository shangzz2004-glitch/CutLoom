"""Compile editable macOS 11.x drafts in isolation and publish by exclusive rename."""

import copy
import errno
import hashlib
import json
import math
import os
import shutil
import tempfile
import time
from pathlib import Path

from ..editorial.profiles import load_profile
from ..editorial.transitions import transition_material
from ..editorial.validation import load_json, plan_errors
from ..media.shot_handles import ShotCatalog, load_catalog
from ..media.visual_timeline import OVERLAY
from ..media.timing import shot_stop
from ..media.safety import (
    STRICT,
    audio_duration_us,
    file_sha256,
    normalize_video,
    rename_exclusive,
    probe_voice_audio,
    stage_stream_copy,
    video_info,
)
from ..motion.contracts import editable_scope
from ..motion.overlay import stage_artifact
from ..motion.router import route
from ..paths import effect_cache, font_bindings, local_path
from ..roughcut.core import PROTOCOL
from . import calibration, native
from ._primitives import _roots, uid, us
from .keyframes import (
    apply_camera_framing,
    make_keyframe_channel,
    make_slow_camera_drift_keyframes,
    shot_camera_parameters,
    source_camera_parameters,
    slice_volume_channel,
)
from .typography import (
    bundle_font,
    left_x_to_jy,
    make_rich_text_material,
    measured_position,
    native_text_extent,
    default_px_per_unit,
    verify_font_glyphs,
    visible_px_to_em,
)
from .verify import narrative_fade_errors, verify_draft, voice_playback_error


class DirectorApprovalRequired(ValueError):
    pass


def _text_role(config, pack):
    return config.get(
        "role",
        "flower" if pack["layout"] in ("flower", "emphasis", "diagram") else "ordinary",
    )


def _animation_spec(config, profile, role):
    return config.get("animation", profile["style"].get("animations", {}).get(role, {}))


def plan_fingerprint(plan, assets):
    profile = load_profile(
        plan["profile"], assets.get("style"), assets.get("overrides")
    )
    return _fingerprint(plan, assets, profile)


def _fingerprint(plan, assets, profile):
    manifest = copy.deepcopy(assets)
    manifest.pop("approved_plan_sha256", None)
    base = local_path(manifest.pop("base_dir", "."))
    manifest["base_dir"] = str(base)
    hashes = {}

    def register(value):
        path = str(local_path(value, base, strict=True))
        if path not in hashes:
            hashes[path] = file_sha256(path)
        return path

    for key, source in manifest.get("sources", {}).items():
        if isinstance(source, str):
            manifest["sources"][key] = register(source)
        else:
            source["path"] = register(source["path"])
    if "shot_catalog" in manifest:
        catalog = manifest["shot_catalog"]
        if isinstance(catalog, str):
            register(catalog)
        for source in ShotCatalog(load_catalog(catalog, base)).sources.values():
            register(source["source_path"])
    for motion in manifest.get("motion", {}).values():
        for key in ("spec", "result"):
            motion[key]["source_path"] = register(motion[key]["source_path"])
        motion["result"]["artifact_path"] = register(motion["result"]["artifact_path"])
    for audio in manifest.get("audio", []):
        audio["path"] = register(audio["path"])
    fonts = font_bindings(manifest, profile, base)
    if fonts:
        manifest["fonts"] = {role: register(value) for role, value in fonts.items()}
    cache = effect_cache(manifest.get("effect_cache"), base)
    if "effect_cache" in manifest:
        manifest["effect_cache"] = str(cache)
    presets = set()
    for i, pack in enumerate(plan["packaging"]):
        if not pack.get("visible", True):
            continue
        config = manifest.get("text", {}).get(str(i), {})
        motion = manifest.get("motion", {}).get(str(i))
        configs = (
            [config]
            if motion is None
            else [
                {**config, **motion.get("slot_styles", {}).get(slot["slot_id"], {})}
                for slot in motion["spec"]["text_slots"]
            ]
        )
        for settings in configs:
            anim = _animation_spec(settings, profile, _text_role(settings, pack))
            for direction in ("in", "out"):
                if anim and anim.get(direction):
                    presets.add(native.animation_key(anim[direction], direction))
    for key in sorted(presets):
        rid = native.NATIVE_ANIM_PRESETS[key]["resource_id"]
        payload = native.resolve_native_anim_cache(rid, cache)
        for file in payload.rglob("*"):
            if file.is_symlink():
                raise ValueError(f"动画资源含符号链接 {file}")
            if file.is_file():
                register(file)
    data = json.dumps(
        [plan, manifest, hashes, profile],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def _approved_profile(plan, assets):
    try:
        profile = load_profile(
            plan["profile"], assets.get("style"), assets.get("overrides")
        )
        if plan.get("mode") == "director" or assets.get("approved_plan_sha256"):
            fingerprint = _fingerprint(plan, assets, profile)
            if assets.get("approved_plan_sha256") != fingerprint:
                raise DirectorApprovalRequired(
                    f"导演确认指纹不匹配，请重新确认 approved_plan_sha256={fingerprint}"
                )
        return profile
    except DirectorApprovalRequired:
        raise
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        IndexError,
    ) as exc:
        if assets.get("approved_plan_sha256"):
            raise DirectorApprovalRequired(
                f"已确认的资产或风格发生变化，请重新确认：{exc}"
            ) from exc
        raise


def inspect_draft(path):
    root = Path(path)
    entry_names = ("draft_info.json", "draft_content.json")
    files = (
        [root / n for n in entry_names if (root / n).exists()]
        if root.is_dir()
        else [root]
    )
    nested = sorted(
        str(p.relative_to(root))
        for n in entry_names
        for p in (root / "Timelines").glob("*/" + n)
    )
    primary = None
    embedded = []
    kind = "missing"
    for file in files:
        try:
            data = load_json(file)
        except FileNotFoundError:
            break
        except (ValueError, UnicodeError):
            kind = "encrypted_or_invalid"
            break
        if (
            isinstance(data, dict)
            and isinstance(data.get("tracks"), list)
            and isinstance(data.get("materials"), dict)
        ):
            if primary is not None and primary != data:
                kind = "conflicting_entries"
                break
            if primary is None:
                embedded = [
                    f"materials.drafts[{i}].draft"
                    for i, item in enumerate(data["materials"].get("drafts", []))
                    if isinstance(item, dict) and isinstance(item.get("draft"), dict)
                ]
                primary = data
            kind = "plaintext"
        else:
            kind = "unknown_structure"
            break
    if (nested or embedded) and kind not in (
        "conflicting_entries",
        "encrypted_or_invalid",
    ):
        kind = "nested"
    return {
        "kind": kind,
        "readable": kind == "plaintext",
        "verifiable": kind == "plaintext",
        "nested_entries": nested + embedded,
        "path": str(root.absolute()),
    }


def _track(kind, name, segments):
    return {
        "id": uid(),
        "type": kind,
        "name": name,
        "segments": segments,
        "flag": 0,
        "attribute": 0,
        "is_default_name": False,
    }


def standard_audio_tracks(*, voice, narrative_bgm, finale_bgm, sfx):
    """Build manifest rows from timed audio cues (seconds for fades, µs for ranges)."""
    rows = []
    for role, name, cue in (
        ("voice", "48kHz 独立人声", voice),
        ("music", "bgm|叙事", narrative_bgm),
        ("music", "bgm|升华", finale_bgm),
        ("sfx", "sfx|点缀", sfx),
    ):
        row = dict(cue, role=role, name=name)
        if role == "voice":
            row["voice_format"] = "pcm_s16_48000"
        if role == "sfx":
            row.setdefault("volume", 10 ** (-19 / 20))
        if name == "bgm|叙事":
            row.setdefault("volume", 10 ** (-13 / 20))
            row.setdefault("fade_out_s", 3.0)
        if name == "bgm|升华":
            row.setdefault("volume", 10 ** (-13 / 20))
            row.setdefault("fade_in_s", 3.0)
        rows.append(row)
    return rows


class _Assembly:
    def __init__(self, plan, assets, profile, stage, final, policy):
        self.profile_checks = policy == "profile"
        self.plan, self.assets, self.profile = plan, assets, profile
        self.stage, self.final = stage, final
        self.base = local_path(assets.get("base_dir", "."))
        self.fonts = font_bindings(assets, profile, self.base)
        self.width, self.height = (plan["canvas"][k] for k in ("width", "height"))
        self.fps = plan["fps"]
        portrait = self.width < self.height
        template = (
            "jianying-base-1080x1920.json"
            if portrait
            else "jianying-base-1920x1080.json"
        )
        if profile["profile_id"] == "talking-head-vertical":
            template = "jianying-base-talking-head.json"
        self.d = load_json(PROTOCOL / template)
        self.d.update(
            id=uid(),
            name=final.name,
            fps=self.fps,
            duration=us(plan["output_duration_us"] / 1e6, self.fps),
        )
        self.d["canvas_config"].update(plan["canvas"])
        self.m = self.d["materials"]
        self.sizing = profile["style"]["strategy"]
        self.format = (
            profile["style"].get("formats", {}).get(f"{self.width}x{self.height}", {})
        )
        self.audit = {
            "strategy": self.sizing,
            "profile": profile["profile_id"],
            "text_segments": {},
        }
        if "editorial_tone" in plan:
            self.audit["editorial_tone"] = plan["editorial_tone"]
        if self.profile_checks:
            self.audit["verification_policy"] = "profile"
        self.audit.update(
            margin_x_px=self.format.get("safe_x_px", 36),
            margin_y_px=self.format.get("safe_y_px", 36),
        )
        if "font_px_per_jy_unit" in self.format:
            self.audit["px_per_unit"] = self.format["font_px_per_jy_unit"]
        self.cache = {}
        self.catalog_durations = {}
        self.catalog = None
        if "shot_catalog" in assets:
            catalog = load_catalog(assets["shot_catalog"], self.base)
            self.catalog = ShotCatalog(catalog)
            self.audit["shot_catalog"] = catalog
        self.source_hashes = {}
        self.local_ids = {}
        self.bundled_fonts = {}
        self.edits = {}
        self.words = {row["word_id"]: row for row in plan["words"]}
        self.sentences = {row["sentence_id"]: row for row in plan["sentences"]}
        (stage / "media").mkdir()

    def path(self, value):
        if not value:
            raise ValueError("资产不足，请提供本地路径")
        return local_path(value, self.base, strict=True)

    def media(self, source, silent):
        src = self.path(source["path"])
        if src not in self.source_hashes:
            self.source_hashes[src] = file_sha256(src)
        digest = self.source_hashes[src]
        key = digest, silent, source.get("type", "video")
        if key[-1] not in ("video", "photo"):
            raise ValueError("视觉素材必须为 video 或 photo")
        if key in self.cache:
            return self.cache[key]
        photo = key[-1] == "photo"
        suffix = src.suffix if photo else ".mp4"
        rel = Path("media") / (digest + ("-silent" if silent else "") + suffix)
        dest = self.stage / rel
        if photo:
            from PIL import Image

            with Image.open(src) as image:
                w, h = image.size
                image.verify()
            if not dest.exists():
                shutil.copyfile(src, dest)
            info = {"width": w, "height": h, "duration": 10800, "has_audio": False}
        elif (
            self.profile_checks
            and self.profile.get("main_video_policy") == "stream_copy"
        ):
            info, stream_hash = stage_stream_copy(src, dest, silent=silent)
            self.audit.setdefault("source_stream_hashes", {})[str(rel)] = stream_hash
        else:
            info = normalize_video(
                src, dest, require_silent=silent, preserve_audio=not silent
            )
        result = self.final / rel, info
        self.cache[key] = result
        return result

    def video_material(self, source, silent):
        path, info = self.media(source, silent)
        mat = native.make_photo_material(
            path, round(info["duration"] * 1e6), info["width"], info["height"]
        )
        if source.get("type", "video") != "photo":
            mat.update(
                type="video", has_audio=info["has_audio"], require_silent=silent
            )
        mat["local_material_id"] = self.local_ids.setdefault(
            path, mat["local_material_id"]
        )
        self.m["videos"].append(mat)
        return mat, info

    def shot_source(self, key):
        if self.catalog is None or key not in self.catalog.shots:
            raise ValueError(f"缺少 shot_catalog 镜头 {key}")
        return self.catalog.shots[key]

    def bind_shot(self, seg, mat, primary, selected, silent):
        refs = {}
        for key in self.catalog.choices(primary, selected):
            source, shot = self.catalog.shots[key]
            if key == selected:
                material = mat
                expected = {"start": shot["source_start_us"],
                            "duration": shot["source_end_us"] - shot["source_start_us"]}
                if seg["source_timerange"] != expected:
                    raise ValueError(f"{key}: 帧对齐后的实际源区间与镜头清单不符")
            else:
                material, _ = self.video_material({"path": source["source_path"]}, silent)
            path = self.path(source["source_path"])
            if path not in self.catalog_durations:
                self.catalog_durations[path] = round(video_info(path)["duration"] * 1e6)
            if (material["type"] != "video" or not
                    material["duration"] == self.catalog_durations[path] == source["source_duration_us"]):
                raise ValueError(f"{key}: 必须绑定与清单时长相符的完整源片")
            material.update(editable_boundary="full_source", source_path=source["source_path"],
                            material_name=Path(source["source_path"]).name)
            refs[key] = material["id"]
        self.audit.setdefault("shot_bindings", {})[seg["id"]] = {
            "shot_id": primary, "selected_shot_id": selected, "materials": refs,
        }

    def broll(self):
        segments = []
        stop = 0
        for row in sorted(self.assets.get("broll", []), key=lambda r: r["start_us"]):
            key = row["shot_id"]
            selected = row.get("candidate_id", key)
            source, shot = self.shot_source(selected)
            start, end = row["start_us"], row["end_us"]
            if not (type(start) is int and type(end) is int and stop <= start < end <= self.d["duration"]):
                raise ValueError("B-roll 成片区间越界或重叠")
            mat, info = self.video_material({"path": source["source_path"]}, silent=True)
            seg = native.make_media_segment(
                mat["id"], start / 1e6, end / 1e6,
                shot["source_start_us"] / 1e6, shot["source_end_us"] / 1e6,
                geometry=native.cover_geometry(info["width"], info["height"], self.width, self.height),
                render_index=1, fps=self.fps,
            )
            if seg["target_timerange"] != {"start": start, "duration": end - start}:
                raise ValueError("B-roll 成片边界须对齐帧")
            self.bind_shot(seg, mat, key, selected, True)
            segments.append(seg)
            stop = end
        if segments:
            self.d["tracks"].append(_track("video", OVERLAY, segments))

    def visuals(self):
        segments = []
        cursor = 0.0
        for decision in self.plan["decisions"]:
            if decision["action"] == "review":
                raise ValueError("存在未审定的 review 剪口")
            if decision["action"] != "keep":
                continue
            sid = decision["source_id"]
            source = self.assets.get("sources", {}).get(sid)
            if "shot_id" in decision:
                catalog_source, shot = self.shot_source(decision["shot_id"])
                if sid != catalog_source["source_id"] or (decision["start_us"], decision["end_us"]) != (
                    shot["source_start_us"], shot["source_end_us"]
                ):
                    raise ValueError(f"{sid}: 主轨剪口与镜头清单不匹配")
                if source is None:
                    source = catalog_source["source_path"]
                path = source if isinstance(source, str) else source["path"]
                if isinstance(source, dict) and (source.get("editable_boundary") == "derived_fixed"
                                                 or "tail_hold_sec" in source):
                    raise ValueError(f"{sid}: 派生贴层不能绑定为实拍完整源片")
                if self.path(path) != self.path(catalog_source["source_path"]):
                    raise ValueError(f"{sid}: 主轨路径与完整源片不匹配")
            if not source:
                raise ValueError(f"资产不足，sources 缺少 {sid}")
            if isinstance(source, str):
                source = {"path": source}
            silent = source.get(
                "silent", self.profile["profile_id"] == "commercial-montage"
            )
            speed = source.get("speed", 1.0)
            if (
                source.get("mode", 0) != 0
                or source.get("curve_speed")
                or speed <= 0
                or (speed != 1 and not silent)
            ):
                raise ValueError("仅无声画面支持 mode=0 定速")
            mat, info = self.video_material(source, silent)
            start, end = decision["start_us"] / 1e6, decision["end_us"] / 1e6
            stop = shot_stop(cursor, decision["start_us"], decision["end_us"], speed)
            geom = native.cover_geometry(
                info["width"],
                info["height"],
                self.width,
                self.height,
                source.get("anchor_x", 0.5),
                source.get("anchor_y", 0.5),
            )
            seg = native.make_media_segment(
                mat["id"],
                cursor,
                stop,
                start,
                end,
                speed=speed,
                geometry=geom,
                fps=self.fps,
            )
            if "shot_id" in decision:
                self.bind_shot(seg, mat, decision["shot_id"], decision["shot_id"], silent)
            seg["reverse"] = decision.get("reverse", False)
            if "native_transition" in decision:
                transition = transition_material(decision["native_transition"])
                if transition is None:
                    raise ValueError("原生转场须绑定有效资源及正时长。")
                transition["id"] = uid()
                self.m["transitions"].append(transition)
                seg["extra_material_refs"].append(transition["id"])
            self.edits.setdefault(sid, []).append((decision, seg))
            seg["volume"] = 0.0 if silent else 1.0
            if speed != 1:
                rate = native.make_speed_material(speed)
                self.m["speeds"].append(rate)
                seg["extra_material_refs"].append(rate["id"])
            drift = None
            if "camera" in decision:
                camera = decision["camera"]
                # Absolute native scale is relative to a contained image. On a mixed-aspect
                # timeline, a centred 1.0 shot can already expose the canvas.
                fit = min(self.width / info["width"], self.height / info["height"])
                params = shot_camera_parameters(camera, fit_x=fit * info["width"] / self.width,
                                                fit_y=fit * info["height"] / self.height)
                apply_camera_framing(seg, scale=params["start_scale"], x=params["start_x"], y=params["start_y"])
                if camera["mode"] not in ("static", "cut_in"):
                    drift = params
                if "trigger_word_id" in camera:
                    self.audit.setdefault("camera_word_anchors", {})[seg["id"]] = camera["trigger_word_id"]
            elif "framing" in decision:
                apply_camera_framing(seg, **decision["framing"])
            elif "camera" in source:
                drift = source_camera_parameters(source["camera"], geom)
            if drift is not None:
                seg["common_keyframes"] = make_slow_camera_drift_keyframes(
                    duration_us=seg["target_timerange"]["duration"], fps=self.fps, **drift
                )
            segments.append(seg)
            cursor = stop
        if not segments or us(cursor, self.fps) != self.d["duration"]:
            raise ValueError("keep 镜头须连续覆盖整个成片")
        self.d["tracks"].append(
            _track(
                "video",
                "主画面"
                if self.profile["profile_id"] != "commercial-montage"
                else "混剪镜头",
                segments,
            )
        )

    def audio(self):
        for row in self.assets.get("audio", []):
            src = self.path(row["path"])
            rel = Path("media") / ("audio-" + file_sha256(src) + src.suffix)
            if not (self.stage / rel).exists():
                shutil.copyfile(src, self.stage / rel)
            name = row.get("name", src.stem)
            label = (name + " " + src.stem).lower()
            voice = (
                row.get("role") == "voice"
                or row.get("kind") == "extract_music"
                or any(key in row for key in ("source_id", "timeline"))
                or any(
                    word in label
                    for word in (
                        "人声",
                        "旁白",
                        "口播",
                        "voice",
                        "narration",
                        "dialogue",
                    )
                )
            )
            if row.get("role") in ("music", "sfx"):
                voice = False
            if voice:
                issue = voice_playback_error(row, row)
                if issue:
                    raise ValueError(issue)
            if voice and (
                row.get("voice_format") == "pcm_s16_48000"
                or (
                    self.profile_checks
                    and self.profile["audio_policy"].get("voice_format")
                    == "pcm_s16_48000"
                )
            ):
                if not probe_voice_audio(self.stage / rel)["ok"]:
                    raise ValueError(
                        "独立人声须为 48kHz/16-bit PCM，首包及流从零开始且无跳样"
                    )
                self.audit.setdefault("pcm_voice_paths", []).append(str(rel))
            spoken = self.plan["words"] or self.profile["profile_id"] in (
                "editorial-landscape",
                "talking-head-vertical",
            )
            trimmed = any(
                seg["source_timerange"] != seg["target_timerange"]
                for cuts in self.edits.values()
                for _, seg in cuts
            )
            if (
                spoken
                and trimmed
                and not voice
                and not row.get("role")
                and not row.get("kind")
                and not any(
                    tag in label
                    for tag in ("bgm", "music", "sfx", "配乐", "音乐", "音效")
                )
            ):
                raise ValueError("裁切口播的独立音轨请明确 role：voice、music 或 sfx")
            material = native.make_audio_material(
                self.final / rel,
                audio_duration_us(self.stage / rel),
                kind="extract_music" if voice else row.get("kind", "music"),
            )
            self.m["audios"].append(material)
            edits = []
            binding = None
            if voice:
                timeline = row.get("timeline", "source")
                if timeline == "source":
                    source = row.get("source_id")
                    if source is None and len(self.edits) == 1:
                        source = next(iter(self.edits))
                    if source not in self.edits:
                        raise ValueError("源时间轴人声需要明确绑定保留镜头的 source_id")
                    if any(key in row for key in ("start_us", "end_us", "src_in_us")):
                        raise ValueError(
                            "源时间轴人声随镜头 EDL 切分，不能另外设置起止"
                        )
                    pictures = [seg for _, seg in self.edits[source]]
                    for seg in pictures:
                        if seg["speed"] != 1:
                            raise ValueError("独立源人声需要原速画面")
                        target = seg["target_timerange"]
                        edits.append(
                            (
                                target["start"],
                                target["start"] + target["duration"],
                                seg["source_timerange"]["start"],
                            )
                        )
                    binding = {"timeline": "source", "source_id": source}
                    self.audit["picture_sources"] = {
                        s["id"]: sid
                        for sid, items in self.edits.items()
                        for _, s in items
                    }
                elif timeline == "output":
                    if (
                        "source_id" in row
                        or row.get("start_us", 0) != 0
                        or row.get("src_in_us", 0) != 0
                        or row.get("end_us", self.d["duration"]) != self.d["duration"]
                    ):
                        raise ValueError("已精剪人声应从零覆盖完整成片")
                    if (
                        abs(material["duration"] - self.d["duration"])
                        > 500000 / self.fps
                    ):
                        raise ValueError("已精剪人声实体时长与成片不匹配")
                    binding = {"timeline": "output"}
                else:
                    raise ValueError("人声 timeline 仅支持 source 或 output")
            if not edits:
                edits = [
                    (
                        row.get("start_us", 0),
                        row.get("end_us", self.d["duration"]),
                        row.get("src_in_us", 0),
                    )
                ]
            points = row.get("points", ())
            source_envelope = None
            if binding and binding["timeline"] == "source" and points:
                source_envelope = native.make_audio_volume_keyframes(
                    material["duration"] / 1e6, points, self.fps
                )[0]
            segments = []
            for idx, (start, end, src_in) in enumerate(edits):
                fade = None
                fade_in = row.get("fade_in_s", 0) if idx == 0 else 0
                fade_out = row.get("fade_out_s", 0) if idx == len(edits) - 1 else 0
                if fade_in or fade_out:
                    fade = native.make_audio_fade_material(fade_in, fade_out, self.fps)
                    self.m["audio_fades"].append(fade)
                segment = native.make_audio_segment(
                    material,
                    start / 1e6,
                    end / 1e6,
                    src_in=src_in / 1e6,
                    volume=row.get("volume", 1.0),
                    points=() if source_envelope else points,
                    fade=fade,
                    fps=self.fps,
                )
                if source_envelope:
                    sliced = slice_volume_channel(source_envelope, src_in, end - start)
                    segment["common_keyframes"] = [sliced]
                    segment["volume"] = sliced["keyframe_list"][0]["values"][0]
                segments.append(segment)
            track = _track("audio", name, segments)
            if binding:
                for segment in segments:
                    issue = voice_playback_error(track, segment)
                    if issue:
                        raise ValueError(issue)
                for sid, items in self.edits.items():
                    if binding["timeline"] == "output" or sid == binding["source_id"]:
                        for _, picture in items:
                            picture["volume"] = 0.0
                self.audit.setdefault("voice_tracks", {})[track["id"]] = binding
            self.d["tracks"].append(track)
        tracks = self.d["tracks"]
        if any(t["name"].startswith("bgm|升华") for t in tracks):
            self.audit["narrative_bgm_tracks"] = [
                t["id"]
                for t in tracks
                if t["type"] == "audio" and t["name"].startswith("bgm|叙事")
            ]
        problems = narrative_fade_errors(tracks, self.m)
        if problems:
            raise ValueError("\n".join(problems))

    def text_runs(self, text, config, role):
        font_role = "subtitle" if role == "ordinary" else "emphasis"
        field = "body_px" if role == "ordinary" else "headline_px"
        px = config.get("px", self.format.get(field))
        runs = config.get("runs", [{"text": text, "font": font_role, "px": px}])
        if "".join(r["text"] for r in runs) != text:
            raise ValueError("富文本 runs 与方案文案不一致")
        result = []
        for run in runs:
            face = run.get("font", font_role)
            src = self.path(
                self.fonts.get(face) or self.fonts.get(self.profile["font_roles"].get(face))
            )
            missing = verify_font_glyphs(src, run["text"])
            if missing:
                raise ValueError(f"{face} 字体缺字 {missing}")
            if src not in self.bundled_fonts:
                self.bundled_fonts[src] = bundle_font(src, self.stage, self.final)
            size = run.get("px", px)
            if size is None:
                raise ValueError("资产不足，请提供该文字在样板中的实测 px")
            color = self.profile["palette"][0 if role == "ordinary" else -1]
            result.append(
                {
                    **run,
                    "color": run.get("color", config.get("color", color)),
                    "px": size,
                    "font": self.bundled_fonts[src],
                    "source_font": str(src),
                }
            )
        return result

    def text_material(self, runs, subtitle, shadow):
        mat = make_rich_text_material(
            runs,
            strategy=self.sizing,
            width=self.width,
            height=self.height,
            px_per_unit=self.format.get("font_px_per_jy_unit"),
            subtitle=subtitle,
            shadow_alpha=shadow,
            font_name=Path(runs[0]["source_font"]).stem,
        )
        if self.sizing == "talking_head_measured" and shadow:
            profile_shadow = self.profile["shadow"]
            mat.update(
                shadow_distance=profile_shadow["distance_px"],
                shadow_angle=profile_shadow["angle_deg"],
                shadow_smoothing=6 / min(self.width, self.height),
            )
            rich = json.loads(mat["content"])
            for style in rich["styles"]:
                for shade in style["shadows"]:
                    shade.update(
                        distance=mat["shadow_distance"],
                        angle=mat["shadow_angle"],
                        diffuse=mat["shadow_smoothing"],
                    )
            mat["content"] = json.dumps(rich, ensure_ascii=False)
        self.m["texts"].append(mat)
        return mat

    def animation(self, config, role, seconds):
        spec = _animation_spec(config, self.profile, role)
        if not spec:
            if self.sizing != "talking_head_measured":
                raise ValueError("活跃文字缺少原生入出场")
            return []
        if self.sizing != "talking_head_measured" and not all(
            spec.get(k) for k in ("in", "out")
        ):
            raise ValueError("活跃文字需要原生入场与出场")
        cache = self.assets.get("effect_cache")
        mat = native.make_native_animation_material(
            spec.get("in"),
            spec.get("in_s"),
            spec.get("out"),
            spec.get("out_s"),
            seconds,
            self.fps,
            self.stage,
            self.final,
            effect_cache(cache, self.base),
            self.profile["profile_id"],
        )
        self.m["material_animations"].append(mat)
        return [mat]

    def position(self, runs, config, role):
        if self.sizing == "talking_head_measured":
            geometry = config.get("geometry")
            if not geometry or len(geometry.get("runs", [])) != len(runs):
                raise ValueError("竖屏口播文字需要逐 run 浏览器实测 geometry")
            for run, metric in zip(runs, geometry["runs"]):
                if (
                    metric.get("fontLoaded") is not True
                    or metric.get("text") != run["text"]
                    or metric.get("size") != run["px"]
                ):
                    raise ValueError("浏览器度量与当前文字、字号或字体加载状态不符")
            return measured_position(config["geometry"], self.width, self.height)
        if "render_center" in config:
            u, v = config["render_center"]
            return calibration.native_center(u, v)
        x = config.get("x", 0.0)
        if "x_left_px" in config:
            x = left_x_to_jy(
                config["x_left_px"],
                [{**r, "font": r["source_font"]} for r in runs],
                self.width,
            )
        if "y" in config:
            return x, config["y"]
        if self.sizing == "editorial_em" and role == "ordinary":
            from PIL import ImageFont

            heights = []
            for r in runs:
                font = ImageFont.truetype(
                    r["source_font"], round(visible_px_to_em(r["px"], r["source_font"]))
                )
                box = font.getbbox(r["text"])
                heights.append(box[3] - box[1])
            center_y = (self.format["glyph_bottom_px"] - max(heights) / 2) / self.height
            return x, calibration.native_center(0.5, center_y)[1]
        field = "body_y" if role == "ordinary" else "headline_y"
        if field not in self.format:
            raise ValueError(f"请提供已定稿的 {role} 文字 y 位置")
        return x, self.format[field]

    def sentence_text(self, sentence):
        return "".join(
            self.words[wid]["text"]
            for wid in sentence["word_ids"]
            if self.word_interval(self.words[wid]) is not None
        )

    def add_overlay(self, pack, motion, decision):
        spec = motion["spec"]
        first, stop = [
            math.floor(pack[k] / 1e6 * self.fps + 0.5) for k in ("start_us", "end_us")
        ]
        if (
            spec["fps"] != self.fps
            or spec["canvas"] != self.plan["canvas"]
            or spec["frame_count"] != stop - first
        ):
            raise ValueError("动效画布、帧率或帧数与全局帧区间不符")
        artifact = self.path(motion["result"]["artifact_path"])
        staged, inspection = stage_artifact(artifact, self.stage / "media", spec)
        rel = staged.relative_to(self.stage)
        path = self.final / rel
        start, end = pack["start_us"] / 1e6, pack["end_us"] / 1e6
        duration = us(end, self.fps) - us(start, self.fps)
        physical_us = round(inspection["actual_frames"] * 1e6 / self.fps)
        mat = native.make_photo_material(
            path, max(duration, physical_us), self.width, self.height
        )
        if spec.get("tail_hold_sec"):
            mat["tail_hold_sec"] = spec["tail_hold_sec"]
        mat.update(
            type="video",
            has_audio=False,
            require_silent=True,
            editable_boundary="derived_fixed",
            motion_alpha=spec.get("requires_alpha", True),
        )
        mat["local_material_id"] = self.local_ids.setdefault(
            path, mat["local_material_id"]
        )
        self.m["videos"].append(mat)
        seg = native.make_media_segment(
            mat["id"], start, end, 0, duration / 1e6, render_index=1, fps=self.fps
        )
        seg["clip"]["transform"]["y"] = 0.0
        self.d["tracks"].append(_track("video", "motion|" + spec["spec_id"], [seg]))
        audit = dict(
            spec_id=spec["spec_id"],
            engine=decision["engine"],
            engine_version=motion["result"]["engine_version"],
            source_path=str(self.path(spec["source_path"])),
            artifact_path=str(rel),
            frames=[first, stop],
            tail_hold_sec=spec.get("tail_hold_sec", 0),
            editable_scope=editable_scope(spec),
            **inspection,
            slots={},
        )
        self.audit.setdefault("motion", {})[seg["id"]] = audit
        return audit

    def add_text(self, groups, pack, text, config):
        role = _text_role(config, pack)
        if role not in groups:
            raise ValueError(f"未知文字角色 {role}")
        runs = self.text_runs(text, config, role)
        mat = self.text_material(
            runs, role == "ordinary", self.profile["shadow"]["opacity"]
        )
        start, end = pack["start_us"] / 1e6, pack["end_us"] / 1e6
        anim = self.animation(config, role, end - start)
        x, y = self.position(runs, config, role)
        seg = native.make_text_segment(
            mat["id"], start, end, x=x, y=y, animations=anim, fps=self.fps
        )
        if "render_scale" in config or "uniform_scale" in config:
            uniform = config.get("uniform_scale", seg["uniform_scale"])
            sx, sy = calibration.native_scale(*config.get("render_scale", (1., 1.)), uniform)
            seg["clip"]["scale"] = {"x": sx, "y": sy}
            seg["uniform_scale"] = uniform
        direction = config.get("alignment", "center")
        mat["alignment"] = {"left": 0, "center": 1, "right": 2}[direction]
        for channel in config.get("keyframes", []):
            seg["common_keyframes"].append(
                make_keyframe_channel(
                    channel["property_type"],
                    channel["points_us"],
                    seg["target_timerange"]["duration"],
                )
            )
        groups[role].append(seg)
        self.audit["text_segments"][seg["id"]] = {
            "person_protection": pack["person_protection"],
            "directions": [a["type"] for m in anim for a in m["animations"]],
        }
        return seg["id"]

    def typography(self):
        groups = {"ordinary": [], "flower": []}
        backup = []
        configs = self.assets.get("text", {})
        motions = self.assets.get("motion", {})
        if set(motions) - {str(i) for i in range(len(self.plan["packaging"]))}:
            raise ValueError("motion 引用了不存在的包装节点")
        sentence_configs = {}
        for i, pack in enumerate(self.plan["packaging"]):
            if not pack.get("visible", True):
                continue
            config = configs.get(str(i), {})
            motion = motions.get(str(i))
            decision = route(
                pack,
                self.profile,
                motion=motion,
                base_dir=self.base,
                measured_native=self.sizing == "talking_head_measured"
                and bool(config.get("geometry")),
            )
            if decision["status"] != "ready":
                raise ValueError(
                    f"packaging[{i}] unresolved：" + "；".join(decision["errors"])
                )
            sentence = self.sentences.get(pack.get("sentence_id"))
            text = self.sentence_text(sentence) if sentence else pack["text"]
            start, end = pack["start_us"] / 1e6, pack["end_us"] / 1e6
            if decision["mode"] == "reuse":
                audit = self.add_overlay(pack, motion, decision)
                styles = motion.get("slot_styles", {})
                for slot in motion["spec"]["text_slots"]:
                    settings = {**config, **styles.get(slot["slot_id"], {})}
                    sid = self.add_text(groups, pack, slot["text"], settings)
                    audit["slots"][slot["slot_id"]] = sid
            elif decision["mode"] == "render":
                raise ValueError(
                    f"packaging[{i}] unresolved：请提供 {decision['engine']} 的渲染结果"
                )
            else:
                self.add_text(groups, pack, text, config)
            if sentence:
                sentence_configs.setdefault(sentence["sentence_id"], config)
            else:
                backup.append((start, end, text, config))
        for sentence in self.sentences.values():
            times = [self.word_interval(self.words[w]) for w in sentence["word_ids"]]
            times = [interval for interval in times if interval is not None]
            if not times:
                continue
            backup.append(
                (
                    min(a for a, b in times) / 1e6,
                    max(b for a, b in times) / 1e6,
                    self.sentence_text(sentence),
                    sentence_configs.get(sentence["sentence_id"], {}),
                )
            )
        hidden = []
        heights = {}
        unit = self.audit.get(
            "px_per_unit", default_px_per_unit(self.width, self.height)
        )
        for start, end, text, config in backup:
            if not text.strip():
                raise ValueError("备用字幕正文为空白")
            fallback = self.assets.get(
                "backup_px", self.format.get("body_px", config.get("px"))
            )
            if fallback is None and config.get("runs"):
                fallback = config["runs"][0]["px"]
            runs = self.text_runs(
                text, {"px": fallback, "color": "#FFFFFF"}, "ordinary"
            )
            mat = self.text_material(runs, True, 0.45)
            _, heights[mat["id"]] = native_text_extent(
                json.loads(mat["content"]),
                self.sizing,
                self.width,
                self.height,
                unit,
                lambda path: self.stage / Path(path).relative_to(self.final),
            )
            hidden.append(
                native.make_text_segment(
                    mat["id"],
                    start,
                    end,
                    y=self.format.get("body_y", -0.72),
                    visible=False,
                    fps=self.fps,
                )
            )
        self.audit["backup"] = [
            {"material_id": s["material_id"], "timerange": s["target_timerange"]}
            for s in hidden
        ]
        backup_tracks = native.pack_non_overlapping_tracks(hidden, 16)
        base_y = self.format.get("body_y", -0.72)
        center = calibration.render_center(0., base_y)[1] * self.height
        previous_height = 0
        for index, track in enumerate(backup_tracks):
            row_height = max(heights[s["material_id"]] for s in track["segments"])
            if index:
                center -= math.ceil((previous_height + row_height) / 2) + 1
                if center - row_height / 2 < self.audit["margin_y_px"]:
                    raise ValueError("备用字幕并发排版超出安全区，请调整句段时码或布局")
                for seg in track["segments"]:
                    seg["clip"]["transform"]["y"] = calibration.native_center(0.5, center / self.height)[1]
            previous_height = row_height
            track.update(name="backup|隐藏备用全字幕", attribute=1)
            self.d["tracks"].append(track)
        for role, segs in groups.items():
            for i, track in enumerate(native.pack_non_overlapping_tracks(segs)):
                track["name"] = f"{role}|{i + 1}"
                self.d["tracks"].append(track)

    def word_interval(self, word):
        if "output_range" in word:
            return [word["output_range"][k] for k in ("start_us", "end_us")]
        source = word["source_id"]
        a, b = word["start_us"], word["end_us"]
        for decision, seg in self.edits.get(source, []):
            if decision["start_us"] <= a < b <= decision["end_us"]:
                offset = seg["target_timerange"]["start"]
                if seg["reverse"]:
                    source = seg["source_timerange"]
                    high = source["start"] + source["duration"]
                    return [offset + round((high-t) / seg["speed"]) for t in (b, a)]
                return [
                    offset + round((t - decision["start_us"]) / seg["speed"])
                    for t in (a, b)
                ]
        if any(
            d["action"] == "delete"
            and d["source_id"] == source
            and d["start_us"] <= a < b <= d["end_us"]
            for d in self.plan["decisions"]
        ):
            return None
        raise ValueError(
            f"请为不能从保留镜头映射的原词 {word['word_id']} 提供成片 output_range"
        )

    def save(self):
        self.visuals()
        self.broll()
        self.audio()
        self.typography()
        self.audit["sha256"] = {
            str(p.relative_to(self.stage)): file_sha256(p)
            for p in self.stage.rglob("*")
            if p.is_file()
        }
        physical = {
            m["local_material_id"]: m for m in self.m["videos"] + self.m["audios"]
        }
        library = [
            {
                "id": m["local_material_id"],
                "file_Path": m["path"],
                "duration": m["duration"],
                "metetype": m["type"],
                "extra_info": Path(m.get("source_path", m["path"])).name,
                "type": 0,
                "width": m.get("width", 0),
                "height": m.get("height", 0),
            }
            for m in physical.values()
        ]
        now = time.time_ns() // 1000
        meta = {
            "draft_id": self.d["id"],
            "draft_name": self.final.name,
            "draft_fold_path": str(self.final),
            "draft_root_path": str(self.final.parent),
            "tm_duration": self.d["duration"],
            "tm_draft_create": now,
            "tm_draft_modified": now,
            "draft_is_invisible": False,
            "draft_cover": "",
            "draft_type": "",
            "draft_materials": [{"type": 0, "value": library}],
            "editing_kit": self.audit,
        }
        for name, data in (
            ("draft_info.json", self.d),
            ("draft_content.json", self.d),
            ("draft_meta_info.json", meta),
        ):
            with (self.stage / name).open("x", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.write("\n")


def compile_draft(plan, assets, target, stage_dir, final_draft_dir, *, policy=STRICT):
    """Build a new staging directory. Relative assets resolve against assets.base_dir."""
    approved = bool(assets.get("approved_plan_sha256"))
    profile = _approved_profile(plan, assets) if approved else None
    errors = plan_errors(plan)
    if errors:
        raise ValueError("\n".join(errors))
    if target != "macos-11x":
        raise ValueError("仅支持 macos-11x")
    if profile is None:
        profile = _approved_profile(plan, assets)
    if (
        profile["canvas"] != plan["canvas"]
        and "canvas" not in profile["project_override_fields"]
    ):
        raise ValueError("画幅与 Profile 不符")
    stage, final = Path(stage_dir).absolute(), Path(final_draft_dir).absolute()
    existing_empty = (
        stage.is_dir() and not stage.is_symlink() and not any(stage.iterdir())
    )
    if (os.path.lexists(stage) and not existing_empty) or os.path.lexists(final):
        raise FileExistsError("目标已存在或 staging 非空")
    stage, final = stage.resolve(), final.resolve()
    if stage == final or stage in final.parents or final in stage.parents:
        raise ValueError("staging 与目标必须是独立目录")
    with tempfile.TemporaryDirectory(dir=stage.parent) as scratch:
        work = Path(scratch) / "draft"
        work.mkdir()
        _roots(work, final)
        effective_assets = assets
        if policy == "profile" and assets.get("motion"):
            effective_assets = copy.deepcopy(assets)
            for motion in effective_assets["motion"].values():
                motion["spec"].setdefault(
                    "tail_hold_sec",
                    profile.get("motion_defaults", {}).get("tail_hold_sec", 0),
                )
        _Assembly(plan, effective_assets, profile, work, final, policy).save()
        if approved:
            _approved_profile(plan, assets)
        if existing_empty:
            # POSIX can replace an empty directory only. A concurrent completed
            # producer or a newly added user file makes this rename fail.
            os.rename(work, stage)
        else:
            rename_exclusive(work, stage)
    return stage


def install_draft(stage, destination, policy=STRICT):
    stage, final = _roots(stage, destination)
    if stage.stat().st_dev != final.parent.stat().st_dev:
        raise OSError(errno.EXDEV, "staging 和目标必须同卷")
    result = verify_draft(stage, policy, final)
    if not result["ok"]:
        raise ValueError("\n".join(result["errors"]))
    rename_exclusive(stage, final)
    return result
