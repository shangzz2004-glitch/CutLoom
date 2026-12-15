import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from _support import ENV, FIXTURES, ROOT

from editing_kit.editorial.validation import load_json, load_schema, schema_errors
from editing_kit.motion.contracts import contract_errors, spec_errors
from editing_kit.motion.cue_driver import bind_cues
from editing_kit.motion.tokens import motion_tokens, spring_javascript, spring_value
from editing_kit.templates import build_plan, remotion_props, studio_html, template_list
from editing_kit.templates.cases import EXAMPLES
from editing_kit.templates.regression import PROFILES, FilmCheck, run_regression
from editing_kit.templates.studio import read_profile
from editing_kit.templates.spatial import SPATIAL


class DiagramTemplates(unittest.TestCase):
    def setUp(self):
        self.profile = read_profile(PROFILES[0])
        self.tokens = motion_tokens(self.profile)
        self.plan = {"element_ids": ["premise", "conclusion"]}
        self.words = [
            {"word": "看", "start": 0.85, "end": 0.95},
            {"word": "看", "start_us": 1040001, "end_us": 1080000},
            {"word": "看", "start": 1.41, "end": 1.50},
        ]
        self.bindings = [
            {"element_id": "premise", "word_index": 1},
            {"element_id": "conclusion", "anchor_word": "看", "occurrence": 2},
        ]

    def bind(self, **change):
        args = {
            "plan": self.plan,
            "words": self.words,
            "clip_start_us": 1000000,
            "clip_end_us": 4000000,
            "fps": 25,
            "tokens": self.tokens,
            "bindings": self.bindings,
        }
        return bind_cues(**{**args, **change})

    def test_token_schema_and_profile_fallback(self):
        for key in ("motion_tokens", "diagram_template"):
            self.assertEqual(
                schema_errors(
                    load_schema(key), load_json(FIXTURES / "draft-07.meta.json")
                ),
                [],
            )
        raw = load_json(ROOT / "profiles" / PROFILES[0] / "profile.json")
        raw.pop("motion_tokens")
        self.assertEqual(schema_errors(raw, load_schema("profile")), [])
        self.assertEqual(motion_tokens(raw)["token_set_id"], "default-v1")
        for parent, key, value in [
            ("spring", "mass", 0),
            ("camera_rig", "drift_scale", 0.081),
            ("dim_transition", "scale", 0.49),
            ("easing", "enter", [0, 0, 1]),
            ("easing", "exit", [-0.1, 0, 1, 1]),
            ("easing", "emphasis", [0, 1, 0, 1, 0]),
        ]:
            bad = deepcopy(self.tokens)
            bad[parent][key] = value
            errors = schema_errors(dict(raw, motion_tokens=bad), load_schema("profile"))
            self.assertIn(parent + "." + key, "\n".join(errors))

    def test_physical_step_response(self):
        cfg = {"mass": 1, "damping": 0, "stiffness": 100, "overshoot_clamping": False}
        self.assertEqual(spring_value(0, 25, cfg), 0)
        self.assertGreater(spring_value(8, 25, cfg), 1.99)
        cfg["overshoot_clamping"] = True
        self.assertEqual(spring_value(16, 25, cfg), 1)
        for damping in (20, 30):
            curve = [
                spring_value(f, 25, dict(cfg, damping=damping)) for f in range(100)
            ]
            self.assertEqual(sorted(curve), curve)
            self.assertAlmostEqual(curve[-1], 1, places=5)

    @unittest.skipUnless(shutil.which("node"), "JS 引擎可用于跨语言数值对照")
    def test_javascript_spring_parity(self):
        configs = [
            dict(
                self.tokens["spring"],
                mass=1,
                stiffness=100,
                damping=d,
                overshoot_clamping=c,
            )
            for d in (0, 5, 20, 50)
            for c in (True, False)
        ]
        samples = [
            [f, 29.97, cfg] for cfg in configs for f in (-1, 0, 1, 7.5, 15, 32, 120)
        ]
        script = (
            spring_javascript()
            + "\nconsole.log(JSON.stringify("
            + json.dumps(samples)
            + ".map(args=>springValue(...args))))"
        )
        values = json.loads(subprocess.check_output(["node", "-e", script], text=True))
        for args, value in zip(samples, values, strict=True):
            self.assertAlmostEqual(value, spring_value(*args), places=11)

    def test_word_binding_microseconds_seconds_and_fractional_fps(self):
        timing = self.bind()["timing"]
        self.assertEqual(timing["premise"]["appear_frame"], 2)
        self.assertEqual(timing["premise"]["dim_frame"], 11)
        self.assertEqual(timing["conclusion"]["appear_frame"], 11)
        self.assertEqual(
            timing["conclusion"]["exit_frame"], 75 - self.tokens["exit_frames"]
        )
        self.assertEqual(self.bind(fps=29.97)["frame_count"], 90)

    def test_unknown_duplicate_outside_and_unreadable_cues(self):
        for change, reason in [
            ({"bindings": [{"element_id": "missing", "word_index": 1}]}, "element_id"),
            ({"bindings": self.bindings[:1] * 2}, "element_id"),
            (
                {"bindings": [{"element_id": "premise", "anchor_word": "其它"}]},
                "[1000000, 4000000)",
            ),
            (
                {"bindings": [{"element_id": "premise", "word_index": 0}]},
                "[1000000, 4000000)",
            ),
            ({"bindings": [{"element_id": "premise", "word_index": 9}]}, "窗口"),
            (
                {
                    "bindings": [
                        {
                            "element_id": "premise",
                            "word_index": 2,
                            "anchor_word": "看",
                            "occurrence": 1,
                        }
                    ]
                },
                "word_cues",
            ),
            ({"clip_end_us": 1700000}, "延长窗口"),
            (
                {
                    "bindings": [
                        {"element_id": "premise", "word_index": 2},
                        {"element_id": "conclusion", "word_index": 1},
                    ]
                },
                "conclusion 起音倒挂",
            ),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError) as err:
                self.bind(**change)
            self.assertIn(reason, str(err.exception))

    def test_required_fields_counts_blank_and_actual_overflow(self):
        for meta in template_list():
            kind = meta["template_id"]
            props = dict(EXAMPLES[kind])
            del props[meta["required"][0]]
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(ValueError, meta["required"][0]),
            ):
                build_plan(kind, props, self.profile)
        for kind, key, n in [
            ("parallel_stack", "items", 6),
            ("causal_flow", "nodes", 1),
            ("vector_callout", "labels", 5),
            ("insight_takeaway", "actions", 4),
            ("insight_takeaway", "actions", 0),
        ]:
            with self.assertRaisesRegex(ValueError, key):
                build_plan(
                    kind, dict(EXAMPLES[kind], **{key: ["词"] * n}), self.profile
                )
        for text, reason in [
            ("   ", "definition"),
            ("长文" * 10000, "definition.*减字"),
        ]:
            with self.assertRaisesRegex(ValueError, reason):
                build_plan(
                    "concept_card",
                    dict(EXAMPLES["concept_card"], definition=text),
                    self.profile,
                )

    def test_layout_and_remotion_contract(self):
        for identifier in PROFILES:
            profile = read_profile(identifier)
            for kind, props in EXAMPLES.items():
                with self.subTest(identifier=identifier, kind=kind):
                    plan = remotion_props(kind, props, profile)
                    self.assertEqual(plan, json.loads(json.dumps(plan)))
                    self.assertEqual(plan["durationInFrames"], plan["frame_count"])
                    self.assertEqual(plan["width"], profile["canvas"]["width"])
                    expected_rig = dict(enabled=True, drift_scale=0.015, idle_float_px=2.5,
                                        idle_period_sec=4.2, parallax_depth=0.35)
                    self.assertEqual(plan["motion_tokens"], {"camera_rig": expected_rig, **profile["motion_tokens"]})
                    self.assertEqual(
                        len(set(plan["element_ids"])), len(plan["elements"])
                    )
                    spec = {
                        k: plan[k]
                        for k in (
                            "fps",
                            "canvas",
                            "frame_count",
                            "text_slots",
                            "motion_tokens",
                            "template_id",
                            "template_props",
                            "word_cues",
                        )
                    }
                    self.assertEqual(
                        contract_errors(
                            dict(
                                spec,
                                spec_id="x",
                                source_path="x.tsx",
                                engine="remotion",
                            ),
                            "MotionSpec",
                        ),
                        [],
                    )

    def test_film_payload_and_script_escaping(self):
        props = dict(EXAMPLES["concept_card"], title="</script><script>1</script>")
        page = studio_html("concept_card", props, self.profile)
        parser = FilmCheck()
        parser.feed(page)
        data = json.loads(parser.payload)
        self.assertEqual(data["initial"]["text_slots"][0]["text"], props["title"])
        self.assertEqual(
            set(data), {"initial", "ultra_short", "ultra_long", "mixed_dense"}
        )
        for key in (
            "window.film =",
            "frame(seconds)",
            "seek(seconds)",
            "renderFrame(frame)",
        ):
            self.assertIn(key, parser.program)
        self.assertNotIn(props["title"], page)
        self.assertIn('<input id="platform-ui" type="checkbox">', page)
        self.assertRegex(page, r"body\.render #platform-overlay\s*\{\s*display:\s*none\b")

    def test_new_studio_graphics_and_slots(self):
        for kind, marker, count in (
            ("timeline_strip", "milestone_dot", 2), ("quote_spotlight", "quote_mark", 1),
            ("quadrant_matrix", "focused", 1), ("checklist_verdict", "verdict", 2),
            ("chapter_bumper", "chapter_bar", 1), ("evidence_cutaway", "highlight_term", 1),
            ("kinetic_subtitle", "highlight_bar", 1), ("insight_takeaway", "action_arrow", 2),
        ):
            parser = FilmCheck()
            parser.feed(studio_html(kind, EXAMPLES[kind], self.profile))
            for variant, plan in json.loads(parser.payload).items():
                with self.subTest(kind=kind, variant=variant):
                    marked = [e for e in plan["elements"] if e.get(marker)]
                    self.assertEqual(len(marked), count)
                    self.assertEqual([s["text"] for s in plan["text_slots"]],
                                     [e["text"] for e in plan["elements"]])
                    if kind == "checklist_verdict":
                        self.assertEqual([e["verdict"] for e in marked], ["pass", "fail"])

    def test_new_motion_prop_constraints(self):
        for kind, changes in (
            ("timeline_strip", {"milestones": [{"time": "一", "label": "始", "extra": 0}] * 2}),
            ("checklist_verdict", {"items": [{"verdict": "maybe", "text": "结果"}] * 2}),
            ("evidence_cutaway", {"excerpt": " "}), ("kinetic_subtitle", {"focus_word": ""}),
            ("insight_takeaway", {"actions": ["读完", " "]}),
            ("quote_spotlight", {"source": " "}), ("chapter_bumper", {"chapter_num": ""}),
            ("quadrant_matrix", {"focus": 4}), ("quadrant_matrix", {"quadrants": ["一"] * 3}),
        ):
            spec = dict(spec_id="test", source_path="film.html", engine="openfilm", fps=25,
                        frame_count=50, canvas=self.profile["canvas"], text_slots=[], template_id=kind,
                        template_props={**EXAMPLES[kind], **changes})
            with self.subTest(kind=kind, changes=changes):
                self.assertIn(next(iter(changes)), " ".join(contract_errors(spec, "MotionSpec")))

    def test_full_regression(self):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-S",
                "-m",
                "editing_kit.cli",
                "template-regress",
                "--json",
            ],
            env=ENV,
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["errors"], [])
        self.assertEqual(sum(row["ok"] for row in report["cases"] if row["template"] not in SPATIAL), 135)
        self.assertEqual(report["passed"], 162)

    def test_regression_reports_offending_case_and_preserves_existing_files(self):
        from editing_kit.templates.cases import CASES

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(CASES, ultra_long="长句" * 1000):
                report = run_regression(PROFILES[0], "dual_compare", root)
            self.assertFalse(report["ok"])
            self.assertEqual(report["passed"], 2)
            self.assertIn("ultra_long", report["errors"][0])
            self.assertIn("template_props", report["errors"][0])
            self.assertTrue((root / "index.html").exists())
            saved = {p.name: p.read_bytes() for p in root.iterdir()}
            with self.assertRaises(FileExistsError):
                run_regression(PROFILES[1], "concept_card", root)
            self.assertEqual(saved, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_cli_paths_filters_exit_codes_and_existing_output(self):
        def invoke(*args):
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "editing_kit.cli",
                    *map(str, args),
                    "--json",
                ],
                check=False,
                cwd=ROOT,
                env=ENV,
                text=True,
                capture_output=True,
            )
            return result.returncode, json.loads(result.stdout)

        code, listing = invoke("template-list")
        self.assertEqual(code, 0)
        ids = [row["template_id"] for row in listing["templates"]]
        self.assertEqual(len(set(ids) - set(SPATIAL)), 15)
        self.assertEqual(len(ids), 18)
        self.assertTrue(set(SPATIAL).issubset(ids))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            props, cues, film = (
                root / n for n in ("props.json", "cues.json", "film.html")
            )
            props.write_text(json.dumps(EXAMPLES["premise_conclusion"]))
            cues.write_text(
                json.dumps(
                    {
                        "clip_start_us": 1000000,
                        "clip_end_us": 4000000,
                        "fps": 25,
                        "words": self.words,
                        "bindings": self.bindings,
                    }
                )
            )
            args = (
                "template-studio",
                "premise_conclusion",
                "--profile",
                ROOT / "profiles" / PROFILES[0] / "profile.json",
                "--props",
                props,
                "--cues",
                cues,
                "--out",
                film,
            )
            self.assertEqual(invoke(*args)[0], 0)
            saved = film.read_bytes()
            self.assertEqual(invoke(*args)[0], 1)
            self.assertEqual(saved, film.read_bytes())
            status, report = invoke(
                "template-regress",
                "--template",
                "metric_callout",
                "--profile",
                PROFILES[1],
                "--out",
                root,
            )
            self.assertEqual((status, report["passed"]), (0, 3))
            self.assertTrue((root / "index.html").exists())
            for r in load_json(root / "regression-report.json")["cases"]:
                self.assertTrue((root / r["film"]).exists())
            self.assertEqual(invoke("template-regress", "--template", "wrong")[0], 1)

    def test_cli_studio_themes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in (None, "cinema-enterprise", "editorial-terracotta", "poster-impeccable",
                         "bento-modern", "classic", "unknown"):
                with self.subTest(theme=name):
                    out = Path(tmp) / f"{name}.html"
                    command = [sys.executable, "-B", "-m", "editing_kit.cli", "template-studio",
                               "concept_card", "--profile", PROFILES[0], "--out", str(out)]
                    if name:
                        command += ["--theme", name]
                    result = subprocess.run(command, env=ENV, capture_output=True, text=True)
                    if name == "unknown":
                        self.assertEqual(result.returncode, 2)
                        self.assertFalse(out.exists())
                        continue
                    self.assertEqual(result.returncode, 0, result.stderr)
                    parser = FilmCheck()
                    parser.feed(out.read_text())
                    for plan in json.loads(parser.payload).values():
                        self.assertEqual(plan["theme"], name or "cinema-enterprise")

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎")
    def test_live_themes_preserve_layers_slots_and_frame(self):
        cards = set(EXAMPLES) - set(SPATIAL)
        self.assertEqual(len(cards), 15)
        for kind in sorted(cards):
            props = EXAMPLES[kind]
            with self.subTest(template=kind):
                parser = FilmCheck()
                parser.feed(studio_html(kind, props, self.profile))
                script = self.studio_dom("?render=1&theme=poster-impeccable") + """
document.createElementNS = (_, tag) => Object.assign(new Element(), {tag});
Element.prototype.getStartPositionOfChar = i => ({x: i * 20});
Element.prototype.getEndPositionOfChar = i => ({x: (i + 1) * 20});
"""
                script += "document.getElementById('plans').textContent=" + json.dumps(parser.payload)
                script += ";\n" + parser.program + """
assert.equal(stage.attrs['data-theme'], 'poster-impeccable');
window.film.renderFrame(33);
const poses = groups.map(g => ({...g.attrs}));
function flat(node){return [node, ...node.children.flatMap(flat)];}
const variants = {
  'cinema-enterprise':[16,'#38BDF8','#E2E8F0'], 'editorial-terracotta':[10,'#9A431E','#1F2937'],
  'poster-impeccable':[8,'#FFFFFF','#111827'], 'bento-modern':[18,'#0F172A','#334155'],
  classic:[12,plan.palette.at(-1),plan.palette[0]]
};
for (const [name,[radius,head,body]] of Object.entries(variants)) {
  byId('theme').onchange({target:{value:name}});
  assert.equal(stage.attrs['data-theme'], name);
  assert.equal(current, 33);
  assert.deepEqual(groups.map(g=>g.attrs), poses);
  assert.deepEqual(window.film.text_slots, plans.initial.text_slots);
  for (const [i, g] of groups.entries()) {
    const e = plan.elements[i];
    const [graphics, text] = g.children;
    assert.equal(graphics.attrs['data-layer'], 'graphics');
    assert.ok(flat(graphics).every(n=>n.tag!=='text' && n.tag!=='tspan'));
    assert.equal(g.children.length, e.arrow ? 1 : 2);
    if (e.arrow) continue;
    assert.equal(text.attrs['data-layer'], 'text');
    assert.equal(text.attrs['data-slot-id'], e.id);
    assert.deepEqual(text.children.map(n=>[n.tag,n.textContent]), e.lines.map(s=>['text',s]));
    assert.equal(text.attrs.fill, e.role !== 'body' || (name !== 'classic' && e.focused) ? head : body);
    const card = graphics.children.find(n=>n.tag==='rect' && n.attrs.x===String(e.x)
      && n.attrs.width===String(e.w) && 'stroke' in n.attrs);
    assert.equal(+card.attrs.rx, name==='classic' && e.chapter_bar ? e.h/2 : radius);
    if (name==='cinema-enterprise') assert.ok(card.attrs.fill.startsWith('url(#surface-'));
    if (name==='poster-impeccable') {
      const shadow = graphics.children[graphics.children.indexOf(card)-1].attrs;
      assert.deepEqual([+shadow.x,+shadow.y,shadow.fill], [e.x+6,e.y+6,'#111827']);
    }
  }
}
"""
                result = subprocess.run(["node"], input=script, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_spatial_cli_props_and_schema(self):
        profile = read_profile("editorial-landscape")
        with tempfile.TemporaryDirectory() as directory:
            for kind in SPATIAL:
                props = deepcopy(EXAMPLES[kind])
                props["title"] = "用户自己的标题 <&>"
                source = Path(directory) / "props.json"
                source.write_text(json.dumps(props))
                out = Path(directory) / (kind + ".html")
                result = subprocess.run([sys.executable, "-B", "-m", "editing_kit.cli",
                    "template-studio", kind, "--profile", "editorial-landscape", "--props",
                    str(source), "--out", str(out)], env=ENV, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                parser = FilmCheck()
                parser.feed(out.read_text())
                self.assertEqual(json.loads(parser.payload)["initial"]["template_props"], props)
                self.assertNotIn(props["title"], out.read_text())
        for kind, field, value in (
            (SPATIAL[0], "layers", EXAMPLES[SPATIAL[0]]["layers"][:2]),
            (SPATIAL[0], "layers", [dict(number="01", title="文", description=" ")] * 3),
            (SPATIAL[1], "pillars", [dict(label="量", value=-1, highlight=True)] * 4),
            (SPATIAL[1], "pillars", [dict(label="量", value=1, highlight=True)] * 4),
            (SPATIAL[1], "pillars", [dict(label="量", value=1)] * 4),
            (SPATIAL[1], "kpi", dict(label="量", value="1", secondary=[])),
            (SPATIAL[2], "nodes", EXAMPLES[SPATIAL[2]]["nodes"][:3]),
            (SPATIAL[2], "core", " "),
        ):
            with self.subTest(kind=kind, field=field), self.assertRaisesRegex(ValueError, field):
                build_plan(kind, dict(EXAMPLES[kind], **{field: value}), profile)

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎")
    def test_spatial_graphics_slots_and_word_onsets(self):
        import xml.etree.ElementTree as ET
        for kind in SPATIAL:
            props = deepcopy(EXAMPLES[kind])
            props["subtitle"] = "指标 <&> 原文"
            profile = read_profile("editorial-landscape")
            ids = build_plan(kind, props, profile)["element_ids"]
            bindings = [dict(element_id=key, word_index=i) for i, key in enumerate(ids)]
            words = [dict(word="词", start=i*.25, end=i*.25+.1) for i in range(len(ids))]
            cues = dict(fps=24, clip_start_us=0, clip_end_us=12_000_000, words=words, bindings=bindings)
            parser = FilmCheck()
            parser.feed(studio_html(kind, props, profile, cues))
            script = self.studio_dom("?render=1") + """
Element.prototype.querySelectorAll = function(){return []};
document.createElementNS = (_, tag) => Object.assign(new Element(), {tag});
"""
            script += "document.getElementById('plans').textContent=" + json.dumps(parser.payload)
            script += ";\n" + parser.program + """
for(const theme of Object.keys(skins)) {
  byId("theme").onchange({target:{value:theme}});
  assert.equal(stage.attrs["data-theme"],theme);
  const [graphics,text]=byId("camera-layer").children;
  assert.equal(graphics.attrs["data-layer"],"graphics");
  assert.equal(text.attrs["data-layer"],"text");
  assert.deepEqual(text.children.map(g=>[g.attrs["data-slot-id"],g.children[0].textContent]),
    plan.text_slots.map(s=>[s.slot_id,s.text]));
  for(const [i,g] of groups.entries()){
    const at = i*6;
    if(at){window.film.seek((at-1)/24); assert.equal(+g.attrs.opacity,0);}
    window.film.seek(at/24); assert.ok(+g.attrs.opacity>0);
  }
}
console.log(byId("camera-layer").children[0].innerHTML);
"""
            run = subprocess.run(["node"], input=script, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            graphics = ET.fromstring("<svg>" + run.stdout + "</svg>")
            self.assertFalse(any(t.strip() for t in graphics.itertext()))
            self.assertFalse({"text", "foreignObject", "tspan"} & {e.tag for e in graphics.iter()})
            self.assertGreater(len(list(graphics.iter("path"))), 80)
            self.assertIsNotNone(graphics.find(".//feGaussianBlur"))
            self.assertIsNotNone(graphics.find(".//clipPath"))
            bound = {e.get("data-scene-element") for e in graphics.iter("g")} - {None}
            self.assertTrue(bound and bound <= set(ids))

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎")
    def test_left_hero_wraps_long_subtitle_before_the_chart(self):
        from editing_kit.templates.regression import _projected_boxes

        props = deepcopy(EXAMPLES["spatial_metric_pillars"])
        props["subtitle"] = "每个阶段均采用相同的指标和统计周期，比较同一组团队持续交付的变化趋势"
        props["pillars"].reverse()
        plan = remotion_props("spatial_metric_pillars", props, read_profile("editorial-landscape"))
        boxes = _projected_boxes(plan)
        subtitle = boxes["subtitle"]
        self.assertGreater(len(subtitle["lines"]), 1)
        self.assertEqual("".join(subtitle["lines"]), props["subtitle"])
        self.assertLess(subtitle["x"] + subtitle["w"], boxes["pillar-0-value"]["x"])
        self.assertLess(subtitle["y"] + subtitle["h"], boxes["kpi-label"]["y"])

    @staticmethod
    def studio_dom(query):
        # Record SVG attributes written by the real exported page without requiring a browser.
        return """
const assert = require('node:assert/strict');
const ids = new Map();
class Element {
  attrs = {}; style = {}; children = [];
  setAttribute(k,v){this.attrs[k]=String(v); if(k==="id") ids.set(v,this);}
  getComputedTextLength(){return 0;}
  appendChild(node){this.children.push(node);} replaceChildren(){this.children=[];}
}
const document = {getElementById(id) {
  if (!ids.has(id)) ids.set(id,new Element()); return ids.get(id);
}, createElementNS(){return new Element()}, fonts:{ready:Promise.resolve()},
body:{classList:{add(){},remove(){}}}};
const window = {}, location = {search:RENDER_QUERY};
function cancelAnimationFrame(){}
""".replace("RENDER_QUERY", json.dumps(query))

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎")
    def test_platform_overlay_in_studio(self):
        for profile_id, portrait in (("talking-head-vertical", True), ("editorial-landscape", False)):
            with self.subTest(profile=profile_id):
                parsed = FilmCheck()
                parsed.feed(studio_html("concept_card", EXAMPLES["concept_card"], read_profile(profile_id)))
                script = self.studio_dom("") + "\ndocument.getElementById('plans').textContent="
                script += json.dumps(parsed.payload) + ";\n" + parsed.program
                script += "\nconst portrait = " + json.dumps(portrait) + ";\n" + """
const cameraToggle = byId('camera-rig');
draw(20);
const snapshot = () => [byId('camera-layer').attrs.transform, groups[0].children[0].attrs.transform];
const still = snapshot();
cameraToggle.checked = true;
cameraToggle.onchange();
const moving = snapshot();
assert.notEqual(moving[0], still[0]);
assert.notEqual(moving[1], still[1]);
assert.equal(groups[0].children[1].attrs.transform, undefined);
draw(21);
assert.notDeepEqual(snapshot(), moving);
cameraToggle.checked = false;
cameraToggle.onchange();
assert.deepEqual(snapshot(), still);
const toggle = byId('platform-ui');
const overlay = () => byId('platform-overlay');
assert.equal(stage.children.at(-2), byId('safe'));
assert.equal(stage.children.at(-1), overlay());
assert.equal(overlay().attrs['pointer-events'], 'none');
assert.equal(overlay().children.length, portrait ? 4 : 3);
assert.equal(overlay().style.visibility, 'hidden');
toggle.checked = true;
toggle.onchange();
assert.equal(overlay().style.visibility, 'visible');
assert.equal(byId('safe').style.visibility, 'hidden');
byId('timeline').oninput({target:{value:'3'}});
assert.equal(current, 3);
const previous = overlay();
byId('variant').onchange({target:{value:'ultra_short'}});
assert.equal(plan, plans.ultra_short);
assert.notEqual(overlay(), previous);
assert.equal(overlay().style.visibility, 'visible');
toggle.checked = false;
toggle.onchange();
assert.equal(overlay().style.visibility, 'hidden');
"""
                run = subprocess.run(["node"], input=script, text=True, capture_output=True)
                self.assertEqual(run.returncode, 0, run.stderr)

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎")
    def test_openfilm_seconds_match_render_frame(self):
        assertions = """
function sample(method, time) {
  window.film[method](time);
  return [byId('counter').textContent, ...groups.map(g=>({...g.attrs}))];
}
for(let f=0; f<plan.frame_count; f++){
  const expected=sample('renderFrame',f);
  assert.deepEqual(sample('frame',f/plan.fps),expected);
  assert.deepEqual(sample('seek',f/plan.fps),expected);
}
if(plan.fps===25){
  assert.equal(Number(sample('frame',1.16)[1].opacity)>0,true);
  assert.equal(Number(sample('frame',(29-.0001)/25)[1].opacity),0);
}
"""
        for fps in (24, 25, 29.97, 30, 60):
            cues = dict(
                fps=fps,
                clip_start_us=0,
                clip_end_us=4_000_000,
                words=[dict(word="锚", start=1.16, end=1.2)],
                bindings=[dict(element_id="premise", word_index=0)],
            )
            parsed = FilmCheck()
            parsed.feed(
                studio_html(
                    "premise_conclusion",
                    EXAMPLES["premise_conclusion"],
                    self.profile,
                    cues,
                )
            )
            script = (
                self.studio_dom("?render=1")
                + "\ndocument.getElementById('plans').textContent="
                + json.dumps(parsed.payload)
                + ";\n"
            )
            run = subprocess.run(
                ["node"],
                input=script + parsed.program + assertions,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, (fps, run.stderr))

    def test_transcript_requires_nondecreasing_onsets(self):
        second = {"word": "看", "start": 2, "end": 2.1}
        first = {"word": "看", "start_us": 1000000, "end_us": 1000000}
        bindings = [{"element_id": "premise", "anchor_word": "看", "occurrence": 1}]
        with self.assertRaisesRegex(
            ValueError, r"words\[1\].start_us.*1000000.*2000000"
        ):
            self.bind(words=[second, first], bindings=bindings)
        timing = self.bind(words=[first, first, second], bindings=bindings)["timing"]
        self.assertEqual(timing["premise"]["appear_frame"], 0)
        with self.assertRaisesRegex(ValueError, r"words\[0\].*1000000.*999999"):
            self.bind(words=[dict(first, end_us=999999)], bindings=bindings)

    def test_numeric_bounds_with_mixed_json_types(self):
        for key, limit, accepted, rejected in [
            ("minimum", 0.5, [1, 1.0, 0.5], [0, 0.0]),
            ("maximum", 0.5, [0, 0.0, 0.5], [1, 1.0]),
            ("exclusiveMinimum", 0.0, [1, 1.0], [0, 0.0]),
            ("exclusiveMaximum", 1.0, [0, 0.0], [1, 1.0]),
        ]:
            schema = {"type": "number", key: limit}
            for value in accepted:
                self.assertEqual(schema_errors(value, schema), [])
            for value in [*rejected, False, True]:
                self.assertTrue(schema_errors(value, schema))
        for scale in (1, 1.0):
            self.tokens["dim_transition"]["scale"] = scale
            self.assertEqual(motion_tokens({"motion_tokens": self.tokens}), self.tokens)

    @unittest.skipUnless(shutil.which("node"), "需要本机 JS 引擎做弹簧对照")
    def test_extreme_springs_stay_finite_across_engines(self):
        base = dict(mass=1, stiffness=100, damping=20, overshoot_clamping=False)
        invalid = [
            dict(base, **{key: value})
            for key, value in (
                ("mass", 0.001),
                ("mass", 1e200),
                ("damping", -1),
                ("damping", 1e200),
                ("stiffness", 0),
                ("stiffness", 1e200),
            )
        ]
        pairs = [(0, 25), (12, 30), (1e308, 1), (1e308, 1e-300)]
        samples = [
            [f, fps, dict(base, damping=d)]
            for d in (0, 1e-12, 1, 20 - 1e-10, 20, 20 + 1e-10, 1000)
            for f, fps in pairs
        ]
        for cfg in invalid:
            with self.assertRaises(ValueError):
                spring_value(0, 25, cfg)
        js = (
            spring_javascript()
            + "\nconst assert=require('node:assert/strict');\nfor(const cfg of "
            + json.dumps(invalid)
            + ")assert.throws(()=>springValue(0,25,cfg),RangeError);\n"
            + "console.log(JSON.stringify("
            + json.dumps(samples)
            + ".map(args=>springValue(...args))))"
        )
        results = json.loads(subprocess.check_output(["node"], input=js, text=True))
        for args, js_value in zip(samples, results, strict=True):
            py_value = spring_value(*args)
            self.assertTrue(math.isfinite(py_value))
            self.assertIsInstance(js_value, (int, float))
            self.assertAlmostEqual(py_value, js_value, places=11)
            if args[0] == 0:
                self.assertEqual(py_value, 0)
            if args[0] == 1e308 and args[2]["damping"] >= 1:
                self.assertEqual(py_value, 1)

    def test_dimmed_premise_bounds_and_collision(self):
        props = EXAMPLES["premise_conclusion"]
        for distance, scale, error in [
            (120, 1, "重叠"),
            (-2000, 0.5, "安全区"),
            (20, 1, None),
            (40, 0.5, None),
        ]:
            self.profile["motion_tokens"]["dim_transition"].update(
                shift_y_px=distance, scale=scale, opacity=0.5
            )
            if error:
                with self.assertRaisesRegex(
                    ValueError, "dim_transition.shift_y_px.*" + error + ".*scale"
                ):
                    build_plan("premise_conclusion", props, self.profile)
            else:
                plan = build_plan("premise_conclusion", props, self.profile)
                premise, conclusion = plan["elements"]
                bounds = premise["dim_bounds"]
                self.assertEqual(
                    bounds["y"],
                    premise["y"] + (1 - scale) * premise["h"] / 2 + distance,
                )
                self.assertLessEqual(bounds["y"] + bounds["h"], conclusion["y"])

    def test_motion_spec_dispatches_template_props(self):
        spec = dict(
            spec_id="demo",
            engine="openfilm",
            canvas=self.profile["canvas"],
            fps=25,
            frame_count=50,
            source_path="film.html",
            text_slots=[],
        )
        schema = load_schema("motion_spec")
        for fields, field in [
            ({}, None),
            ({"template_props": {"custom": 1}}, None),
            ({"template_id": "missing", "template_props": {}}, "template_id"),
            ({"template_id": "concept_card"}, "template_props"),
            (
                {"template_id": "concept_card", "template_props": {}},
                "template_props.definition",
            ),
            (
                {
                    "template_id": "parallel_stack",
                    "template_props": {"title": "标题", "items": ["甲"]},
                },
                "template_props.items",
            ),
            (
                {
                    "template_id": "concept_card",
                    "template_props": EXAMPLES["concept_card"],
                },
                None,
            ),
        ]:
            record = {**spec, **fields}
            for errors in (
                schema_errors(record, schema),
                contract_errors(record, "MotionSpec"),
                spec_errors(record, "openfilm"),
            ):
                if field:
                    self.assertIn(field, "\n".join(errors))
                else:
                    self.assertEqual(errors, [])

    def test_default_preview_rounds_fractional_read_up_to_68_frames(self):
        self.profile["motion_tokens"]["min_read_sec"] = 2.2333333333333334
        plan = remotion_props("concept_card", EXAMPLES["concept_card"], self.profile)
        tokens = plan["motion_tokens"]
        last = max(t["appear_frame"] for t in plan["timing"].values())
        self.assertEqual(plan["frame_count"] - last - max(
            tokens["enter_frames"], tokens["dim_transition"]["duration_frames"]
        ) - tokens["exit_frames"], 68)

    def test_premise_entry_can_collide_before_settling(self):
        tokens = self.profile["motion_tokens"]
        tokens.update(enter_frames=40, stagger_frames=1)
        tokens["dim_transition"].update(shift_y_px=27, scale=1, duration_frames=1)
        tokens["easing"]["enter"] = [0, 0, 1, 1]
        tokens["spring"]["damping"] = 0
        with self.assertRaisesRegex(ValueError, "重叠.*减小"):
            build_plan("premise_conclusion", EXAMPLES["premise_conclusion"], self.profile)

    def test_default_preview_has_exact_frame_count(self):
        for kind, props in EXAMPLES.items():
            plan = remotion_props(kind, props, self.profile)
            tokens = plan["motion_tokens"]
            last_onset = (len(plan["elements"]) - 1) * tokens["stagger_frames"]
            expected = last_onset + max(
                tokens["enter_frames"], tokens["dim_transition"]["duration_frames"]
            )
            expected += (
                math.ceil(30 * max(2, tokens["min_read_sec"])) + tokens["exit_frames"]
            )
            self.assertEqual(plan["durationInFrames"], expected)
            for entry in plan["timing"].values():
                self.assertEqual(entry["exit_frame"] + tokens["exit_frames"], expected)
