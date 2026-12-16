"""Native outgoing-shot bindings backed by the shipped transition catalog."""

from functools import lru_cache
from pathlib import Path

from .validation import load_json


@lru_cache(maxsize=1)
def _catalog():
    return load_json(Path(__file__).resolve().parents[1] /
                     "jianying/protocols/macos-11x/metadata-kb/transitions.json")


def transition_material(binding, fps=None):
    """Resolve a plan binding to the same material the compiler attaches to the outgoing shot."""
    if not isinstance(binding, dict):
        return None
    duration = binding.get("duration_us")
    min_dur = round(1_000_000 / fps) if fps else 1
    if type(duration) is not int or duration < min_dur:
        return None
    row = _catalog().get(binding.get("resource_id"))
    if row is None:
        return None
    fields = ("resource_id", "effect_id", "type", "name", "category_id", "category_name", "is_overlap")
    return {**{k: row[k] for k in fields}, "duration": duration}
