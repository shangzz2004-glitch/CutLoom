"""Schedule relative to a half-open clip on the edited timeline."""

from fractions import Fraction
from math import ceil, floor

from ..editorial.validation import load_schema, schema_errors
from .tokens import motion_tokens


def _number(value, path):
    if type(value) not in (float, int):
        raise ValueError(f"{path} 请填写有限数值。")
    try:
        return Fraction(str(value))
    except ValueError as exc:
        raise ValueError(f"{path} 请填写有限数值。") from exc


def reading_frames(seconds, fps):
    return ceil(_number(seconds, "$.min_read_sec") * _number(fps, "$.fps"))


def _words(rows):
    errors = schema_errors(rows, {"type": "array"}, "$.words")
    if errors:
        raise ValueError("\n".join(errors))
    words = []
    for i, row in enumerate(rows):
        path = f"$.words[{i}]"
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("word"), str)
            or not row["word"].strip()
        ):
            raise ValueError(f"{path}.word 请填写非空原词。")
        micros = "start_us" in row or "end_us" in row
        keys = ("start_us", "end_us") if micros else ("start", "end")
        if micros and ("start" in row or "end" in row):
            raise ValueError(f"{path} 请统一使用秒或微秒。")
        start, end = (_number(row.get(k), f"{path}.{k}") for k in keys)
        if (
            start < 0
            or end < start
            or (micros and (start.denominator != 1 or end.denominator != 1))
        ):
            raise ValueError(
                f"{path} 起止时间 {start}, {end} 须满足 0 ≤ start ≤ end，微秒使用整数。"
            )
        factor = 1 if micros else 1_000_000
        start, end = start * factor, end * factor
        if words and start < words[-1][1]:
            raise ValueError(
                f"{path}.{keys[0]} 起音 {start} µs 早于 $.words[{i - 1}] 的 {words[-1][1]} µs，请按起音排列词稿。"
            )
        words.append((row["word"], start, end))
    return words


def bind_cues(plan, words, clip_start_us, clip_end_us, fps, tokens, bindings=None):
    """Index is zero-based globally. Keyword occurrence is one-based within the clip."""
    tokens = motion_tokens({"motion_tokens": tokens})
    rate = _number(fps, "$.fps")
    if not 1 <= rate <= 120:
        raise ValueError("$.fps 请使用 1 至 120 帧/秒。")
    if (
        type(clip_start_us) is not int
        or type(clip_end_us) is not int
        or not 0 <= clip_start_us < clip_end_us
    ):
        raise ValueError("$.clip_end_us 请填写晚于非负起点的整数微秒。")
    window = f"[{clip_start_us}, {clip_end_us}) µs"
    words = _words(words)
    bindings = plan.get("word_cues", []) if bindings is None else bindings
    schema = load_schema("motion_spec")["definitions"]["MotionSpec"]["properties"][
        "word_cues"
    ]
    errors = schema_errors(bindings, schema, "$.word_cues")
    if errors:
        raise ValueError("\n".join(errors))
    ids = plan["element_ids"]
    anchors = {}
    for i, binding in enumerate(bindings):
        path = f"$.word_cues[{i}]"
        element = binding["element_id"]
        if element not in ids or element in anchors:
            raise ValueError(
                f"{path}.element_id 请使用已知且唯一的子元素，收到 {element}。"
            )
        if "word_index" in binding:
            index = int(binding["word_index"])
            match = words[index] if index < len(words) else None
        else:
            hits = [
                w
                for w in words
                if w[0] == binding["anchor_word"]
                and clip_start_us <= w[1] < clip_end_us
                and w[2] <= clip_end_us
            ]
            occurrence = int(binding.get("occurrence", 1))
            match = hits[occurrence - 1] if occurrence <= len(hits) else None
        if (
            match is None
            or not clip_start_us <= match[1] < clip_end_us
            or match[2] > clip_end_us
        ):
            raise ValueError(f"{path} {element} 请绑定窗口 {window} 内的完整词。")
        anchors[element] = (match[1] - clip_start_us) * rate / 1_000_000

    length = (clip_end_us - clip_start_us) * rate / 1_000_000
    return frame_schedule(ids, anchors, length, fps, tokens, window)


def frame_schedule(ids, anchors, length, fps, tokens, window):
    """Schedule exact local frame positions, including subframe transcript onsets."""
    # Keep unbound elements staggered from the preceding onset. Check order before quantization.
    previous = 0
    frames = {}
    for i, element in enumerate(ids):
        onset = anchors.get(
            element,
            previous + (tokens["stagger_frames"] if i else 0),
        )
        if onset < previous:
            raise ValueError(f"{element} 起音倒挂，请检查词序与窗口 {window}。")
        frames[element] = {
            "appear_frame": ceil(onset),
            "anchored": element in anchors,
        }
        previous = onset
    exit_frame = floor(length) - tokens["exit_frames"]
    stable_start = (
        max(f["appear_frame"] for f in frames.values()) + tokens["enter_frames"]
    )
    if "premise" in frames and "conclusion" in frames:
        dim = frames["conclusion"]["appear_frame"]
        frames["premise"]["dim_frame"] = dim
        stable_start = max(
            stable_start, dim + tokens["dim_transition"]["duration_frames"]
        )
    if exit_frame - stable_start < reading_frames(tokens["min_read_sec"], fps):
        raise ValueError(
            f"{ids[-1]} 在 {window} 稳定阅读不足 {tokens['min_read_sec']} 秒，请减字或延长窗口。"
        )
    for entry in frames.values():
        entry["exit_frame"] = exit_frame
    return {"fps": fps, "frame_count": ceil(length), "timing": frames}
