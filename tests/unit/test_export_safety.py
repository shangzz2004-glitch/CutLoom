"""Common mechanics tests, independent of any typography or workflow."""

import copy
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from _media_fixtures import mutation_cases, video
from _support import ROOT

from editing_kit.media.safety import (
    LEGACY,
    STRICT,
    MediaPolicy,
    assert_new_stage,
    export_checks,
    media_errors,
    normalize_video,
    rename_exclusive,
    require_export_safe,
    video_info,
)


class ExportSafety(unittest.TestCase):
    def test_normalize_10bit_and_copy_compatible(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2]
        ) as tmp:
            root = Path(tmp)
            src = video(root / "bad.mp4", fps="30000/1001", duration="1.001", bad=True)
            out = root / "safe.mp4"
            before = video_info(src)
            self.assertEqual(before["pix_fmt"], "yuv444p10le")
            after = normalize_video(src, out)
            self.assertEqual(after["pix_fmt"], "yuv420p")
            self.assertEqual(after["profile"], "High")
            self.assertEqual(after["nb_frames"], before["nb_frames"])
            self.assertEqual(Fraction(after["r_frame_rate"]), Fraction("30000/1001"))
            self.assertLess(abs(after["duration"] - before["duration"]), 0.02)
            copyfile = root / "copy.mp4"
            normalize_video(out, copyfile)
            self.assertEqual(copyfile.read_bytes(), out.read_bytes())

    def test_rotation_and_non_h264_normalization(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2]
        ) as tmp:
            root = Path(tmp)
            safe = video(root / "source.mp4")
            rot = root / "rotated.mp4"
            _cmd = [
                "ffmpeg",
                "-v",
                "error",
                "-n",
                "-display_rotation:v:0",
                "90",
                "-i",
                str(safe),
                "-c",
                "copy",
                str(rot),
            ]
            __import__("subprocess").run(_cmd, check=True)
            fixed = normalize_video(rot, root / "fixed.mp4")
            self.assertEqual(
                (fixed["width"], fixed["height"], fixed["rotation"]), (180, 320, 0)
            )
            mpeg = video(root / "mpeg.mp4", codec="mpeg4")
            self.assertEqual(
                normalize_video(mpeg, root / "h264.mp4")["codec_name"], "h264"
            )

    def test_locked_timelines_encrypted_stage_rejected(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2]
        ) as tmp:
            root = Path(tmp)
            for name in (
                ".locked",
                "Timelines",
                "draft_info.json",
                "draft_content.json",
                "draft_meta_info.json",
            ):
                p = root / name
                p.write_bytes(b"ENCRYPTED\xff")
                with self.assertRaises(ValueError):
                    assert_new_stage(root)
                p.unlink()
            assert_new_stage(root)

    def test_exact_durations_speed_and_shared_materials(self):
        # Photos deliberately exercise the same ID/time rules without needing a codec.
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2]
        ) as tmp:
            root = Path(tmp)
            m = {
                "id": "m",
                "type": "photo",
                "duration": 9000000,
                "path": str(root / "image.png"),
            }
            s = {
                "id": "s",
                "material_id": "m",
                "speed": 1,
                "target_timerange": {"start": 0, "duration": 1433333},
                "source_timerange": {"start": 0, "duration": 1433333},
            }
            d = {
                "materials": {"videos": [m]},
                "tracks": [{"type": "video", "segments": [s]}],
            }
            self.assertTrue(all(c["passed"] for c in export_checks(root, d)))
            s["source_timerange"]["duration"] += 1
            self.assertFalse(export_checks(root, d)[2]["passed"])
            s["source_timerange"]["duration"] -= 1
            for speed in (1.25, 0.8):
                s["speed"] = speed
                s["source_timerange"]["duration"] = round(
                    s["target_timerange"]["duration"] * speed
                )
                self.assertTrue(export_checks(root, d)[2]["passed"])
            d["tracks"][0]["segments"].append(copy.deepcopy(s))
            self.assertFalse(export_checks(root, d)[0]["passed"])

    def test_framerates_2997_and_5994_no_drift(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[2]
        ) as tmp:
            root = Path(tmp)
            for i, fps in enumerate(("30000/1001", "60000/1001")):
                src = video(root / f"{i}.mp4", fps=fps, duration="1.001", bad=True)
                out = normalize_video(src, root / f"{i}_safe.mp4")
                old = video_info(src)
                self.assertEqual(out["nb_frames"], old["nb_frames"])
                self.assertEqual(out["duration"], old["duration"])
                self.assertEqual(out["r_frame_rate"], old["r_frame_rate"])


class MediaPolicies(unittest.TestCase):
    def test_all_seven_draft_faults_against_specific_assertion(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            draft = root / "baseline"
            (draft / "media").mkdir(parents=True)
            path = video(draft / "media/source.mp4")
            span = {"start": 0, "duration": 1000000}
            segment = {
                "id": "s",
                "material_id": "m",
                "source_timerange": span,
                "target_timerange": span,
            }
            data = {
                "materials": {
                    "videos": [
                        {
                            "id": "m",
                            "type": "video",
                            "duration": 1000000,
                            "path": str(path),
                        }
                    ]
                },
                "tracks": [{"type": "video", "segments": [segment]}],
            }
            for entry in ("draft_info.json", "draft_content.json"):
                (draft / entry).write_text(json.dumps(data))

            def verify(folder, **kw):
                actual = json.loads((folder / "draft_info.json").read_text())
                return {"checks": export_checks(folder, actual, **kw)}

            self.assertTrue(all(row["passed"] for row in verify(draft)["checks"]))
            self.assertEqual(len(mutation_cases(draft, root / "faults", verify)), 7)
            (draft / "draft_content.json").write_text("{}")
            self.assertFalse(verify(draft)["checks"][3]["passed"])

    def test_silence_and_transcode_switches(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            sound = video(root / "sound.mp4", audio=True)
            info = video_info(sound)
            self.assertTrue(
                media_errors(sound, dict(info, has_audio=False), require_silent=True)
            )
            silent = normalize_video(sound, root / "silent.mp4", require_silent=True)
            self.assertFalse(silent["has_audio"])
            with self.assertRaises(ValueError):
                normalize_video(
                    sound,
                    root / "invalid.mp4",
                    require_silent=True,
                    preserve_audio=True,
                )
            with self.assertRaisesRegex(ValueError, "Incompatible"):
                normalize_video(
                    sound,
                    root / "reject.mp4",
                    require_silent=True,
                    policy=replace(STRICT, transcode_incompatible=False),
                )
            self.assertFalse((root / "reject.mp4").exists())

    def test_packet_vfr_and_hdr(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            src = video(root / "source.mp4")
            vfr = root / "vfr.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    src,
                    "-vf",
                    "select=not(eq(n\\,9))",
                    "-fps_mode",
                    "vfr",
                    "-c:v",
                    "libx264",
                    vfr,
                ],
                check=True,
            )
            hdr = root / "hdr.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    src,
                    "-c",
                    "copy",
                    "-bsf:v",
                    "h264_metadata=transfer_characteristics=16",
                    "-color_trc",
                    "smpte2084",
                    hdr,
                ],
                check=True,
            )
            for media, key in [(vfr, "is_vfr"), (hdr, "is_hdr")]:
                self.assertTrue(video_info(media)[key])
                with self.assertRaisesRegex(ValueError, "VFR/HDR"):
                    normalize_video(media, root / "new.mp4")
                self.assertFalse((root / "new.mp4").exists())
            self.assertIsNone(video_info(vfr, policy=LEGACY)["is_vfr"])
            with self.assertRaises(ValueError):
                MediaPolicy(check_packet_pts=False)

    def test_exclusive_publish_in_both_modes(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            src = video(root / "source.mp4")
            for index, policy in enumerate([STRICT, LEGACY]):
                dst = root / f"published-{index}.mp4"

                def publish(dst=dst, policy=policy):
                    try:
                        normalize_video(src, dst, policy=policy)
                    except FileExistsError:
                        return False
                    return True

                with ThreadPoolExecutor(2) as pool:
                    jobs = [pool.submit(publish) for _ in range(2)]
                    self.assertEqual(sorted(j.result() for j in jobs), [False, True])
                self.assertEqual(dst.read_bytes(), src.read_bytes())


class CompleteDraft(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root / "staging"
        self.final = self.root / "published"
        self.stage.mkdir()
        (self.stage / "media").mkdir()
        self.video = video(self.stage / "media/source.mp4")
        span = {"start": 0, "duration": 1000000}
        self.data = {
            "id": "D",
            "name": "fixture",
            "duration": 1000000,
            "tracks": [
                {
                    "type": "video",
                    "segments": [
                        {
                            "id": "s",
                            "material_id": "v",
                            "source_timerange": span,
                            "target_timerange": span,
                        }
                    ],
                }
            ],
            "materials": {
                "videos": [
                    {
                        "id": "v",
                        "type": "video",
                        "path": str(self.final / "media/source.mp4"),
                        "duration": 1000000,
                    }
                ]
            },
        }
        self.meta = {
            "draft_id": "D",
            "draft_name": "fixture",
            "tm_duration": 1000000,
            "draft_materials": [
                {
                    "type": 0,
                    "value": [{"file_Path": str(self.final / "media/source.mp4")}],
                }
            ],
        }
        (self.stage / "draft_meta_info.json").write_text(json.dumps(self.meta))
        self.verify()

    def verify(self):
        for name in ("draft_content.json", "draft_info.json"):
            (self.stage / name).write_text(json.dumps(self.data))
        return require_export_safe(self.stage, self.data, final_draft_dir=self.final)

    def test_external_valid_video_rejected(self):
        external = self.root / "external.mp4"
        external.write_bytes(self.video.read_bytes())
        self.data["materials"]["videos"][0]["path"] = str(external)
        with self.assertRaisesRegex(ValueError, "outside draft"):
            self.verify()

    def test_staging_absolute_video_path_rejected_before_publication(self):
        self.data["materials"]["videos"][0]["path"] = str(self.video)
        with self.assertRaisesRegex(ValueError, "outside draft publication directory"):
            self.verify()

    def test_staging_absolute_symlink_and_indirect_links_rejected(self):
        media = self.stage / "media"
        (media / "stale").symlink_to(self.video)
        (self.stage / "media-alias").symlink_to("media", target_is_directory=True)
        (media / "indirect").symlink_to("stale")
        self.data["materials"]["videos"][0]["path"] = "media-alias/indirect"
        with self.assertRaisesRegex(ValueError, "symlink outside draft after publication"):
            self.verify()

        # Also reject an unreferenced stale link shipped alongside a valid reference.
        self.data["materials"]["videos"][0]["path"] = str(self.final / "media/source.mp4")
        with self.assertRaisesRegex(ValueError, "symlink outside draft after publication"):
            self.verify()

    def test_resources_remain_readable_after_exclusive_rename(self):
        media = self.stage / "media"
        (self.stage / "links").mkdir()
        (self.stage / "links/video").symlink_to("../media/source.mp4")
        (media / "published-link").symlink_to(self.final / "links/video")
        published = self.final / "media/published-link"
        self.data["materials"]["videos"][0]["path"] = str(published)
        expected = self.video.read_bytes()
        self.verify()
        rename_exclusive(self.stage, self.final)
        self.assertFalse(self.stage.exists())
        self.assertEqual(published.read_bytes(), expected)
        data = json.loads((self.final / "draft_info.json").read_text())
        self.assertTrue(all(check["passed"] for check in require_export_safe(self.final, data)))

    def test_missing_audio_rejected(self):
        self.data["materials"]["audios"] = [
            {"id": "a", "path": "media/missing.wav", "duration": 1000000}
        ]
        self.data["tracks"].append(
            {
                "type": "audio",
                "segments": [
                    dict(self.data["tracks"][0]["segments"][0], material_id="a")
                ],
            }
        )
        with self.assertRaisesRegex(ValueError, "missing.wav"):
            self.verify()

    def test_absent_or_invalid_meta_rejected(self):
        entry = self.stage / "draft_meta_info.json"
        entry.unlink()
        with self.assertRaisesRegex(ValueError, "draft_meta_info.json"):
            self.verify()
        for value in (
            "broken JSON",
            "[]",
            "{}",
            json.dumps(dict(self.meta, draft_id="wrong")),
        ):
            with self.subTest(value=value):
                entry.write_text(value)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_font_image_animation_and_symlink_escape(self):
        materials = self.data["materials"]
        (self.stage / "escape").symlink_to(self.root, target_is_directory=True)
        (self.root / "font.otf").write_bytes(b"external")
        for kind, records, match in [
            (
                "videos",
                [{"type": "photo", "id": "p", "path": "media/missing.png"}],
                "missing.png",
            ),
            (
                "texts",
                [{"font_path": "escape/font.otf", "content": "{}"}],
                "outside draft",
            ),
            (
                "texts",
                [
                    {
                        "content": json.dumps(
                            {"styles": [{"font": {"path": "missing.otf"}}]}
                        )
                    }
                ],
                "missing.otf",
            ),
            (
                "texts",
                [{"fonts": [{"path": "missing.otf"}], "content": "{}"}],
                "missing.otf",
            ),
            (
                "material_animations",
                [{"animations": [{"path": "effects/absent"}]}],
                "effects/absent",
            ),
        ]:
            with self.subTest(kind=kind, match=match):
                prior = materials.get(kind, [])
                materials[kind] = prior + records
                with self.assertRaisesRegex(ValueError, match):
                    self.verify()
                materials[kind] = prior
        (self.stage / "escape").unlink()
        payload = self.stage / "effects/in"
        payload.mkdir(parents=True)
        materials["material_animations"] = [
            {"animations": [{"path": str(self.final / "effects/in")}]}
        ]
        (payload / "config.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "content.json"):
            self.verify()
        (payload / "content.json").write_text("{}")
        self.verify()
        (payload / "asset").symlink_to(self.root / "font.otf")
        with self.assertRaisesRegex(ValueError, "linked animation payload"):
            self.verify()

    def test_strict_reprobes_legacy_vfr_metadata(self):
        vfr = self.stage / "media/vfr.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                self.video,
                "-vf",
                "select='not(eq(n,9))'",
                "-fps_mode",
                "vfr",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-profile:v",
                "high",
                "-movflags",
                "+faststart",
                vfr,
            ],
            check=True,
        )
        legacy = video_info(vfr, policy=LEGACY)
        self.assertIsNone(legacy["is_vfr"])
        self.assertEqual(media_errors(vfr, legacy, policy=LEGACY), [])
        for metadata in (legacy, {k: v for k, v in legacy.items() if k != "is_vfr"}):
            self.assertIn(
                "VFR presentation timestamps",
                media_errors(vfr, metadata, policy=STRICT),
            )
