"""Two offline planning roles. The proposer never selects the winning plan."""

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import TypedDict

from . import safe_zones
from .profiles import load_profile
from .qa_gates import check_plan_pacing_qa
from .semantic_presets import action_motion_frames, resolve_semantic_preset
from .validation import load_schema, plan_errors, schema_errors, word_timeline
from ..media.shot_handles import ShotCatalog
from ..motion.tokens import motion_tokens


class CouncilRecord(TypedDict):
    version: int
    context: dict
    policy: dict
    platform: str | None
    proposals: list
    rulings: list
    final_decision: dict


def _check(value, definition=None):
    schema = load_schema("creative_council")
    errors = schema_errors(value, schema["definitions"][definition] if definition else schema, root=schema)
    if errors:
        raise ValueError("\n".join(errors))


def policy_snapshot(profile):
    if not isinstance(profile, dict):
        path = Path(profile)
        if path.is_file() and path.name == "profile.json":
            path = path.parent
        profile = (load_profile(path.resolve().name, root=path.resolve().parent)
                   if path.is_dir() else load_profile(str(profile)))
    policy = {key: deepcopy(profile[key]) for key in ("profile_id", "canvas", "allowed_engines")}
    policy.update(editorial_rules=deepcopy(profile.get("editorial_rules", {})), motion_tokens=motion_tokens(profile))
    _check(policy, "policy")
    return policy


@dataclass
class Scene:
    segment: dict
    words: list
    relation: str
    boxes: list
    shot_notes: str
    source_motion: str

    def preset(self, policy, fps, previous_heavy=False, template_engine=None):
        s = self.segment
        return resolve_semantic_preset(
            self.relation, profile=policy, duration_us=s["end_us"] - s["start_us"],
            template_engine=template_engine, prev_heavy_packaging=previous_heavy or s.get("prev_heavy_packaging", False),
            content=dict(words=self.words, fps=fps, emotional_low=s.get("emotional_low", False),
                         output_range={"start_us": s["start_us"], "end_us": s["end_us"]}))


def _scenes(context):
    _check(context, "context")
    plan = context["plan"]
    errors = plan_errors(plan)
    if errors:
        raise ValueError("\n".join(errors))
    timeline = word_timeline(plan, errors)[0]
    words = {w["word_id"]: w for w in plan["words"]}
    sentences = {s["sentence_id"]: s for s in plan["sentences"]}
    catalog = ShotCatalog(context["shot_catalog"]) if "shot_catalog" in context else None
    scenes = {}
    last_end = 0
    for segment in context["segments"]:
        sid, index = segment["sentence_id"], segment["decision_index"]
        if sid not in sentences or sid in scenes or index >= len(plan["decisions"]):
            raise ValueError(f"{sid}: 句子或镜头引用无效、重复")
        sentence, shot = sentences[sid], plan["decisions"][index]
        start, end = segment["start_us"], segment["end_us"]
        if not last_end <= start < end <= plan["output_duration_us"] or shot["action"] != "keep":
            raise ValueError(f"{sid}: 成片区间越界、重叠或未绑定保留镜头")
        last_end = end
        visible_words = []
        for wid in sentence["word_ids"]:
            if wid in timeline:
                a, b = timeline[wid]
                if not start <= a < b <= end:
                    raise ValueError(f"{sid}: 段落区间须覆盖本句全部保留词，{wid} 越界")
                visible_words.append(dict(words[wid], output_range=dict(start_us=a, end_us=b)))
        if not visible_words or not any(w["source_id"] == shot["source_id"] and
                                       shot["start_us"] <= w["start_us"] < shot["end_us"] for w in visible_words):
            raise ValueError(f"{sid}: 区间内需要保留镜头上的真实词锚")
        boxes = list(segment["person_protection"])
        for pack in plan["packaging"]:
            if pack["start_us"] < end and start < pack["end_us"]:
                boxes.extend(box for box in pack["person_protection"] if box not in boxes)
        if any(b["x"] + b["width"] > 1 or b["y"] + b["height"] > 1 for b in boxes):
            raise ValueError(f"{sid}: 人物保护框超出画布")
        notes = motion = ""
        if "shot_id" in shot:
            if catalog is None:
                raise ValueError(f"{sid}: 已绑定 shot_id，须附镜头清单")
            key = shot["shot_id"]
            choices = catalog.choices(key, key)
            source, item = catalog.shots[key]
            if (source["source_id"], item["source_start_us"], item["source_end_us"]) != (
                    shot["source_id"], shot["start_us"], shot["end_us"]):
                raise ValueError(f"{key}: 镜头清单与保留区间不符")
            motion = item["camera_motion"]
            notes = "；".join(f"{k}（{'、'.join(catalog.shots[k][1]['tags'])}，"
                             f"{catalog.shots[k][1]['camera_motion']}）" for k in choices)
        # The first EditPlan sentence has no predecessor. Use its level to choose an opening cue.
        relation = sentence["relation_to_prev"] or ("举证" if sentence["level"] == "quote" else "总分")
        scenes[sid] = Scene(segment, visible_words, relation, boxes, notes, motion)
    if context["scope"] == "film" and scenes.keys() != sentences.keys():
        raise ValueError("全片裁决须覆盖每个句子")
    return scenes


def generate_proposals(context):
    """Produce usable alternatives without a model service or filesystem media reads."""
    scenes = _scenes(context)
    packs, cameras, evidence = [], {}, []
    for sid, scene in scenes.items():
        s = scene.segment
        cue = scene.preset(None, context["plan"]["fps"])
        if cue["engine"]:
            packs.append(dict(sentence_id=sid, layout=cue["template_id"] or "flower",
                              engine=cue["engine"], allow_native_fallback=True))
        close = "近景" in s["visual_context"] or "特写" in s["visual_context"]
        moving = scene.source_motion and scene.source_motion not in ("固定", "static", "locked")
        mode = "pull_out" if close or moving else "push_in"
        current = context["plan"]["decisions"][s["decision_index"]].get("camera", {})
        if current.get("mode") == mode:
            mode = "push_in" if mode == "pull_out" else "pull_out"
        cameras[s["decision_index"]] = {"mode": mode, "curve": "ease_in_out"}
        copy = "".join(w["text"] for w in scene.words)
        evidence.append(f"{sid}「{copy}」/{scene.relation}：{s['visual_context']} {scene.shot_notes}".strip())
    rationale = "；".join(evidence)
    proposals = [
        dict(proposal_id="preset", strategy="conservative_preset", rationale=rationale,
             packaging=packs, camera=[], text_box=dict(x=.10, y=.65, width=.65, height=.08),
             estimated_reading_us=1_000_000, creative_intent="在关系词起音处给出可读的结构提示。"),
        dict(proposal_id="camera", strategy="camera_and_rhythm", rationale=rationale, packaging=[],
             camera=[dict(decision_index=i, params=v) for i, v in cameras.items()],
             text_box=None, estimated_reading_us=0, creative_intent="让观众沿着说话者的表情进入判断。"),
        dict(proposal_id="blank", strategy="leave_blank", rationale=rationale, packaging=[], camera=[],
             text_box=None, estimated_reading_us=0, creative_intent="保留原构图与气口。"),
    ]

    if not packs:
        # The conservative preset already leaves the picture clear. Offer a distinct counterproposal.
        proposals[0].update(proposal_id="metaphor", strategy="visual_metaphor",
                            packaging=[dict(sentence_id=sid, layout="concept_card", engine="hyperframes",
                                            allow_native_fallback=True) for sid in scenes],
                            creative_intent="把段落中的概念作为视觉卡片，与保留表情的剪法比样。")
    return proposals


def _fingerprint(proposal):
    packs = [(p["sentence_id"], p["layout"], p["engine"], p.get("text_box", proposal["text_box"]))
             for p in proposal["packaging"]]
    cameras = sorted(proposal["camera"], key=lambda c: c["decision_index"])
    return json.dumps([sorted(packs, key=lambda p: p[0]), cameras], sort_keys=True)


def _overlaps(a, b):
    return all(min(a[k] + a[size], b[k] + b[size]) - max(a[k], b[k]) > 1e-12
               for k, size in (("x", "width"), ("y", "height")))


def _check_placement(sid, box, targets, protected_boxes, hit):
    if box is None:
        hit("platform_text_box_missing", f"{sid} 的文字缺少预排边界。", reject=True)
        return
    x, y = box["x"], box["y"]
    bounds = (x, y, x + box["width"], y + box["height"])
    if not (0 <= x < bounds[2] <= 1 and 0 <= y < bounds[3] <= 1):
        hit("platform_text_box_invalid", f"{sid} 的文字框 {box} 超出画布或没有正面积。", reject=True)
        return
    for target in targets:
        for region in safe_zones.collisions(target, bounds):
            hit("platform_safe_zone", f"{sid} · {safe_zones.collision_message(target, region)}", reject=True)
    for protected in protected_boxes:
        if _overlaps(box, protected):
            hit("person_protection", f"{sid} 文字框与保护框 {protected} 相交。", reject=True)


def _ruling(context, scenes, proposal, policy, platform):
    base = context["plan"]
    decisions = deepcopy(base["decisions"])
    packaging = [deepcopy(p) for p in base["packaging"] if p.get("sentence_id") not in scenes]
    rules, reasons = [], []
    blocked = False

    def hit(code, reason, *, reject=False):
        nonlocal blocked
        if code not in rules:
            rules.append(code)
        reasons.append(f"{code} · {reason}")
        blocked |= reject

    targets = safe_zones.platform_targets(platform, policy["editorial_rules"])
    packs = {p["sentence_id"]: p for p in proposal["packaging"]}
    cameras = {c["decision_index"]: c["params"] for c in proposal["camera"]}
    indices = {s.segment["decision_index"] for s in scenes.values()}
    if (packs.keys() - scenes.keys() or cameras.keys() - indices or len(packs) != len(proposal["packaging"])
            or len(cameras) != len(proposal["camera"])):
        hit("scope", "包装或运镜引用范围外或重复的句子／镜头。", reject=True)
    if proposal["strategy"] == "leave_blank" and (packs or cameras):
        hit("strategy", "留白提案含新增包装或运镜。", reject=True)

    sentence_order = [row["sentence_id"] for row in base["sentences"]]
    predecessors = dict(zip(sentence_order[1:], sentence_order))
    heavy = {p.get("sentence_id") for p in packaging
             if p.get("visible", True) and p["engine"] not in ("auto", "native")}
    suppress_camera = set()
    for sid, scene in scenes.items():
        s = scene.segment
        request = packs.get(sid)
        route = request["engine"] if request and request["engine"] != "native" else None
        preset = scene.preset(policy, base["fps"], sid in predecessors and predecessors[sid] in heavy, route)
        camera_index = s["decision_index"]
        blank = preset["action"] == "leave_blank"
        if blank and (request or camera_index in cameras):
            for code in preset["matched_rules"] or ["semantic_leave_blank"]:
                hit(code, f"{sid} · {preset['reason']}")
            suppress_camera.add(camera_index)
        if not request:
            continue
        engine, layout = request["engine"], request["layout"]
        box = request.get("text_box", proposal["text_box"])
        _check_placement(sid, box, targets, scene.boxes, hit)
        if engine not in policy["allowed_engines"]:
            fallback = request.get("allow_native_fallback", False) and "native" in policy["allowed_engines"]
            action = "改用 native 可改花字。" if fallback else "无授权的替代路线。"
            hit("engine_not_allowed", f"{sid} · Profile 未允许 {engine}。{action}", reject=not fallback)
            if fallback:
                engine, layout = "native", "flower"
        if blank:
            continue
        if (preset["degraded"] and preset["engine"] == "native" and engine != "native"
                and engine in policy["allowed_engines"]):
            for code in preset["matched_rules"]:
                hit(code, f"{sid} · 预设 {preset['preset_id']}：{preset['reason']} 改用原生强调。")
            engine, layout = "native", "flower"
        anchor = preset["anchor"]
        onset = anchor["output_us"]
        tokens = policy["motion_tokens"]
        fps = base["fps"]
        min_read = math.ceil(math.ceil(tokens["min_read_sec"] * fps) * 1e6 / fps)
        reading = max(proposal["estimated_reading_us"], min_read)
        kind = "native_emphasis" if engine == "native" else "template"
        motion_frames = action_motion_frames(kind, preset["native_animation"], policy, fps)
        available = s["end_us"] - onset - math.ceil(motion_frames * 1e6 / base["fps"])
        if reading > available:
            hit("reading_duration", f"{sid} 词锚 {onset}µs 后可稳定阅读 {available}µs，需要 {reading}µs。", reject=True)
        pack = dict(sentence_id=sid, start_us=onset, end_us=s["end_us"],
                    anchors=[dict(word_id=anchor["word_id"], output_us=onset)], layout=layout,
                    engine=engine, editable=True, reading_us=reading, person_protection=scene.boxes)
        if box:
            pack["text_box"] = box
        packaging.append(pack)
        if engine != "native":
            heavy.add(sid)
    for index, params in cameras.items():
        if index in indices and index not in suppress_camera:
            decisions[index]["camera"] = params
    packaging.sort(key=lambda p: p["start_us"])
    changes = dict(decisions=decisions, packaging=packaging)
    candidate = dict(base, **changes)
    errors = plan_errors(candidate)
    for error in errors:
        hit("edit_plan", error, reject=True)
    try:
        qa = check_plan_pacing_qa(candidate, platform=platform, rules=policy["editorial_rules"])
    except ValueError as exc:
        hit("edit_plan", str(exc), reject=True)
    else:
        for issue in qa["issues"]:
            hit(issue["code"], issue["reason"], reject=True)
    if not blocked:
        detail = [f"{p['sentence_id']} · {p['layout']}/{p['engine']}，词锚 {p['start_us']}µs，"
                  f"稳定阅读 {p['reading_us']}µs" for p in packaging if p.get("sentence_id") in scenes]
        detail.extend(f"镜头 {i} · {cameras[i]['mode']}" for i in cameras if i not in suppress_camera)
        reasons.append(f"{policy['profile_id']}（{'、'.join(targets) or '未指定平台'}）校验通过："
                       + ("；".join(detail) or "保留原构图与气口。"))
    status = "rejected" if blocked else "degraded" if rules else "accepted"
    return dict(proposal_id=proposal["proposal_id"], status=status, matched_rules=rules,
                reasons=reasons, adjusted_params=None if blocked else changes)


def review_proposals(context, proposals, profile, platform=None) -> CouncilRecord:
    """Validate independent input, arbitrate each alternative, and freeze a replayable record."""
    scenes = _scenes(context)
    policy = policy_snapshot(profile)
    plan = context["plan"]
    if (plan["profile"], plan["canvas"]) != (policy["profile_id"], policy["canvas"]):
        raise ValueError("EditPlan 与裁决 Profile 的账号或画幅不一致")
    _check(proposals, "proposals")
    if len({p["proposal_id"] for p in proposals}) != len(proposals):
        raise ValueError("proposal_id 须唯一")
    if len({_fingerprint(p) for p in proposals}) != len(proposals):
        raise ValueError("候选须在实际包装、文字位置或运镜上有差异")
    rulings = [_ruling(context, scenes, proposal, policy, platform) for proposal in proposals]
    winner = next((r for status in ("accepted", "degraded") for r in rulings if r["status"] == status), None)
    final = dict(proposal_id=winner["proposal_id"] if winner else None,
                 reason="优先原案通过，其次可执行降级；同级采用提交顺序。" if winner else "全部退回，须重新提案。",
                 adjusted_params=winner["adjusted_params"] if winner else None)
    record = dict(version=1, context=context, proposals=proposals, platform=platform,
                  policy=policy, rulings=rulings, final_decision=final)
    _check(record)
    return deepcopy(record)


def replay_record(record):
    """Re-run with the recorded policy snapshot and compare the complete decision trail."""
    _check(record)
    reproduced = review_proposals(record["context"], record["proposals"], record["policy"], record["platform"])
    if reproduced != record:
        raise ValueError("复算结果与记录不一致，请检查输入、规则版本或裁决记录")
    return reproduced
