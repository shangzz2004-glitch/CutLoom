"""Speech-envelope estimates on existing word windows and frame-based subtitle cues."""

import copy
import json
import math
import subprocess
import sys
from array import array
from fractions import Fraction

RATE = 16000
HOP = 160
STEP = HOP / RATE


def read_audio(path):
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-read_intervals",
            "%+#32",
            "-show_streams",
            "-show_frames",
            "-show_entries",
            "stream=start_pts,time_base:frame=best_effort_timestamp",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
    )
    if probe.returncode:
        raise ValueError(probe.stderr.decode(errors="replace")[-1200:])
    metadata = json.loads(probe.stdout)
    streams, frames = metadata.get("streams", []), metadata.get("frames", [])
    if not streams or not frames or "best_effort_timestamp" not in frames[0]:
        raise ValueError("无法确认音频首帧时间戳，请复核声学时间轴")
    stream = streams[0]
    tick = Fraction(stream["time_base"])
    first = int(frames[0]["best_effort_timestamp"])
    start = int(stream.get("start_pts", first))
    if abs(start - first) > 1:
        raise ValueError("音频流起点与首个解码帧不一致，请复核声学时间轴")
    origin = first * tick
    # Anchor the decoded samples to the presentation clock before resampling.
    # first_pts=0 inserts leading silence for positive PTS and trims negative PTS.
    clock_filter = f"asetpts=PTS-STARTPTS+({origin})/TB,aresample={RATE}:first_pts=0"
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-ac",
            "1",
            "-af",
            clock_filter,
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[-1200:])
    samples = array("f")
    samples.frombytes(result.stdout)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _percentile(ordered, fraction):
    index = (len(ordered) - 1) * fraction
    lo = math.floor(index)
    return ordered[lo] + (ordered[math.ceil(index)] - ordered[lo]) * (index - lo)


class Envelope:
    """20 ms centered RMS, sampled every 10 ms on normalized mono PCM."""

    def __init__(self, samples):
        if not len(samples):
            raise ValueError("没有可分析的音频采样")
        self.duration = len(samples) / RATE
        energy = []
        peaks = []
        for i in range(0, len(samples), HOP):
            powers = [v * v for v in samples[i : i + HOP]]
            energy.append(sum(powers))
            peaks.append(max(powers))
        # Energy / peak power is the effective number of full-amplitude samples.
        # Require 2 ms of support within the centered 20 ms RMS window.
        peaks = [0, *peaks, 0]
        padded = [0.0, *energy, 0.0]
        self.db = [
            10 * math.log10(max(1e-18, (a + b) / (2 * HOP)))
            for a, b in zip(padded, padded[1:])
        ]
        self.sustained = [
            a + b > 0 and a + b >= 0.002 * RATE * max(peaks[i : i + 2])
            for i, (a, b) in enumerate(zip(padded, padded[1:]))
        ]
        ordered = sorted(self.db)
        self.noise = _percentile(ordered, 0.15)
        speech = _percentile(ordered, 0.90)
        self.base = max(-52.0, min(self.noise + 12, speech - 10), speech - 32)

    def bounds(self, start, end, *, reject_boundary_tail=False):
        if not (0 <= start < end <= self.duration + 1 / RATE):
            raise ValueError(f"声学窗口越界 {start}–{end}（音频 {self.duration}s）")
        lo = round(start / STEP)
        hi = min(len(self.db), math.ceil(end / STEP) + 1)
        window = self.db[lo:hi]
        threshold = max(self.base, _percentile(sorted(window), 0.95) - 32)
        active = [
            i
            for i in range(lo + 1, hi - 1)
            if self.sustained[i] and min(self.db[i - 1 : i + 2]) >= threshold
        ]
        row = dict(
            wav_onset=start,
            wav_offset=end,
            threshold_db=threshold,
            confidence=False,
            ignored_boundary_carryover=[],
        )
        if not active:
            return dict(row, reason="no sustained speech envelope")
        groups = [[active[0]]]
        for i in active[1:]:
            if i - groups[-1][-1] > 8:
                groups.append([])
            groups[-1].append(i)
        preceding = self.db[max(0, lo - 3) : lo]
        voiced_before = sum(v >= threshold for v in preceding) >= 2
        while (
            reject_boundary_tail
            and voiced_before
            and len(groups) > 1
            and groups[0][0] * STEP - start <= 0.03
            and (groups[0][-1] - groups[0][0] <= 28)
        ):
            first = groups.pop(0)
            row["ignored_boundary_carryover"].append(
                [first[0] * STEP, first[-1] * STEP]
            )
        onset = max(start, (groups[0][0] - 1) * STEP)
        offset = min(end, (groups[-1][-1] + 1) * STEP)
        if (
            reject_boundary_tail
            and onset - start <= 0.03
            and offset - onset <= 0.28
            and end - offset > 0.20
            and voiced_before
        ):
            return dict(row, reason="only preceding-word tail in window")
        return dict(row, wav_onset=onset, wav_offset=offset, confidence=True, reason="")

    def valley(self, start, end):
        indices = range(
            max(0, math.ceil(start / STEP)),
            min(len(self.db), math.floor(end / STEP) + 1),
        )
        if not indices:
            return (start + end) / 2
        return (
            min(indices, key=lambda i: (self.db[i], abs(i * STEP - (start + end) / 2)))
            * STEP
        )


def _window(row, remapped=False):
    # A rough-cut word may retain source ASR corrections. Search on the output clock.
    if remapped and "source_start" in row and "acoustic_input_start" not in row:
        start, end = row["start"], row["end"]
    else:
        start = row.get("acoustic_input_start", row.get("asr_start", row["start"]))
        end = row.get("acoustic_input_end", row.get("asr_end", row["end"]))
    row.setdefault("asr_start", start)
    row.setdefault("asr_end", end)
    row.update(acoustic_input_start=start, acoustic_input_end=end)
    return start, end


def _recover(words, start, env):
    for i, word in enumerate(words[:-1]):
        if (
            word["confidence"]
            or word["acoustic_input_end"] - word["acoustic_input_start"] < STEP
        ):
            continue
        prev = words[i - 1] if i else None
        nxt = words[i + 1]
        if (prev and not prev["confidence"]) or not nxt["confidence"]:
            continue
        lo = prev["wav_offset"] if prev else start
        hi = nxt["wav_onset"] - STEP
        if hi <= lo:
            continue
        candidate = env.bounds(lo, hi, reject_boundary_tail=True)
        if candidate["confidence"]:
            word.update(
                candidate,
                recovered_neighbor_window=True,
                acoustic_search_start=lo,
                acoustic_search_end=hi,
                reason="isolated neighbor-gap candidate; review word identity",
            )


def align_transcript(transcript, env, fps):
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("fps 必须为正的有限数值")
    result = copy.deepcopy(transcript)
    segments = result["segments"]
    if not segments:
        raise ValueError("缺少待校准的词级稿")

    def frame(t):
        return math.floor(t * fps + 0.5)

    seen = set()
    review = []
    for seg in segments:
        start, end = _window(seg)
        words = seg["words"]
        if not words:
            raise ValueError("句段缺少词级时码")
        seg.update(env.bounds(start, end))
        for word in words:
            wid = word["id"]
            if wid in seen:
                raise ValueError(f"重复的词 ID {wid}")
            seen.add(wid)
            a, b = _window(word, remapped=True)
            if a < start - 1 / RATE or b > end + 1 / RATE:
                raise ValueError(f"{wid} 词窗口超出句段")
            word.update(env.bounds(a, b, reject_boundary_tail=True))
            for key in (
                "acoustic_search_start",
                "acoustic_search_end",
                "recovered_neighbor_window",
            ):
                word.pop(key, None)
        _recover(words, start, env)
        for word in words:
            word.update(start=word["wav_onset"], end=word["wav_offset"])
            word["review"] = not word["confidence"] or word.get(
                "recovered_neighbor_window", False
            )
            if word["review"]:
                review.append(word["id"])
        seg["review"] = not seg["confidence"] or any(w["review"] for w in words)
        if seg["confidence"]:
            # Use the first and last anchored word where available.
            for word, key in ((words[0], "wav_onset"), (words[-1], "wav_offset")):
                if word["confidence"]:
                    seg[key] = word[key]
        seg["start"] = max(0, frame(seg["wav_onset"]) - 1) / fps
        seg["end"] = (
            min(math.floor(env.duration * fps + 1e-9), frame(seg["wav_offset"] + 0.12))
            / fps
        )
        if seg["start"] >= seg["end"]:
            raise ValueError("字幕区间不足一帧")
        seg.pop("handoff", None)
    for left, right in zip(segments, segments[1:]):
        if right["acoustic_input_start"] < left["acoustic_input_start"]:
            raise ValueError("句段顺序与音频时间轴不符")
        if (
            left["confidence"]
            and right["confidence"]
            and right["wav_onset"] - left["wav_offset"] <= 0.12
        ):
            valley = env.valley(
                max(left["wav_onset"], left["wav_offset"] - 0.04),
                min(right["wav_offset"], right["wav_onset"] + 0.04),
            )
            lo, hi = frame(left["start"]) + 1, frame(right["end"]) - 1
            if lo > hi:
                raise ValueError("连读交接后的字幕区间不足一帧")
            right["start"] = left["end"] = max(lo, min(hi, frame(valley))) / fps
            left["handoff"] = right["handoff"] = "acoustic valley"
        elif left["end"] > right["start"]:
            left["end"] = right["start"]
            if left["end"] <= left["start"]:
                raise ValueError("待复核句段在帧时间轴上重叠")
    result["acoustic_alignment"] = dict(
        method="16kHz mono, 20ms RMS / 10ms hop, 3-hop gate",
        fps=fps,
        noise_db=env.noise,
        base_threshold_db=env.base,
        phonetic_alignment=False,
        review_word_ids=review,
    )
    return result
