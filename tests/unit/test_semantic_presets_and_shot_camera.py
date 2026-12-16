import json
import tempfile
import unittest
from pathlib import Path

from _media_fixtures import video
from _support import FIXTURES, ROOT
from test_cli import invoke
from test_jianying_writer_verify import fixture

from editing_kit.editorial.hard_cuts import _plan_shots, plan_cut_issues
from editing_kit.editorial.semantic_presets import list_semantic_presets, resolve_semantic_preset
from editing_kit.editorial.validation import load_json, plan_errors
from editing_kit.jianying import compile_draft, verify_draft
from editing_kit.jianying.verify import _state
from editing_kit.jianying.keyframes import make_slow_camera_drift_keyframes, shot_camera_parameters


class SemanticPresets(unittest.TestCase):
    def test_eight_contracts_and_plan_relations(self):
        expected = {"因果": "causal_flow", "转折": "native_emphasis", "递进": "native_emphasis",
                    "对比": "dual_compare", "并列": "parallel_stack", "总分": "vector_callout",
                    "承接": "leave_blank", "举证": "evidence_cutaway"}
        self.assertEqual({r["relation"] for r in list_semantic_presets()}, set(expected))
        plan = load_json(FIXTURES / "plan-valid.json")
        plan["sentences"].append(dict(plan["sentences"][0], sentence_id="S2"))
        for relation, choice in expected.items():
            with self.subTest(relation=relation):
                plan["sentences"][1]["relation_to_prev"] = relation
                self.assertEqual(plan_errors(plan), [])
                action = resolve_semantic_preset(relation, duration_us=4_000_000)
                self.assertEqual(action["template_id"] or action["action"], choice)
                self.assertFalse(action["degraded"])
                self.assertTrue(action["forbidden"])
                self.assertTrue(action["reason"])

    def test_breathing_permissions_and_reading(self):
        for kwargs in (dict(prev_heavy_packaging=True), dict(content={"emotional_low": True}),
                       dict(duration_us=1_199_999), dict(profile={"allowed_engines": []})):
            result = resolve_semantic_preset("因果", **kwargs)
            self.assertEqual((result["action"], result["engine"], result["camera_cue"],
                              result["template_id"], result["native_animation"], result["degraded"]),
                             ("leave_blank", None, "none", None, None, True))
        for kwargs in (dict(profile="commercial-montage"), dict(duration_us=1_200_000),
                       dict(content={"fps": 10}, duration_us=2_900_000)):
            result = resolve_semantic_preset("因果", **kwargs)
            self.assertEqual((result["action"], result["engine"], result["native_animation"],
                              result["template_id"], result["degraded"]),
                             ("native_emphasis", "native", "fade_in", None, True))
        self.assertEqual(resolve_semantic_preset("因果", duration_us=2_000_000)["action"], "template")

    def test_reading_window_after_trigger_and_native_fallback(self):
        # At 25 fps, native fade takes 4 frames, followed by 25 stable reading frames.
        for remaining, expected in ((2_000_000, "template"), (1_999_999, "native_emphasis"),
                                    (1_160_000, "native_emphasis"), (1_159_999, "leave_blank"),
                                    (100_000, "leave_blank")):
            onset = 4_000_000 - remaining
            words = [dict(word_id="a", text="原因", start_us=0),
                     dict(word_id="b", text="所以", start_us=onset)]
            result = resolve_semantic_preset("因果", duration_us=4_000_000, content={"words": words})
            self.assertEqual(result["action"], expected, result)
            if expected == "leave_blank":
                self.assertIsNone(result["anchor"])
                self.assertIn(str(remaining), result["reason"])
            else:
                self.assertEqual(result["anchor"]["source_us"], onset)
        denied = resolve_semantic_preset("因果", profile={"allowed_engines": ["native"]},
                                         duration_us=4_000_000, content={"words": words})
        self.assertEqual(denied["action"], "leave_blank")
        self.assertIn("remotion", denied["reason"])
        self.assertIn("100000", denied["reason"])
        native = resolve_semantic_preset("转折", duration_us=4_000_000, content={"words": [
            dict(word_id="last", text="但是", start_us=3_900_000)]})
        self.assertEqual(native["action"], "leave_blank")

    def test_anchor_window_uses_one_clock_and_sentence_origin(self):
        words = [dict(word_id="a", source_id="A", text="原因", start_us=12_000_000),
                 dict(word_id="b", source_id="A", text="所以", start_us=15_900_000)]
        resolve = lambda ctx: resolve_semantic_preset("因果", duration_us=4_000_000, content=ctx)
        self.assertEqual(resolve({"words": words})["action"], "leave_blank")
        words[0]["output_range"] = {"start_us": 5_000_000}
        words[1]["output_range"] = {"start_us": 5_400_000, "end_us": 5_500_000}
        words[1]["source_id"] = "B"
        self.assertEqual(resolve({"words": words})["action"], "template")
        # Include leading silence before the first spoken word and exclude trailing source time.
        ctx = {"words": words, "output_range": {"start_us": 1_500_000, "end_us": 5_500_000}}
        self.assertEqual(resolve(ctx)["action"], "leave_blank")
        self.assertEqual(resolve_semantic_preset("因果", content=ctx)["action"], "leave_blank")

    def test_word_onset_and_cli(self):
        words = [dict(word_id=f"W{i}", text=t, start_us=i*100_000,
                      output_range={"start_us": i*100_000+50_000})
                 for i, t in enumerate(("原来", "而", "是"))]
        action = resolve_semantic_preset("对比", content={"words": words})
        self.assertEqual(action["anchor"], {"word_id": "W1", "source_us": 100_000, "output_us": 150_000})
        self.assertEqual(resolve_semantic_preset("因果", content={"words": words})["anchor"]["word_id"], "W0")
        result = invoke("preset-list", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["presets"], list_semantic_presets())
        result = invoke("resolve-preset", "举证", "--duration-us", "1500000", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["action"], "native_emphasis")
        self.assertEqual(invoke("resolve-preset", "未知", "--json").returncode, 1)


CAMERAS = [
    dict(mode="static", scale=1.),
    dict(mode="push_in", start_scale=1., end_scale=1.08, end_x=.04,
         curve="ease_in_out", trigger_word_id="cue"),
    dict(mode="cut_in", scale=1.12),
    dict(mode="pull_out", start_scale=1.1, end_scale=1., start_y=.04, end_y=0., curve="ease_in_out"),
]


def four_shot_plan(root):
    plan, assets = fixture(root)
    video(root / "four.mp4", duration=4, fps="25")
    assets["sources"] = {"s0": dict(assets["sources"]["s0"], path="four.mp4")}
    assets["audio"][0]["end_us"] = 2_000_000
    plan.update(packaging=[], evidence_catalog=[], output_duration_us=4_000_000,
                words=[dict(word_id="claim", source_id="s0", text="Claim", start_us=0, end_us=160_000),
                       dict(word_id="cue", source_id="s0", text="Example", start_us=1_000_000, end_us=1_160_000)],
                sentences=[dict(sentence_id="s1", group_id="g", relation_to_prev=None,
                                level="point", word_ids=["claim"], protected_spans=[]),
                           dict(sentence_id="s2", group_id="g", relation_to_prev="举证",
                                level="point", word_ids=["cue"], protected_spans=[])])
    model = plan["decisions"][0]
    plan["decisions"] = []
    for i, camera in enumerate(CAMERAS):
        times = dict(start_us=i*1_000_000, end_us=(i+1)*1_000_000)
        plan["decisions"].append(dict(model, **times, evidence=dict(model["evidence"], **times),
                                      camera=camera, framing=dict(scale=1.30, x=0, y=0)))
    return plan, assets


class ShotCameras(unittest.TestCase):
    def test_four_segments_build_verify_and_readback(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = four_shot_plan(root)
            path = root / "plan.json"
            path.write_text(json.dumps(plan))
            path.with_suffix(".assets.json").write_text(json.dumps(assets))
            draft = root / "draft"
            build = invoke("build", path, "--out", draft, "--policy", "strict", "--json")
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            self.assertTrue(json.loads(build.stdout)["installed"])
            verify = invoke("verify", draft, "--policy", "strict", "--json")
            self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
            report = json.loads(verify.stdout)
            expected_checks = [
                "track_non_overlap", "single_line_text", "keyframes_valid", "uniform_text_scale",
                "broll_flower_exclusive", "ordinary_flower_exclusive", "text_safe_area",
                "text_boxes_non_overlap", "all_asset_paths_exist", "hidden_backup_valid",
                "native_animation_integrity", "voice_edl_alignment", "unique_visual_material_ids",
                "macos_8bit_h264_media", "exact_source_target_microseconds", "clean_independent_draft",
                "no_staircase_tracks", "no_handoff_flash_gap",
            ]
            self.assertEqual([c["name"] for c in report["checks"]], expected_checks)
            self.assertEqual((report["passed_count"], report["total_checks"]), (18, 18))
            data = load_json(draft / "draft_info.json")
            self.assertEqual(load_json(draft / "draft_content.json"), data)
            shots = data["tracks"][0]["segments"]
            self.assertEqual(len(shots), 4)
            paths = {m["id"]: m["path"] for m in data["materials"]["videos"]}
            self.assertEqual(len({paths[s["material_id"]] for s in shots}), 1)
            meta = load_json(draft / "draft_meta_info.json")["editing_kit"]
            self.assertEqual(meta["camera_word_anchors"], {shots[1]["id"]: "cue"})
            for i, (shot, start, end) in enumerate(zip(shots, (1., 1., 1.12, 1.1), (1., 1.08, 1.12, 1.))):
                self.assertEqual(shot["source_timerange"], dict(start=i*1_000_000, duration=1_000_000))
                self.assertEqual(shot["clip"]["scale"], {"x": start, "y": start})
                self.assertEqual(shot["clip"]["transform"], {"x": 0., "y": .04 if i == 3 else 0.})
                channels = shot["common_keyframes"]
                if start == end:
                    self.assertEqual(channels, [])
                    continue
                expected = {"KFTypeScaleX": [start, end], "KFTypeScaleY": [start, end]}
                expected.update({"KFTypePositionX": [0., .04]} if i == 1 else {"KFTypePositionY": [.04, 0.]})
                self.assertEqual([ch["property_type"] for ch in channels], list(expected))
                for channel in channels:
                    a, b = channel["keyframe_list"]
                    self.assertEqual([a["time_offset"], b["time_offset"]], [0, 1_000_000])
                    self.assertEqual([a["values"][0], b["values"][0]], expected[channel["property_type"]])
                    self.assertEqual(a["curveType"], "FreeCurveInOut")
                    self.assertEqual(b["curveType"], "FreeCurveInOut")
                    self.assertEqual(a["right_control"], {"x": 420_000, "y": 0.})
                    self.assertEqual(b["left_control"], {"x": -420_000, "y": 0.})

    def test_build_rejects_letterboxed_absolute_camera(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = four_shot_plan(root)
            plan["canvas"] = dict(width=1080, height=1920)
            path = root / "plan.json"
            path.write_text(json.dumps(plan))
            path.with_suffix(".assets.json").write_text(json.dumps(assets))
            result = invoke("build", path, "--out", root / "draft", "--policy", "strict", "--json")
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("黑边", result.stdout)
            self.assertFalse((root / "draft").exists())

    def test_mode_coverage_directions_and_word_validation(self):
        plan = load_json(FIXTURES / "plan-valid.json")
        for camera in (dict(mode="push_in", end_scale=1.), dict(mode="pull_out", end_scale=2.),
                       dict(mode="cut_in", end_x=.08), dict(mode="static", scale=1.1, start_x=.11),
                       dict(mode="side_shift", scale=1., end_y=.01), dict(mode="static", trigger_word_id="missing"),
                       dict(mode="cut_in", scale=1.1, end_scale=1.2)):
            plan["decisions"][0]["camera"] = camera
            self.assertIn("decisions[0].camera", " ".join(plan_errors(plan)))
        valid = dict(mode="push_in", trigger_word_id="W1")
        plan["decisions"][0]["camera"] = valid
        self.assertEqual(plan_errors(plan), [])
        plan["decisions"][0]["start_us"] = 300_000
        self.assertIn("camera.trigger_word_id", " ".join(plan_errors(plan)))

    def test_side_shift_and_curve_handles(self):
        for curve, right, left in (("linear", 0, 0), ("ease_in", 28_000, 0),
                                   ("ease_out", 0, -28_000), ("ease_in_out", 28_000, -28_000)):
            p = shot_camera_parameters(dict(mode="side_shift", scale=1.2, end_x=-.12, curve=curve))
            channel = make_slow_camera_drift_keyframes(duration_us=66_666, **p)[-1]
            self.assertEqual(channel["property_type"], "KFTypePositionX")
            a, b = channel["keyframe_list"]
            self.assertEqual((a["time_offset"], b["time_offset"]), (0, 66_666))
            self.assertEqual((a["values"], b["values"]), ([0.], [-.12]))
            self.assertEqual((a["right_control"]["x"], b["left_control"]["x"]), (right, left))

    def test_p4_plan_and_real_draft_agree_on_scale_boundary(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = four_shot_plan(root)
            first, second = plan["decisions"][:2]
            first["camera"] = dict(mode="push_in", end_scale=1.08, curve="ease_out")
            second.update(start_us=1_400_000, end_us=2_400_000, camera=dict(mode="static", scale=1.))
            second["evidence"].update(start_us=1_400_000, end_us=2_400_000)
            plan.update(decisions=[first, second], words=[], sentences=[], output_duration_us=2_000_000,
                        editorial_tone=dict(emotion="neutral", density="narrative", pacing="breathing", rationale="气口"))
            path = root / "plan.json"
            path.with_suffix(".assets.json").write_text(json.dumps(assets))
            # Preserve the incoming threshold checks and distinguish eased from linear motion
            # using the *same* encoded zoom endpoints.
            for index, (curve, end_scale, scale, expected_code) in enumerate((
                ("ease_out", 1.08, 1., 1), ("ease_out", 1.08, 1.0001, 1),
                ("linear", 1.08, 1., 1), ("linear", 1.081, 1., 1), ("ease_out", 1.081, 1., 0),
                ("linear", 1 + .08/.96, 1., 0), ("linear", 1 + .08/.96, 1.0001, 1),
            )):
                first["camera"].update(curve=curve, end_scale=end_scale)
                second["camera"]["scale"] = scale
                path.write_text(json.dumps(plan))
                qa = invoke("qa-check", "--plan", path, "--json")
                self.assertEqual(qa.returncode, expected_code, qa.stdout)
                target = root / f"draft-{index}"
                build = invoke("build", path, "--out", target, "--policy", "strict", "--json")
                self.assertEqual(build.returncode, expected_code, build.stdout)
                if expected_code:
                    issue, = json.loads(qa.stdout)["issues"]
                    self.assertEqual((issue["cut_us"], issue["jump_us"]), (1_000_000, 400_000))
                    self.assertIn(issue["reason"], build.stdout)
                    self.assertFalse(target.exists())
                    stage = root / f"stage-{index}"
                    compile_draft(plan, assets, "macos-11x", stage, target)
                    report = verify_draft(stage, "strict", target)
                    self.assertEqual(report["issues"], [issue])
                else:
                    report = json.loads(invoke("verify", target, "--json").stdout)
                    self.assertTrue(report["ok"], report["errors"])
                    self.assertIn("slow_pace_same_frame_hard_cut", [c["name"] for c in report["checks"]])

    def test_last_displayed_state_with_one_frame_and_native_bezier(self):
        shot = dict(action="keep", source_id="a", start_us=0, end_us=1_000_000,
                    camera={"mode": "push_in", "end_scale": 1.08})
        plan = dict(fps=25, decisions=[shot])
        self.assertAlmostEqual(next(_plan_shots(plan, {}))[-1][2], 1.0768)
        shot["end_us"] = 40_000
        self.assertEqual(next(_plan_shots(plan, {}))[-1][2], 1.)
        # Over 120 ms these native time handles make Bézier time exactly linear.
        # At the last displayed frame, t=2/3, the vertical controls yield p=t**3.
        del shot["camera"]
        shot["end_us"] = 120_000
        drift = dict(end_scale=1.18, easing="cubic_bezier", bezier=(1/3, 0., 2/3, 0.))
        expected = 1 + .18 * (2/3)**3
        self.assertAlmostEqual(next(_plan_shots(plan, {"a": {"camera": drift}}))[-1][2], expected)
        seg = {"common_keyframes": make_slow_camera_drift_keyframes(duration_us=120_000, **drift)}
        self.assertAlmostEqual(_state(seg, 80_000)[2], expected)

    def test_p4_compares_outgoing_end_to_incoming_start(self):
        first = dict(source_id="A", action="keep", start_us=0, end_us=1_000_000,
                     camera={"mode": "push_in", "end_scale": 1.08})
        second = dict(first, start_us=1_200_000, end_us=2_200_000, camera={"mode": "static"})
        plan = dict(decisions=[first, second], packaging=[], fps=25)
        def issues():
            return list(plan_cut_issues(plan, {"A": {"camera": {"end_scale": 1.5}}}))
        self.assertEqual(len(issues()), 1)
        first["camera"]["end_scale"] = 1.09
        self.assertEqual(issues(), [])
        second["camera"] = dict(mode="push_in", start_scale=1.08, end_scale=1.20)
        self.assertEqual([r["cut_us"] for r in issues()], [1_000_000])
        first["camera"] = dict(mode="side_shift", scale=1.08, end_x=.04)
        self.assertEqual(len(issues()), 1)
        first["camera"]["end_x"] = .04/.96
        self.assertEqual(issues(), [])
        first["camera"]["end_x"] = .0399
        self.assertEqual(len(issues()), 1)
        del first["camera"]
        second["camera"] = dict(mode="static", scale=1.5)
        self.assertEqual(len(issues()), 1)
        first["framing"] = dict(scale=1., x=0., y=0.)
        self.assertEqual(issues(), [])
