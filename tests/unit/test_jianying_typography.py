import json
import unittest

from _support import system_test_font

from editing_kit.jianying import typography as ty
from editing_kit.jianying.keyframes import (
    make_audio_volume_keyframes,
    make_camera_zoom_keyframes,
    make_mid_dim_keyframes,
    make_slow_camera_drift_keyframes,
)

FONT = system_test_font()


class Typography(unittest.TestCase):
    def test_non_bmp_ranges_and_split_surrogate(self):
        runs = [{"text": s, "font": FONT, "px": 56} for s in ["A🙂", "𠀀", "B"]]
        content = json.loads(ty.make_rich_text_material(runs)["content"])
        self.assertEqual(
            [s["range"] for s in content["styles"]], [[0, 3], [3, 5], [5, 6]]
        )
        self.assertEqual([txt for _, txt in ty.rich_runs(content)], ["A🙂", "𠀀", "B"])
        for end in (1, 2, 4):
            content["styles"][0]["range"][1] = end
            with self.assertRaises(ValueError):
                list(ty.rich_runs(content))

    def test_fonts_and_three_calibrations(self):
        self.assertEqual(ty.verify_font_glyphs(FONT, "A\U0010ffff"), ["\U0010ffff"])
        self.assertEqual(ty.native_size("montage_canvas", 50.4, 1080, 1920), 10)
        self.assertEqual(ty.native_size("montage_canvas", 115, 1920, 1080), 10)
        with self.assertRaises(ValueError):
            ty.native_size("montage_canvas", 50.4, 1080, 1920, px_per_unit=9)
        runs = [{"text": "Test", "font": FONT, "px": 50.4}]
        w, _ = ty.measure_runs_exact(runs)
        self.assertAlmostEqual((ty.left_x_to_jy(96, runs, 1080) + 1) * 540 - w / 2, 96)
        self.assertAlmostEqual(
            ty.native_size("editorial_em", 58, 1920, 1080, font=FONT),
            58 / ty.font_glyph_ratio(str(FONT)) / (11.5 / 0.912),
        )
        self.assertEqual(ty.native_size("talking_head_measured", 60, 1080, 1920), 8)
        self.assertEqual(
            ty.measured_position(
                {"cx": 540, "baseline": 960, "runs": [{"ascent": 16, "descent": 4}]},
                1080,
                1920,
            ),
            (0, 1 - 954 / 960),
        )

    def test_sparse_camera_and_dim_endpoints(self):
        for duration, fps in ((5, 25), (12, 60)):
            channels = make_slow_camera_drift_keyframes(duration, end_x=.05, end_y=.03, fps=fps)
            self.assertEqual(len(channels), 4)
            for channel in channels:
                self.assertEqual([k["time_offset"] for k in channel["keyframe_list"]],
                                 [0, duration * 1_000_000])
        for channels, expected in (
            (make_camera_zoom_keyframes(5, 1, 4, ramp=.4, x=.1), [0, 1, 1.4, 3.6, 4, 5]),
            (make_camera_zoom_keyframes(2, ramp=1), [0, 1, 2]),
            (make_mid_dim_keyframes(5, 1, transition=.4), [0, 1, 1.4, 5]),
        ):
            for channel in channels:
                self.assertEqual([k["time_offset"] for k in channel["keyframe_list"]],
                                 [round(t * 1e6) for t in expected])

    def test_invalid_camera_and_volume(self):
        with self.assertRaises(ValueError):
            make_slow_camera_drift_keyframes(1, end_x=0.2, end_scale=1.1)
        for times in ([(0, 1), (0.01, 0.5)], [(0, 1), (1.1, 0.5)], [(0, 1), (0.8, -1)]):
            with self.assertRaises(ValueError):
                make_audio_volume_keyframes(1, times)
