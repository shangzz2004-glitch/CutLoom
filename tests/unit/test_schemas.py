import copy
import unittest

from _support import FIXTURES

from editing_kit.editorial.validation import (
    load_json,
    load_schema,
    plan_errors,
    schema_errors,
)


class Contracts(unittest.TestCase):
    def test_all_contracts_match_draft7_metaschema(self):
        meta = load_json(FIXTURES / "draft-07.meta.json")
        for name in ("profile", "style", "motion_spec", "edit_plan"):
            with self.subTest(name=name):
                schema = load_schema(name)
                self.assertEqual(schema["$schema"], meta["$id"])
                self.assertEqual(schema_errors(schema, meta), [])
                broken = dict(schema, required="invalid")
                self.assertTrue(schema_errors(broken, meta))

    def test_plan_files(self):
        for file, expected in [
            ("plan-valid", None),
            ("plan-invalid-engine", "packaging[0].engine"),
            ("plan-invalid-time", "words[1].end_us"),
        ]:
            errors = plan_errors(load_json(FIXTURES / (file + ".json")))
            if expected:
                self.assertIn(expected, "\n".join(errors))
            else:
                self.assertEqual(errors, [])

    def test_legacy_plan_without_editorial_tone(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        self.assertNotIn("editorial_tone", plan)
        self.assertEqual(plan_errors(plan), [])

    def test_valid_editorial_tone(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        tone = dict(emotion="restrained", density="narrative", pacing="breathing",
                    rationale="停顿中保留人物表情")
        plan["editorial_tone"] = tone
        self.assertEqual(plan_errors(plan), [])
        for ratio in (0, 0.2, 1):
            with self.subTest(ratio=ratio):
                tone["emphasis_budget_ratio"] = ratio
                self.assertEqual(plan_errors(plan), [])

    def test_invalid_editorial_tone(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        tone = dict(emotion="neutral", density="analytical", pacing="balanced",
                    rationale="结论处强调")
        for field, value in (("emotion", "loud"), ("density", "dense"),
                             ("pacing", "fast"), ("emphasis_budget_ratio", -0.1),
                             ("emphasis_budget_ratio", 1.1), ("rationale", ""),
                             ("extra", True)):
            with self.subTest(field=field, value=value):
                plan["editorial_tone"] = dict(tone, **{field: value})
                self.assertIn("$.editorial_tone." + field, " ".join(plan_errors(plan)))

    def test_time_evidence_references_and_protected_words(self):
        for path, value, field in [
            (["words", 1, "start_us"], 0, "words[1].start_us"),
            (["packaging", 0, "anchors", 0, "output_us"], 1000000, "output_us"),
            (["packaging", 0, "anchors", 0, "word_id"], "W99", "word_id"),
            (["packaging", 0, "reading_us"], 1000001, "reading_us"),
            (["packaging", 0, "person_protection", 0, "x"], 0.9, "person_protection"),
            (["decisions", 0, "evidence"], {}, "evidence"),
            (["decisions", 0, "action"], "delete", "protected_spans"),
            (["sentences", 0, "relation_to_prev"], "递进", "relation_to_prev"),
        ]:
            with self.subTest(path=path):
                plan = load_json(FIXTURES / "plan-valid.json")
                target = plan
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                self.assertIn(field, " ".join(plan_errors(plan)))

    def test_multisource_decisions_and_simultaneous_packaging(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        plan["mode"] = "auto"
        other = copy.deepcopy(plan["decisions"][0])
        other.update(
            source_id="B",
            action="review",
            evidence={
                "source_id": "B",
                "start_us": 0,
                "end_us": 100,
                "observation": "换气",
            },
        )
        plan["decisions"].append(other)
        plan["packaging"] *= 2
        self.assertEqual(plan_errors(plan), [])
        plan["decisions"].append(other)
        self.assertIn("decisions[2].start_us", " ".join(plan_errors(plan)))

    def test_motion_and_profile_contracts(self):
        canvas = {"width": 1920, "height": 1080}
        spec = {
            "spec_id": "M1",
            "engine": "remotion",
            "canvas": canvas,
            "fps": 25,
            "frame_count": 25,
            "source_path": "src/figure.tsx",
            "text_slots": [],
        }
        result = {
            "spec_id": "M1",
            "engine": "remotion",
            "engine_version": "fixture-version",
            "source_path": "src/figure.tsx",
            "artifact_path": "figure.mov",
            "actual_frames": 25,
            "alpha_check": {
                "required": True,
                "light_background": "pass",
                "dark_background": "pass",
            },
            "first_frame_ok": True,
            "last_frame_ok": True,
            "editable_text_slots": [],
        }
        profile = {
            "profile_id": "demo",
            "sector": "课程",
            "client_style": "访谈",
            "canvas": canvas,
            "font_roles": {"subtitle": "常规", "emphasis": "重点"},
            "palette": ["#FFFFFF"],
            "shadow": {
                "color": "#000000",
                "opacity": 0.4,
                "distance_px": 4,
                "angle_deg": -51,
            },
            "packaging_density": {"description": "仅重点句"},
            "allowed_engines": ["native"],
            "audio_policy": {
                "voice": "原声",
                "music": "人声优先",
                "effects": "按词触发",
            },
            "project_override_fields": ["canvas"],
        }
        for name, value, key, bad in [
            ("motion_spec", spec, "fps", 0),
            ("motion_spec", result, "actual_frames", -1),
            ("profile", profile, "project_override_fields", ["unknown"]),
        ]:
            self.assertEqual(schema_errors(value, load_schema(name)), [])
            self.assertTrue(schema_errors(dict(value, **{key: bad}), load_schema(name)))

    def test_word_anchor_mapping_after_delete_and_multi_source(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        cut = {
            "source_id": "A",
            "start_us": 0,
            "end_us": 80000,
            "action": "delete",
            "reason": "去掉片头",
            "evidence": {
                "source_id": "A",
                "start_us": 0,
                "end_us": 80000,
                "observation": "无声",
            },
        }
        plan["decisions"][0]["start_us"] = 80000
        plan["decisions"].insert(0, cut)
        plan["packaging"][0]["anchors"][0]["output_us"] = 20000
        self.assertEqual(plan_errors(plan), [])
        plan["packaging"][0]["anchors"][0]["output_us"] = 280000
        self.assertIn("[20000, 220000)", " ".join(plan_errors(plan)))
        plan["words"][1]["source_id"] = "B"
        plan["decisions"][1]["evidence"] = {"word_ids": ["W1"]}
        self.assertIn("output_range", " ".join(plan_errors(plan)))
        plan["words"][0]["output_range"] = {"start_us": 250000, "end_us": 450000}
        self.assertTrue(plan_errors(plan))
        plan["words"][0]["output_range"] = {"start_us": 20000, "end_us": 220000}
        plan["packaging"][0]["anchors"][0]["output_us"] = 20000
        self.assertEqual(plan_errors(plan), [])

    def test_group_order_across_separate_overlays(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        first = plan["packaging"][0]
        first["anchors"] = [{"word_id": "W2", "output_us": 295000}]
        second = copy.deepcopy(first)
        second["anchors"] = [{"word_id": "W1", "output_us": 305000}]
        plan["packaging"].append(second)
        self.assertIn("同一句组内词序倒置", " ".join(plan_errors(plan)))


class NonSpeechPackaging(unittest.TestCase):
    def setUp(self):
        self.plan = load_json(FIXTURES / "plan-valid.json")
        self.plan.update(
            profile="commercial-montage",
            words=[],
            sentences=[],
            evidence_catalog=[
                dict(
                    reference="beats.json#4",
                    source_id="A",
                    kind="beat",
                    start_us=80000,
                    end_us=80001,
                )
            ],
        )
        self.plan["decisions"][0]["evidence"] = dict(
            source_id="A", start_us=0, end_us=1000000, observation="主画面"
        )
        pack = self.plan["packaging"][0]
        del pack["sentence_id"], pack["anchors"]
        pack.update(
            text="课程开场",
            non_speech_evidence={
                "kind": "beat",
                "reference": "beats.json#4",
                "output_us": 80000,
            },
        )

    def test_beat_and_visual_evidence(self):
        for kind in ("beat", "visual"):
            self.plan["evidence_catalog"][0]["kind"] = kind
            self.plan["packaging"][0]["non_speech_evidence"]["kind"] = kind
            self.assertEqual(plan_errors(self.plan), [])

    def test_missing_invented_or_mixed_binding(self):
        pack = self.plan["packaging"][0]
        for change in ({"reference": " "}, {"output_us": 1000000}, {"kind": "asr"}):
            with self.subTest(change=change):
                invalid = copy.deepcopy(self.plan)
                invalid["packaging"][0]["non_speech_evidence"].update(change)
                self.assertTrue(plan_errors(invalid))
        pack["sentence_id"] = "S1"
        self.assertTrue(plan_errors(self.plan))
        del pack["sentence_id"], pack["non_speech_evidence"]
        self.assertTrue(plan_errors(self.plan))
