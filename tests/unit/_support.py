import os
import sys
import unittest
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
FIXTURES = ROOT / "tests/fixtures"
_legacy_root = os.environ.get("EDITING_KIT_LEGACY_SKILLS_DIR")
OLD = (
    Path(os.path.expandvars(_legacy_root)).expanduser().resolve() if _legacy_root else None
)
requires_legacy = unittest.skipUnless(OLD, "历史双跑须设置 EDITING_KIT_LEGACY_SKILLS_DIR")
sys.path.insert(0, str(SRC))
ENV = dict(os.environ, PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1")


@lru_cache(maxsize=1)
def system_test_font():
    """Use an installed Latin font readable by Pillow and the native writer."""
    from PIL import ImageFont
    from editing_kit.jianying.typography import verify_font_glyphs

    names = ("Arial.ttf", "Helvetica.ttc", "SFNS.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf")
    for name in names:
        try:
            face = ImageFont.truetype(name, 24)
            path = Path(os.fsdecode(face.path)).resolve(strict=True)
        except OSError:
            continue
        if not verify_font_glyphs(path, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"):
            return path
    raise RuntimeError("找不到可供测试的系统拉丁字体")
