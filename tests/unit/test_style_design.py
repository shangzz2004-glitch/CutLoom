import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from itertools import combinations

from PIL import Image, ImageChops, ImageStat
from _support import ENV, FIXTURES


class StyleDesign(unittest.TestCase):
    sample = FIXTURES / "style-candidates-sample.json"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.spec = self.tmp / "spec.json"
        self.profiles = self.tmp / "profiles"

    def cli(self, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "editing_kit.cli", *map(str, args), "--json"],
            env=ENV,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(result["ok"], code == 0)
        return result

    def test_review_files_and_contrast(self):
        frame = self.tmp / "white.jpg"
        Image.new("RGB", (240, 120), "white").save(frame)
        for name, args in (("gradient", []), ("image", ["--frame", frame])):
            out = self.tmp / name
            report = self.cli("style-preview", self.sample, "--out", out, *args)
            board = (out / "style-board.html").read_text()
            for row in report["candidates"]:
                filename = row["id"] + ".png"
                self.assertIn(f'src="{filename}"', board)
                with Image.open(out / filename) as img:
                    self.assertEqual(img.size, (1080, 1920))
                self.assertTrue(row["resolved_font"])
                self.assertIn("emphasis", row["contrast_ratio"])
            with Image.open(out / "comparison.png") as img:
                self.assertEqual(img.size, (2160, 1920))
            white = report["candidates"][1]
            self.assertEqual(white["meets_4_5"]["subtitle"], name == "gradient")
            if name == "image":
                self.assertEqual(white["contrast_ratio"]["subtitle"], 1)

    def test_directed_grades_and_layouts_change_pixels_independently(self):
        from editing_kit.editorial.style_preview import directed_background, render

        spec = json.loads(self.sample.read_text())
        row = spec["candidates"][0]
        base = Image.new("RGB", (360, 640), (167, 153, 148))
        face = (0, 103, 360, 332)
        graded = [
            directed_background(base, {"grade": grade}, "classic")
            for grade in (
                "neutral",
                "documentary-warm",
                "editorial-cool",
                "punchy-bright",
            )
        ]
        for first, second in combinations(graded, 2):
            delta = ImageChops.difference(first, second)
            self.assertGreater(sum(ImageStat.Stat(delta).mean) / 3, 3)
        frames = []
        for layout in (
            "classic",
            "interview-magazine",
            "explainer-card",
            "hook-conversion",
        ):
            direction = dict(layout_archetype=layout, bottom_scrim=0)
            frame, report = render(
                base,
                dict(row, visual_direction=direction),
                spec["sample_text"],
                self.tmp,
            )
            self.assertEqual(frame.crop(face).tobytes(), base.crop(face).tobytes())
            self.assertIn("subtitle", report["contrast_ratio"])
            frames.append(frame)
        for first, second in combinations(frames, 2):
            delta = ImageChops.difference(first, second)
            self.assertGreater(sum(ImageStat.Stat(delta).mean) / 3, 5)

    def test_scrim_strength_and_contrast_on_composited_panel(self):
        from editing_kit.editorial.style_preview import (
            directed_background,
            render,
            contrast,
        )

        spec = json.loads(self.sample.read_text())
        base = Image.new("RGB", (360, 640), "white")
        dark = directed_background(base, {"bottom_scrim": 0.7}, "classic")
        self.assertEqual(dark.getpixel((0, 400)), (255, 255, 255))
        self.assertLess(dark.getpixel((0, 639))[0], 80)
        with self.assertRaises(ValueError):
            directed_background(base, {"bottom_scrim": 0.9}, "classic")
        row = dict(
            spec["candidates"][0],
            visual_direction={"layout_archetype": "hook-conversion"},
        )
        img, report = render(base, row, spec["sample_text"], self.tmp)
        expected = contrast(img, (27, 427, 30, 432), "#11151A")
        self.assertEqual(report["contrast_ratio"]["emphasis"], round(expected, 3))

    def test_video_frame_falls_back_to_first_frame(self):
        frame = self.tmp / "single.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=white:s=128x96:r=25",
                "-frames:v",
                "1",
                str(frame),
            ],
            check=True,
        )
        out = self.tmp / "frames"
        result = self.cli("style-preview", self.sample, "--out", out, "--frame", frame)
        self.assertEqual(result["candidates"][1]["contrast_ratio"]["subtitle"], 1)
        with Image.open(out / "leaf-lab.png") as img:
            self.assertEqual(img.getpixel((0, 0)), (255, 255, 255))

    def init(self, *args, code=0):
        return self.cli(
            "profile-init", self.spec, "--out-dir", self.profiles, *args, code=code
        )

    def select(self, sid="field-notes"):
        self.spec.write_text(
            json.dumps(
                dict(
                    candidates_file=str(self.sample),
                    candidate_id=sid,
                    profile_id="tea-class",
                )
            )
        )

    def test_strategies_and_exclusive_publication(self):
        self.select()
        self.init()
        target = self.profiles / "tea-class"
        self.cli("profile-check", target)
        self.assertTrue((target / "cases/examples.md").is_file())
        self.init(code=1)
        self.select("leaf-lab")
        self.init("--force")
        self.cli("profile-check", target)
        spec = dict(
            profile=json.loads((target / "profile.json").read_text()),
            style=dict(id="leaf-lab", strategy="editorial_em"),
        )
        self.spec.write_text(json.dumps(spec))
        self.init("--force")
        self.cli("profile-check", target)
        spec["style"]["strategy"] = "unknown"
        self.spec.write_text(json.dumps(spec))
        self.init("--force", code=1)
        self.cli("profile-check", target)
        spec["profile"]["profile_id"] = "invalid-new"
        self.spec.write_text(json.dumps(spec))
        self.init(code=1)
        self.assertFalse((self.profiles / "invalid-new").exists())

    def test_profile_checks(self):
        for pid in ("talking-head-vertical", "editorial-landscape", "commercial-montage"):
            self.assertEqual(self.cli("profile-check", pid)["profile_id"], pid)
        self.select()
        self.init()
        target = self.profiles / "tea-class"
        relocated = self.tmp / "送审目录"
        target.rename(relocated)
        target = relocated
        self.cli("profile-check", target)
        md = target / "styles/field-notes.md"
        md.unlink()
        self.assertIn(md.name, str(self.cli("profile-check", target, code=1)["errors"]))
        for path in (
            "/" + "Users" + "/xxx",
            "/" + "home" + "/xxx",
            "C:" + chr(92) + "Users" + chr(92) + "xxx",
        ):
            md.write_text(path)
            self.assertIn(
                "本机路径", str(self.cli("profile-check", target, code=1)["errors"])
            )
        md.write_text("")
        style = md.with_suffix(".json")
        style.write_text('{"id":"other","strategy":"editorial_em"}')
        self.assertIn("标识", str(self.cli("profile-check", target, code=1)["errors"]))
        style.write_text("{}")
        self.assertIn(
            "strategy", str(self.cli("profile-check", target, code=1)["errors"])
        )
        (target / "profile.json").write_text("{}")
        self.assertIn(
            "client_style", str(self.cli("profile-check", target, code=1)["errors"])
        )
