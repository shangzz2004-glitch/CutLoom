import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _support import FIXTURES, ROOT
from test_cli import invoke
from test_jianying_writer_verify import fixture

from editing_kit.editorial import safe_zones
from editing_kit.editorial.qa_gates import check_plan_pacing_qa
from editing_kit.editorial.validation import load_json, load_schema, plan_errors, schema_errors
from editing_kit.jianying import compile_draft


class PlatformRules(unittest.TestCase):
    def test_all_guides_have_disjoint_subtitle_band_and_normalized_rectangles(self):
        self.assertEqual(set(safe_zones.PLATFORMS), {"douyin", "channels", "xiaohongshu", "landscape_standard"})
        for target, config in safe_zones.PLATFORMS.items():
            self.assertEqual(set(config["regions"]), {*safe_zones.AVOID, "subtitle_band"})
            for name, (x, y, w, h) in config["regions"].items():
                self.assertTrue(0 <= x <= x+w <= 1 and 0 <= y <= y+h <= 1)
                hits = list(safe_zones.collisions(target, (x, y, x+w, y+h)))
                self.assertEqual(hits, [] if not w or name == "subtitle_band" else [name])

    def test_strict_profile_types(self):
        schema = load_schema("profile")["properties"]["editorial_rules"]
        for invalid in ({"max_static_sec": -1}, {"max_plain_sentences": .5}, {"pacing_mode": "wide"},
                        {"opening_density_gate": 1}, {"forbid_same_frame_hard_cut": "true"},
                        {"platform_targets": ["bilibili"]}, {"platform_targets": ["douyin"]*2},
                        {"platform_targets": "douyin"}, {"extra": True}):
            with self.subTest(invalid=invalid):
                self.assertTrue(schema_errors(invalid, schema))

    def test_profile_thresholds_and_missing_profile_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "custom"
            shutil.copytree(ROOT/"profiles/talking-head-vertical", profile)
            file = profile/"profile.json"
            data = load_json(file)
            data.update(profile_id="custom", editorial_rules=dict(
                pacing_mode="tight", max_static_sec=1, max_plain_sentences=1, opening_density_gate=True))
            file.write_text(json.dumps(data))
            plan = dict(profile=str(profile), sentences=[dict(sentence_id=i) for i in range(2)],
                        output_duration_us=2_000_000, packaging=[])
            codes = lambda **kw: {i["code"] for i in check_plan_pacing_qa(plan, **kw)["issues"]}
            self.assertEqual(codes(), {"static_gap", "plain_sentences"})
            self.assertFalse(codes(max_static_sec=2, max_consecutive_plain_sentences=2))
            plan["output_duration_us"] = 30_000_000
            self.assertIn("opening_15s_beats", codes())
            plan.update(profile="missing-profile", output_duration_us=2_000_000)
            self.assertFalse(codes())

    def test_plan_profile_target_cli_override_and_visible_box(self):
        plan = load_json(FIXTURES/"plan-valid.json")
        plan["canvas"] = dict(width=540, height=960)
        pack = plan["packaging"][0]
        pack["text_box"] = dict(x=.84, y=.43, width=.015, height=.02)
        self.assertEqual(plan_errors(plan), [])
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)/"custom"
            shutil.copytree(ROOT/"profiles/talking-head-vertical", profile)
            file = profile/"profile.json"
            data = load_json(file)
            data.update(profile_id="custom", editorial_rules={"platform_targets": ["channels", "douyin"]})
            file.write_text(json.dumps(data))
            plan["profile"] = str(profile)
            issue, = check_plan_pacing_qa(plan)["issues"]
            self.assertEqual((issue["platform"], issue["region"]), ("douyin", "right_avoid"))
            path = Path(tmp)/"plan.json"
            path.write_text(json.dumps(plan))
            self.assertEqual(invoke("qa-check", "--plan", path, "--platform", "xiaohongshu").returncode, 0)
            self.assertEqual(invoke("qa-check", "--plan", path).returncode, 1)
            pack["visible"] = False
            self.assertTrue(check_plan_pacing_qa(plan)["ok"])
            pack.pop("visible")
            pack["text_box"]["x"] = 1
            self.assertEqual(check_plan_pacing_qa(plan)["issues"][0]["code"], "platform_text_box_invalid")
            pack.pop("text_box")
            self.assertEqual(check_plan_pacing_qa(plan)["issues"][0]["code"], "platform_text_box_missing")
            plan.pop("profile")
            self.assertTrue(check_plan_pacing_qa(plan)["ok"])

    def test_visible_noneditable_native_title_still_needs_a_safe_box(self):
        plan = load_json(FIXTURES/"plan-valid.json")
        pack = plan["packaging"][0]
        pack.update(editable=False, layout="flower", engine="native")
        def issues():
            return check_plan_pacing_qa(plan, platform="landscape_standard")["issues"]
        self.assertEqual([i["code"] for i in issues()], ["platform_text_box_missing"])
        pack["text_box"] = dict(x=.2, y=.01, width=.5, height=.1)
        self.assertEqual([i["region"] for i in issues()], ["top_avoid"])
        pack["text_box"]["y"] = .6
        self.assertFalse(issues())
        del pack["text_box"]
        pack["visible"] = False
        self.assertFalse(issues())
        pack.update(visible=True, engine="openfilm", layout="cutaway")
        self.assertFalse(issues())  # A visual insert may be timed by a sentence without displaying it.
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp)/"plan.assets.json"
            manifest.write_text(json.dumps({"motion": {"0": {"spec": {"text_slots": [{"text": "标题"}]}}}}))
            report = check_plan_pacing_qa(plan, platform="landscape_standard", assets_path=manifest)
            self.assertEqual([i["code"] for i in report["issues"]], ["platform_text_box_missing"])

    def test_verify_reads_displayed_native_text_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            stage, final = root/"stage", root/"final"
            compile_draft(plan, assets, "macos-11x", stage, final)
            draft = load_json(stage/"draft_info.json")
            seg = next(t for t in draft["tracks"] if t["name"].startswith("flower|"))["segments"][0]
            seg["clip"]["transform"]["y"] = .91
            for name in ("draft_info.json", "draft_content.json"):
                (stage/name).write_text(json.dumps(draft))
            cmd = ("verify", stage, "--final-dir", final, "--json")
            checks = lambda *args: {c["name"]: c for c in json.loads(invoke(*cmd, *args).stdout)["checks"]}
            self.assertNotIn("platform_safe_zone", checks())
            check = checks("--platform", "bilibili")["platform_safe_zone"]
            self.assertFalse(check["passed"])
            self.assertTrue(any(seg["id"] in e and "landscape_standard" in e and "top_avoid" in e
                                for e in check["errors"]))
            self.assertIn("9:16", str(checks("--platform", "douyin")["platform_safe_zone"]["errors"]))
            directory = root/"custom"
            shutil.copytree(ROOT/"profiles/commercial-montage", directory)
            profile = load_json(directory/"profile.json")
            profile.update(profile_id="custom", editorial_rules={"platform_targets": ["landscape_standard"]})
            (directory/"profile.json").write_text(json.dumps(profile))
            meta_path = stage/"draft_meta_info.json"
            metadata = load_json(meta_path)
            metadata["editing_kit"]["profile"] = str(directory)
            meta_path.write_text(json.dumps(metadata))
            self.assertEqual(checks()["platform_safe_zone"]["errors"], check["errors"])
