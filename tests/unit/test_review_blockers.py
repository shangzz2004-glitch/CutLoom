"""Independent observations on the published timeline and failure exit codes."""

import array
import copy
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from _support import ENV, FIXTURES, ROOT
from test_cli import invoke
from test_jianying_writer_verify import fixture

from editing_kit.editorial.validation import load_json
from editing_kit.jianying import compile_draft, verify_draft
from editing_kit.jianying.writer import install_draft, plan_fingerprint
from editing_kit.legacy.adapters import montage_to_edit_plan


def ffmpeg(*args):
    return subprocess.check_output(
        ["ffmpeg", "-v", "error", "-nostdin", *map(str, args)]
    )


class ReviewBlockers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root / "stage"
        self.final = self.root / "final"
        self.path = self.root / "plan.json"

    def flash_project(self):
        voice = self.root / "voice.wav"
        pcm = array.array(
            "h",
            (
                int(18000 * math.sin(2 * math.pi * 1000 * i / 48000))
                if 28800 <= i < 30720
                else 0
                for i in range(48000)
            ),
        )
        with wave.open(str(voice), "wb") as stream:
            stream.setparams((1, 2, 48000, 0, "NONE", ""))
            stream.writeframes(pcm.tobytes())
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=25:d=1",
            "-i",
            voice,
            "-vf",
            "drawbox=color=white:t=fill:enable='eq(n,15)'",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            self.root / "source.mp4",
        )
        plan = load_json(FIXTURES / "plan-valid.json")
        plan.update(
            mode="auto", words=[], sentences=[], packaging=[], output_duration_us=800000
        )
        d = plan["decisions"][0]
        d.update(
            start_us=200000,
            evidence=dict(
                source_id="A", start_us=200000, end_us=1000000, observation="片头裁切"
            ),
        )
        return plan, dict(
            base_dir=str(self.root),
            sources={"A": {"path": "source.mp4", "silent": True}},
            audio=[{"path": "voice.wav", "kind": "extract_music", "source_id": "A"}],
        )

    def publish(self, plan, assets):
        compile_draft(plan, assets, "macos-11x", self.stage, self.final)
        install_draft(self.stage, self.final)
        return load_json(self.final / "draft_info.json")

    def check_bad(self, draft, message):
        for name in ("draft_info.json", "draft_content.json"):
            (self.final / name).write_text(json.dumps(draft))
        result = invoke("verify", self.final, "--policy", "strict", "--json")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(message, " ".join(json.loads(result.stdout)["errors"]))

    def test_decoded_flash_and_tone_after_head_trim(self):
        plan, assets = self.flash_project()
        draft = self.publish(plan, assets)
        observed = []
        for kind in ("video", "audio"):
            track = next(t for t in draft["tracks"] if t["type"] == kind)
            seg = track["segments"][0]
            material = next(
                m
                for m in draft["materials"][kind + "s"]
                if m["id"] == seg["material_id"]
            )
            r = seg["source_timerange"]
            trim = [
                "-ss",
                r["start"] / 1e6,
                "-i",
                material["path"],
                "-t",
                r["duration"] / 1e6,
            ]
            if kind == "video":
                pixels = ffmpeg(
                    *trim,
                    "-an",
                    "-vf",
                    "scale=1:1,format=gray",
                    "-f",
                    "rawvideo",
                    "pipe:1",
                )
                offset = next(i for i, p in enumerate(pixels) if p > 200) / draft["fps"]
            else:
                samples = array.array("h")
                samples.frombytes(
                    ffmpeg(
                        *trim,
                        "-vn",
                        "-ar",
                        "48000",
                        "-ac",
                        "1",
                        "-f",
                        "s16le",
                        "pipe:1",
                    )
                )
                offset = next(i for i, v in enumerate(samples) if abs(v) > 500) / 48000
            observed.append(seg["target_timerange"]["start"] / 1e6 + offset)
        for when in observed:
            self.assertLess(abs(when - 0.4), 1 / 25)
        self.assertLess(abs(observed[0] - observed[1]), 1 / 25)
        print(f"EDL 实测：闪白 {observed[0]:.6f}s，人声提示音 {observed[1]:.6f}s")
        track = next(t for t in draft["tracks"] if t["type"] == "audio")
        track["segments"][0]["source_timerange"]["start"] = 0
        self.check_bad(draft, "独立人声与画面 EDL")

    def test_source_voice_follows_every_noncontiguous_keep(self):
        plan, assets = self.flash_project()
        first = plan["decisions"][0]
        second = copy.deepcopy(first)
        first["end_us"] = 400000
        second["start_us"] = 600000
        plan["decisions"].append(second)
        plan["output_duration_us"] = 600000
        assets["audio"][0]["points"] = [(0, 0), (1, 1)]
        draft = self.publish(plan, assets)
        pic, voice = draft["tracks"]

        def ranges(track):
            return [
                (s["source_timerange"], s["target_timerange"])
                for s in track["segments"]
            ]

        self.assertEqual(len(voice["segments"]), 2)
        self.assertAlmostEqual(voice["segments"][0]["volume"], 0.2)
        self.assertAlmostEqual(voice["segments"][1]["volume"], 0.6)
        self.assertEqual(ranges(pic), ranges(voice))
        voice["segments"].pop()
        self.check_bad(draft, "独立人声与画面 EDL")

    def test_explicit_edited_voice(self):
        plan, assets = self.flash_project()
        ffmpeg(
            "-ss",
            "0.200",
            "-i",
            self.root / "voice.wav",
            "-c:a",
            "pcm_s16le",
            self.root / "edited.wav",
        )
        assets["audio"] = [{"path": "edited.wav", "role": "voice"}]
        with self.assertRaisesRegex(ValueError, "音频源区间超出"):
            compile_draft(plan, assets, "macos-11x", self.stage, self.final)
        assets["audio"][0]["timeline"] = "output"
        draft = self.publish(plan, assets)
        seg = draft["tracks"][1]["segments"][0]
        self.assertEqual(seg["source_timerange"], {"start": 0, "duration": 800000})
        self.assertTrue(verify_draft(self.final)["ok"])

    def test_audio_requires_physical_stream(self):
        plan, assets = fixture(self.root)
        draft = self.publish(plan, assets)
        silent = draft["materials"]["videos"][0]["path"]
        draft["materials"]["audios"][0]["path"] = silent
        self.check_bad(draft, "缺少有效音频流")

    def test_zero_duration_audio_stream(self):
        plan, assets = fixture(self.root)
        draft = self.publish(plan, assets)
        empty = self.final / "media" / "empty.wav"
        with wave.open(str(empty), "wb") as stream:
            stream.setparams((1, 2, 48000, 0, "NONE", ""))
            stream.writeframes(b"")
        draft["materials"]["audios"][0]["path"] = str(empty)
        self.check_bad(draft, "音频流时长无效")

    def test_hidden_main_video(self):
        plan, assets = fixture(self.root)
        draft = self.publish(plan, assets)
        main = draft["tracks"][0]
        main["attribute"] = 1
        for seg in main["segments"]:
            seg["visible"] = False
        self.check_bad(draft, "缺少活跃可见的主画面")

    def test_transparent_main_requires_visible_alpha_keyframe(self):
        plan, assets = fixture(self.root)
        draft = self.publish(plan, assets)
        segments = draft["tracks"][0]["segments"]
        for seg in segments:
            seg["clip"]["alpha"] = 0
        self.check_bad(draft, "缺少活跃可见的主画面")
        channel = dict(
            property_type="KFTypeGlobalAlpha",
            keyframe_list=[
                dict(time_offset=0, values=[0]),
                dict(time_offset=40000, values=[0]),
            ],
        )
        segments[0]["common_keyframes"].append(channel)
        self.check_bad(draft, "缺少活跃可见的主画面")
        segments[1]["clip"]["alpha"] = 1
        channel["keyframe_list"][1]["values"] = [1]
        for name in ("draft_info.json", "draft_content.json"):
            (self.final / name).write_text(json.dumps(draft))
        report = verify_draft(self.final)
        self.assertTrue(report["ok"], report["errors"])

    def test_one_transparent_main_segment_fails_strict_verify(self):
        plan, assets = fixture(self.root)
        draft = self.publish(plan, assets)
        first, second = draft["tracks"][0]["segments"]
        self.assertGreater(second["clip"]["alpha"], 0)
        first["clip"]["alpha"] = 0
        self.check_bad(draft, "片段全透明")

    def test_build_and_verify_through_parent_alias(self):
        plan, assets = fixture(self.root)
        self.path.write_text(json.dumps(plan))
        self.path.with_suffix(".assets.json").write_text(json.dumps(assets))
        parent = self.root / "physical"
        parent.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(parent, target_is_directory=True)
        final = alias / "draft"
        result = invoke("build", self.path, "--out", final, "--json")
        self.assertEqual(result.returncode, 0, result.stdout)
        meta = load_json(final / "draft_meta_info.json")
        self.assertEqual(meta["draft_fold_path"], str(final.resolve()))

        # Also verify drafts written by the previous version, which saved the alias.
        for legacy_paths in (False, True):
            if legacy_paths:
                for name in (
                    "draft_info.json",
                    "draft_content.json",
                    "draft_meta_info.json",
                ):
                    path = final / name
                    path.write_text(path.read_text().replace(str(parent), str(alias)))
            for location in (final, final.resolve()):
                for options in ((), ("--final-dir", location)):
                    with self.subTest(
                        location=location, legacy_paths=legacy_paths, options=options
                    ):
                        result = invoke(
                            "verify", location, *options, "--policy", "strict", "--json"
                        )
                        self.assertEqual(result.returncode, 0, result.stdout)

    def check_plan(self, plan, expected):
        self.path.write_text(json.dumps(plan))
        result = invoke("plan-check", self.path, "--json")
        self.assertEqual(result.returncode, expected, result.stdout)
        return " ".join(json.loads(result.stdout)["errors"])

    def test_spoken_fake_beat(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        pack = plan["packaging"][0]
        del pack["anchors"], pack["sentence_id"]
        pack.update(
            text="不是偶然",
            non_speech_evidence=dict(
                kind="beat", reference="missing-beats.json#999", output_us=100000
            ),
        )
        self.assertIn("word_id", self.check_plan(plan, 1))

    def test_music_requires_registered_matching_evidence(self):
        plan = montage_to_edit_plan(FIXTURES / "legacy-montage.json")
        self.check_plan(plan, 0)
        evidence = plan["packaging"][0]["non_speech_evidence"]
        original = evidence["reference"]
        evidence["reference"] = "missing-beats.json#999"
        self.assertIn("依据", self.check_plan(plan, 1))
        evidence["reference"] = original
        evidence["output_us"] += 1
        self.assertIn("依据", self.check_plan(plan, 1))

    def test_spoken_project_with_independent_title_card(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        pack = copy.deepcopy(plan["packaging"][0])
        del pack["sentence_id"], pack["anchors"]
        pack.update(
            layout="title_card",
            text="第一章",
            end_us=100000,
            reading_us=80000,
            non_speech_evidence=dict(
                kind="visual", reference="shots/A", output_us=40000
            ),
        )
        plan["packaging"].append(pack)
        plan["evidence_catalog"] = [
            dict(
                kind="visual",
                reference="shots/A",
                source_id="A",
                start_us=0,
                end_us=1000000,
            )
        ]
        self.check_plan(plan, 0)
        pack["text"] = "不是偶然"
        self.assertIn("word_id", self.check_plan(plan, 1))

    def test_punctuation_cannot_turn_spoken_copy_into_a_beat(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        pack = plan["packaging"][0]
        del pack["sentence_id"], pack["anchors"]
        pack.update(
            layout="title_card",
            non_speech_evidence=dict(kind="beat", reference="self", output_us=100000),
        )
        plan["evidence_catalog"] = [
            dict(
                reference="self",
                kind="beat",
                source_id="A",
                start_us=100000,
                end_us=100001,
            )
        ]
        for text in ("不是偶然。", "「不是，偶然！」", " 不是, 偶然. ", "不是\t偶然"):
            with self.subTest(text=text):
                pack["text"] = text
                self.assertIn("word_id", self.check_plan(plan, 1))

    def test_spoken_fragments_controls_and_output_overlap_need_word_ids(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        pack = plan["packaging"][0]
        del pack["anchors"], pack["sentence_id"]
        pack.update(
            layout="title_card",
            end_us=100000,
            reading_us=80000,
            non_speech_evidence=dict(kind="beat", reference="self", output_us=40000),
        )
        plan["evidence_catalog"] = [
            dict(
                reference="self",
                source_id="A",
                kind="beat",
                start_us=40000,
                end_us=40001,
            )
        ]
        # The title ends before the first spoken word: the copy itself must be checked.
        for text in ("偶然。", "是偶", "不是\u200b偶然", "不\ufeff是偶然"):
            with self.subTest(text=text):
                pack["text"] = text
                self.assertIn("word_id", self.check_plan(plan, 1))
        plan["sentences"] = []
        pack["text"] = "偶然。"
        self.assertIn("word_id", self.check_plan(plan, 1))
        pack["text"] = "第一章"
        self.check_plan(plan, 0)
        pack["end_us"] += 1
        self.assertIn("word_id", self.check_plan(plan, 1))

    def test_legacy_voice_rejects_non_speech_reference(self):
        old = load_json(FIXTURES / "legacy-montage.json")
        old["audio"]["voice"] = "voice.wav"
        old["texts"][0]["non_speech_evidence"] = dict(
            kind="beat", reference="missing-beats.json#999", output_us=1000000
        )
        self.path.write_text(json.dumps(old))
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import sys; from editing_kit.legacy.adapters import montage_to_edit_plan; montage_to_edit_plan(sys.argv[1])",
                str(self.path),
            ],
            env=ENV,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("真实 word_id", proc.stderr)

    def test_keep_only_word_interval(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        plan["decisions"][0]["start_us"] = 80000
        anchor = plan["packaging"][0]["anchors"][0]
        anchor["output_us"] = 20000
        self.check_plan(plan, 0)
        anchor["output_us"] = 280000
        self.assertIn("[20000, 220000)", self.check_plan(plan, 1))

    def test_director_confirmation_binds_manifest_bytes_and_style(self):
        plan, assets = fixture(self.root)
        plan["mode"] = "director"
        self.path.write_text(json.dumps(plan))
        token = plan_fingerprint(plan, assets)
        assets["approved_plan_sha256"] = token
        shutil.copyfile(self.root / "source.mp4", self.root / "other.mp4")

        def build(expected, changed):
            self.path.with_suffix(".assets.json").write_text(json.dumps(changed))
            p = (
                invoke("build", self.path, "--out", self.final, "--dry-run", "--json")
                if expected == 0
                else invoke("build", self.path, "--out", self.final, "--json")
            )
            self.assertEqual(p.returncode, expected, p.stdout)
            self.assertFalse(self.final.exists())
            if expected == 3:
                self.assertIn("重新确认", p.stdout)

        build(0, assets)
        for kind in ("换路径", "删配乐", "改风格"):
            changed = copy.deepcopy(assets)
            if kind == "换路径":
                changed["sources"]["s0"]["path"] = "other.mp4"
            elif kind == "删配乐":
                changed["audio"].clear()
            else:
                changed["style"] = "masterclass-promo"
            with self.subTest(change=kind):
                build(3, changed)
        changed_plan = copy.deepcopy(plan)
        changed_plan["packaging"][0]["end_us"] = 0
        self.path.write_text(json.dumps(changed_plan))
        build(3, assets)
        self.path.write_text(json.dumps(plan))
        with (self.root / "source.mp4").open("ab") as stream:
            stream.write(b"changed")
        build(3, assets)
