import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from _media_fixtures import video
from _support import ROOT
from test_jianying_writer_verify import fixture

from editing_kit.editorial.hard_cuts import CODE
from editing_kit.editorial.qa_gates import check_plan_pacing_qa
from editing_kit.editorial.validation import load_json
from editing_kit.jianying import compile_draft, native, verify_draft
from editing_kit.jianying.verify import _draft_cut_issues


def plan_fixture():
    return dict(output_duration_us=2_000_000, sentences=[], packaging=[], fps=25,
                editorial_tone={"pacing": "breathing"}, decisions=[
                    dict(action="keep", source_id="a", start_us=0, end_us=1_000_000),
                    dict(action="delete", source_id="a", start_us=1_000_000, end_us=1_500_000),
                    dict(action="keep", source_id="a", start_us=1_500_000, end_us=2_500_000)])


class SlowCuts(unittest.TestCase):
    def test_plan_boundaries_and_all_repairs(self):
        def issues(p):
            return [i for i in check_plan_pacing_qa(p)["issues"] if i["code"] == CODE]
        plan = plan_fixture()
        issue, = issues(plan)
        self.assertEqual((issue["cut_us"], issue["jump_us"]), (1_000_000, 500_000))
        for word in ("1.000000s", "+0.500000s", "B-roll", "0.08", "转场"):
            self.assertIn(word, issue["reason"])
        for change in (dict(start_us=1_000_000), dict(start_us=1_120_000), dict(source_id="b"),
                       dict(framing=dict(scale=1.08, x=0, y=0)),
                       dict(framing=dict(scale=1.06, x=.04, y=0))):
            p = copy.deepcopy(plan)
            p["decisions"][-1].update(change)
            self.assertFalse(issues(p), change)
        for change in (dict(start_us=1_120_001), dict(framing=dict(scale=1.0799, x=.0399, y=0))):
            p = copy.deepcopy(plan)
            p["decisions"][-1].update(change)
            self.assertTrue(issues(p), change)
        for layout, fields, blocked in (
            ("cutaway", {"full_screen": True}, False), ("cutaway", {}, True), ("diagram", {"full_screen": True}, False),
            ("diagram", {}, True), ("broll", {"full_screen": False}, True),
            ("broll", {"full_screen": True, "over_person": True}, True),
            ("broll", {"full_screen": True, "visible": False}, True),
            ("transition", {"start_us": 1_000_000}, True), ("transition", {}, True),
            ("cutaway", {"full_screen": True, "end_us": 1_000_000}, True),
            ("cutaway", {"full_screen": True, "person_protection": [{"x": .2, "y": .1, "width": .3, "height": .4}]}, True)):
            plan["packaging"] = [dict(layout=layout, start_us=900_000, end_us=1_100_000) | fields]
            self.assertEqual(bool(issues(plan)), blocked, (layout, fields))
        plan["packaging"].clear()
        plan["editorial_tone"]["pacing"] = "tight"
        self.assertFalse(issues(plan))
        del plan["editorial_tone"]
        with patch("editing_kit.editorial.qa_gates.profile_rules", return_value={"forbid_same_frame_hard_cut": True}):
            self.assertTrue(issues(plan))

    def test_draft_cut_reads_shared_path_keyframes_cover_and_cut_specific_transition(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            plan["editorial_tone"] = dict(emotion="neutral", density="narrative", pacing="breathing", rationale="保留气口")
            for d in plan["decisions"]:
                d["framing"] = dict(scale=1., x=0., y=0.)
            stage, final = root/"stage", root/"final"
            compile_draft(plan, assets, "macos-11x", stage, final)
            report = verify_draft(stage, "strict", final)
            self.assertFalse(report["ok"])
            self.assertEqual([i["code"] for i in report["issues"]], [CODE])
            self.assertEqual([c["name"] for c in report["checks"] if not c["passed"]], [CODE])
            draft = load_json(stage/"draft_info.json")
            main = draft["tracks"][0]
            first, second = main["segments"]
            def blocked():
                return bool(list(_draft_cut_issues(draft, main, lambda path: stage/Path(path).relative_to(final))))
            for jump, expected in ((0, False), (120000, False), (120001, True)):
                second["source_timerange"]["start"] = 1_000_000+jump
                self.assertEqual(blocked(), expected)
            first["common_keyframes"] = [dict(property_type="KFTypeScaleX", keyframe_list=[
                dict(time_offset=0, values=[1.]), dict(time_offset=1_000_000, values=[1.12])])]
            self.assertFalse(blocked())
            first["common_keyframes"] = []
            draft["materials"]["transitions"] = [dict(id="T", duration=200000)]
            second["extra_material_refs"].append("T")
            self.assertTrue(blocked())
            first["extra_material_refs"].append("T")
            self.assertFalse(blocked())
            first["extra_material_refs"].remove("T")
            insert = copy.deepcopy(second)
            insert["target_timerange"] = dict(start=980000, duration=100000)
            layer = dict(type="video", name="cutaway", segments=[insert])
            draft["tracks"].append(layer)
            self.assertFalse(blocked())
            for change in (dict(alpha=.5), dict(scale={"x": .5, "y": .5}), dict(transform={"x": .1, "y": 0})):
                original = insert["clip"]
                insert["clip"] = original | change
                self.assertTrue(blocked())
                insert["clip"] = original
            layer["attribute"] = 1
            self.assertTrue(blocked())
            draft["tracks"].pop()
            second["clip"]["scale"].update(x=1.12, y=1.12)
            self.assertFalse(blocked())

    def test_all_builtin_profiles_accept_unmarked_legacy_plan_and_draft(self):
        p = plan_fixture()
        del p["editorial_tone"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            for decision in plan["decisions"]:
                decision["framing"] = dict(scale=1, x=0, y=0)
            stage, final = root/"stage", root/"final"
            compile_draft(plan, assets, "macos-11x", stage, final)
            meta = stage/"draft_meta_info.json"
            data = load_json(meta)
            for file in sorted((ROOT/"profiles").glob("*/profile.json")):
                with self.subTest(profile=file.parent.name):
                    p["profile"] = data["editing_kit"]["profile"] = file.parent.name
                    self.assertNotIn(CODE, [i["code"] for i in check_plan_pacing_qa(p)["issues"]])
                    meta.write_text(json.dumps(data))
                    result = verify_draft(stage, final_draft_dir=final)
                    self.assertTrue(result["ok"], result["errors"])
                    self.assertNotIn(CODE, [c["name"] for c in result["checks"]])
            data["editing_kit"]["editorial_tone"] = None
            meta.write_text(json.dumps(data))
            self.assertTrue(verify_draft(stage, final_draft_dir=final)["ok"])
            with patch("editing_kit.jianying.verify.profile_rules", return_value={"forbid_same_frame_hard_cut": True}):
                forced = verify_draft(stage, final_draft_dir=final)
                self.assertEqual([i["code"] for i in forced["issues"]], [CODE])

    def test_actual_transition_bound_to_outgoing_shot_survives_compilation(self):
        transition = {"resource_id": "6724845717472416269", "duration_us": 200_000}
        p = plan_fixture()
        p["decisions"][-1]["native_transition"] = transition
        self.assertFalse(check_plan_pacing_qa(p)["ok"])
        p["decisions"][-1].pop("native_transition")
        p["decisions"][0]["native_transition"] = dict(transition, resource_id="missing")
        self.assertFalse(check_plan_pacing_qa(p)["ok"])
        p["decisions"][0]["native_transition"] = transition
        self.assertTrue(check_plan_pacing_qa(p)["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            plan["editorial_tone"] = dict(emotion="neutral", density="narrative", pacing="breathing", rationale="停顿")
            for d in plan["decisions"]:
                d["framing"] = dict(scale=1, x=0, y=0)
            plan["decisions"][0]["native_transition"] = transition
            stage, final = root/"stage", root/"final"
            compile_draft(plan, assets, "macos-11x", stage, final)
            draft = load_json(stage/"draft_info.json")
            material, = draft["materials"]["transitions"]
            self.assertEqual(material["resource_id"], transition["resource_id"])
            self.assertIn(material["id"], draft["tracks"][0]["segments"][0]["extra_material_refs"])
            report = verify_draft(stage, "strict", final)
            self.assertTrue(report["ok"], report["errors"])

    def test_real_alpha_and_free_render_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, alpha in enumerate((255, 127)):
                im = Image.new("RGBA", (32, 32), (120, 120, 120, 255))
                im.putpixel((31, 31), (120, 120, 120, alpha))
                im.save(root/f"image{i}.png")
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(root/"image%d.png"), "-c:v", "ffv1",
                            "-pix_fmt", "bgra", str(root/"alpha.mkv")], check=True)
            mat = dict(id="a", path=str(root/"image0.png"), width=32, height=32)
            overlay = dict(mat, id="b")
            a = native.make_media_segment("a", 0, 1, 0, 1, fps=25)
            b = native.make_media_segment("a", 1, 2, 0, 1, fps=25)
            cover = native.make_media_segment("b", 0, 2, 0, 2, fps=25)
            for seg in (a, b, cover):
                seg["clip"]["transform"]["y"] = 0
            main = dict(type="video", name="主画面", segments=[a,b])
            layer = dict(type="video", name="空镜", segments=[cover])
            draft = dict(materials={"videos": [mat, overlay]}, canvas_config=dict(width=32, height=32),
                         tracks=[main,layer], free_render_index_mode_on=True, fps=25)
            def blocked():
                return bool(list(_draft_cut_issues(draft, main, Path)))
            a["render_index"] = b["render_index"] = 5
            for index in (4, 5, 6):
                cover["render_index"] = index
                self.assertEqual(blocked(), index <= 5)
            draft["tracks"].reverse()
            self.assertFalse(blocked())
            draft["free_render_index_mode_on"] = False
            self.assertTrue(blocked())
            draft["tracks"].reverse()
            self.assertFalse(blocked())
            palette = Image.new("P", (32, 32))
            palette.save(root/"palette.png", transparency=0)
            near_white = b"\0\0" * 3 + b"\xfe\xff"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba64le",
                            "-s", "32x32", "-i", "-", "-frames:v", "1", str(root/"alpha16.png")],
                           input=near_white * (32*32), check=True)
            for filename in ("image1.png", "alpha.mkv", "palette.png", "alpha16.png"):
                overlay["path"] = str(root/filename)
                self.assertTrue(blocked(), filename)

    def test_rounding_and_reverse_roundtrip_through_real_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            video(root/"long.mp4", fps="25", duration=3)
            assets["sources"]["s0"]["path"] = "long.mp4"
            plan.update(packaging=[], evidence_catalog=[], editorial_tone=dict(
                emotion="neutral", density="narrative", pacing="breathing", rationale="停顿"))
            for d, a, b in zip(plan["decisions"], (0, 1_130_000), (1_019_000, 2_111_000)):
                d.update(source_id="s0", start_us=a, end_us=b, framing=dict(scale=1, x=0, y=0))
                d["evidence"].update(source_id="s0", start_us=a, end_us=b)
            for reverse, jump in ((False, 130_000), (True, 1_130_000)):
                plan["decisions"][1]["reverse"] = reverse
                stage, final = root/f"stage-{reverse}", root/f"final-{reverse}"
                compile_draft(plan, assets, "macos-11x", stage, final)
                planned, = check_plan_pacing_qa(plan)["issues"]
                report = verify_draft(stage, "strict", final)
                self.assertEqual([c["name"] for c in report["checks"] if not c["passed"]], [CODE])
                self.assertEqual(report["issues"], [planned])
                self.assertEqual((planned["cut_us"], planned["jump_us"]), (1_000_000, jump))

    def test_cli_uses_source_speed_when_projecting_rounded_ranges(self):
        from test_cli import invoke

        p = plan_fixture()
        first, last = p["decisions"][0], p["decisions"][-1]
        first["end_us"] = 1_030_000
        last.update(start_us=1_162_000, end_us=2_162_000)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"plan.json"
            path.write_text(json.dumps(p))
            path.with_suffix(".assets.json").write_text(json.dumps({"sources": {"a": {"speed": 2}}}))
            result = invoke("qa-check", "--plan", path, "--json")
            self.assertEqual(result.returncode, 1)
            issue, = json.loads(result.stdout)["issues"]
            self.assertEqual((issue["code"], issue["cut_us"], issue["jump_us"]), (CODE, 520_000, 122_000))

    def test_frame_rounded_and_reverse_source_endpoints_match_native(self):
        # Both native ranges derive their duration from adjacent rounded output boundaries.
        for raw_end, next_start, rev_a, rev_b, jump in (
            (1_019_000, 1_130_000, False, False, 130_000),
            (1_021_000, 1_156_000, False, False, 116_000),
            (1_000_000, 1_000_000, True, False, 1_000_000),
            (1_000_000, 1_000_000, False, True, 1_000_000),
            (1_000_000, 0, False, True, 0),
            (1_000_000, 0, True, False, 0),
            (1_000_000, 0, True, True, 1_000_000)):
            with self.subTest(raw_end=raw_end, next_start=next_start, reverse=(rev_a, rev_b)):
                p = plan_fixture()
                first, last = p["decisions"][0], p["decisions"][-1]
                first.update(end_us=raw_end, reverse=rev_a)
                last.update(start_us=next_start, end_us=next_start+1_000_000, reverse=rev_b)
                a = native.make_media_segment("m", 0, raw_end/1e6, 0, raw_end/1e6, fps=25)
                b = native.make_media_segment("m", raw_end/1e6, raw_end/1e6+1, next_start/1e6, next_start/1e6+1, fps=25)
                a["reverse"], b["reverse"] = rev_a, rev_b
                main = dict(type="video", segments=[a,b])
                draft = dict(tracks=[main], materials={"videos": [dict(id="m",path="same.mov")]},
                             canvas_config=dict(width=32,height=32),fps=25)
                planned = [i for i in check_plan_pacing_qa(p)["issues"] if i["code"] == CODE]
                actual = list(_draft_cut_issues(draft, main, Path))
                self.assertEqual(actual, planned)
                self.assertEqual([i["jump_us"] for i in planned], [jump] if abs(jump)>120_000 else [])
