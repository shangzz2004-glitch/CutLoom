import json
import subprocess
import sys
import unittest

from _support import ENV, FIXTURES, ROOT


def invoke(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "editing_kit.cli", *args],
        env=ENV,
        check=False,
        capture_output=True,
        text=True,
    )


class CLI(unittest.TestCase):
    def test_console_entrypoint(self):
        section = (ROOT / "pyproject.toml").read_text().split("[project.scripts]", 1)[1]
        self.assertRegex(section.split("[", 1)[0], r'(?m)^editing-kit\s*=\s*"editing_kit\.cli:main"\s*$')

    def test_doctor(self):
        p = invoke("doctor", "--json")
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        data = json.loads(p.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(all(c["ok"] for c in data["checks"] if c["required"]))
        self.assertEqual(len(data["checks"]), 11)

    def test_plan_exit_codes(self):
        for file, code, key in [
            ("plan-valid", 0, ""),
            ("plan-invalid-time", 1, "end_us"),
            ("plan-invalid-engine", 1, "engine"),
            ("missing", 1, "JSON"),
        ]:
            with self.subTest(file=file):
                p = invoke("plan-check", FIXTURES / (file + ".json"), "--json")
                self.assertEqual(p.returncode, code, p.stderr)
                data = json.loads(p.stdout)
                self.assertEqual(data["ok"], code == 0)
                self.assertIn(key, " ".join(data["errors"]))

    def test_displaced_word_anchor_reports_expected_interval(self):
        result = invoke(
            "plan-check", FIXTURES / "plan-invalid-anchor-time.json", "--json"
        )
        self.assertEqual(result.returncode, 1)
        errors = " ".join(json.loads(result.stdout)["errors"])
        for value in (
            "$.packaging[0].anchors[0].output_us",
            "W1",
            "[100000, 300000)",
            "20000",
        ):
            self.assertIn(value, errors)

    def test_reversed_word_order_with_increasing_output_times(self):
        result = invoke(
            "plan-check", FIXTURES / "plan-invalid-anchor-order.json", "--json"
        )
        self.assertEqual(result.returncode, 1)
        errors = " ".join(json.loads(result.stdout)["errors"])
        for value in ("$.packaging[0].anchors[1].word_id", "W1", "词序倒置"):
            self.assertIn(value, errors)


class NativeCLI(unittest.TestCase):
    def test_build_and_verify_exit_codes(self):
        import tempfile
        from pathlib import Path

        from test_jianying_writer_verify import fixture

        from editing_kit.jianying.writer import plan_fingerprint

        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            path = root / "plan.json"
            final = root / "final"

            def build(*options):
                path.write_text(json.dumps(plan))
                result = invoke("build", path, "--out", final, *options, "--json")
                return result.returncode, json.loads(result.stdout)

            self.assertEqual(build()[0], 1)
            plan["mode"] = "director"
            self.assertEqual(build()[0], 3)
            manifest = root / "plan.assets.json"
            assets["approved_plan_sha256"] = plan_fingerprint(plan, assets)
            manifest.write_text(json.dumps(assets))
            code, result = build("--dry-run", "--profile", "commercial-montage")
            self.assertEqual(code, 0, result)
            self.assertFalse(final.exists())
            self.assertEqual(build()[0], 0)
            self.assertEqual(build()[0], 1)
            p = invoke(
                "verify", final, "--final-dir", final, "--policy", "strict", "--json"
            )
            self.assertEqual(p.returncode, 0, p.stdout)
            (final / "draft_content.json").write_bytes(b"bad")
            self.assertEqual(
                invoke("verify", final, "--policy", "legacy", "--json").returncode, 1
            )
