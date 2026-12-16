import copy
import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from _media_fixtures import video
from _support import ROOT, system_test_font
from test_jianying_writer_verify import fixture
from editing_kit.editorial.validation import load_json
from editing_kit.jianying import compile_draft, verify_draft
from editing_kit.jianying import calibration as cal
from editing_kit.jianying.verify import read_segment_bounds
from editing_kit.media.shot_handles import ShotCatalog
from editing_kit.media.visual_timeline import OVERLAY
from editing_kit.motion.remotion import RemotionAdapter


def source_row(path, source_id, key, start, duration, candidates):
    return dict(source_id=source_id, source_path=str(path), source_duration_us=duration,
                shots=[dict(shot_id=key, source_start_us=start, source_end_us=start + 1_000_000,
                            lead_handle_us=300_000, tail_handle_us=500_000, tags=["人物", "近景"],
                            mood="平静", camera_motion="固定", candidates=candidates)])


class CatalogDraft(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan, self.assets = fixture(self.root)
        a = video(self.root / "primary.mp4", fps="25", duration=3)
        b = video(self.root / "alternative.mp4", fps="25", duration=4)
        self.rows = [source_row(a, "s0", "A", 400_003, 3_000_000, ["B"]),
                     source_row(b, "alt", "B", 1_200_009, 4_000_000, [])]
        self.assets["shot_catalog"] = {"sources": self.rows}
        self.assets["sources"]["s0"]["path"] = str(a)
        self.plan["decisions"][0].update(shot_id="A", start_us=400_003, end_us=1_400_003)
        self.assets["broll"] = [dict(shot_id="A", start_us=0, end_us=1_000_000)]

    def compile(self, name):
        stage, final = self.root / name, self.root / (name + "-final")
        compile_draft(self.plan, self.assets, "macos-11x", stage, final)
        return stage, final

    def test_full_source_main_broll_and_cross_file_replacement(self):
        for selected, start, duration in (("A", 400_003, 3_000_000), ("B", 1_200_009, 4_000_000)):
            with self.subTest(selected=selected):
                if selected == "B":
                    (self.root / "catalog.json").write_text(json.dumps(self.assets["shot_catalog"]))
                    self.assets["shot_catalog"] = "catalog.json"
                self.assets["broll"][0]["candidate_id"] = selected
                stage, final = self.compile(selected)
                d = load_json(stage / "draft_info.json")
                meta = load_json(stage / "draft_meta_info.json")
                mats = {m["id"]: m for m in d["materials"]["videos"]}
                library = {m["id"]: m for m in meta["draft_materials"][0]["value"]}
                main = d["tracks"][0]["segments"][0]
                self.assertEqual(main["source_timerange"], {"start": 400_003, "duration": 1_000_000})
                self.assertEqual(mats[main["material_id"]]["duration"], 3_000_000)
                seg = next(t for t in d["tracks"] if t["name"] == OVERLAY)["segments"][0]
                mat = mats[seg["material_id"]]
                self.assertEqual(mat["duration"], duration)
                self.assertEqual(seg["source_timerange"], {"start": start, "duration": 1_000_000})
                self.assertGreaterEqual(start, 300_000)
                self.assertGreaterEqual(duration - start - 1_000_000, 500_000)
                binding = meta["editing_kit"]["shot_bindings"][seg["id"]]
                self.assertEqual(set(binding["materials"]), {"A", "B"})
                self.assertEqual(binding["materials"][selected], mat["id"])
                for key, mid in binding["materials"].items():
                    m = mats[mid]
                    original = self.rows["AB".index(key)]
                    item = library[m["local_material_id"]]
                    self.assertEqual(m["source_path"], original["source_path"])
                    self.assertEqual(item["duration"], original["source_duration_us"])
                    bundled = stage / Path(item["file_Path"]).relative_to(final)
                    self.assertTrue(bundled.is_file())
                report = verify_draft(stage, "strict", final)
                self.assertTrue(report["ok"], report["errors"])
                self.assertTrue(next(c for c in report["checks"] if c["name"] == "shot_handles")["passed"])

    def test_readback_detects_trim_and_candidate_metadata_tampering(self):
        stage, final = self.compile("stage")
        d = load_json(stage / "draft_info.json")
        seg = next(t for t in d["tracks"] if t["name"] == OVERLAY)["segments"][0]
        seg["source_timerange"]["start"] += 1
        for name in ("draft_info.json", "draft_content.json"):
            (stage / name).write_text(json.dumps(d))
        self.assertIn("实际源区间", str(verify_draft(stage, "strict", final)["errors"]))
        path = stage / "draft_meta_info.json"
        meta = load_json(path)
        del meta["editing_kit"]["shot_bindings"][seg["id"]]["materials"]["B"]
        path.write_text(json.dumps(meta))
        self.assertIn("候选素材绑定", str(verify_draft(stage, "strict", final)["errors"]))

    def test_legacy_and_derived_boundaries(self):
        from test_motion_router import make_spec, movie
        from editing_kit.motion.alpha_verify import verify_alpha
        from editing_kit.motion.contracts import render_result

        del self.assets["broll"], self.assets["shot_catalog"], self.plan["decisions"][0]["shot_id"]
        self.plan["profile"] = "editorial-landscape"
        pack = self.plan["packaging"][0]
        pack.update(layout="title_card", engine="remotion", end_us=1_519_000,
                    reading_us=300_000, person_protection=[dict(x=0, y=0, width=.01, height=.01)])
        self.plan["packaging"] = [pack]
        self.assets["text"] = {"0": dict(y=-.1, px=40, role="flower")}
        entry = self.root / "entry.tsx"
        entry.write_text("// local fixture")
        spec = make_spec(entry, (1920, 1080), 13)
        artifact = movie(self.root, spec)
        self.assets["motion"] = {"0": dict(spec=spec, result=render_result(
            spec, artifact, "fixture", verify_alpha(artifact, spec)))}
        stage, final = self.compile("overlay")
        draft = load_json(stage / "draft_info.json")
        seg = next(t for t in draft["tracks"] if t["name"].startswith("motion|"))["segments"][0]
        material = next(m for m in draft["materials"]["videos"] if m["id"] == seg["material_id"])
        self.assertEqual(material.pop("editable_boundary"), "derived_fixed")
        # Old motion layers omitted the optional boundary marker.
        for name in ("draft_info.json", "draft_content.json"):
            (stage / name).write_text(json.dumps(draft))
        report = verify_draft(stage, "strict", final)
        self.assertTrue(report["ok"], report["errors"])
        self.assertFalse(any(c["name"] == "shot_handles" for c in report["checks"]))
        required = verify_draft(stage, "strict", final, require_shot_handles=True)
        self.assertIn("缺少实拍镜头余量绑定", str(required["errors"]))

    def test_invalid_catalog_and_missing_handles(self):
        for changes in (dict(lead_handle_us=400_004), dict(tail_handle_us=2_000_000),
                        dict(candidates=["A"]), dict(candidates=["missing"]), dict(tags=[]),
                        dict(source_end_us=400_003), dict(shot_id="B"), dict(lead_handle_us=0)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                rows = copy.deepcopy(self.rows)
                rows[0]["shots"][0].update(changes)
                ShotCatalog({"sources": rows}).choices("A", "A")

    def test_wrong_full_length_or_shortened_source_is_rejected_atomically(self):
        self.rows[1]["source_duration_us"] += 1
        with self.assertRaisesRegex(ValueError, "完整源片"):
            self.compile("bad")
        self.assertFalse((self.root / "bad").exists())
        self.rows[1]["source_duration_us"] -= 1
        self.assets["sources"]["s0"].update(editable_boundary="derived_fixed")
        with self.assertRaisesRegex(ValueError, "派生贴层"):
            self.compile("derived")
        self.assets["sources"]["s0"] = "source.mp4"
        with self.assertRaisesRegex(ValueError, "主轨路径"):
            self.compile("wrong-path")


def raster_bounds(bounds):
    # Overscan includes the entire zoomed source rectangle outside the canvas.
    left, top, right, bottom = (round(value) for value in bounds)
    mask = Image.new("1", (right - left + 4, bottom - top + 4))
    ImageDraw.Draw(mask).rectangle((2, 2, right - left + 1, bottom - top + 1), fill=1)
    x0, y0, x1, y1 = mask.getbbox()
    return (x0 + left - 2, y0 + top - 2, x1 + left - 2, y1 + top - 2)


class CanvasCalibration(unittest.TestCase):
    def test_two_canvases_three_font_policies(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            plan["packaging"] = plan["packaging"][:1]
            face = str(system_test_font())
            styles_root = root / "profiles"
            profile = styles_root / "commercial-montage"
            shutil.copytree(ROOT / "profiles" / "commercial-montage", profile)
            styles = profile / "styles"
            base_style = load_json(styles / "default-commercial.json")
            for strategy in ("commercial_px", "talking_head_measured", "editorial_em"):
                name = strategy.replace("_", "-")
                style = dict(base_style, strategy=strategy, id=name)
                (styles / (name + ".json")).write_text(json.dumps(style))
            portrait = video(root / "portrait.mp4", width=180, height=320, fps="25")
            for w, h in ((1920, 1080), (1080, 1920)):
                plan["canvas"] = dict(width=w, height=h)
                for source in assets["sources"].values():
                    source["path"] = str(portrait if w < h else root / "source.mp4")
                plan["decisions"][0]["camera"] = dict(mode="push_in", start_scale=1.15, end_scale=1.35,
                                                     start_x=.04, end_x=.12, start_y=-.06, end_y=.02)
                for strategy in ("commercial_px", "talking_head_measured", "editorial_em"):
                    with self.subTest(canvas=(w, h), strategy=strategy):
                        assets["style"] = strategy.replace("_", "-")
                        text, px = plan["packaging"][0]["text"], 47.0
                        cx, cy = w * .41 + .25, h * .37 + .75
                        uniform = {"on": True, "value": 1.25}
                        cfg = dict(px=px, render_center=[cx/w, cy/h], render_scale=[1.1, 1.1],
                                   uniform_scale=uniform)
                        cfg["keyframes"] = [dict(property_type="KFTypeScale" + axis,
                                                 points_us=[[0, 1.1/1.25], [1_000_000, 1.3/1.25]])
                                            for axis in ("X", "Y")]
                        calibration_face = ImageFont.truetype(face, 1000)
                        ratio = min(1.05, max(.8, sum(calibration_face.getbbox(c)[3] -
                                    calibration_face.getbbox(c)[1] for c in "中国人说话分寸道师国永") / 11000))
                        em = px / {"commercial_px": .84, "talking_head_measured": 1, "editorial_em": ratio}[strategy]
                        font = ImageFont.truetype(face, math.floor(em+.5))
                        left, top, right, bottom = font.getbbox(text)
                        box_w = max(font.getlength(text), right-left) * 1.05
                        box_h = (bottom-top) * 1.12
                        if strategy == "talking_head_measured":
                            cfg["geometry"] = dict(cx=cx, baseline=cy+(bottom-top)/2, runs=[
                                dict(text=text, size=px, ascent=bottom-top, descent=0, fontLoaded=True)])
                        assets["text"] = {"0": cfg}
                        name = str(w) + strategy
                        stage, final = root / name, root / (name + "-final")
                        with patch("editing_kit.editorial.profiles._profile_root", return_value=styles_root):
                            compile_draft(plan, assets, "macos-11x", stage, final)
                            report = verify_draft(stage, "strict", final)
                        self.assertTrue(report["ok"], report["errors"])
                        draft = load_json(stage / "draft_info.json")
                        seg = next(t for t in draft["tracks"] if t["name"].startswith("flower|"))["segments"][0]
                        mat = next(m for m in draft["materials"]["texts"] if m["id"] == seg["material_id"])
                        size = json.loads(mat["content"])["styles"][0]["size"]
                        unit = (5.04 if w < h else 11.5)
                        factor = {"commercial_px": unit, "talking_head_measured": min(w,h)/144,
                                  "editorial_em": ratio*11.5/.912}[strategy]
                        errors = [abs(size * factor - px),
                                  abs(cal.render_font_px(strategy, size, w, h, font=face) - px)]
                        self.assertEqual(seg["uniform_scale"], uniform)
                        self.assertAlmostEqual(seg["clip"]["scale"]["x"], 1.1/1.25)
                        main = draft["tracks"][0]["segments"][0]
                        video_mat = next(m for m in draft["materials"]["videos"] if m["id"] == main["material_id"])
                        for time in (0, 500_000, 1_000_000):
                            f = time / 1_000_000
                            ts = 1.1 + .2*f
                            expected = (cx-box_w*ts/2, cy-box_h*ts/2, cx+box_w*ts/2, cy+box_h*ts/2)
                            actual = read_segment_bounds(seg, mat, plan["canvas"], time, strategy=strategy,
                                resolve_font=lambda p: stage / Path(p).relative_to(final))
                            errors.extend(abs(a-b) for a,b in zip(actual, raster_bounds(expected)))
                            vs = 1.15+.2*f
                            vx, vy = (.52+.04*f)*w, (.53-.04*f)*h
                            expected = (vx-w*vs/2, vy-h*vs/2, vx+w*vs/2, vy+h*vs/2)
                            actual = read_segment_bounds(main, video_mat, plan["canvas"], time)
                            errors.extend(abs(a-b) for a,b in zip(actual, raster_bounds(expected)))
                        self.assertLessEqual(max(errors), 1.0, (name, errors))
                        print(f"{w}x{h} {strategy}: max error {max(errors):.3g} px")

    def test_scale_and_position_inverses(self):
        self.assertEqual(cal.native_center(0, 0), (-1, 1))
        self.assertEqual(cal.render_center(1, -1), (1, 1))
        for on in (True, False):
            uniform = {"on": on, "value": 2.}
            native = cal.native_scale(1.25, .75, uniform)
            self.assertEqual(native, (.625, .375) if on else (1.25, .75))
            self.assertEqual(cal.render_scale(*native, uniform), (1.25, .75))


class RemotionProbe(unittest.TestCase):
    def test_cli_without_project_and_project_install(self):
        cli = RemotionAdapter()
        header = "@remotion/cli 4.0.550\nCommands"
        cases = [
            ([(0, "No Remotion packages found"), (0, header)], "4.0.550"),
            ([(1, "no package.json"), (1, header), (0, header)], "4.0.550"),
            ([(0, "On version: 4.0.123\n- @remotion/cli")], "4.0.123"),
            ([(1, "4.0.999"), (0, "unknown tool v4.0.550"), (0, "help")], None),
        ]
        for results, expected in cases:
            with self.subTest(results=results), patch("editing_kit.motion.adapters.executable", return_value="remotion"):
                runs = [subprocess.CompletedProcess([], rc, out, "") for rc, out in results]
                with patch("editing_kit.motion.adapters.subprocess.run", side_effect=runs) as run:
                    result = cli.probe()
                self.assertEqual(result["version"], expected)
                self.assertEqual(result["available"], bool(expected))
                self.assertEqual(run.call_count, len(results))
                if expected:
                    self.assertIn("node_modules", result["detail"])
