import inspect
import json
import tempfile
import unittest
from pathlib import Path

from _media_fixtures import video
from _support import ROOT
from test_jianying_writer_verify import fixture

from editing_kit.jianying import (
    apply_camera_framing,
    compile_draft,
    make_side_shift_framing,
    verify_draft,
)
from editing_kit.jianying._primitives import us
from editing_kit.jianying.keyframes import (
    make_camera_zoom_keyframes,
    make_keyframe_channel,
    make_slow_camera_drift_keyframes,
)


class CameraFraming(unittest.TestCase):
    def test_endpoint_contract(self):
        drift = make_slow_camera_drift_keyframes
        self.assertEqual(inspect.signature(drift).parameters["easing"].default, "linear")
        duration = us(4 / 30, 30) - us(2 / 30, 30)
        self.assertEqual(duration, 66666)
        for easing in ("linear", "ease_in_out", "ease_in", "ease_out", "sine", "cubic_bezier"):
            with self.subTest(easing=easing):
                channels = drift(duration_us=duration, fps=30, easing=easing, end_y=.04)
                self.assertEqual([ch["property_type"] for ch in channels],
                                 ["KFTypeScaleX", "KFTypeScaleY", "KFTypePositionY"])
                for ch in channels:
                    self.assertEqual([k["time_offset"] for k in ch["keyframe_list"]], [0, duration])
        self.assertEqual(len(drift(1)), 2)
        self.assertEqual(drift(2 / 30, fps=30)[0]["keyframe_list"][-1]["time_offset"], 66667)
        for kwargs in ({}, {"duration_us": True}, {"duration_us": 0},
                       {"duration_us": 1.5}, {"duration_us": 1, "seg_dur_sec": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                drift(**kwargs)

    def test_static_framing_preserves_other_animation(self):
        alpha = {"property_type": "KFTypeGlobalAlpha"}
        seg = {"clip": {"rotation": 10}, "common_keyframes": [
            *make_slow_camera_drift_keyframes(1, end_x=.06, end_y=.02),
            {"property_type": "KFTypeRotation"}, alpha,
        ]}
        for side, x in (("right", .20), ("left", -.20)):
            framing = make_side_shift_framing(side=side, shift_y=.03)
            self.assertEqual(framing, {"scale": 1.24, "x": x, "y": .03})
            self.assertIs(apply_camera_framing(seg, **framing), seg)
            self.assertEqual(seg["clip"], {"scale": {"x": 1.24, "y": 1.24},
                                          "transform": {"x": x, "y": .03}, "rotation": 0.0})
            self.assertEqual(seg["common_keyframes"], [alpha])
        for kwargs in ({"side": "middle"}, {"shift_x": 0}, {"shift_x": -.2},
                       {"scale": 1.1}, {"shift_y": .25}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                make_side_shift_framing(**kwargs)
        with self.assertRaises(ValueError):
            apply_camera_framing(seg, scale=1.1, x=.11)


class CompiledCamera(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan, self.assets = fixture(self.root)
        self.stage, self.final = self.root / "stage", self.root / "final"

    def compile(self):
        compile_draft(self.plan, self.assets, "macos-11x", self.stage, self.final)
        return json.loads((self.stage / "draft_info.json").read_text())

    def test_writer_uses_exact_nonzero_cut_at_30fps(self):
        self.plan["fps"] = 30
        first, second = self.plan["decisions"]
        self.plan["decisions"] = [dict(first, end_us=566667), dict(second, end_us=866667),
                                  dict(first, source_id="s2", end_us=566666)]
        for shot in self.plan["decisions"]:
            shot["evidence"] = dict(shot["evidence"], source_id=shot["source_id"], end_us=shot["end_us"])
        self.assets["sources"]["s2"] = dict(self.assets["sources"]["s0"])
        video(self.root / "source30.mp4", fps="30")
        for source in self.assets["sources"].values():
            source["path"] = "source30.mp4"
        draft = self.compile()
        shot = draft["tracks"][0]["segments"][1]
        self.assertEqual(shot["target_timerange"], {"start": 566667, "duration": 866666})
        for ch in shot["common_keyframes"]:
            self.assertEqual([k["time_offset"] for k in ch["keyframe_list"]], [0, 866666])
        report = verify_draft(self.stage, "strict", self.final)
        self.assertTrue(report["ok"], report["errors"])

    def test_verify_static_and_animated_framing(self):
        data = self.compile()
        first, second = data["tracks"][0]["segments"]
        duration = first["target_timerange"]["duration"]

        def check(error=None):
            for name in ("draft_info.json", "draft_content.json"):
                (self.stage / name).write_text(json.dumps(data))
            report = verify_draft(self.stage, "strict", self.final)
            self.assertEqual(report["ok"], error is None, report["errors"])
            if error:
                self.assertIn(error, str(report["errors"]))

        apply_camera_framing(first, scale=1.)
        apply_camera_framing(second, scale=1.20)
        check()
        apply_camera_framing(first, **make_side_shift_framing(side="left"))
        check()
        first["clip"]["transform"]["x"] = -.25
        check("黑边")
        apply_camera_framing(first)
        first["common_keyframes"] = make_slow_camera_drift_keyframes(duration_us=duration)
        check()
        first["common_keyframes"] = make_camera_zoom_keyframes(1, .12, .88, ramp=.16, x=.1)
        self.assertTrue(all(len(ch["keyframe_list"]) == 6 for ch in first["common_keyframes"]))
        check()
        for count, step in ((5, 240000), (4, 40000), (7, 140000), (3, 500000)):
            with self.subTest(count=count, step=step):
                points = [(i * step, 1 + i / 100) for i in range(count)]
                first["common_keyframes"] = [make_keyframe_channel(p, points, duration)
                                             for p in ("KFTypeScaleX", "KFTypeScaleY")]
                check(None if step == 500000 else "主轨相机关键帧过密")

    def assert_four_second_shot_rejects_points(self, points):
        video(self.root / "long.mp4", duration=4, fps="25")
        self.assets["sources"]["s0"]["path"] = "long.mp4"
        self.plan["decisions"][0]["end_us"] = 4_000_000
        self.assets["audio"][0]["end_us"] = 2_000_000
        self.plan["output_duration_us"] = 5_000_000
        data = self.compile()
        shot = data["tracks"][0]["segments"][0]
        shot["common_keyframes"] = [make_keyframe_channel(p, points, 4_000_000)
                                    for p in ("KFTypeScaleX", "KFTypeScaleY")]
        for name in ("draft_info.json", "draft_content.json"):
            (self.stage / name).write_text(json.dumps(data))
        report = verify_draft(self.stage, "strict", self.final)
        self.assertFalse(report["ok"])
        self.assertIn("主轨相机关键帧过密", str(report["errors"]))

    def test_seven_widely_spaced_points_exceed_channel_limit(self):
        points = [(i * 600_000, 1 + i / 100) for i in range(7)]
        self.assert_four_second_shot_rejects_points(points)

    def test_long_hold_after_local_camera_burst(self):
        points = [(0, 1.00), (80_000, 1.20), (160_000, 1.00),
                  (240_000, 1.20), (320_000, 1.00), (4_000_000, 1.00)]
        self.assert_four_second_shot_rejects_points(points)

    def test_30fps_zoom_window_tolerates_one_us_quantization(self):
        from editing_kit.jianying.verify import _dense_camera_window
        dur = us(41 / 30, 30) - us(16 / 30, 30)
        self.assertEqual(dur, 833_334)
        channels = make_camera_zoom_keyframes(dur / 1e6, start=0.1, end=0.7, ramp=0.2, zoom=1.2, fps=30)
        self.assertEqual(channels[0]["keyframe_list"][-1]["time_offset"], 833_333)
        for ch in channels:
            self.assertFalse(_dense_camera_window(ch["keyframe_list"], ch["property_type"], dur))
