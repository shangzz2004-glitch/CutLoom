import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, system_test_font
from test_jianying_writer_verify import fixture

from editing_kit.editorial.profiles import load_profile
from editing_kit.editorial.validation import load_json, load_schema, schema_errors
from editing_kit.jianying import compile_draft, native, verify_draft
from editing_kit.jianying.writer import plan_fingerprint
from editing_kit.paths import effect_cache, local_path


class Portability(unittest.TestCase):
    def test_no_machine_paths_in_distribution(self):
        forbidden = re.compile(
            r"/(?:Users|home|Volumes)/|[a-z]:[\\/]+users[\\/]+", re.IGNORECASE
        )
        offenders = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or {".git", "__pycache__"} & set(path.relative_to(ROOT).parts):
                continue
            data = path.read_bytes()
            if b"\x00" in data:
                continue
            for number, line in enumerate(data.splitlines(), 1):
                if forbidden.search(line.decode("utf-8", errors="replace")):
                    offenders.append(f"{path.relative_to(ROOT)}:{number}")
        self.assertEqual(offenders, [])

    def test_every_profile_and_style_loads_without_local_assets(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}, clear=True):
            for directory in sorted((ROOT / "profiles").iterdir()):
                if not directory.is_dir():
                    continue
                with self.subTest(profile=directory.name):
                    profile = load_json(directory / "profile.json")
                    self.assertEqual(schema_errors(profile, load_schema("profile")), [])
                    self.assertEqual(load_profile(directory.name)["client_style"], profile["client_style"])
                for style in sorted((directory / "styles").glob("*.json")):
                    with self.subTest(profile=directory.name, style=style.stem):
                        loaded = load_profile(directory.name, style.stem)
                        self.assertEqual(loaded["style"], load_json(style))
                        self.assertEqual(schema_errors(loaded["style"], load_schema("style")), [])

    def test_cache_override_home_expansion_and_manifest_priority(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}, clear=True):
            home = Path(tmp).resolve()
            self.assertEqual(effect_cache(), home / "Movies/JianyingPro/User Data/Cache/effect")
            os.environ["EDITING_KIT_JIANYING_CACHE"] = "~/effects"
            for cache in ("effects", "manifest"):
                payload = home / cache / "123" / "payload"
                payload.mkdir(parents=True)
                for name in ("config.json", "content.json"):
                    (payload / name).write_text("{}")
            self.assertEqual(native.resolve_native_anim_cache("123"), home / "effects/123/payload")
            self.assertEqual(native.resolve_native_anim_cache("123", "$HOME/manifest"), payload)
            self.assertEqual(local_path("~/effects"), local_path("$HOME/effects"))

    def test_font_and_cache_bindings_compile_a_director_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            plan, assets = fixture(root)
            plan["mode"] = "director"
            assets.pop("effect_cache")
            assets.pop("fonts")
            style = load_profile("commercial-montage")["style"]
            font_dir = root / "fonts"
            font_dir.mkdir()
            subtitle = font_dir / Path(style["body_font"]).name
            emphasis = root / "cache" / style["headline_font"]
            emphasis.parent.mkdir(parents=True)
            for path in (subtitle, emphasis):
                shutil.copyfile(system_test_font(), path)
            with patch.dict(os.environ, {
                "HOME": str(root),
                "EDITING_KIT_FONT_DIR": "$HOME/fonts",
                "EDITING_KIT_JIANYING_CACHE": "~/cache",
            }):
                token = plan_fingerprint(plan, assets)
                assets["approved_plan_sha256"] = token
                stage, final = root / "stage", root / "final"
                compile_draft(plan, assets, "macos-11x", stage, final)
                self.assertTrue(verify_draft(stage, "strict", final)["ok"])
                bundled = {p.name.split("_", 1)[1] for p in (stage / "fonts").iterdir()}
                self.assertEqual(bundled, {subtitle.name, emphasis.name})
                with emphasis.open("ab") as f:
                    f.write(b"changed")
                self.assertNotEqual(token, plan_fingerprint(plan, assets))
                assets["fonts"] = {"emphasis": "~/fonts/" + subtitle.name}
                replacement = root / "replacement"
                assets["approved_plan_sha256"] = plan_fingerprint(plan, assets)
                compile_draft(plan, assets, "macos-11x", replacement, final)
                self.assertEqual(len(list((replacement / "fonts").iterdir())), 1)
