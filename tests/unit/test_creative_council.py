import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import ENV, FIXTURES, ROOT
from editing_kit.editorial.creative_council import generate_proposals, replay_record, review_proposals
from editing_kit.editorial.profiles import load_profile
from editing_kit.editorial.validation import load_json, load_schema, plan_errors, schema_errors


class CreativeCouncil(unittest.TestCase):
    def setUp(self):
        bundle = load_json(FIXTURES / "council-review.json")
        self.context = bundle["context"]
        self.plan = self.context["plan"]
        self.proposals = bundle["proposals"]
        self.profile = load_profile(self.plan["profile"])

    def review(self):
        return review_proposals(self.context, self.proposals, self.profile, "douyin")

    def test_three_rulings_are_executable_and_replayable(self):
        original = copy.deepcopy((self.context, self.proposals))
        record = self.review()
        self.assertEqual(schema_errors(record, load_schema("creative_council")), [])
        bad, fallback, good = record["rulings"]
        self.assertEqual([r["status"] for r in record["rulings"]], ["rejected", "degraded", "accepted"])
        self.assertIsNone(bad["adjusted_params"])
        self.assertIn("engine_not_allowed", bad["matched_rules"])
        self.assertIn("platform_safe_zone", bad["matched_rules"])
        self.assertIn("right_avoid", " ".join(bad["reasons"]))
        pack, = fallback["adjusted_params"]["packaging"]
        self.assertEqual((pack["engine"], pack["layout"]), ("native", "flower"))
        self.assertEqual(pack["anchors"], [{"word_id": "w2", "output_us": 1360000}])
        for r in [good, fallback]:
            self.assertEqual(plan_errors(dict(self.plan, **r["adjusted_params"])), [])
        self.assertEqual(record["final_decision"]["adjusted_params"], good["adjusted_params"])
        self.assertEqual(good["adjusted_params"]["decisions"][1]["camera"]["mode"], "push_in")
        self.assertEqual((self.context, self.proposals), original)
        self.profile["allowed_engines"].append("remotion")
        self.assertEqual(replay_record(json.loads(json.dumps(record))), record)
        record["rulings"][0]["reasons"] = ["手工改过"]
        with self.assertRaisesRegex(ValueError, "复算"):
            replay_record(record)

    def test_generator_uses_words_relations_and_real_catalog_contract(self):
        decision = self.plan["decisions"][1]
        decision["shot_id"] = "front"
        shot = dict(shot_id="front", source_start_us=1200000, source_end_us=5200000,
                    lead_handle_us=1200000, tail_handle_us=800000, tags=["肩部特写"],
                    mood="平静", camera_motion="固定", candidates=["side"])
        other = dict(shot, shot_id="side", tags=["侧脸"], candidates=[])
        self.context["shot_catalog"] = {"sources": [dict(source_id="interview", source_path="/footage/a.mov",
                                                        source_duration_us=6000000, shots=[shot, other])]}
        self.proposals = generate_proposals(self.context)
        self.assertEqual(len(self.proposals), 3)
        self.assertIn("side（侧脸", self.proposals[1]["rationale"])
        self.assertIn("而现在", self.proposals[1]["rationale"])
        self.assertEqual(self.proposals[0]["packaging"][0]["layout"], "dual_compare")
        self.assertEqual(len(self.review()["rulings"]), 3)
        other["lead_handle_us"] = 0
        with self.assertRaisesRegex(ValueError, "双向余量"):
            self.review()

    def test_reading_and_person_collisions_survive_fallback(self):
        p = self.proposals[1]
        p["text_box"]["y"] = .25
        p["estimated_reading_us"] = 3900000  # 3.84 s remain after the real word onset.
        r = self.review()["rulings"][1]
        self.assertEqual(r["status"], "rejected")
        self.assertTrue({"person_protection", "reading_duration", "engine_not_allowed"} <= set(r["matched_rules"]))

    def test_outside_canvas_is_a_ruling_and_other_candidates_survive(self):
        self.proposals[0]["text_box"]["x"] = -.05
        record = self.review()
        self.assertEqual(record["rulings"][0]["status"], "rejected")
        self.assertIn("platform_text_box_invalid", record["rulings"][0]["matched_rules"])
        self.assertEqual(record["final_decision"]["proposal_id"], "face-and-line")

    def test_breathing_removes_camera_and_packaging(self):
        self.context["segments"][0]["prev_heavy_packaging"] = True
        r = self.review()["rulings"][2]
        self.assertEqual(r["status"], "degraded")
        self.assertIn("prev_heavy_breathing", r["matched_rules"])
        self.assertEqual(r["adjusted_params"], {k: self.plan[k] for k in ["packaging", "decisions"]})

    def test_p4_hard_cut_checks_adjusted_camera_and_all_rejected(self):
        self.profile["editorial_rules"]["forbid_same_frame_hard_cut"] = True
        for key in ("start_us", "end_us"):
            self.plan["decisions"][1][key] += 400000
            self.plan["words"][1][key] += 400000
        record = self.review()
        self.assertIsNone(record["final_decision"]["proposal_id"])
        for r in record["rulings"]:
            self.assertEqual(r["status"], "rejected")
            self.assertIn("slow_pace_same_frame_hard_cut", r["matched_rules"])
            self.assertIn("1200000µs", " ".join(r["reasons"]))
        self.proposals[-1]["camera"][0]["params"] = {"mode": "cut_in", "scale": 1.08}
        self.assertEqual(self.review()["rulings"][2]["status"], "accepted")

    def test_full_film_and_profile_pacing(self):
        self.context["scope"] = "film"
        with self.assertRaisesRegex(ValueError, "全片"):
            self.review()
        self.context["segments"].insert(0, dict(self.context["segments"][0], sentence_id="setup",
                                               decision_index=0, start_us=0, end_us=1200000))
        self.proposals = generate_proposals(self.context)
        self.profile["editorial_rules"]["max_plain_sentences"] = 0
        record = review_proposals(self.context, self.proposals, self.profile)
        self.assertIn("plain_sentences", record["rulings"][2]["matched_rules"])
        self.assertEqual(record["context"], self.context)

    def test_invalid_or_cosmetic_alternatives(self):
        self.proposals[0] = dict(self.proposals[1], proposal_id="cosmetic", rationale="改个说法",
                                 strategy="visual_metaphor", estimated_reading_us=1500000)
        with self.assertRaisesRegex(ValueError, "实际包装"):
            self.review()
        self.proposals.pop(0)
        self.proposals[0]["proposal_id"] = self.proposals[1]["proposal_id"]
        with self.assertRaisesRegex(ValueError, "唯一"):
            self.review()
        self.proposals.pop()
        with self.assertRaises(ValueError):
            self.review()

    def test_approved_alternate_engine_and_reading_after_native_motion(self):
        self.profile["allowed_engines"].append("hyperframes")
        self.proposals[1]["packaging"][0].update(engine="hyperframes", layout="concept_card")
        self.proposals[2]["estimated_reading_us"] = 3800000
        _, alternate, native = self.review()["rulings"]
        self.assertEqual(alternate["status"], "accepted")
        self.assertEqual(alternate["adjusted_params"]["packaging"][0]["engine"], "hyperframes")
        self.assertEqual(native["status"], "rejected")
        self.assertIn("reading_duration", native["matched_rules"])

    def test_scope_rejects_writes_to_unbound_shot_and_keeps_other_proposals(self):
        self.proposals[-1]["camera"][0]["decision_index"] = 0
        record = self.review()
        self.assertIn("scope", record["rulings"][2]["matched_rules"])
        self.assertEqual(record["final_decision"]["proposal_id"], "two-columns")
        invalid = copy.deepcopy(record)
        invalid["rulings"][2]["adjusted_params"] = record["final_decision"]["adjusted_params"]
        self.assertTrue(schema_errors(invalid, load_schema("creative_council")))
        invalid = copy.deepcopy(record)
        invalid["rulings"][1]["adjusted_params"] = None
        self.assertTrue(schema_errors(invalid, load_schema("creative_council")))

    def test_adjacent_heavy_packaging_from_plan_and_unrelated_pack_preserved(self):
        self.plan["packaging"] = [dict(sentence_id="setup", start_us=0, end_us=1200000,
                                      layout="concept_card", engine="hyperframes", editable=True,
                                      reading_us=1000000, person_protection=[], text_box=self.proposals[2]["text_box"],
                                      anchors=[dict(word_id="w1", output_us=0)])]
        self.profile["allowed_engines"].append("hyperframes")
        record = self.review()
        good = record["rulings"][2]
        self.assertIn("prev_heavy_breathing", good["matched_rules"])
        self.assertEqual(good["adjusted_params"]["packaging"], self.plan["packaging"])

    def test_cli_file_stdout_help_and_exclusive_output(self):
        cmd = [sys.executable, "-B", "-m", "editing_kit.cli", "council-review"]
        def run(*args):
            return subprocess.run(cmd + list(args), env=ENV, capture_output=True, text=True)
        help_ = run("--help")
        self.assertEqual(help_.returncode, 0, help_.stderr)
        self.assertIn("--platform", help_.stdout)
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            output = Path(tmp) / "record.json"
            args = [FIXTURES / "council-review.json", "--profile", self.plan["profile"],
                    "--platform", "douyin", "--out", output, "--json"]
            result = run(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(load_json(output), self.review())
            self.assertEqual(json.loads(result.stdout), load_json(output))
            saved = output.read_bytes()
            self.assertNotEqual(run(*args).returncode, 0)
            self.assertEqual(output.read_bytes(), saved)
            self.proposals[2]["estimated_reading_us"] = 9900000
            self.proposals[1]["packaging"][0]["allow_native_fallback"] = False
            bundle = Path(tmp) / "rejected.json"
            bundle.write_text(json.dumps(dict(context=self.context, proposals=self.proposals)))
            result = run(bundle, "--profile", self.plan["profile"], "--platform", "douyin", "--json")
            self.assertEqual(result.returncode, 1)
            self.assertIsNone(json.loads(result.stdout)["final_decision"]["adjusted_params"])
