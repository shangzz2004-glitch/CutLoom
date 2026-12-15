"""Choose a renderer or verify a previously rendered asset for offline reuse."""

from ..paths import local_path

from .adapters import NativeAdapter
from .alpha_verify import verify_alpha
from .contracts import result_errors, spec_errors
from .hyperframes import HyperFramesAdapter
from .openfilm import OpenFilmAdapter
from .remotion import RemotionAdapter
from .selector import CONTEXT, LAYOUTS, LEGACY_LAYOUTS, select_framework


ADAPTERS = {
    a.name: a
    for a in (
        NativeAdapter(),
        HyperFramesAdapter(),
        RemotionAdapter(),
        OpenFilmAdapter(),
    )
}

# Only fall back to an engine capable of the same type of work.
CANDIDATES = {
    "native": ("native",),
    "hyperframes": ("hyperframes",),
    "remotion": ("remotion", "hyperframes"),
    "openfilm": ("openfilm", "remotion"),
}


def route(
    pack, profile, *, motion=None, base_dir=".", adapters=None, measured_native=False
):
    registry = ADAPTERS if adapters is None else adapters
    layout = pack["layout"]
    preferred = next((k for k, names in LAYOUTS.items() if layout in names), "native")
    over_person = bool(pack.get("person_protection") or pack.get("over_person"))
    selected = pack.get("engine", "auto")
    choices = CANDIDATES[preferred] if selected == "auto" else (selected,)
    legacy_layout = layout in LEGACY_LAYOUTS[preferred]
    if selected == "auto" and (not legacy_layout or CONTEXT.intersection(pack)):
        decision = select_framework(pack)
        preferred = decision["ideal_engine"]
        choices = decision["fallback_chain"]
        measured_native = measured_native or pack.get("measured_native", False)
    problems = []
    for name in choices:
        if name not in profile["allowed_engines"] or name not in registry:
            problems.append(f"{name} 不在 Profile 的可用引擎中")
            continue
        if motion is not None:
            spec, result = motion["spec"], motion["result"]
            errors = spec_errors(spec, name)
            if not errors:
                errors = result_errors(result, spec)
            if errors or name == "native":
                problems.extend(errors or ["外部渲染件需要外部引擎"])
                continue
            if pack["editable"] and not spec["text_slots"]:
                problems.append("缺少原生可改文字槽")
                continue
            if (over_person or preferred != "openfilm") and not spec.get(
                "requires_alpha", True
            ):
                problems.append("叠加片段需要已验证的透明路线")
                continue
            try:
                source = local_path(spec["source_path"], base_dir, strict=True)
                if not source.is_file():
                    raise ValueError("动效源码须引用工程入口文件")
                artifact = local_path(
                    result["artifact_path"], base_dir, strict=True
                )
                measured = verify_alpha(artifact, spec)
            except (OSError, ValueError) as exc:
                problems.append(str(exc))
                continue
            return dict(
                status="ready", engine=name, mode="reuse", result={**result, **measured}
            )
        probe = registry[name].probe()
        if not probe["available"]:
            problems.append(f"{name} 当前不可用")
            continue
        if name == "hyperframes" and measured_native:
            return dict(status="ready", engine=name, mode="measured_native")
        if name != "native" and over_person:
            problems.append(f"{name} 尚无通过明暗底校验的贴层")
            continue
        return dict(
            status="ready", engine=name, mode="native" if name == "native" else "render"
        )
    return dict(status="unresolved", engine=None, errors=problems)
