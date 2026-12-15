"""Read-only projections of the three legacy editorial formats into EditPlan.

Spoken overlays require the original word evidence. A cue's display interval is
not an ASR observation. For a cue-only V4 file supply the source, fps and actual
duration of the edited master; the last subtitle can end before the picture.
"""

import copy
from pathlib import Path

from ..editorial.validation import load_json, plan_errors


def _data(value):
    return load_json(value) if isinstance(value, (str, Path)) else copy.deepcopy(value)


def _us(seconds):
    return round(seconds * 1_000_000)


def _keep(source, start, end, observation):
    return {
        "source_id": source,
        "start_us": start,
        "end_us": end,
        "action": "keep",
        "reason": observation,
        "evidence": {
            "source_id": source,
            "start_us": start,
            "end_us": end,
            "observation": observation,
        },
    }


def _words(value, source):
    raw = _data(value)
    if isinstance(raw, dict):
        raw = [word for segment in raw["segments"] for word in segment["words"]]
    normalized = []
    for i, word in enumerate(raw):
        if "start_us" in word:
            normalized.append(word)
        else:
            normalized.append(
                {
                    "source_id": word.get("source_id", source),
                    "word_id": word.get("id", f"W{i + 1}"),
                    "text": word["word"] if "word" in word else word["text"],
                    "start_us": _us(word["start"]),
                    "end_us": _us(word["end"]),
                }
            )
    return normalized


def _plan(profile, width, height, fps, duration, words, decisions):
    return {
        "mode": "director",
        "profile": profile,
        "canvas": {"width": width, "height": height},
        "fps": fps,
        "output_duration_us": _us(duration),
        "words": _words(words, decisions[0]["source_id"] if decisions else ""),
        "decisions": decisions,
        "sentences": [],
        "packaging": [],
    }


def _package(plan, row, evidence=None):
    start, end = _us(row["start"]), _us(row["end"])
    text = row["text"]
    pack = {
        "start_us": start,
        "end_us": end,
        "layout": row.get("role", "ordinary"),
        "person_protection": row.get("person_protection", []),
        "engine": "native",
        "editable": True,
        "reading_us": row.get("reading_us", end - start),
    }
    if evidence is not None:
        pack.update(text=text, non_speech_evidence=evidence)
    else:

        def timing(word):
            return word.get("output_range", word)

        ids = row.get("word_ids")
        if ids is None and "word_indices" in row:
            indices = row["word_indices"]
            if any(type(i) != int or not 0 <= i < len(plan["words"]) for i in indices):
                raise ValueError("旧词表索引越界")
            ids = [plan["words"][i]["word_id"] for i in indices]
        if ids is None:
            matches = []
            words = plan["words"]
            for i, first in enumerate(words):
                when = timing(first)["start_us"]
                if not start <= when < end:
                    continue
                phrase = ""
                for j in range(i, len(words)):
                    phrase += words[j]["text"]
                    if timing(words[j])["start_us"] >= end or not text.startswith(
                        phrase
                    ):
                        break
                    if phrase == text:
                        matches.append([w["word_id"] for w in words[i : j + 1]])
                        break
            if len(matches) != 1:
                raise ValueError("口播包装需要唯一可核对的真实词表及 word_ids：" + text)
            ids = matches[0]
        by_id = {w["word_id"]: w for w in plan["words"]}
        if not ids or "".join(by_id[i]["text"] for i in ids) != text:
            raise ValueError("旧文案与词级证据不符：" + text)
        sid = row.get("id") or f"S{len(plan['sentences']) + 1}"
        plan["sentences"].append(
            {
                "sentence_id": sid,
                "group_id": row.get("group_id", sid),
                "relation_to_prev": row.get("relation_to_prev", "承接")
                if plan["sentences"]
                else None,
                "level": row.get("level", "narrative"),
                "word_ids": ids,
                "protected_spans": [ids],
            }
        )
        anchors = [
            {"word_id": i, "output_us": timing(by_id[i])["start_us"]}
            for i in ids
            if start <= timing(by_id[i])["start_us"] < end
        ]
        pack.update(sentence_id=sid, anchors=anchors)
    plan["packaging"].append(pack)


def _finish(plan):
    errors = plan_errors(plan)
    if errors:
        raise ValueError("\n".join(errors))
    return plan


def talking_head_to_edit_plan(value, *, words=None):
    old = _data(value)
    source = old["media"]
    plan = _plan(
        "talking-head-vertical",
        old["width"],
        old["height"],
        old["fps"],
        old["duration"],
        words if words is not None else old.get("words", []),
        [_keep(source, 0, _us(old["duration"]), "packaging-plan 已精剪底片")],
    )
    for row in sorted(old["components"], key=lambda r: r["start"]):
        if row["type"] == "text":
            text = "".join(run["text"] for run in row["runs"])
            _package(plan, {**row, "text": text}, row.get("non_speech_evidence"))
    return _finish(plan)


def editorial_to_edit_plan(value, *, source_id, duration, fps, words):
    old = _data(value)
    cues = old["cues"] if isinstance(old, dict) else old
    plan = _plan(
        "editorial-landscape",
        1920,
        1080,
        fps,
        duration,
        words,
        [_keep(source_id, 0, _us(duration), "V4 已精剪母版")],
    )
    for row in sorted(cues, key=lambda r: r["start"]):
        _package(plan, row)
    return _finish(plan)


def montage_to_edit_plan(value, *, words=None):
    old = _data(value)
    if old.get("schema") != 1 or any(
        r["status"] != "resolved" for r in old.get("missing_visual", [])
    ):
        raise ValueError("混剪版本不符或仍有缺失画面")
    if not old.get("audio", {}).get("bgm"):
        raise ValueError("混剪缺少 BGM 资产依据")
    decisions = []
    shots = {}
    cursor = 0
    for shot in old["shots"]:
        sid = shot["id"]
        start, end = _us(shot["start"]), _us(shot["end"])
        if not shot.get("path") or sid in shots or start != cursor or end <= start:
            raise ValueError("镜头标识重复或成片区间不连续")
        speed = shot.get("speed", 1)
        if (
            speed <= 0
            or abs(_us(shot["src_out"] - shot["src_in"]) - (end - start) * speed)
            > 1e6 / old["fps"]
        ):
            raise ValueError("镜头源区间与成片时长不符")
        shots[sid] = shot
        decisions.append(
            _keep(
                sid,
                _us(shot["src_in"]),
                _us(shot["src_out"]),
                f"{shot['path']}，成片区间 [{start},{end})，速率 {speed}",
            )
        )
        cursor = end
    if cursor != _us(old["duration"]):
        raise ValueError("镜头未覆盖成片")
    voice = old["audio"].get("voice")
    voice_words = _words(words if words is not None else old.get("words", []), voice)
    for word in voice_words:
        if voice and word["source_id"] == voice:
            word.setdefault(
                "output_range", {k: word[k] for k in ("start_us", "end_us")}
            )
    plan = _plan(
        "commercial-montage",
        old["width"],
        old["height"],
        old["fps"],
        old["duration"],
        voice_words,
        decisions,
    )
    catalog = []
    for sid, shot in shots.items():
        catalog.append(
            dict(
                kind="visual",
                reference=f"shots/{sid}: {shot['path']}",
                source_id=sid,
                start_us=_us(shot["start"]),
                end_us=_us(shot["end"]),
            )
        )
    for beat in old.get("beat_targets", []):
        sid = beat["shot_id"]
        if beat["kind"] in ("strong", "weak"):
            if (
                sid not in shots
                or abs(beat["time"] - shots[sid]["start"]) > 1 / old["fps"]
            ):
                raise ValueError("混剪拍点未对应已登记的镜头")
            when = _us(beat["time"])
            catalog.append(
                dict(
                    kind="beat",
                    reference=f"beat_targets/{sid}/{beat['kind']}",
                    source_id=sid,
                    start_us=when,
                    end_us=when + 1,
                )
            )
    plan["evidence_catalog"] = catalog
    for row in sorted(old["texts"], key=lambda r: r["start"]):
        evidence = row.get("non_speech_evidence")
        if voice and evidence is not None:
            raise ValueError("口播混剪包装必须引用真实 word_id，不能以节拍或画面替代")
        if not voice and evidence is None:
            beat = next(
                (
                    b
                    for b in old.get("beat_targets", [])
                    if b["kind"] in ("strong", "weak")
                    and b["shot_id"] in shots
                    and row["start"] <= b["time"] < row["end"]
                    and abs(b["time"] - shots[b["shot_id"]]["start"]) <= 1 / old["fps"]
                ),
                None,
            )
            shot = shots.get(row.get("shot_id"))
            if shot is None and "shot_id" not in row:
                # A title on a documented cut can cite the visible shot directly.
                shot = next(
                    (v for v in shots.values() if v["start"] == row["start"]), None
                )
            if beat:
                evidence = {
                    "kind": "beat",
                    "reference": f"beat_targets/{beat['shot_id']}/{beat['kind']}",
                    "output_us": _us(beat["time"]),
                }
            elif shot and max(row["start"], shot["start"]) < min(
                row["end"], shot["end"]
            ):
                evidence = {
                    "kind": "visual",
                    "reference": f"shots/{shot['id']}: {shot['path']}",
                    "output_us": _us(max(row["start"], shot["start"])),
                }
            else:
                raise ValueError("纯音乐大字缺少可引用的节拍或画面依据：" + row["text"])
        _package(plan, row, evidence)
    return _finish(plan)
