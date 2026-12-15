"""Wire records are JSON dictionaries conforming to the bundled Draft 7 contract."""

import math
from fractions import Fraction
from pathlib import Path
from typing import Protocol, TypedDict

from ..editorial.validation import load_schema, schema_errors


class ProbeResult(TypedDict):
    engine: str
    available: bool
    version: str | None
    path: str | None
    detail: str


class RenderResult(TypedDict):
    spec_id: str
    engine: str
    engine_version: str
    source_path: str
    artifact_path: str
    actual_frames: int
    alpha_check: dict
    first_frame_ok: bool
    last_frame_ok: bool
    boundary_check: dict
    editable_text_slots: list
    editable_scope: dict


class MotionAdapter(Protocol):
    def probe(self) -> ProbeResult: ...
    def validate(self, spec: dict) -> list[str]: ...
    def render(self, spec: dict, out_dir: Path) -> RenderResult: ...


def contract_errors(record, name):
    schema = load_schema("motion_spec")
    return schema_errors(record, schema["definitions"][name], root=schema)


def spec_errors(spec, engine):
    errors = contract_errors(spec, "MotionSpec")
    if errors:
        return errors
    if spec["engine"] != engine:
        errors.append(f"MotionSpec.engine 与适配器 {engine} 不符")
    ids = [slot["slot_id"] for slot in spec["text_slots"]]
    if len(ids) != len(set(ids)):
        errors.append("重复的文字槽 slot_id")
    return errors


def physical_frame_count_ok(actual, target, fps, tail_hold_sec=0):
    """Old contracts specify an exact count. A hold specifies a minimum physical length."""
    hold = Fraction(str(tail_hold_sec))
    if hold < 0:
        raise ValueError("tail_hold_sec 必须为非负数")
    if not hold:
        return actual == target
    return actual >= target + math.ceil(hold * Fraction(str(fps)))


def result_errors(result, spec):
    errors = contract_errors(result, "RenderResult")
    if errors:
        return errors
    for key in ("spec_id", "engine", "source_path"):
        if result[key] != spec[key]:
            errors.append(f"RenderResult.{key} 与 MotionSpec 不符")
    slots = spec["text_slots"]
    if result["editable_text_slots"] != slots or not physical_frame_count_ok(
        result["actual_frames"],
        spec["frame_count"],
        spec["fps"],
        spec.get("tail_hold_sec", 0),
    ):
        errors.append("RenderResult 文字槽或实际帧数与 MotionSpec 不符")
    if not (result["first_frame_ok"] and result["last_frame_ok"]):
        errors.append("首尾帧未通过")
    alpha = result["alpha_check"]
    if spec.get("requires_alpha", spec["engine"] != "native") and not (
        alpha["required"]
        and all(alpha[k] == "pass" for k in ("light_background", "dark_background"))
    ):
        errors.append("unresolved：缺少明暗底透明验证")
    if "editable_scope" in result and result["editable_scope"] != editable_scope(spec):
        errors.append("可编辑范围与引擎或原生文字槽不符")
    return errors


def editable_scope(spec):
    return dict(
        graphics="native" if spec["engine"] == "native" else "source",
        text="native_slots" if spec["text_slots"] else "none",
    )


def render_result(spec, artifact, version, inspection):
    result = RenderResult(
        spec_id=spec["spec_id"],
        engine=spec["engine"],
        engine_version=version,
        source_path=spec["source_path"],
        artifact_path=str(artifact),
        editable_text_slots=spec["text_slots"],
        editable_scope=editable_scope(spec),
        **inspection,
    )
    errors = result_errors(result, spec)
    if errors:
        raise ValueError("\n".join(errors))
    return result
