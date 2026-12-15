import copy
import json
import math
import subprocess
import tempfile
import unittest
import wave
from array import array
from dataclasses import replace
from pathlib import Path

from _media_fixtures import video
from _support import ROOT
from test_cli import invoke
from test_jianying_writer_verify import fixture
from test_motion_router import make_spec, movie

from editing_kit.editorial.profiles import load_profile
from editing_kit.editorial.validation import load_json, load_schema, schema_errors
from editing_kit.jianying.writer import (
    compile_draft,
    standard_audio_tracks,
    verify_draft,
)
from editing_kit.media.safety import (
    STRICT,
    probe_voice_audio,
    verify_video_stream_copy,
    video_stream_hash,
)
from editing_kit.motion.alpha_verify import verify_alpha
from editing_kit.motion.contracts import render_result
from editing_kit.roughcut.acoustic_align import Envelope, RATE, align_transcript


def speech(*ranges):
    return array(
        "f",
        (
            0.5 * math.sin(i * math.tau * 400 / RATE)
            if any(a <= i / RATE < b for a, b in ranges)
            else 0
            for i in range(RATE)
        ),
    )


def transcript(*segments):
    rows = []
    for i, spans in enumerate(segments):
        words = [
            dict(id=f"w{i}-{j}", word="词", start=a, end=b)
            for j, (a, b) in enumerate(spans)
        ]
        rows.append(dict(id=f"s{i}", start=spans[0][0], end=spans[-1][1], words=words))
    return dict(segments=rows)


class AcousticAlignment(unittest.TestCase):
    def test_tighten_word_and_pad_display_on_explicit_clock(self):
        raw = transcript([(0, 1)])
        env = Envelope(speech((0.32, 0.60)))
        for fps in (25, 30):
            out = align_transcript(raw, env, fps)
            seg = out["segments"][0]
            word = seg["words"][0]
            self.assertAlmostEqual(word["start"], 0.32, delta=0.012)
            self.assertAlmostEqual(word["end"], 0.6, delta=0.012)
            self.assertAlmostEqual(
                seg["start"], word["start"] - 1 / fps, delta=0.5 / fps
            )
            self.assertAlmostEqual(seg["end"], word["end"] + 0.12, delta=0.5 / fps)
            self.assertFalse(word["review"])
            self.assertEqual(out, align_transcript(out, env, fps))
        self.assertEqual(raw, transcript([(0, 1)]))

    def test_previous_tail_is_excluded(self):
        env = Envelope(speech((0.02, 0.18), (0.48, 0.71)))
        w = align_transcript(transcript([(0.10, 0.90)]), env, 25)["segments"][0][
            "words"
        ][0]
        self.assertTrue(w["ignored_boundary_carryover"])
        self.assertAlmostEqual(w["start"], 0.48, delta=0.012)
        carry = env.bounds(0.10, 0.46, reject_boundary_tail=True)
        self.assertFalse(carry["confidence"])

    def test_three_hop_gate_rejects_impulse(self):
        samples = speech()
        samples[RATE // 2] = 1
        self.assertFalse(Envelope(samples).bounds(0, 1)["confidence"])

    def test_two_sample_impulse_across_hops_requires_review(self):
        samples = speech()
        samples[RATE // 2 - 1] = samples[RATE // 2] = 1
        result = align_transcript(transcript([(0, 1)]), Envelope(samples), 25)
        word = result["segments"][0]["words"][0]
        self.assertFalse(word["confidence"])
        self.assertTrue(word["review"])

    def test_silent_word_stays_review(self):
        out = align_transcript(transcript([(0.2, 0.8)]), Envelope(speech()), 25)
        word = out["segments"][0]["words"][0]
        self.assertEqual((word["start"], word["end"]), (0.2, 0.8))
        self.assertTrue(word["review"])
        self.assertFalse(out["acoustic_alignment"]["phonetic_alignment"])

    def test_neighbor_gap_recovery_is_a_review_candidate(self):
        raw = transcript([(0, 0.23), (0.25, 0.32), (0.64, 0.97)])
        env = Envelope(speech((0.06, 0.16), (0.42, 0.54), (0.69, 0.90)))
        row = align_transcript(raw, env, 25)["segments"][0]["words"][1]
        self.assertTrue(row["review"] and row["recovered_neighbor_window"])
        self.assertAlmostEqual(row["start"], 0.42, delta=0.012)
        self.assertAlmostEqual(row["end"], 0.54, delta=0.012)

    def test_connected_handoff_and_breath(self):
        raw = transcript([(0, 0.5)], [(0.5, 1)])
        env = Envelope(speech((0.10, 0.485), (0.527, 0.90)))
        first, second = align_transcript(raw, env, 25)["segments"]
        self.assertEqual(first["handoff"], "acoustic valley")
        self.assertEqual(first["end"], second["start"])
        self.assertIn(first["end"], (0.48, 0.52))
        env = Envelope(speech((0.10, 0.30), (0.67, 0.90)))
        first, second = align_transcript(raw, env, 25)["segments"]
        self.assertLess(first["end"], second["start"])

    def test_cli_writes_aligned_transcript_and_preserves_input(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            wav, inp, out = (
                root / name for name in ("voice.wav", "words.json", "aligned.json")
            )
            pcm = array("h", (int(v * 32767) for v in speech((0.32, 0.60))))
            with wave.open(str(wav), "wb") as dest:
                dest.setparams((1, 2, RATE, 0, "NONE", ""))
                dest.writeframes(pcm.tobytes())
            raw = transcript([(0, 1)])
            inp.write_text(json.dumps(raw))
            args = (
                "align-audio",
                "--audio",
                wav,
                "--transcript",
                inp,
                "--fps",
                "30",
                "--json",
            )
            p = invoke(*args, "--out", out)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual(json.loads(p.stdout)["fps"], 30)
            self.assertTrue(load_json(out)["segments"][0]["confidence"])
            folder = root / "alignment"
            self.assertEqual(invoke(*args, "--out", folder).returncode, 0)
            self.assertEqual(
                load_json(folder / "aligned_transcript.json"), load_json(out)
            )
            self.assertNotEqual(invoke(*args, "--out", inp).returncode, 0)
            self.assertEqual(raw, load_json(inp))


class DeliveryStandards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage, self.final = self.root / "stage", self.root / "final"

    def project(self):
        plan, assets = fixture(self.root)
        plan["profile"] = "editorial-landscape"
        plan["packaging"] = plan["packaging"][:1]
        plan["packaging"][0]["layout"] = "title_card"
        assets["text"] = {"0": dict(px=108, y=-0.28, role="flower")}
        return plan, assets

    def build(self, plan, assets, **kwargs):
        compile_draft(plan, assets, "macos-11x", self.stage, self.final, **kwargs)
        return load_json(self.stage / "draft_info.json")

    def verify(self, policy="profile"):
        return verify_draft(self.stage, policy, self.final)

    def write_draft(self, draft):
        for name in ("draft_info.json", "draft_content.json"):
            (self.stage / name).write_text(json.dumps(draft))

    def test_cli_keeps_delayed_pcm_origin(self):
        path = self.root / "delayed.mkv"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=400:duration=1:sample_rate=48000",
                "-af",
                "volume=0:enable='lt(t,0.32)+gt(t,0.65)',asetpts=PTS+0.25/TB",
                "-c:a",
                "pcm_s16le",
                path,
            ],
            check=True,
        )
        origin = probe_voice_audio(path)
        self.assertAlmostEqual(float(origin["start_time"]), 0.25)
        inp, out = self.root / "words.json", self.root / "aligned.json"
        inp.write_text(json.dumps(transcript([(0, 1)])))
        run = invoke(
            "align-audio",
            "--audio",
            path,
            "--transcript",
            inp,
            "--fps",
            "25",
            "--out",
            out,
            "--json",
        )
        self.assertEqual(run.returncode, 0, run.stdout)
        word = load_json(out)["segments"][0]["words"][0]
        self.assertTrue(word["confidence"])
        self.assertAlmostEqual(word["start"], 0.57, delta=0.02)

    def test_copy_rejects_sps_crop_and_extradata_only_change(self):
        src = video(self.root / "source.mp4", fps="25")
        for key, change in (
            ("width", "crop_left=2"),
            ("extradata", "sample_aspect_ratio=2/1"),
        ):
            with self.subTest(change=change):
                changed = self.root / (key + ".mp4")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        src,
                        "-c:v",
                        "copy",
                        "-bsf:v",
                        "h264_metadata=" + change,
                        changed,
                    ],
                    check=True,
                )
                self.assertEqual(video_stream_hash(src), video_stream_hash(changed))
                with self.assertRaisesRegex(ValueError, key):
                    verify_video_stream_copy(src, changed)

    def test_overlay_rejects_delayed_source_clock(self):
        spec = dict(make_spec(self.root / "entry", count=15), tail_hold_sec=3)
        original = movie(self.root, dict(spec, frame_count=90))
        self.assertEqual(verify_alpha(original, spec)["actual_frames"], 90)
        shifted = self.root / "offset.mov"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                original,
                "-c",
                "copy",
                "-output_ts_offset",
                "0.4",
                shifted,
            ],
            check=True,
        )
        with self.assertRaisesRegex(ValueError, "零点"):
            verify_alpha(shifted, spec)

    def split_audio_project(self):
        plan, assets = self.project()
        cue = dict(path="music.wav")
        assets["audio"] = standard_audio_tracks(
            voice=dict(cue, timeline="output"),
            narrative_bgm=dict(cue, end_us=1000000, fade_out_s=0.24),
            finale_bgm=dict(cue, start_us=1000000, fade_in_s=0.24),
            sfx=dict(cue, start_us=800000, end_us=1200000),
        )
        return plan, assets

    def test_compile_rejects_unavailable_voice(self):
        plan, assets = self.split_audio_project()
        for change in (dict(volume=0), dict(visible=False), dict(attribute=1)):
            with self.subTest(change=change):
                manifest = copy.deepcopy(assets)
                manifest["audio"][0].update(change)
                with self.assertRaisesRegex(ValueError, "人声"):
                    self.build(plan, manifest)
                self.assertFalse(self.stage.exists())

    def test_verify_rejects_muted_hidden_voice_segment_or_track(self):
        plan, assets = self.split_audio_project()
        baseline = self.build(plan, assets, policy="profile")
        for key, value in (("volume", 0), ("visible", False), ("attribute", 1)):
            with self.subTest(field=key):
                draft = copy.deepcopy(baseline)
                voice = next(t for t in draft["tracks"] if "独立人声" in t["name"])
                target = voice if key == "attribute" else voice["segments"][0]
                target[key] = value
                self.write_draft(draft)
                row = next(
                    c
                    for c in self.verify()["checks"]
                    if c["name"] == "voice_edl_alignment"
                )
                self.assertFalse(row["passed"])

    def test_two_part_bgm_requires_attached_fade_out(self):
        plan, assets = self.split_audio_project()
        narrative = assets["audio"][1]
        narrative["fade_out_s"] = 0
        with self.assertRaisesRegex(ValueError, "叙事.*淡出"):
            self.build(plan, assets)
        narrative["points"] = [(0, 0.3), (1, 0)]
        draft = self.build(plan, assets, policy="profile")
        good = self.verify()
        self.assertTrue(good["ok"], good["errors"])
        seg = next(t for t in draft["tracks"] if t["name"] == "bgm|叙事")["segments"][0]
        seg["common_keyframes"] = []
        self.write_draft(draft)
        self.assertTrue(any("淡出" in e for e in self.verify()["errors"]))

    def test_removing_native_bgm_fade_reference_fails_verification(self):
        plan, assets = self.split_audio_project()
        draft = self.build(plan, assets, policy="profile")
        seg = next(t for t in draft["tracks"] if t["name"] == "bgm|叙事")["segments"][0]
        seg["extra_material_refs"].clear()
        self.write_draft(draft)
        self.assertTrue(any("淡出" in e for e in self.verify()["errors"]))

    def test_whitespace_backup_is_not_recoverable(self):
        plan, assets = self.project()
        draft = self.build(plan, assets, policy="profile")
        seg = next(t for t in draft["tracks"] if t["name"].startswith("backup|"))[
            "segments"
        ][0]
        mat = next(
            m for m in draft["materials"]["texts"] if m["id"] == seg["material_id"]
        )
        content = json.loads(mat["content"])
        content["text"] = " " * len(content["text"])
        mat["content"] = json.dumps(content)
        self.write_draft(draft)
        row = next(
            c
            for c in self.verify()["checks"]
            if c["name"] == "backup_track_recoverable"
        )
        self.assertFalse(row["passed"])

    def test_concurrent_backup_titles_get_distinct_rows_and_reject_late_collision(self):
        plan, assets = self.project()
        other = dict(plan["packaging"][0], text="Two")
        plan["packaging"].append(other)
        assets["text"]["1"] = dict(assets["text"]["0"], y=0.45)
        draft = self.build(plan, assets, policy="profile")
        ok = self.verify()
        self.assertTrue(ok["ok"], ok["errors"])
        a, b = [
            s
            for t in draft["tracks"]
            if t["name"].startswith("backup|")
            for s in t["segments"]
        ]
        y1, y2 = [s["clip"]["transform"]["y"] for s in (a, b)]
        self.assertNotEqual(y1, y2)
        duration = b["target_timerange"]["duration"]
        b["common_keyframes"] = [
            dict(
                property_type="KFTypePositionY",
                keyframe_list=[
                    dict(time_offset=0, values=[y2]),
                    dict(time_offset=duration // 2, values=[y1]),
                    dict(time_offset=duration, values=[y2]),
                ],
            )
        ]
        self.write_draft(draft)
        row = next(
            c
            for c in self.verify()["checks"]
            if c["name"] == "backup_track_recoverable"
        )
        self.assertTrue(any("相交" in e for e in row["errors"]))

    def test_renamed_small_flower_is_still_measured(self):
        plan, assets = self.project()
        draft = self.build(plan, assets, policy="profile")
        flower = next(t for t in draft["tracks"] if t["name"].startswith("flower|"))
        flower.update(name="标题")
        flower["segments"][0]["clip"]["scale"] = dict(x=0.2, y=0.2)
        self.write_draft(draft)
        row = next(
            c
            for c in self.verify()["checks"]
            if c["name"] == "flower_size_distribution"
        )
        self.assertTrue(any("21.60" in e for e in row["errors"]))

    def test_profile_tail_minimum_is_two_seconds(self):
        plan, assets = self.project()
        plan["fps"] = 5
        plan["packaging"][0].update(
            engine="remotion", end_us=1600000, reading_us=300000
        )
        source = self.root / "graphic.tsx"
        source.write_text("// fixture")
        for hold, count, expected in ((2.4, 15, True), (1.8, 12, False)):
            with self.subTest(hold=hold):
                folder = self.root / str(hold)
                folder.mkdir()
                spec = dict(
                    make_spec(source, (1920, 1080), 3), fps=5, tail_hold_sec=hold
                )
                path = movie(folder, dict(spec, frame_count=count))
                result = render_result(spec, path, "test", verify_alpha(path, spec))
                assets["motion"] = {"0": dict(spec=spec, result=result)}
                stage = folder / "stage"
                compile_draft(
                    plan, assets, "macos-11x", stage, self.final, policy="profile"
                )
                report = verify_draft(stage, "profile", self.final)
                self.assertEqual(report["ok"], expected, report["errors"])
                if not expected:
                    self.assertTrue(any("2.0s" in e for e in report["errors"]))

    def test_documented_full_build_and_verify_select_profile(self):
        for name in ("docs/TECHNICAL.md", "skills/editing-delivery/SKILL.md"):
            lines = (ROOT / name).read_text().splitlines()
            builds = [
                line.split("editing-kit build ", 1)[1].split(chr(96))[0]
                for line in lines
                if "editing-kit build " in line and "--dry-run" in line
            ]
            self.assertTrue(builds, name)
            self.assertTrue(all("--policy profile" in cmd for cmd in builds))
            self.assertTrue(
                any(
                    "editing-kit verify" in line and "--policy profile" in line
                    for line in lines
                )
            )

    def test_profile_and_contract(self):
        d = load_json(ROOT / "profiles/editorial-landscape/profile.json")
        schema = load_schema("profile")
        self.assertEqual(schema_errors(d, schema), [])
        profile = load_profile(d["profile_id"])
        limits = profile["verification"]["flower_size_distribution"]
        self.assertEqual(
            limits, dict(min_max_px=108, min_median_px=76, min_segment_px=52)
        )
        self.assertEqual(limits, profile["style"]["flower_size_distribution"])
        self.assertEqual(profile["motion_defaults"]["tail_hold_sec"], 3.0)
        self.assertEqual(profile["audio_policy"]["voice_format"], "pcm_s16_48000")
        d["verification"]["flower_size_distribution"]["min_segment_px"] = -1
        self.assertTrue(schema_errors(d, schema))

    def test_video_packet_hash_survives_remux_rejects_changes(self):
        src = video(self.root / "source.mp4", fps="25", audio=True)
        dest = self.root / "silent.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", src, "-an", "-c:v", "copy", dest],
            check=True,
        )
        self.assertNotEqual(src.read_bytes(), dest.read_bytes())
        self.assertEqual(verify_video_stream_copy(src, dest), video_stream_hash(src))
        changed = video(self.root / "short.mp4", fps="25", duration=0.8)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify_video_stream_copy(src, changed)

    def test_pcm_voice_and_native_split_tracks(self):
        plan, assets = self.project()
        audio = dict(path="music.wav")
        assets["audio"] = standard_audio_tracks(
            voice=dict(audio, timeline="output"),
            narrative_bgm=dict(audio, end_us=1000000, fade_out_s=0.24),
            finale_bgm=dict(audio, start_us=1000000, fade_in_s=0.24),
            sfx=dict(audio, start_us=800000, end_us=1200000),
        )
        draft = self.build(plan, assets, policy="profile")
        self.assertTrue(probe_voice_audio(self.root / "music.wav")["ok"])
        tracks = [t for t in draft["tracks"] if t["type"] == "audio"]
        self.assertEqual(
            [t["name"] for t in tracks],
            ["48kHz 独立人声", "bgm|叙事", "bgm|升华", "sfx|点缀"],
        )
        self.assertAlmostEqual(tracks[1]["segments"][0]["volume"], 10 ** (-13 / 20))
        self.assertAlmostEqual(tracks[3]["segments"][0]["volume"], 10 ** (-19 / 20))
        fades = {m["id"]: m for m in draft["materials"]["audio_fades"]}
        for track, key in zip(tracks[1:3], ("fade_out_duration", "fade_in_duration")):
            refs = track["segments"][0]["extra_material_refs"]
            self.assertTrue(any(fades[r][key] == 240000 for r in refs if r in fades))
        self.assertTrue(all(s["volume"] == 0 for s in draft["tracks"][0]["segments"]))
        report = self.verify()
        self.assertTrue(report["ok"], report["errors"])

    def test_voice_probe_rejects_priming_and_nonzero_origin(self):
        for args, name in (
            (["-c:a", "aac"], "delayed.m4a"),
            (["-af", "asetpts=PTS+0.25/TB", "-c:a", "pcm_s16le"], "shift.mkv"),
        ):
            path = self.root / name
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=48000:duration=1",
                    *args,
                    path,
                ],
                check=True,
            )
            self.assertFalse(probe_voice_audio(path)["zero_start"])

    def overlay(self, hold, physical_count):
        plan, assets = self.project()
        pack = plan["packaging"][0]
        pack.update(
            layout="title_card", engine="remotion", end_us=1519000, reading_us=300000
        )
        source = self.root / "entry.tsx"
        source.write_text("// test")
        spec = dict(make_spec(source, (1920, 1080), 13), tail_hold_sec=hold)
        path = movie(self.root, dict(spec, frame_count=physical_count))
        result = render_result(spec, path, "test", verify_alpha(path, spec))
        assets["motion"] = {"0": dict(spec=spec, result=result)}
        return plan, assets, spec

    def test_tail_room_verified_after_compile_and_physical_truncation(self):
        plan, assets, spec = self.overlay(0.12, 17)
        draft = self.build(plan, assets)
        report = self.verify("strict")
        self.assertTrue(report["ok"], report["errors"])
        overlay = next(t for t in draft["tracks"] if t["name"].startswith("motion|"))[
            "segments"
        ][0]
        mat = next(
            m for m in draft["materials"]["videos"] if m["id"] == overlay["material_id"]
        )
        self.assertEqual(
            overlay["target_timerange"], dict(start=1000000, duration=520000)
        )
        self.assertEqual(mat["duration"], 680000)
        fresh = self.root / "short"
        fresh.mkdir()
        short = movie(fresh, dict(spec, frame_count=15))
        Path(self.stage / "media" / Path(mat["path"]).name).write_bytes(
            short.read_bytes()
        )
        report = self.verify("strict")
        self.assertFalse(report["ok"])
        self.assertTrue(any("尾帧余量" in e for e in report["errors"]))
        assets["motion"]["0"]["result"]["artifact_path"] = str(short)
        with self.assertRaisesRegex(ValueError, "尾帧余量"):
            compile_draft(plan, assets, "macos-11x", self.root / "second", self.final)

    def test_profile_build_inherits_three_seconds_and_strict_rechecks(self):
        plan, assets = self.project()
        plan["fps"] = 5
        plan["packaging"][0].update(
            engine="remotion", end_us=1600000, reading_us=300000
        )
        source = self.root / "graphic.tsx"
        source.write_text("// fixture")
        spec = dict(make_spec(source, (1920, 1080), 3), fps=5)
        rendered = dict(spec, tail_hold_sec=3)
        path = movie(self.root, dict(spec, frame_count=18))
        result = render_result(rendered, path, "test", verify_alpha(path, rendered))
        assets["motion"] = {"0": dict(spec=spec, result=result)}
        draft = self.build(plan, assets, policy="profile")
        segment = next(t for t in draft["tracks"] if t["name"].startswith("motion|"))[
            "segments"
        ][0]
        self.assertEqual(
            segment["target_timerange"], dict(start=1000000, duration=600000)
        )
        mat = next(
            m for m in draft["materials"]["videos"] if m["id"] == segment["material_id"]
        )
        self.assertEqual(mat["duration"], 3600000)
        self.assertEqual(mat["tail_hold_sec"], 3)
        report = self.verify("strict")
        self.assertTrue(report["ok"], report["errors"])
        self.assertIn("backup_track_recoverable", {c["name"] for c in report["checks"]})

    def test_opaque_tail_cannot_turn_black_after_a_visible_cut(self):
        path = self.root / "hold.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=white:s=64x40:r=25:d=0.4",
                "-vf",
                "drawbox=color=black:t=fill:enable='gte(n,5)'",
                "-pix_fmt",
                "yuv420p",
                path,
            ],
            check=True,
        )
        spec = dict(
            make_spec(self.root / "entry", count=5),
            requires_alpha=False,
            tail_hold_sec=0.2,
        )
        with self.assertRaisesRegex(ValueError, "纯黑"):
            verify_alpha(path, spec)

    def test_three_second_hold_counts_fractional_frames(self):
        spec = dict(make_spec(self.root / "entry", count=3), fps=29.97, tail_hold_sec=3)
        path = movie(self.root, dict(spec, frame_count=93))
        self.assertEqual(verify_alpha(path, spec)["actual_frames"], 93)
        with self.assertRaisesRegex(ValueError, "尾帧余量"):
            verify_alpha(path, dict(spec, tail_hold_sec=3.01))

    def test_restoring_backup_does_not_edit_draft_and_rejects_bad_geometry(self):
        plan, assets = self.project()
        baseline = self.build(plan, assets, policy="profile")
        original = (self.stage / "draft_info.json").read_bytes()
        good = self.verify()
        self.assertTrue(good["ok"], good["errors"])
        self.assertEqual((self.stage / "draft_info.json").read_bytes(), original)
        for fault in ("overlap", "time", "position", "scale"):
            with self.subTest(fault=fault):
                draft = copy.deepcopy(baseline)
                track = next(
                    t for t in draft["tracks"] if t["name"].startswith("backup|")
                )
                seg = track["segments"][0]
                if fault == "overlap":
                    track["segments"].append(dict(seg, id="overlap"))
                elif fault == "time":
                    seg["target_timerange"]["duration"] = draft["duration"] + 1
                elif fault == "position":
                    seg["clip"]["transform"]["x"] = 1
                else:
                    seg["clip"]["scale"]["y"] = 0.25
                self.write_draft(draft)
                rows = {c["name"]: c for c in self.verify()["checks"]}
                self.assertFalse(rows["backup_track_recoverable"]["passed"])

    def test_distribution_uses_visible_native_size_and_scale(self):
        plan, assets = self.project()
        draft = self.build(plan, assets, policy="profile")
        report = self.verify()
        self.assertTrue(report["ok"], report["errors"])
        flower = next(t for t in draft["tracks"] if t["name"].startswith("flower|"))[
            "segments"
        ][0]
        flower["clip"]["scale"] = dict(x=0.2, y=0.2)
        self.write_draft(draft)
        issues = next(
            c["errors"]
            for c in self.verify()["checks"]
            if c["name"] == "flower_size_distribution"
        )
        self.assertTrue(
            all(
                any(key in e for e in issues)
                for key in ("min_max_px", "min_median_px", "min_segment_px")
            )
        )
        custom = replace(
            STRICT,
            flower_size_distribution=dict(
                min_max_px=20, min_median_px=20, min_segment_px=20
            ),
        )
        self.assertTrue(self.verify(custom)["ok"])
