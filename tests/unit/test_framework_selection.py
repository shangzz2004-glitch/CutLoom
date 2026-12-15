import json
import unittest
from unittest.mock import Mock

from _support import ROOT
from editing_kit.motion import recommend_for_plan, select_framework
from editing_kit.motion.router import route
from test_cli import invoke


class FrameworkSelection(unittest.TestCase):
    def test_templates_and_router(self):
        for layout in ("concept_card", "dual_compare", "parallel_stack", "causal_flow",
                       "premise_conclusion", "metric_callout", "vector_callout", "timeline_strip",
                       "quote_spotlight", "quadrant_matrix", "checklist_verdict", "chapter_bumper",
                       "evidence_cutaway", "kinetic_subtitle", "insight_takeaway"):
            engine = {"concept_card": "hyperframes", "quote_spotlight": "hyperframes",
                      "kinetic_subtitle": "hyperframes", "chapter_bumper": "openfilm"}.get(layout, "remotion")
            with self.subTest(layout=layout):
                result = select_framework({"layout": layout})
                self.assertEqual((result["ideal_engine"], result["recommended_template"]), (engine, layout))
                adapter = Mock()
                adapter.probe.return_value = {"available": True}
                routed = route({"layout": layout}, {"allowed_engines": [engine]}, adapters={engine: adapter})
                self.assertEqual(routed, dict(status="ready", engine=engine, mode="render"))

    def test_router_applies_context_to_known_and_unknown_layouts(self):
        adapter = Mock()
        adapter.probe.return_value = {"available": True}
        for layout in ("subtitle", "自定义版式"):
            pack = dict(layout=layout, relation_to_prev="对比", level="point")
            result = route(pack, {"allowed_engines": ["remotion"]}, adapters={"remotion": adapter})
            self.assertEqual(result, dict(status="ready", engine="remotion", mode="render"))

    def test_relation_requires_emphasis(self):
        for relation, template in (("因果", "causal_flow"), ("对比", "dual_compare"), ("并列", "parallel_stack"),
                                   ("递进", "parallel_stack"), ("转折", "premise_conclusion"), ("总分", "vector_callout")):
            content = {"relation_to_prev": relation}
            self.assertEqual(select_framework(content)["ideal_engine"], "native")
            for emphasis in (dict(level="point"), dict(anchor_count=2), dict(density="analytical")):
                result = select_framework({**content, **emphasis})
                self.assertEqual((result["ideal_engine"], result["recommended_template"]), ("remotion", template))

    def test_quote_and_fullscreen_recommendations(self):
        quote = select_framework(dict(layout="quote_spotlight", multi_element=True))
        self.assertEqual((quote["ideal_engine"], quote["recommended_template"]), ("remotion", "quote_spotlight"))
        self.assertEqual(select_framework(dict(content_type="chapter_bumper"))["recommended_template"], "chapter_bumper")
        self.assertIsNone(select_framework(dict(standalone_fullscreen=True))["recommended_template"])

    def test_priority(self):
        cases = [
            ({}, "native"), (dict(content_type="product_showcase"), "native"),
            (dict(level="quote", emotion="restrained"), "native"), (dict(level="quote"), "hyperframes"),
            (dict(non_speech_driven=True, layout="subtitle"), "native"),
            (dict(needs_typography_measure=True), "hyperframes"),
            (dict(layout="kinetic_subtitle", multi_element=True), "remotion"),
            (dict(layout="concept_card", multi_element=True), "remotion"),
            (dict(non_speech_driven=True), "openfilm"),
            (dict(non_speech_evidence=dict(kind="beat", reference="b1", output_us=0), layout="title_card"), "openfilm"),
            (dict(layout="mg_intro", over_person=True), "openfilm"),
            (dict(content_type="chapter_bumper", over_person=True, has_data_metrics=True), "remotion"),
            (dict(standalone_fullscreen=True, multi_element=True), "openfilm"),
            (dict(standalone_fullscreen=True, engine="native"), "native"),
        ]
        for content, engine in cases:
            with self.subTest(content=content):
                self.assertEqual(select_framework(content)["ideal_engine"], engine)

    def test_explicit_constraints_and_fallback(self):
        result = select_framework(dict(engine="remotion", person_protection=[{}], measured_native=True),
                                  ROOT / "profiles/talking-head-vertical/profile.json")
        self.assertEqual(result["matched_rules"], ["explicit_engine"])
        self.assertEqual(result["selected_engine"], "hyperframes")
        self.assertEqual(result["mode"], "measured_native")
        self.assertEqual(len(result["constraints"]), 2)
        for word in ("Profile", "--alpha", "许可"):
            self.assertIn(word, " ".join(result["warnings"]))

    def test_availability(self):
        adapter = Mock()
        adapter.probe.return_value = {"available": False}
        profile = {"allowed_engines": ["hyperframes"]}
        content = dict(layout="mg_intro", editable=False)
        result = select_framework(content, profile, adapters={"hyperframes": adapter})
        adapter.probe.assert_not_called()
        self.assertFalse(result["constraints"])
        self.assertEqual(result["selected_engine"], "hyperframes")
        for registry in ({}, {"hyperframes": adapter}):
            row = select_framework(content, profile, adapters=registry, check_availability=True)
            self.assertIsNone(row["selected_engine"])
            self.assertEqual(row["mode"], "unresolved")
            self.assertIn("不可用", row["fallback_reason"])

    def test_plan_context_and_profile(self):
        plan = dict(profile="talking-head-vertical", editorial_tone=dict(density="high_density"),
                    sentences=[dict(sentence_id="s", relation_to_prev="对比")],
                    packaging=[dict(sentence_id="s", start_us=5, end_us=10), dict(engine="native")])
        report = recommend_for_plan(plan)
        self.assertEqual(report["summary"], dict(total=2, fallback_count=1,
                         ideal_engine={"remotion": 1, "native": 1}, selected_engine={"hyperframes": 1, "native": 1}))
        self.assertEqual(report["items"][0]["recommended_template"], "dual_compare")
        self.assertEqual(report["items"][0]["start_us"], 5)

    def test_cli_modes(self):
        for args in (("--input", ROOT / "tests/fixtures/plan-valid.json", "--layout", "chart"),
                     ("--plan", "a", "--input", "b")):
            self.assertEqual(invoke("select-framework", *args).returncode, 2)
        run = invoke("select-framework", "--layout", "metric_callout", "--no-editable", "--json")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)["constraints"], [])
