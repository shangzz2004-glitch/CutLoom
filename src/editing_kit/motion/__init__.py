"""Engine-neutral motion contracts for renderer and draft integrations."""

from .contracts import MotionAdapter, ProbeResult, RenderResult

from .selector import recommend_for_plan, select_framework

__all__ = ["MotionAdapter", "ProbeResult", "RenderResult", "select_framework", "recommend_for_plan"]
