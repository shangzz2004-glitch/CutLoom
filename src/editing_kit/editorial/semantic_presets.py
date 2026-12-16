"""Offline, relation-driven execution contracts for the planning layer."""

import math
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from .profiles import load_profile
from .validation import SCHEMAS, load_json, load_schema, schema_errors
from ..motion.tokens import motion_tokens


@lru_cache(maxsize=1)
def _catalog():
    rows = load_json(SCHEMAS / "semantic_presets.json")
    errors = schema_errors(rows, load_schema("semantic_preset"))
    if errors:
        raise ValueError("\n".join(errors))
    templates = load_schema("diagram_template")["definitions"]
    from ..jianying.native import NATIVE_ANIM_PRESETS

    relations = load_schema("edit_plan")["properties"]["sentences"]["items"]["properties"]["relation_to_prev"]["enum"]
    by_relation = {row["relation"]: row for row in rows}
    if (len(by_relation) != len(rows) or set(by_relation) != set(relations) - {None}
            or len({row["preset_id"] for row in rows}) != len(rows)):
        raise ValueError("语义预设须用唯一 ID 完整覆盖 EditPlan 的句间关系")
    for row in rows:
        for key in ("primary_action", "fallback_action"):
            item = row[key]
            kind, engine = item["action"], item["engine_preference"]
            template, animation = item["template_id"], item["native_animation"]
            if kind == "template":
                valid = template in templates and engine not in (None, "native")
            elif kind == "native_emphasis":
                valid = template is None and engine == "native" and animation is not None
            else:
                valid = (template is None and engine is None and animation is None
                         and item["camera_cue"] == "none")
            if not valid or (animation is not None and animation not in NATIVE_ANIM_PRESETS):
                raise ValueError(f"{row['preset_id']}.{key} 含无效动作、母版或原生动画")
    return by_relation


def list_semantic_presets():
    """Return independent copies so planners can annotate their own plans."""
    return deepcopy(list(_catalog().values()))


def _word_anchor(rule, words):
    if not words:
        return None
    # Match across ASR token boundaries, anchoring to the first token's onset.
    text = "".join(w["text"] for w in words)
    hits = [text.find(trigger) for trigger in rule["trigger_words"]]
    position = min((index for index in hits if index >= 0), default=0)
    offset = 0
    for word in words:
        offset += len(word["text"])
        if position < offset:
            anchor = {"word_id": word["word_id"], "source_us": word["start_us"]}
            if "output_range" in word:
                anchor["output_us"] = word["output_range"]["start_us"]
            return anchor
    raise ValueError("词锚需要非空的词级文本")


def _reading_window(content, words, anchor, duration_us):
    if anchor is None:
        return duration_us
    first, last = words[0], words[-1]
    output = content.get("output_range", {})
    if "output_us" in anchor and ("start_us" in output or "output_range" in first):
        origin = output["start_us"] if "start_us" in output else first["output_range"]["start_us"]
        onset = anchor["output_us"]
        end = output.get("end_us")
        last_end = last.get("output_range", {}).get("end_us")
    else:
        # EditPlan source times are absolute; simple sentence-relative word lists start at zero.
        origin = content.get("start_us", first["start_us"] if "source_id" in first else 0)
        onset = anchor["source_us"]
        end = content.get("end_us")
        last_end = last.get("end_us")
        if len({word.get("source_id") for word in words}) > 1:
            raise ValueError("跨源句的词锚须提供成片 output_range，以计算剩余阅读窗口")
    if duration_us is not None:
        stop = origin + duration_us
        end = stop if end is None else min(stop, end)
    elif end is None:
        end = last_end
    return None if end is None else max(0, end - max(origin, onset))


def action_motion_frames(kind, animation, profile, fps):
    """Frames unavailable for stable reading in the semantic action."""
    if kind == "template":
        tokens = motion_tokens(profile)
        return tokens["enter_frames"] + tokens["exit_frames"]
    if animation:
        from ..jianying.native import NATIVE_ANIM_PRESETS

        anim = NATIVE_ANIM_PRESETS[animation]
        timing = anim["profiles"].get(profile.get("profile_id"), {})
        entrance = timing.get("default_duration_s", timing.get("recommended_duration", anim["recommended_duration"]))
        return max(1, math.floor(entrance * fps + .5))
    return 0


def _action_blocker(action, profile, fps, window, minimum):
    engine = action["engine_preference"]
    if engine is None:
        return None
    if profile is not None and engine not in profile["allowed_engines"]:
        return "engine_not_allowed", f"Profile 未允许 {engine}。"
    if window is None:
        return None
    if type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0:
        raise ValueError("content.fps 须为正的有限帧率")
    tokens = motion_tokens(profile or {})
    frames = math.ceil(tokens["min_read_sec"] * fps) + action_motion_frames(
        action["action"], action["native_animation"], profile or {}, fps)
    minimum = max(minimum, math.ceil(frames * 1_000_000 / fps))
    if window < minimum:
        return "reading_duration", f"起音后剩余 {window} 微秒，不足 {action['action']} 稳定阅读所需的 {minimum} 微秒。"
    return None


def resolve_semantic_preset(relation, *, profile=None, duration_us=None, prev_heavy_packaging=False, content=None, template_engine=None):
    """Resolve at word onset. content.start_us / output_range can specify sentence origins
    including leading silence; otherwise absolute EditPlan words start the sentence at its first word.
    """
    row = _catalog().get(relation)
    if row is None:
        raise ValueError(f"未知句间关系 {relation!r}")
    if duration_us is not None and (type(duration_us) is not int or duration_us < 0):
        raise ValueError("duration_us 须为非负整数微秒")
    if profile is not None and not isinstance(profile, dict):
        path = Path(profile)
        if path.is_dir():
            profile = load_profile(path.resolve().name, root=path.resolve().parent)
        else:
            profile = load_json(path) if path.is_file() else load_profile(str(profile))
    content = {} if content is None else content
    if not isinstance(content, dict):
        raise ValueError("content 须为句子上下文对象")
    primary = row["primary_action"]
    if template_engine is not None and primary["action"] == "template":
        # An alternative composition can execute the same relation on a different route.
        if template_engine not in ("hyperframes", "remotion", "openfilm"):
            raise ValueError("外部母版需要明确的包装引擎")
        primary = dict(primary, engine_preference=template_engine)
    rule = row["breathing_rule"]
    blank = dict(action="leave_blank", template_id=None, engine_preference=None,
                 camera_cue="none", native_animation=None)
    action = primary
    anchor = None
    rule_hits = []
    reason = row["intent"]
    if prev_heavy_packaging and rule["after_heavy"]:
        rule_hits.append("prev_heavy_breathing")
        action, reason = blank, "上一句刚用重包装，留白一个气口。"
    elif content.get("emotional_low") and rule["emotional_low"]:
        rule_hits.append("emotional_low")
        action, reason = blank, "情绪低点，保留人物原画。"
    elif duration_us is not None and duration_us < rule["shorter_than_us"]:
        rule_hits.append("short_sentence")
        action, reason = blank, f"句长不足 {rule['shorter_than_us'] / 1e6:g} 秒，保留原画。"
    elif primary["action"] != "leave_blank":
        words = content.get("words")
        anchor = _word_anchor(row["anchor_rule"], words)
        window = _reading_window(content, words, anchor, duration_us)
        fps = content.get("fps", 25)
        blocker = _action_blocker(primary, profile, fps, window, row["min_duration_us"])
        if blocker:
            code, reason = blocker
            rule_hits.append(code)
            action = row["fallback_action"]
            fallback_blocker = _action_blocker(action, profile, fps, window, 0)
            if fallback_blocker:
                code, detail = fallback_blocker
                rule_hits.append(code)
                action, reason = blank, reason + detail

    result = dict(action)
    result["engine"] = result.pop("engine_preference")
    if action["action"] == "leave_blank":
        anchor = None
    return dict(result, preset_id=row["preset_id"], relation=relation, degraded=action != primary,
                reason=reason, matched_rules=rule_hits, anchor=anchor, anchor_rule=deepcopy(row["anchor_rule"]),
                forbidden=list(row["forbidden"]))
