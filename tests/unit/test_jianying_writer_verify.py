import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from _media_fixtures import mutation_cases, video
from _support import FIXTURES, OLD, ROOT, requires_legacy, system_test_font

from editing_kit.editorial.validation import load_json
from editing_kit.jianying import (
    compile_draft,
    inspect_draft,
    install_draft,
    native,
    verify_draft,
)
from editing_kit.legacy.adapters import montage_to_edit_plan


def fixture(root):
    plan = montage_to_edit_plan(FIXTURES / "legacy-montage.json")
    plan["mode"] = "auto"
    second = copy.deepcopy(plan["packaging"][0])
    second["text"] = "Two"
    plan["packaging"].append(second)
    video(root / "source.mp4", fps="25")
    with wave.open(str(root / "music.wav"), "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", ""))
        stream.writeframes(b"\0" * (2 * 48000 * 2))
    font = str(system_test_font())
    for key in ("gentle_zoom", "fade_out"):
        rid = native.NATIVE_ANIM_PRESETS[key]["resource_id"]
        payload = root / "cache" / rid / "synthetic"
        payload.mkdir(parents=True)
        for name in ("config.json", "content.json"):
            (payload / name).write_text("{}")
    assets = {
        "base_dir": str(root),
        "effect_cache": "cache",
        "sources": {
            key: {
                "path": "source.mp4",
                "camera": {"end_scale": 1.15, "end_x": 0.06, "end_y": 0.03},
            }
            for key in ("s0", "s1")
        },
        "fonts": {"subtitle": font, "emphasis": font},
        "text": {"0": {"y": 0.45}, "1": {"y": -0.2}},
        "audio": [
            {
                "path": "music.wav",
                "fade_out_s": 0.20,
                "points": [[0, 0.6], [1, 0.4], [2, 0.6]],
            }
        ],
    }
    return plan, assets


class Writer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.plan, self.assets = fixture(self.root)
        self.stage, self.final = self.root / "stage", self.root / "final"
        compile_draft(self.plan, self.assets, "macos-11x", self.stage, self.final)
        self.data = load_json(self.stage / "draft_info.json")

    def test_compile_verify_install(self):
        result = verify_draft(self.stage, "strict", self.final)
        self.assertTrue(result["ok"], result["errors"])
        self.assertGreaterEqual(result["geometry"]["sampled_times"], 50)
        self.assertEqual(result["native_animation_coverage"]["in_ratio"], 1)
        self.assertEqual(result["native_animation_coverage"]["out_ratio"], 1)
        tracks = self.data["tracks"]
        self.assertEqual(len([t for t in tracks if t["name"].startswith("flower|")]), 2)
        hidden = [t for t in tracks if t["attribute"] == 1]
        self.assertEqual(len(hidden), 2)
        self.assertTrue(all(not s["visible"] for t in hidden for s in t["segments"]))
        shots = tracks[0]["segments"]
        self.assertNotEqual(shots[0]["material_id"], shots[1]["material_id"])
        self.assertEqual(
            {ch["property_type"] for ch in shots[0]["common_keyframes"]},
            {"KFTypeScaleX", "KFTypeScaleY", "KFTypePositionX", "KFTypePositionY"},
        )
        audio = next(t for t in tracks if t["type"] == "audio")["segments"][0]
        self.assertIn(
            self.data["materials"]["audio_fades"][0]["id"], audio["extra_material_refs"]
        )
        self.assertEqual(audio["common_keyframes"][0]["property_type"], "KFTypeVolume")
        install_draft(self.stage, self.final, "strict")
        self.assertFalse(self.stage.exists())
        shutil.rmtree(self.root / "cache")
        self.assertEqual(inspect_draft(self.final)["kind"], "plaintext")
        self.assertTrue(verify_draft(self.final, "legacy")["ok"])
        with self.assertRaises(FileExistsError):
            compile_draft(self.plan, self.assets, "macos-11x", self.stage, self.final)

    def test_dense_audio_keyframes_block_verification(self):
        audio = next(t for t in self.data["tracks"] if t["type"] == "audio")
        channel = audio["segments"][0]["common_keyframes"][0]
        channel["keyframe_list"] = [
            dict(channel["keyframe_list"][0], time_offset=i * 40000, values=[.5 + i * .1])
            for i in range(4)
        ]
        for name in ("draft_info.json", "draft_content.json"):
            (self.stage / name).write_text(json.dumps(self.data))
        result = verify_draft(self.stage, "strict", self.final)
        self.assertFalse(result["ok"])
        self.assertIn("禁止逐帧采样写密集关键帧，请改用稀疏端点关键帧交由剪映原生插值", str(result["errors"]))

    def test_volume_step_and_density_limits(self):
        from editing_kit.jianying.verify import _stepwise_or_dense_volume

        # Space the points widely enough to isolate the count and gain rules.
        for gains, blocked in (
            ([0, 1] * 3, False),
            ([0, 1] * 3 + [0], True),
            ([0.80, 0.88, 0.80], True),
            ([0.80, 0.880001, 0.80], False),
            ([0.80, 0.84, 0.84, 0.88], False),
        ):
            with self.subTest(gains=gains):
                keys = [
                    {"time_offset": i * 1_000_000, "values": [gain]}
                    for i, gain in enumerate(gains)
                ]
                self.assertEqual(_stepwise_or_dense_volume(keys), blocked)

    def test_verify_audio_volume_curves(self):
        audio = next(t for t in self.data["tracks"] if t["type"] == "audio")
        segment = audio["segments"][0]
        channel = segment["common_keyframes"][0]
        key = channel["keyframe_list"][0]
        message = (f"{segment['id']} KFTypeVolume: 禁止对声音做一点点碎步微调或密集音量打点；"
                   "请改为分段固定音量，或仅在明确淡入淡出/避让处使用 2–4 个稀疏端点")
        for label, times, gains, blocked in (
            ("fixed", [], [], False),
            ("fade in", [0, 500_000], [0, 1], False),
            ("fade out", [0, 500_000], [1, 0], False),
            ("duck", [0, 500_000, 1_000_000, 1_500_000], [1, .3, .3, 1], False),
            ("small steps", [0, 500_000, 1_000_000, 1_500_000], [.80, .84, .88, .92], True),
            ("seven points", range(0, 1_800_001, 300_000), [0, 1, 0, 1, 0, 1, 0], True),
            ("late burst", [0, 500_000, 1_000_000, 1_500_000, 1_999_999], [1, .3, 1, .3, 1], True),
        ):
            with self.subTest(curve=label):
                segment["common_keyframes"] = [channel] if times else []
                channel["keyframe_list"] = [
                    dict(key, time_offset=time, values=[gain]) for time, gain in zip(times, gains)
                ]
                for name in ("draft_info.json", "draft_content.json"):
                    (self.stage / name).write_text(json.dumps(self.data))
                result = verify_draft(self.stage, "strict", self.final)
                self.assertEqual(result["ok"], not blocked, result["errors"])
                self.assertEqual(result["checks"][2]["errors"], [message] if blocked else [])

    def test_four_export_rules_on_compiled_draft(self):
        results = mutation_cases(
            self.stage, self.root / "faults", verify_draft, final_draft_dir=self.final
        )
        self.assertEqual(len(results), 7)
        self.assertEqual(len({row["assertion"] for row in results}), 4)

    def test_faults_prevent_install(self):
        def change(d, fault):
            tracks = d["tracks"]
            seg = next(t for t in tracks if t["name"].startswith("flower|"))[
                "segments"
            ][0]
            shots = tracks[0]["segments"]
            if fault == "overlap":
                shots[1]["target_timerange"]["start"] -= 1
            elif fault == "scale":
                seg["clip"]["scale"]["y"] = 1.2
            elif fault == "bounds":
                seg["clip"]["transform"]["x"] = 1.1
            elif fault == "collision":
                other = next(
                    t["segments"][0]
                    for t in tracks
                    if t["name"].startswith("flower|") and t["segments"][0] is not seg
                )
                seg["clip"]["transform"]["y"] = other["clip"]["transform"]["y"]
            elif fault == "path":
                d["materials"]["videos"][0]["path"] = str(
                    self.stage / "media/broken.mp4"
                )
            elif fault == "time":
                shots[0]["source_timerange"]["duration"] += 1
            elif fault == "speed":
                d["materials"]["speeds"].append({"id": "bad", "mode": 1})
            elif fault == "key":
                pts = shots[0]["common_keyframes"][0]["keyframe_list"]
                pts[1]["time_offset"] = pts[0]["time_offset"]
            elif fault == "missing animation":
                seg["extra_material_refs"] = []

        for fault in (
            "overlap",
            "scale",
            "bounds",
            "collision",
            "path",
            "time",
            "speed",
            "key",
            "missing animation",
        ):
            with self.subTest(fault=fault):
                data = copy.deepcopy(self.data)
                change(data, fault)
                for name in ("draft_info.json", "draft_content.json"):
                    (self.stage / name).write_text(json.dumps(data))
                self.assertFalse(verify_draft(self.stage, "strict", self.final)["ok"])
                with self.assertRaises(ValueError):
                    install_draft(self.stage, self.final, "strict")
                self.assertFalse(self.final.exists())

    def test_nested_and_encrypted_primary(self):
        nested = self.stage / "Timelines" / "one"
        nested.mkdir(parents=True)
        shutil.copy(self.stage / "draft_info.json", nested / "draft_info.json")
        self.assertEqual(inspect_draft(self.stage)["kind"], "nested")
        (self.stage / "draft_info.json").write_bytes(b"\xffENC")
        self.assertEqual(inspect_draft(self.stage)["kind"], "encrypted_or_invalid")
        self.assertFalse(verify_draft(self.stage, "legacy", self.final)["ok"])

    def test_existing_destination_survives(self):
        self.final.mkdir()
        marker = self.final / "user.txt"
        marker.write_text("保留")
        with self.assertRaises(FileExistsError):
            install_draft(self.stage, self.final)
        self.assertEqual(marker.read_text(), "保留")

    @requires_legacy
    def test_native_segments_match_both_old_writers(self):
        code = """import json,sys
sys.path.insert(0,sys.argv[1])
import jianying_native_kit as old
seg=old.make_media_segment("stable",0,1,0,1,geometry={"scale":1.,"x":0.,"y":0.},fps=25)
seg.pop("id")
print(json.dumps(seg))"""
        segment = copy.deepcopy(self.data["tracks"][0]["segments"][0])
        segment.update(material_id="stable", common_keyframes=[])
        segment.pop("id")
        for skill in ("editorial-ai-editing", "montage-ai-editing"):
            p = subprocess.run(
                [sys.executable, "-B", "-c", code, str(OLD / skill / "scripts")],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(segment, json.loads(p.stdout))

    @requires_legacy
    def test_complete_old_montage_structure(self):
        """Build the same two-shot narrative through the historical native assembler."""
        old_plan = load_json(FIXTURES / "legacy-montage.json")
        old_plan["texts"][0].update(y=0.45)
        old_plan["texts"].append(
            {**old_plan["texts"][0], "id": "second", "text": "Two", "y": -0.2}
        )
        old_plan["audio"]["bgm"] = str(self.root / "music.wav")
        for shot in old_plan["shots"]:
            shot["path"] = str(self.root / "source.mp4")
        path = self.root / "legacy.json"
        path.write_text(json.dumps(old_plan))
        code = """import functools,json,shutil,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import assemble_montage as old
p=Path(sys.argv[2])
plan=json.loads(p.read_text())
root=p.parent
stage=root/'old-stage'
(stage/'media').mkdir(parents=True)
final=root/'old-final'
source_font=Path(sys.argv[3])
font=root/('local-font'+source_font.suffix)
shutil.copyfile(source_font,font)
style=old.load(old.ROOT/'styles/default-commercial/style.json')
style.update(body_font=str(font),headline_font=str(font))
old.jy.make_native_animation_material=functools.partial(old.jy.make_native_animation_material,cache_root=root/'cache')
plan=old.validate_plan(plan,style)
audio=dict(inputs={'bgm':{'path':str(final/'media/music.wav')}},master_linear=1,
           ducking=[dict(time=t,volume=v) for t,v in [(0,.6),(1,.4),(2,.6)]])
shutil.copyfile(root/'music.wav',stage/'media/music.wav')
draft,meta=old.build_draft(plan,style,audio,stage,final)
print(json.dumps(draft))"""
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(OLD / "montage-ai-editing/scripts"),
                str(path),
                str(system_test_font()),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        old = json.loads(p.stdout)

        def structure(draft):
            materials = draft["materials"]
            texts = {m["id"]: json.loads(m["content"]) for m in materials["texts"]}
            animations = {
                m["id"]: m["animations"] for m in materials["material_animations"]
            }
            rows = []
            for track in draft["tracks"]:
                for seg in track["segments"]:
                    words = texts.get(seg["material_id"], {})
                    rich = [(s["range"], s["size"]) for s in words.get("styles", [])]
                    effects = [
                        (a["type"], a["resource_id"], a["duration"])
                        for ref in seg["extra_material_refs"]
                        for a in animations.get(ref, [])
                    ]
                    rows.append(
                        (
                            track["type"],
                            track["attribute"],
                            seg["visible"],
                            seg["target_timerange"],
                            seg["source_timerange"],
                            words.get("text"),
                            rich,
                            effects,
                        )
                    )
            return sorted(json.dumps(row, sort_keys=True) for row in rows)

        self.assertEqual(old["canvas_config"], self.data["canvas_config"])
        self.assertEqual(old["duration"], self.data["duration"])
        self.assertEqual(structure(old), structure(self.data))

    def test_spoken_profiles(self):
        from editing_kit.legacy.adapters import (
            editorial_to_edit_plan,
            talking_head_to_edit_plan,
        )

        words = {
            "segments": [
                {"words": [{"id": "w", "word": "Yes", "start": 0.04, "end": 0.8}]}
            ]
        }
        plans = [
            talking_head_to_edit_plan(FIXTURES / "legacy-talking-head.json", words=words),
            editorial_to_edit_plan(
                FIXTURES / "legacy-v4-cues.json",
                words=words,
                source_id="base.mp4",
                duration=1,
                fps=25,
            ),
        ]
        for plan in plans:
            key = plan["profile"]
            with self.subTest(profile=key):
                plan["mode"] = "auto"
                stage, final = self.root / (key + "-stage"), self.root / key
                stage.mkdir()
                assets = {
                    **self.assets,
                    "sources": {"base.mp4": "source.mp4"},
                    "audio": [],
                    "text": {},
                }
                if key == "talking-head-vertical":
                    assets["text"] = {
                        "0": {
                            "px": 56,
                            "geometry": {
                                "cx": 540,
                                "baseline": 1400,
                                "runs": [
                                    {
                                        "ascent": 40,
                                        "descent": 6,
                                        "fontLoaded": True,
                                        "size": 56,
                                        "text": "Yes",
                                    }
                                ],
                            },
                            "animation": {"out": "渐隐"},
                        }
                    }
                else:
                    payload = (
                        self.root
                        / "cache"
                        / native.NATIVE_ANIM_PRESETS["fade_in"]["resource_id"]
                        / "synthetic"
                    )
                    payload.mkdir(parents=True)
                    for name in ("config.json", "content.json"):
                        (payload / name).write_text("{}")
                compile_draft(plan, assets, "macos-11x", stage, final)
                result = verify_draft(stage, "strict", final)
                self.assertTrue(result["ok"], result)
                old_style = load_json(stage / "draft_meta_info.json")["editing_kit"][
                    "strategy"
                ]
                self.assertEqual(
                    old_style,
                    "talking_head_measured" if key == "talking-head-vertical" else "editorial_em",
                )
