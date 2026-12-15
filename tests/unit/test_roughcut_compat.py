import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from array import array
from dataclasses import replace
from pathlib import Path

from _support import ENV, OLD, ROOT, requires_legacy

from editing_kit.media.safety import file_sha256
from editing_kit.roughcut import core


class Cuts(unittest.TestCase):
    def setUp(self):
        self.t = {
            "source": {"duration": 10.01, "sha256": "same"},
            "segments": [
                {
                    "id": "S1",
                    "start": 1,
                    "end": 6,
                    "text": "非常重要非常重要",
                    "words": [
                        {"id": "W1", "start": 1, "end": 2, "word": "非常重要"},
                        {"id": "W2", "start": 5, "end": 6, "word": "非常重要"},
                    ],
                }
            ],
        }
        self.d = {
            "source_sha256": "same",
            "analysis_complete": True,
            "reviewed_by": "test agent",
            "decisions": [],
        }

    def deletion(self, lo, hi, words=None):
        return {
            "id": "D1",
            "start": lo,
            "end": hi,
            "action": "delete",
            "certainty": "clear",
            "reason": "confirmed rehearsal",
            "evidence": "context checked",
            "word_ids": words or [],
        }

    def test_no_mechanical_repeat_deletion(self):
        edl, t = core.compile_edl(self.t, self.d, 30)
        self.assertEqual(len(edl["keep"]), 1)
        self.assertEqual(len(t["segments"][0]["words"]), 2)

    def test_same_edl_and_exact_mapping(self):
        self.d["decisions"] = [self.deletion(2.5, 4.5)]
        edl, t = core.compile_edl(self.t, self.d, 30)
        self.assertEqual(edl["output_frames"], 240)
        self.assertEqual([k["speed"] for k in edl["keep"]], [1, 1])
        self.assertEqual(t["segments"][1]["words"][0]["start"], 3)

    def test_unknown_word_cannot_be_swallowed(self):
        self.d["decisions"] = [self.deletion(0.5, 2.5)]
        with self.assertRaises(ValueError):
            core.compile_edl(self.t, self.d, 30)

    def test_word_may_not_be_split_even_if_declared(self):
        self.d["decisions"] = [self.deletion(1.5, 2.5, ["W1"])]
        with self.assertRaises(ValueError):
            core.compile_edl(self.t, self.d, 30)

    def test_uncertain_and_explicit_keep_are_preserved(self):
        for action in ["review", "keep"]:
            self.d["decisions"] = [
                self.deletion(2.5, 4.5),
                {
                    "id": "R1",
                    "start": 3,
                    "end": 4,
                    "action": action,
                    "reason": "emphasis pause",
                },
            ]
            with self.assertRaises(ValueError):
                core.compile_edl(self.t, self.d, 30)

    def test_wrong_source_and_incomplete_analysis_are_rejected(self):
        for key, val in [("source_sha256", "different"), ("analysis_complete", False)]:
            d = copy.deepcopy(self.d)
            d[key] = val
            with self.assertRaises(ValueError):
                core.compile_edl(self.t, d, 30)

    def test_overlaps_are_merged_with_no_double_deletion(self):
        d1 = self.deletion(2.2, 3.5)
        d2 = self.deletion(3, 4.5)
        d2["id"] = "D2"
        self.d["decisions"] = [d1, d2]
        edl, _ = core.compile_edl(self.t, self.d, 30)
        self.assertEqual(edl["delete_frame_ranges"], [[66, 135]])
        self.assertEqual(edl["output_frames"], 231)

    def test_deleting_whole_word_removes_it_from_new_script(self):
        self.d["decisions"] = [self.deletion(0.5, 2.5, ["W1"])]
        _edl, t = core.compile_edl(self.t, self.d, 30)
        self.assertEqual([w["id"] for s in t["segments"] for w in s["words"]], ["W2"])

    def test_timing_calibration_is_audited_and_does_not_change_raw_asr(self):
        self.d["timing_corrections"] = [
            {
                "word_id": "W2",
                "start": 5.2,
                "end": 6,
                "reason": "quiet lead-in",
                "evidence": "source waveform",
            }
        ]
        self.d["decisions"] = [self.deletion(2.5, 4.5)]
        edl, t = core.compile_edl(self.t, self.d, 30)
        word = t["segments"][1]["words"][0]
        self.assertEqual(word["asr_start"], 5)
        self.assertAlmostEqual(word["start"], 3.2)
        self.assertEqual(self.t["segments"][0]["words"][1]["start"], 5)
        self.assertEqual(len(edl["timing_corrections"]), 1)

    def test_invalid_timing_calibration_is_rejected(self):
        self.d["timing_corrections"] = [
            {
                "word_id": "W2",
                "start": 6,
                "end": 5,
                "reason": "invalid",
                "evidence": "test",
            }
        ]
        with self.assertRaises(ValueError):
            core.compile_edl(self.t, self.d, 30)


def normalize_values(data, directory):
    # Share the UUID map across entries so mismatched metadata references stay visible.
    ids = {}

    def stable(value):
        if isinstance(value, dict):
            return {key: stable(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [stable(v) for v in value]
        if isinstance(value, str):
            if re.fullmatch(
                r"[\dA-Fa-f]{8}(?:-[\dA-Fa-f]{4}){3}-[\dA-Fa-f]{12}", value
            ):
                return ids.setdefault(value, ("uuid", len(ids)))
            if value == str(directory.parent):
                return "<project>"
            if value == str(directory) or value.startswith(str(directory) + "/"):
                return value.replace(str(directory), "<draft>", 1)
        return (type(value).__name__, value)

    return stable(data)


def normalized_bundle(directory):
    bundle = {
        name: core.load(directory / name)
        for name in ("draft_info.json", "draft_content.json", "draft_meta_info.json")
    }
    meta = bundle["draft_meta_info.json"]
    # Absolute creation times differ per run. Preserve their type and relative interval.
    created = meta["tm_draft_create"]
    for key in ("tm_draft_create", "tm_draft_modified"):
        if type(meta[key]) is int and type(created) is int:
            meta[key] -= created
    return normalize_values(bundle, directory)


class DraftComparison(unittest.TestCase):
    def test_field_order_and_uuid_renaming_preserve_references(self):
        def sample(first, second):
            return {
                "materials": {"videos": [{"id": first}, {"id": second}]},
                "tracks": [
                    {"segments": [{"material_id": second}, {"material_id": first}]}
                ],
            }

        a, b, c, d = (f"00000000-0000-4000-8000-{i:012x}" for i in range(4))
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / "draft_info.json"
            core.dump(path, sample(a, b))
            expected = normalize_values(core.load(path), path.parent)
            revised = sample(c, d)
            core.dump(path, dict(reversed(revised.items())))
            self.assertEqual(normalize_values(core.load(path), path.parent), expected)
            revised["tracks"][0]["segments"][0]["material_id"] = c
            core.dump(path, revised)
            self.assertNotEqual(
                normalize_values(core.load(path), path.parent), expected
            )

    def test_all_entries_preserve_boolean_and_numeric_types(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            samples = {
                "draft_info.json": {"visible": True},
                "draft_content.json": {"visible": True},
                "draft_meta_info.json": {
                    "visible": True,
                    "tm_draft_create": 990,
                    "tm_draft_modified": 990,
                },
            }
            for name, data in samples.items():
                core.dump(root / name, data)
            expected = normalized_bundle(root)
            for name, data in samples.items():
                with self.subTest(entry=name):
                    core.dump(root / name, dict(data, visible=1))
                    self.assertNotEqual(normalized_bundle(root), expected)
                    core.dump(root / name, data)


def streams(path):
    p = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-show_streams",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        check=True,
    )
    return json.loads(p.stdout)["streams"]


def decoded_digest(path, selector):
    return subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            selector,
            "-f",
            "hash",
            "-hash",
            "sha256",
            "-",
        ]
    )


class EndToEnd(unittest.TestCase):
    @requires_legacy
    def test_all_three_original_apply_commands(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=1280x360:rate=30:duration=2",
                    "-f",
                    "lavfi",
                    "-i",
                    "aevalsrc=0.15*sin(2*PI*(220*t+60*t*t)):s=48000:d=2",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    src,
                ],
                check=True,
            )
            transcript = {
                "complete": True,
                "source": dict(
                    core.probe(src, "ffprobe"), path=str(src), sha256=file_sha256(src)
                ),
                "segments": [
                    {
                        "id": "S1",
                        "start": 0.08,
                        "end": 1.72,
                        "text": "先看再判断",
                        "words": [
                            {"id": "W1", "word": "先看", "start": 0.08, "end": 0.38},
                            {"id": "W2", "word": "再判断", "start": 1.21, "end": 1.72},
                        ],
                    }
                ],
            }
            decisions = {
                "source_sha256": file_sha256(src),
                "analysis_complete": True,
                "reviewed_by": "回归样本",
                "decisions": [
                    {
                        "id": "D1",
                        "start": 0.49,
                        "end": 1.05,
                        "action": "delete",
                        "certainty": "clear",
                        "reason": "测试素材的指定剪口",
                        "evidence": "双入口读取同一剪口",
                        "word_ids": [],
                    }
                ],
            }
            for folder, settings in [
                ("talking-head-ai-editing", core.TALKING_HEAD),
                ("editorial-ai-editing", core.EDITORIAL),
                ("montage-ai-editing", core.MONTAGE),
            ]:
                with self.subTest(profile=folder):
                    legacy = root / folder / "old"
                    new = root / folder / "new"
                    for project in (legacy, new):
                        project.mkdir(parents=True)
                        core.dump(project / "source_transcript.json", transcript)
                        core.dump(project / "rough_cut_decisions.json", decisions)
                    cmd = [
                        sys.executable,
                        "-B",
                        OLD / folder / "scripts/rough_cut.py",
                        "apply",
                        "--project",
                        legacy,
                    ]
                    p = subprocess.run(
                        cmd, check=False, capture_output=True, text=True, env=ENV
                    )
                    self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                    result = core.apply(new, settings=settings)
                    baseline = legacy / "edit"
                    for name in (
                        "source_timeline_map.json",
                        "rough_cut_transcript.json",
                        "rough_cut_report.json",
                        "切点复核.json",
                        "删减清单.csv",
                        "初剪字幕.srt",
                        "film.html",
                        settings.transcript_filename,
                    ):
                        self.assertEqual(
                            (result / name).read_bytes(),
                            (baseline / name).read_bytes(),
                            name,
                        )
                    entry = "jianying_draft/draft_info.json"
                    self.assertEqual(
                        normalized_bundle(result / "jianying_draft"),
                        normalized_bundle(baseline / "jianying_draft"),
                    )
                    draft = core.load(result / entry)
                    safe = Path(draft["materials"]["videos"][0]["path"])
                    self.assertTrue(safe.is_relative_to(result))
                    self.assertTrue(safe.is_file())
                    mapping = core.load(result / "source_timeline_map.json")
                    preview = result / "rough_cut_preview.mp4"
                    vs, aus = streams(preview)
                    self.assertEqual(
                        (vs["codec_type"], aus["codec_type"]), ("video", "audio")
                    )
                    self.assertEqual(vs["width"], settings.preview_width)
                    self.assertEqual(
                        int(vs["nb_read_frames"]), mapping["output_frames"]
                    )
                    self.assertAlmostEqual(
                        float(vs["duration"]), mapping["output_duration"], places=5
                    )
                    self.assertLess(
                        abs(float(aus["duration"]) - mapping["output_duration"]), 0.12
                    )
                    for selector in ("0:v", "0:a"):
                        self.assertEqual(
                            decoded_digest(preview, selector),
                            decoded_digest(baseline / preview.name, selector),
                        )
                    self.assertEqual(
                        (result / "切点复核/cut-001.wav").read_bytes(),
                        (baseline / "切点复核/cut-001.wav").read_bytes(),
                    )
                    with self.assertRaises(FileExistsError):
                        core.apply(new, settings=settings)

    def test_offset_stream_flash_and_tone_follow_source_pts(self):
        def event_times(media):
            frames = json.loads(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-select_streams",
                        "v:0",
                        "-show_frames",
                        "-show_entries",
                        "frame=best_effort_timestamp_time",
                        "-of",
                        "json",
                        media,
                    ]
                )
            )["frames"]
            luminance = subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    media,
                    "-map",
                    "0:v:0",
                    "-vf",
                    "scale=1:1,format=gray",
                    "-fps_mode",
                    "passthrough",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            )
            self.assertEqual(len(frames), len(luminance))
            flash = next(i for i, value in enumerate(luminance) if value > 200)
            samples = array(
                "h",
                subprocess.check_output(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        media,
                        "-map",
                        "0:a:0",
                        "-ac",
                        "1",
                        "-ar",
                        "48000",
                        "-f",
                        "s16le",
                        "-",
                    ]
                ),
            )
            tone = next(i for i, value in enumerate(samples) if abs(value) > 5000)
            return float(frames[flash]["best_effort_timestamp_time"]), tone / 48000

        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            media = root / "offset.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-itsoffset",
                    "0.400",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=black:s=96x64:r=25:d=1.6,drawbox=color=white:t=fill:enable='eq(t,0.4)'",
                    "-f",
                    "lavfi",
                    "-i",
                    "aevalsrc='0.8*sin(2*PI*1000*t)*between(t,0.8,0.84)':s=48000:d=2",
                    "-c:v",
                    "libx264",
                    "-fps_mode",
                    "passthrough",
                    "-c:a",
                    "aac",
                    media,
                ],
                check=True,
            )
            source = dict(
                core.probe(media, "ffprobe"), path=str(media), sha256=file_sha256(media)
            )
            self.assertAlmostEqual(float(source["video_start_time"]), 0.4)
            self.assertAlmostEqual(float(source["audio_start_time"]), 0)
            for t in event_times(media):
                self.assertAlmostEqual(t, 0.8, delta=0.002)
            for label, cuts, expected in [
                ("full", [], 0.8),
                ("cut", [(0.12, 0.28)], 0.64),
            ]:
                with self.subTest(label=label):
                    project = root / label
                    project.mkdir()
                    core.dump(
                        project / "source_transcript.json",
                        {"source": source, "segments": []},
                    )
                    core.dump(
                        project / "rough_cut_decisions.json",
                        {
                            "source_sha256": source["sha256"],
                            "analysis_complete": True,
                            "reviewed_by": "fixture",
                            "decisions": [
                                dict(
                                    id="D",
                                    action="delete",
                                    start=a,
                                    end=b,
                                    reason="声音事件前剪口",
                                    evidence="合成音轨",
                                    certainty="clear",
                                    word_ids=[],
                                )
                                for a, b in cuts
                            ],
                        },
                    )
                    out = core.apply(project, settings=core.EDITORIAL)
                    flash, tone = event_times(out / "rough_cut_preview.mp4")
                    self.assertAlmostEqual(flash, expected, delta=0.04)
                    self.assertAlmostEqual(tone, expected, delta=0.04)
                    self.assertLessEqual(abs(flash - tone), 0.04)
                    print(f"{label}: flash={flash:.6f}s tone={tone:.6f}s")

    def test_failed_native_draft_can_retry(self):
        from _media_fixtures import video

        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            out = Path(tmp)
            t = {
                "source": {
                    "duration": 1,
                    "sha256": "test",
                    "width": 320,
                    "height": 180,
                },
                "segments": [],
            }
            d = {
                "source_sha256": "test",
                "analysis_complete": True,
                "reviewed_by": "fixture",
                "decisions": [],
            }
            mapping, _ = core.compile_edl(t, d, 30)
            asset = out / "source.mp4"
            with self.assertRaises(ValueError):
                core.native_draft(out, mapping, asset, settings=core.TALKING_HEAD)
            self.assertEqual(list(out.iterdir()), [])
            video(asset, audio=True)
            draft = core.native_draft(out, mapping, asset, settings=core.TALKING_HEAD)
            self.assertTrue((draft / "draft_info.json").is_file())

    def test_transcript_and_configuration(self):
        c = Cuts()
        c.setUp()
        for change in ("duplicate", "out_of_bounds", "incomplete"):
            t = copy.deepcopy(c.t)
            if change == "duplicate":
                t["segments"][0]["words"][1]["id"] = "W1"
            elif change == "out_of_bounds":
                t["segments"][0]["words"][0]["end"] = 100
            else:
                t["complete"] = False
            with self.assertRaises(ValueError):
                core.compile_edl(t, c.d, 25)
        with self.assertRaises(ValueError):
            replace(core.TALKING_HEAD, transcript_filename="../elsewhere.md")
