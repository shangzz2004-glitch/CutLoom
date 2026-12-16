"""Offline checks for the Draft 7 vocabulary used in the bundled contracts."""

import json
import math
import operator
import re
import unicodedata
from pathlib import Path

from ..media.timing import frame_time, shot_stop, source_endpoints, source_range

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def load_json(path):
    def invalid(value):
        raise ValueError(f"请将 {value} 改为有限数值。")

    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=invalid)


def load_schema(name):
    return load_json(SCHEMAS / f"{name}.schema.json")


def has_type(value, name):
    if name == "integer":
        return type(value) is int or (type(value) is float and value.is_integer())
    if name == "number":
        return type(value) is int or (type(value) is float and math.isfinite(value))
    return (
        type(value)
        is {
            "string": str,
            "object": dict,
            "array": list,
            "boolean": bool,
            "null": type(None),
        }[name]
    )


def schema_errors(value, schema, path="$", root=None):
    """Evaluate local contracts only. References never trigger a network request."""
    if root is None:
        root = schema
    if isinstance(schema, bool):
        return [] if schema else [f"{path} 请移除此项。"]
    if "$ref" in schema:
        target = root
        ref = schema["$ref"]
        filename, _, fragment = ref.partition("#")
        if filename:
            if filename not in {"motion_tokens.schema.json", "diagram_template.schema.json",
                                "edit_plan.schema.json", "shot_catalog.schema.json", "profile.schema.json"}:
                raise ValueError("仅支持内置 Schema 的离线引用。")
            root = target = load_schema(filename.removesuffix(".schema.json"))
        if fragment and not fragment.startswith("/"):
            raise ValueError("请使用 JSON Pointer 引用。")
        for part in fragment[1:].split("/") if fragment else ():
            target = target[part]
        return schema_errors(value, target, path, root)
    errors = []
    types = schema.get("type", [])
    if isinstance(types, str):
        types = [types]
    if types and not any(has_type(value, t) for t in types):
        return [f"{path} 请使用 {' / '.join(types)} 类型。"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path} 请选择 {schema['enum']} 中的一个值。")
    if "if" in schema:
        branch = "else" if schema_errors(value, schema["if"], path, root) else "then"
        errors.extend(schema_errors(value, schema.get(branch, True), path, root))
    for branch in schema.get("allOf", []):
        errors.extend(schema_errors(value, branch, path, root))
    for key in ("oneOf", "anyOf"):
        if key in schema:
            results = [
                schema_errors(value, branch, path, root) for branch in schema[key]
            ]
            matches = results.count([])
            if not matches or (key == "oneOf" and matches != 1):
                errors.append(f"{path} 请按契约选择一种完整结构。")
                if not matches:
                    errors.extend(min(results, key=len))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key} 请补齐必填字段。")
        for key, item in value.items():
            child = schema.get("properties", {}).get(
                key, schema.get("additionalProperties", True)
            )
            errors.extend(schema_errors(item, child, f"{path}.{key}", root))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path} 至少需要 {schema['minItems']} 项。")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path} 请减至最多 {schema['maxItems']} 项。")
        if schema.get("uniqueItems") and len(
            {json.dumps(i, sort_keys=True) for i in value}
        ) != len(value):
            errors.append(f"{path} 请移除重复项。")
        for i, item in enumerate(value):
            child = schema.get("items", True)
            if isinstance(child, list):
                child = child[i] if i < len(child) else schema.get("additionalItems", True)
            errors.extend(schema_errors(item, child, f"{path}[{i}]", root))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path} 请填写文本。")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path} 请遵守格式 {schema['pattern']}。")
    if type(value) in (float, int):
        if type(value) is float and not math.isfinite(value):
            errors.append(f"{path} 请使用有限数值。")
        for bound, violated in (
            ("minimum", operator.lt),
            ("maximum", operator.gt),
            ("exclusiveMinimum", operator.le),
            ("exclusiveMaximum", operator.ge),
        ):
            if bound in schema and violated(value, schema[bound]):
                errors.append(f"{path} 请按 {bound}={schema[bound]} 调整数值。")
    return errors


def _spoken_text(text):
    return "".join(
        char
        for char in unicodedata.normalize("NFKC", text)
        if not char.isspace()
        and unicodedata.category(char) != "Cf"
        and not unicodedata.category(char).startswith("P")
    )


def word_timeline(plan, errors):
    """Project source words to the same output clock used by EditPlan anchors."""
    fps = plan["fps"]
    tolerance = math.ceil(500_000 / fps)
    multisource = len({w["source_id"] for w in plan["words"]}) > 1
    keeps = {}
    elapsed = 0.0
    for d in plan["decisions"]:
        if d["action"] == "keep":
            target = frame_time(elapsed, fps)
            elapsed = shot_stop(elapsed, d["start_us"], d["end_us"], 1)
            high = None
            if d.get("reverse"):
                duration = frame_time(elapsed, fps) - target
                high, _ = source_endpoints(source_range(d["start_us"], duration), True)
            keeps.setdefault(d["source_id"], []).append((d["start_us"], d["end_us"], target, high))
    word_times = {}
    speech_intervals = []
    source_words = {}
    for i, w in enumerate(plan["words"]):
        wid = w["word_id"]
        source_words.setdefault(w["source_id"], []).append(w["text"])
        evidence = w.get("output_range")
        # Map even partially kept words to output time. Anchor evidence for a
        # multi-source plan still requires its explicit output_range below.
        mapped = None
        for a, b, t, reverse_origin in keeps.get(w["source_id"], []):
            left, right = max(a, w["start_us"]), min(b, w["end_us"])
            if left < right:
                output = ((t + left - a, t + right - a) if reverse_origin is None else
                          (t + reverse_origin - right, t + reverse_origin - left))
                speech_intervals.append(output)
                if left == w["start_us"] and right == w["end_us"]:
                    mapped = output
        if evidence is not None:
            interval_us = (evidence["start_us"], evidence["end_us"])
            if not 0 <= interval_us[0] < interval_us[1] <= plan["output_duration_us"]:
                errors.append(f"$.words[{i}].output_range {wid} 的成片证据区间越界。")
            if mapped and any(
                abs(x - y) > tolerance for x, y in zip(interval_us, mapped)
            ):
                errors.append(
                    f"$.words[{i}].output_range {wid} 与保留镜头映射 {mapped} 不符。"
                )
            if mapped is None and w["source_id"] in keeps:
                errors.append(f"$.words[{i}].output_range {wid} 未落在保留镜头内。")
            word_times[wid] = mapped or interval_us
            if mapped is None:
                speech_intervals.append(interval_us)
        elif not multisource and mapped:
            word_times[wid] = mapped

    return word_times, speech_intervals, source_words, keeps


def plan_errors(plan):
    errors = schema_errors(plan, load_schema("edit_plan"))
    if errors:
        return errors
    words = {}
    sentences = {}
    previous = {}
    deleted = {}

    def interval(row, path, timeline):
        start, end = row["start_us"], row["end_us"]
        if start >= end:
            errors.append(f"{path}.end_us 必须晚于 start_us。")
        if start < previous.get(timeline, 0):
            errors.append(f"{path}.start_us 请按时间顺序排列并检查区间冲突。")
        previous[timeline] = end if timeline[0] == "decisions" else start

    for i, w in enumerate(plan["words"]):
        path = f"$.words[{i}]"
        interval(w, path, ("words", w["source_id"]))
        if w["word_id"] in words:
            errors.append(f"{path}.word_id 请使用唯一词 ID。")
        words[w["word_id"]] = w

    from ..jianying.keyframes import shot_camera_parameters
    from .transitions import transition_material

    last_keep = next((d for d in reversed(plan["decisions"]) if d["action"] == "keep"), None)
    for i, d in enumerate(plan["decisions"]):
        path = f"$.decisions[{i}]"
        interval(d, path, ("decisions", d["source_id"]))
        if "native_transition" in d and (d["action"] != "keep" or d is last_keep
                                        or transition_material(d["native_transition"]) is None):
            errors.append(f"{path}.native_transition 须将目录中的原生转场绑定至有后续镜头的保留段末尾。")
        if "shot_id" in d and d["action"] != "keep":
            errors.append(f"{path}.shot_id 仅用于保留镜头。")
        if "camera" in d:
            if d["action"] != "keep":
                errors.append(f"{path}.camera 仅用于保留镜头。")
            try:
                shot_camera_parameters(d["camera"])
            except ValueError as exc:
                errors.append(f"{path}.camera {exc}")
            wid = d["camera"].get("trigger_word_id")
            if wid is not None:
                word = words.get(wid)
                if (not word or word["source_id"] != d["source_id"]
                        or not d["start_us"] <= word["start_us"] < d["end_us"]):
                    errors.append(f"{path}.camera.trigger_word_id 须引用在该保留段内起音的同源词。")
        evidence = d["evidence"]
        if "word_ids" in evidence:
            for wid in evidence["word_ids"]:
                if wid not in words or words[wid]["source_id"] != d["source_id"]:
                    errors.append(
                        f"{path}.evidence.word_ids 请引用同一源片的已知词 {wid}。"
                    )
        elif (
            evidence["source_id"] != d["source_id"]
            or evidence["start_us"] >= evidence["end_us"]
        ):
            errors.append(f"{path}.evidence 请提供同源有效音频区间。")
        if d["action"] == "delete":
            deleted.setdefault(d["source_id"], []).append((d["start_us"], d["end_us"]))

    def touches_deletion(wid):
        word = words.get(wid)
        if word is None:
            return False
        return any(
            a < word["end_us"] and b > word["start_us"]
            for a, b in deleted.get(word["source_id"], ())
        )

    order = {wid: i for i, wid in enumerate(words)}
    for i, sentence in enumerate(plan["sentences"]):
        path = f"$.sentences[{i}]"
        sid = sentence["sentence_id"]
        if sid in sentences:
            errors.append(f"{path}.sentence_id 请使用唯一句 ID。")
        sentences[sid] = sentence
        if (i == 0) != (sentence["relation_to_prev"] is None):
            errors.append(
                f"{path}.relation_to_prev 首句填 null，后续句填写与前句的关系。"
            )
        ids = sentence["word_ids"]
        if any(wid not in words for wid in ids):
            errors.append(f"{path}.word_ids 请引用已有词。")
        elif (
            sorted(ids, key=order.get) != ids
            and len({words[w]["source_id"] for w in ids}) == 1
        ):
            errors.append(f"{path}.word_ids 请按源词顺序排列。")
        for span in sentence["protected_spans"]:
            if (
                span[0] not in ids
                or ids[ids.index(span[0]) : ids.index(span[0]) + len(span)] != span
            ):
                errors.append(f"{path}.protected_spans 请保留句内连续原词。")
            for wid in span:
                if touches_deletion(wid):
                    errors.append(
                        f"{path}.protected_spans 请收窄触及必保词 {wid} 的删口。"
                    )
    word_times, speech_intervals, source_words, keeps = word_timeline(plan, errors)
    tolerance = math.ceil(500_000 / plan["fps"])

    catalog = {}
    for i, item in enumerate(plan.get("evidence_catalog", [])):
        ref = item["reference"]
        if (
            ref in catalog
            or item["source_id"] not in keeps
            or not 0 <= item["start_us"] < item["end_us"] <= plan["output_duration_us"]
            or (item["kind"] == "beat" and item["end_us"] != item["start_us"] + 1)
        ):
            errors.append(f"$.evidence_catalog[{i}] 依据重复、源镜头未知或时间无效。")
        catalog[ref] = item

    spoken_lines = {
        _spoken_text("".join(words[w]["text"] for w in row["word_ids"] if w in words))
        for row in sentences.values()
    }
    spoken_lines.update(_spoken_text("".join(parts)) for parts in source_words.values())
    group_anchors = {}
    for i, pack in enumerate(plan["packaging"]):
        path = f"$.packaging[{i}]"
        interval(pack, path, ("packaging",))
        if pack["end_us"] > plan["output_duration_us"]:
            errors.append(f"{path}.end_us 请收回到成片时长内。")
        if pack["reading_us"] > pack["end_us"] - pack["start_us"]:
            errors.append(f"{path}.reading_us 请留足稳定阅读时长或缩短文案。")
        for box in pack["person_protection"]:
            if box["x"] + box["width"] > 1 or box["y"] + box["height"] > 1:
                errors.append(f"{path}.person_protection 请将保护区收回画布内。")
        if "non_speech_evidence" in pack:
            evidence = pack["non_speech_evidence"]
            when = evidence["output_us"]
            spoken_context = (
                words
                or sentences
                or plan["profile"] in ("talking-head-vertical", "editorial-landscape")
            )
            copy_text = _spoken_text(pack["text"])
            if spoken_context and (
                pack["layout"] != "title_card"
                or any(copy_text in line for line in spoken_lines)
                or any(
                    pack["start_us"] < end and start < pack["end_us"]
                    for start, end in speech_intervals
                )
            ):
                errors.append(f"{path}.anchors 口播包装须引用真实 word_id。")
            item = catalog.get(evidence["reference"])
            if (
                not item
                or item["kind"] != evidence["kind"]
                or not item["start_us"] <= when < item["end_us"]
            ):
                errors.append(
                    f"{path}.non_speech_evidence 未找到该类型、时码对应的节拍或画面依据。"
                )
            if not pack["start_us"] <= when < pack["end_us"]:
                errors.append(
                    f"{path}.non_speech_evidence.output_us 请引用显示区间内的节拍或画面。"
                )
            continue
        sentence = sentences.get(pack["sentence_id"])
        if not sentence:
            errors.append(f"{path}.sentence_id 请引用已有句。")
        last = pack["start_us"]
        last_rank = -1
        for j, anchor in enumerate(pack["anchors"]):
            ap = f"{path}.anchors[{j}]"
            if sentence and anchor["word_id"] not in sentence["word_ids"]:
                errors.append(f"{ap}.word_id 请绑定本句原词。")
            if touches_deletion(anchor["word_id"]):
                errors.append(f"{ap}.word_id 请改用成片中保留的词。")
            when = anchor["output_us"]
            wid = anchor["word_id"]
            if wid not in words:
                errors.append(f"{ap}.word_id 词表中没有 {wid}。")
            else:
                rank = order[wid]
                if rank < last_rank:
                    errors.append(f"{ap}.word_id {wid} 的词序倒置，请按词表顺序绑定。")
                last_rank = rank
                if sentence:
                    group_anchors.setdefault(sentence["group_id"], []).append(
                        (when, rank, ap, wid)
                    )
                if wid not in word_times:
                    errors.append(
                        f"{ap}.output_us 请为多来源词 {wid} 提供成片 output_range。"
                    )
                else:
                    start, end = word_times[wid]
                    if not start - tolerance <= when < end + tolerance:
                        errors.append(
                            f"{ap}.output_us {wid} 的期望区间为 [{start}, {end}) µs，容差 ±{tolerance} µs。"
                        )
            if not last <= when < pack["end_us"]:
                errors.append(f"{ap}.output_us 请按成片时序放入包装区间。")
            last = when
    for anchors in group_anchors.values():
        last_rank = -1
        for _, rank, ap, wid in sorted(anchors):
            if rank < last_rank:
                errors.append(f"{ap}.word_id {wid} 在同一句组内词序倒置。")
            last_rank = max(rank, last_rank)
    return errors
