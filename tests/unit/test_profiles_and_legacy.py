import copy
import json
import tempfile
import unittest
from pathlib import Path

from _support import FIXTURES, ROOT
from test_cli import invoke

from editing_kit.editorial.profiles import load_profile
from editing_kit.editorial.validation import load_json, load_schema, schema_errors
from editing_kit.legacy.adapters import (
    editorial_to_edit_plan,
    montage_to_edit_plan,
    talking_head_to_edit_plan,
)


class ProfilesAndLegacy(unittest.TestCase):
    def test_profiles_and_styles(self):
        for key in ("talking-head-vertical", "editorial-landscape", "commercial-montage"):
            with self.subTest(profile=key):
                directory = ROOT / "profiles" / key
                self.assertEqual(
                    schema_errors(
                        load_json(directory / "profile.json"), load_schema("profile")
                    ),
                    [],
                )
                profile = load_profile(key, overrides={"palette": ["#123456"]})
                self.assertEqual(profile["palette"], ["#123456"])
                self.assertTrue(
                    (directory / "styles" / (profile["client_style"] + ".md")).is_file()
                )
                self.assertTrue((directory / "cases/examples.md").stat().st_size)
                with self.assertRaisesRegex(ValueError, "未授权"):
                    load_profile(
                        key, overrides={"project_override_fields": ["allowed_engines"]}
                    )
                with self.assertRaises(ValueError):
                    load_profile(key, "../other")
        promo = load_profile("commercial-montage", "masterclass-promo")
        self.assertEqual(promo["palette"][1], "#FFF16B")

    def test_legacy_plans_pass_actual_cli(self):
        words = [
            {
                "source_id": "base.mp4",
                "word_id": "w",
                "text": "Yes",
                "start_us": 40000,
                "end_us": 800000,
            }
        ]
        plans = [
            talking_head_to_edit_plan(FIXTURES / "legacy-talking-head.json", words=words),
            editorial_to_edit_plan(
                FIXTURES / "legacy-v4-cues.json",
                source_id="base.mp4",
                duration=1.4,
                fps=25,
                words=words,
            ),
            montage_to_edit_plan(FIXTURES / "legacy-montage.json"),
        ]
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            path = Path(tmp) / "plan.json"
            for plan in plans:
                path.write_text(json.dumps(plan))
                result = invoke("plan-check", path, "--json")
                self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(plans[0]["packaging"][0]["anchors"][0]["output_us"], 40000)
        self.assertEqual(plans[1]["output_duration_us"], 1400000)
        self.assertEqual(plans[2]["words"], [])
        self.assertEqual(plans[2]["packaging"][0]["text"], "Build")
        self.assertEqual(
            plans[2]["packaging"][0]["non_speech_evidence"]["kind"], "beat"
        )

    def test_unbound_title_and_missing_spoken_words(self):
        old = load_json(FIXTURES / "legacy-montage.json")
        old["beat_targets"] = []
        cut = montage_to_edit_plan(old)["packaging"][0]["non_speech_evidence"]
        self.assertEqual(cut["kind"], "visual")
        old["texts"][0]["start"] = 1.4
        with self.assertRaisesRegex(ValueError, "节拍或画面"):
            montage_to_edit_plan(old)
        old["texts"][0]["shot_id"] = "s1"
        original = copy.deepcopy(old)
        evidence = montage_to_edit_plan(old)["packaging"][0]["non_speech_evidence"]
        self.assertEqual((evidence["kind"], evidence["output_us"]), ("visual", 1400000))
        self.assertEqual(old, original)
        with self.assertRaisesRegex(ValueError, "真实词表"):
            talking_head_to_edit_plan(FIXTURES / "legacy-talking-head.json")
