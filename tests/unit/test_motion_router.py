import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from _support import ROOT
from test_cli import invoke
from test_jianying_writer_verify import fixture

from editing_kit.editorial.validation import load_json
from editing_kit.jianying import (
    compile_draft,
    install_draft,
    inspect_draft,
    verify_draft,
)
from editing_kit.jianying.writer import plan_fingerprint
from editing_kit.motion.alpha_verify import verify_alpha
from editing_kit.motion.contracts import contract_errors, render_result, result_errors
from editing_kit.motion.router import ADAPTERS, route


def make_spec(source, size=(64, 40), count=5, engine="remotion"):
    return dict(
        spec_id="Graphic",
        engine=engine,
        source_path=str(source),
        canvas=dict(width=size[0], height=size[1]),
        fps=25,
        frame_count=count,
        text_slots=[dict(slot_id="caption", text="Build")],
    )


def movie(root, spec, *, opaque=False, intermittent=False):
    size = tuple(spec["canvas"][k] for k in ("width", "height"))
    im = Image.new("RGBA", size, "black" if opaque else (0, 0, 0, 0))
    im.paste((255, 64, 0, 255), (0, 0, size[0] // 4, size[1] // 4))
    png = root / "shape.png"
    im.save(png)
    inputs = ["-loop", "1", "-framerate", str(spec["fps"]), "-i", str(png)]
    target = root / ("black.mov" if opaque else "overlay.mov")
    if intermittent:
        frames = root / "frames"
        frames.mkdir()
        black = Image.new("RGBA", size, "black")
        last = spec["frame_count"] - 1
        for i in range(last + 1):
            (im if i in {0, spec["frame_count"] // 2, last} else black).save(
                frames / f"{i:03}.png"
            )
        inputs = ["-framerate", str(spec["fps"]), "-i", str(frames / "%03d.png")]
        target = root / "intermittent.mov"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            *inputs,
            "-frames:v",
            str(spec["frame_count"]),
            "-an",
            "-c:v",
            "prores_ks",
            "-profile:v",
            "4444",
            "-pix_fmt",
            "yuva444p10le",
            str(target),
        ],
        check=True,
    )
    return target


class MotionRouter(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "entry.tsx"
        self.source.write_text("// Synthetic graphics-only fixture")
        self.spec = make_spec(self.source)
        self.pack = dict(
            layout="chart", editable=True, engine="auto", person_protection=[]
        )
        self.profile = dict(allowed_engines=list(ADAPTERS))

    def test_live_probe_matches_doctor(self):
        result = invoke("doctor", "--json")
        self.assertEqual(result.returncode, 0, result.stdout)
        rows = json.loads(result.stdout)["engines"]
        self.assertEqual(set(rows), set(ADAPTERS))
        for key, adapter in ADAPTERS.items():
            row = adapter.probe()
            self.assertEqual(row, rows[key])
            self.assertEqual(row["available"], bool(row["version"]))
            if row["available"] and key != "native":
                run = subprocess.run(
                    [row["path"], *adapter.version_args], capture_output=True, text=True
                )
                self.assertEqual(run.returncode, 0)
                self.assertIn(row["version"], run.stdout + run.stderr)

    def test_invalid_cli_is_unavailable(self):
        cli = self.root / "tool"
        cli.write_text("#!/bin/sh\necho 1.2.3\nexit 3\n")
        cli.chmod(0o700)
        with patch("editing_kit.motion.adapters.executable", return_value=str(cli)):
            self.assertFalse(ADAPTERS["remotion"].probe()["available"])

    def test_validate_spec_and_render_result(self):
        adapter = ADAPTERS["remotion"]
        self.assertEqual(adapter.validate(self.spec), [])
        for bad in (
            dict(engine="native"),
            dict(frame_count=0),
            dict(unknown=True),
            dict(text_slots=self.spec["text_slots"] * 2),
            dict(source_path="/missing"),
        ):
            self.assertTrue(adapter.validate({**self.spec, **bad}))
        artifact = movie(self.root, self.spec)
        result = render_result(
            self.spec, artifact, "fixture", verify_alpha(artifact, self.spec)
        )
        self.assertFalse(result_errors(result, self.spec))
        old = {
            k: v
            for k, v in result.items()
            if k not in ("boundary_check", "editable_scope")
        }
        del old["alpha_check"]["samples"]
        self.assertEqual(result_errors(old, self.spec), [])
        for field in ("first_frame_ok", "last_frame_ok"):
            invalid = copy.deepcopy(result)
            invalid["boundary_check"][field] = False
            self.assertTrue(contract_errors(invalid, "RenderResult"))
        result["editable_scope"]["text"] = "none"
        self.assertTrue(result_errors(result, self.spec))

    def test_route_priority_profile_and_availability(self):
        registry = {k: Mock() for k in ADAPTERS}
        for adapter in registry.values():
            adapter.probe.return_value = dict(available=True)
        for layout, wanted in (
            ("subtitle", "native"),
            ("flower", "native"),
            ("push_in", "native"),
            ("volume_fade", "native"),
            ("measured_flower", "hyperframes"),
            ("connector", "remotion"),
            ("complex_card", "remotion"),
            ("mg_intro", "openfilm"),
            ("concept_film", "openfilm"),
        ):
            decision = route(
                {**self.pack, "layout": layout}, self.profile, adapters=registry
            )
            self.assertEqual(decision["engine"], wanted, layout)
        registry["remotion"].probe.return_value = dict(available=False)
        self.assertEqual(
            route(self.pack, self.profile, adapters=registry)["engine"], "hyperframes"
        )
        for pack, profile in (
            (self.pack, {"allowed_engines": ["native"]}),
            ({**self.pack, "engine": "remotion"}, self.profile),
            ({**self.pack, "person_protection": [{}]}, self.profile),
        ):
            self.assertEqual(
                route(pack, profile, adapters=registry)["status"], "unresolved"
            )

    def test_alpha_on_black_and_white_and_media_clock(self):
        artifact = movie(self.root, self.spec)
        data = verify_alpha(artifact, self.spec)
        self.assertEqual(data["actual_frames"], 5)
        samples = data["alpha_check"]["samples"]
        self.assertEqual([s["frame"] for s in samples], list(range(5)))
        self.assertTrue(
            all(
                s["alpha_min"] == 0
                and s["alpha_max"] == 255
                and s["background_difference"] == 255
                for s in samples
            )
        )
        for bad in (
            dict(fps=24),
            dict(frame_count=4),
            dict(canvas=dict(width=65, height=40)),
        ):
            with self.assertRaises(ValueError):
                verify_alpha(artifact, {**self.spec, **bad})
        black = movie(self.root, self.spec, opaque=True)
        with self.assertRaisesRegex(ValueError, "明暗底"):
            verify_alpha(black, self.spec)
        claimed = render_result(self.spec, black, "fixture", data)
        binding = dict(spec=self.spec, result=claimed)
        self.pack["person_protection"] = [dict(x=0, y=0, width=0.1, height=0.1)]
        self.assertEqual(
            route(self.pack, self.profile, motion=binding)["status"], "unresolved"
        )
        binding["spec"] = {**self.spec, "requires_alpha": False}
        self.assertEqual(
            route(self.pack, self.profile, motion=binding)["status"], "unresolved"
        )
        binding["spec"] = {**self.spec, "text_slots": []}
        binding["result"] = render_result(binding["spec"], artifact, "fixture", data)
        self.assertEqual(
            route(self.pack, self.profile, motion=binding)["status"], "unresolved"
        )

    def test_native_render_produces_an_editable_draft(self):
        plan, assets = fixture(self.root)
        entry = self.root / "plan.json"
        entry.write_text(json.dumps(plan))
        entry.with_suffix(".assets.json").write_text(json.dumps(assets))
        spec = make_spec(entry, (1920, 1080), 50, "native")
        result = ADAPTERS["native"].render(spec, self.root / "native-out")
        self.assertEqual(result_errors(result, spec), [])
        self.assertEqual(result["actual_frames"], 50)
        self.assertEqual(result["editable_scope"]["graphics"], "native")
        self.assertEqual(inspect_draft(result["artifact_path"])["kind"], "plaintext")

    def test_external_command_contracts_and_atomic_render(self):
        # Test transport with a local stand-in. The real CLI version test runs separately.
        project = self.root / "source"
        project.mkdir()
        entry = project / "film.html"
        entry.write_text("<html></html>")
        spec = make_spec(entry, engine="openfilm")
        fixture_file = movie(self.root, spec)
        cli = self.root / "fake-openfilm"
        cli.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--version" ]; then echo 1.2.3; exit 0; fi\n'
            'if [ "$1" = look ]; then touch look-ran; exit 0; fi\n'
            'test -f look-ran && test "$1" = render && test "$2" = --out && '
            'cp "$TEST_MOVIE" "$3"\n'
        )
        cli.chmod(0o700)
        adapter = ADAPTERS["openfilm"]
        out = self.root / "render"
        with (
            patch("editing_kit.motion.adapters.executable", return_value=str(cli)),
            patch.dict("os.environ", {"TEST_MOVIE": str(fixture_file)}),
        ):
            result = adapter.render(spec, out)
            self.assertEqual(result_errors(result, spec), [])
            self.assertEqual(result["engine_version"], "1.2.3")
            self.assertFalse((project / "look-ran").exists())
            with self.assertRaises(FileExistsError):
                adapter.render(spec, out)
            bad = dict(spec, frame_count=4)
            failed = self.root / "failed"
            with self.assertRaisesRegex(ValueError, "实际帧数"):
                adapter.render(bad, failed)
            self.assertEqual(list(failed.iterdir()), [])
        (hf,) = ADAPTERS["hyperframes"].commands(
            spec, "hyperframes", entry, fixture_file
        )
        self.assertEqual(hf[hf.index("--format") + 1], "mov")
        with patch.dict("os.environ", {"REMOTION_BROWSER_EXECUTABLE": str(cli)}):
            (rem,) = ADAPTERS["remotion"].commands(
                spec, "remotion", self.source, fixture_file
            )
        self.assertIn("--pixel-format=yuva444p10le", rem)
        self.assertIn("--muted", rem)
        self.assertEqual(
            ADAPTERS["remotion"].parse_version("On version: 4.0.123\n- @remotion/cli"),
            "4.0.123",
        )

    def overlay_project(self):
        plan, assets = fixture(self.root)
        plan["profile"] = "editorial-landscape"
        pack = plan["packaging"][0]
        plan["packaging"] = [pack]
        pack.update(
            layout="title_card",
            engine="remotion",
            end_us=1519000,
            reading_us=300000,
            person_protection=[dict(x=0, y=0, width=0.01, height=0.01)],
        )
        styles = dict(y=-0.1, px=40, role="flower")
        assets["text"] = {"0": styles}
        spec = make_spec(self.source, (1920, 1080), 13)
        artifact = movie(self.root, spec)
        result = render_result(
            spec, artifact, "synthetic-ffmpeg-fixture", verify_alpha(artifact, spec)
        )
        assets["motion"] = {"0": dict(spec=spec, result=result)}
        return plan, assets, spec, artifact

    def test_intermediate_black_frame_blocks_decode_build_and_verify(self):
        plan, assets, spec, artifact = self.overlay_project()
        entry = self.root / "plan.json"
        manifest = entry.with_suffix(".assets.json")
        entry.write_text(json.dumps(plan))
        manifest.write_text(json.dumps(assets))
        installed = self.root / "installed"
        good = invoke("build", entry, "--out", installed, "--json")
        self.assertEqual(good.returncode, 0, good.stdout)
        bad = movie(self.root, spec, intermittent=True)
        with self.assertRaisesRegex(ValueError, "第 1 帧完全不透明"):
            verify_alpha(bad, spec)
        assets["motion"]["0"]["result"]["artifact_path"] = str(bad)
        manifest.write_text(json.dumps(assets))
        rejected = self.root / "rejected"
        result = invoke("build", entry, "--out", rejected, "--json")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("第 1 帧完全不透明", result.stdout)
        self.assertFalse(rejected.exists())
        saved = next((installed / "media").glob("motion-*.mov"))
        saved.write_bytes(bad.read_bytes())
        verified = invoke("verify", installed, "--policy", "strict", "--json")
        self.assertEqual(verified.returncode, 1, verified.stdout)
        self.assertIn("第 1 帧完全不透明", verified.stdout)

    def test_invisible_native_motion_slot_fails_strict_verify(self):
        plan, assets, _, _ = self.overlay_project()
        stage, final = self.root / "stage", self.root / "final"
        compile_draft(plan, assets, "macos-11x", stage, final)
        install_draft(stage, final)
        draft = load_json(final / "draft_info.json")
        slot = next(
            s
            for t in draft["tracks"]
            if t["type"] == "text" and not t["attribute"]
            for s in t["segments"]
            if s["visible"]
        )
        slot["clip"]["alpha"] = 0
        for name in ("draft_info.json", "draft_content.json"):
            (final / name).write_text(json.dumps(draft))
        result = invoke("verify", final, "--policy", "strict", "--json")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("全透明", result.stdout)

    def test_hyperframes_accepts_integer_and_fraction_fps(self):
        adapter = ADAPTERS["hyperframes"]
        entry = self.root / "index.html"
        entry.write_text("<html></html>")
        cli = adapter.probe()
        for fps, expected in ((25.0, "25"), (29.97, "2997/100")):
            with self.subTest(fps=fps):
                spec = dict(make_spec(entry, engine="hyperframes"), fps=fps)
                self.assertEqual(adapter.validate(spec), [])
                (cmd,) = adapter.commands(
                    spec, cli["path"] or "hyperframes", entry, self.root / "out.mov"
                )
                self.assertEqual(cmd[cmd.index("--fps") + 1], expected)
                if cli["available"] and cli["version"] == "0.6.76":
                    # This sentinel is parsed after fps and before any render/download.
                    run = subprocess.run(
                        [*cmd, "--quality", "parser-test"],
                        cwd=self.root,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(run.returncode, 1)
                    self.assertIn("Invalid quality", run.stdout + run.stderr)
                    self.assertNotIn("Invalid fps", run.stdout + run.stderr)

    def test_offline_external_overlay_to_installed_draft(self):
        plan, assets, spec, artifact = self.overlay_project()
        stage, final = self.root / "stage", self.root / "installed"
        compile_draft(plan, assets, "macos-11x", stage, final)
        report = verify_draft(stage, "strict", final)
        self.assertTrue(report["ok"], report["errors"])
        report = install_draft(stage, final)
        self.assertTrue(all(c["passed"] for c in report["checks"]))
        self.assertTrue(inspect_draft(final)["verifiable"])
        draft = load_json(final / "draft_info.json")
        by_kind = draft["materials"]
        tracks = draft["tracks"]
        track = next(t for t in tracks if t["name"] == "motion|Graphic")
        self.assertEqual(track["type"], "video")
        (overlay,) = track["segments"]
        expected = dict(start=1000000, duration=520000)
        self.assertEqual(overlay["target_timerange"], expected)
        self.assertEqual(overlay["source_timerange"], dict(start=0, duration=520000))
        video = next(m for m in by_kind["videos"] if m["id"] == overlay["material_id"])
        self.assertTrue(Path(video["path"]).is_relative_to(final))
        self.assertEqual(verify_alpha(video["path"], spec)["actual_frames"], 13)
        (active_text,) = [
            s
            for t in tracks
            if t["type"] == "text" and not t["attribute"]
            for s in t["segments"]
        ]
        self.assertEqual(active_text["target_timerange"], expected)
        material = next(
            m for m in by_kind["texts"] if m["id"] == active_text["material_id"]
        )
        self.assertEqual(json.loads(material["content"])["text"], "Build")
        audit = load_json(final / "draft_meta_info.json")["editing_kit"]["motion"][
            overlay["id"]
        ]
        self.assertEqual(audit["slots"], dict(caption=active_text["id"]))
        self.assertEqual(audit["frames"], [25, 38])
        self.assertEqual(
            audit["editable_scope"], dict(graphics="source", text="native_slots")
        )
        active_text["target_timerange"]["start"] += 40000
        for name in ("draft_info.json", "draft_content.json"):
            (final / name).write_text(json.dumps(draft))
        self.assertIn("不同帧", " ".join(verify_draft(final)["errors"]))

        planfile = self.root / "plan.json"
        planfile.write_text(json.dumps(plan))
        planfile.with_suffix(".assets.json").write_text(json.dumps(assets))
        cli = invoke(
            "build", planfile, "--out", self.root / "cli-final", "--dry-run", "--json"
        )
        self.assertEqual(cli.returncode, 0, cli.stdout)
        token = plan_fingerprint(plan, assets)
        artifact.write_bytes(movie(self.root, spec, opaque=True).read_bytes())
        self.assertNotEqual(token, plan_fingerprint(plan, assets))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            compile_draft(plan, assets, "macos-11x", stage, self.root / "rejected")
        self.assertFalse(stage.exists())
