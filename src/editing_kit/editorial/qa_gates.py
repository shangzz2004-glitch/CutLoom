"""Offline checks against the edit timeline and synchronized PCM stems."""

import math
import struct
import wave
from . import hard_cuts, safe_zones
from .profiles import profile_rules
from .validation import load_json
from ..paths import local_path
from ..media.visual_timeline import opening_density
from fractions import Fraction
from itertools import groupby


PLAIN_LAYOUTS = {"subtitle", "caption", "字幕", "普通字幕", "push_in", "推近", "轻微推拉",
                 "sticker", "小贴纸", "volume_fade", "淡化"}


OPENING_LAYOUTS = ("花字", "空镜", "底片", "硬切景别", "景别硬切", "侧移", "推近", "推拉",
                   "flower", "broll", "cutaway", "diagram", "html", "hard_cut", "side_shift",
                   "破题横幅", "分栏", "overlay_visual", "push_in", "camera_drift", "kinetic_subtitle", "图解")


def check_plan_pacing_qa(plan, *, max_static_sec=None, max_consecutive_plain_sentences=None, platform=None, assets_path=None, rules=None):
    """With no declared pace, enforce the sentence cap only if explicitly requested."""
    if rules is None:
        rules = profile_rules(plan.get("profile"))
    targets = safe_zones.platform_targets(platform, rules)
    if max_static_sec is None:
        max_static_sec = rules.get("max_static_sec", 6.0)
    if max_consecutive_plain_sentences is None:
        max_consecutive_plain_sentences = rules.get("max_plain_sentences")
    explicit_limit = max_consecutive_plain_sentences is not None
    limit = max_consecutive_plain_sentences if explicit_limit else 4
    if not math.isfinite(max_static_sec) or max_static_sec < 0 or limit < 0:
        raise ValueError("静止时长与连续句数阈值须为非负有限值")
    tone = plan.get("editorial_tone", {})
    pace = hard_cuts.pacing(tone, rules)
    duration = plan["output_duration_us"]
    intervals, covered, issues = [], set(), []
    opening_hook = False
    packaging_spans = []
    for index, pack in enumerate(plan["packaging"]):
        if not pack.get("visible", True):
            continue
        start, end = pack["start_us"], pack["end_us"]
        if end <= start or end - start < pack.get("reading_us", 0):
            issues.append(dict(code="reading_duration", severity="error", index=index,
                               start_us=start, end_us=end, reading_us=pack.get("reading_us"),
                               reason="包装时长须为正且覆盖阅读时间"))
        start, end = max(0, start), min(duration, end)
        layout = pack["layout"].strip().lower()
        if (end > start
                and not any(word in layout for word in ("标注", "仅备注", "annotation"))
                and any(tag in layout for tag in OPENING_LAYOUTS)):
            packaging_spans.append((start, start if layout in ("hard_cut", "硬切景别", "景别硬切", "side_shift", "侧移") else end))
            opening_hook |= start < 10_000_000
        if end > start and pack["layout"].strip().lower() not in PLAIN_LAYOUTS:
            intervals.append((start, end))
            covered.add(pack.get("sentence_id"))
    # A malformed interval must first pass the existing reading-duration gate.
    if duration >= 10_000_000 and not opening_hook and not issues:
        issues.append(dict(code="opening_hook", severity="error", start_us=0, end_us=10_000_000,
                           reason="请在前 10 秒安排花字、空镜、图解底片或明确的主轨景别变化"))
    if rules.get("opening_density_gate") and not any(i["code"] == "reading_duration" for i in issues):
        for code, start, end, reason in opening_density(duration, packaging_spans):
            issues.append(dict(code=code, severity="error", start_us=start, end_us=end, reason=reason))
    if pace == "tight" or (pace is None and explicit_limit):
        ids = (s["sentence_id"] for s in plan["sentences"])
        for plain, run in groupby(ids, key=lambda sid: sid not in covered):
            group = list(run)
            if plain and len(group) > limit:
                issues.append(dict(code="plain_sentences", severity="error",
                                   start_sentence_id=group[0], end_sentence_id=group[-1],
                                   reason=f"连续 {len(group)} 句缺少重包装，超过 {limit} 句"))
    if pace != "breathing":
        cursor = 0
        for start, end in sorted(intervals) + [(duration, duration)]:
            if start - cursor > max_static_sec * 1_000_000:
                issues.append(dict(code="static_gap", severity="error", start_us=cursor,
                                   end_us=start, reason=f"无有效包装区间超过 {max_static_sec:g} 秒"))
            cursor = max(cursor, end)
    check_cuts = hard_cuts.enabled(tone, rules)
    assets = {}
    if (targets or check_cuts) and assets_path is not None and assets_path.is_file():
        assets = load_json(assets_path)
    issues.extend(safe_zones.plan_safe_zone_issues(plan, targets, assets.get("motion")))
    if check_cuts:
        base = local_path(assets.get("base_dir", "."), assets_path.parent) if assets else None
        issues.extend(hard_cuts.plan_cut_issues(plan, assets.get("sources"), base_dir=base))
    return dict(ok=not issues, issues=issues)


def _window_db(reader, end_frame):
    count = end_frame - reader.tell()
    data = reader.readframes(count)
    if len(data) != count * reader.getnchannels() * 2:
        raise ValueError("WAV 数据截断")
    energy = sum(v * v for (v,) in struct.iter_unpack("<h", data))
    return 10 * math.log10(energy / (len(data) // 2) / 32768**2) if energy else -math.inf


def check_audio_masking(voice_wav, bg_wav, *, window_ms=200, voice_threshold_db=-35.0,
                        max_bg_rel_db=-6.0):
    if not all(map(math.isfinite, (window_ms, voice_threshold_db, max_bg_rel_db))) or window_ms <= 0:
        raise ValueError("时间窗须为正数，音量阈值须为有限值")
    issues = []
    with wave.open(str(voice_wav), "rb") as voice, wave.open(str(bg_wav), "rb") as bg:
        for reader in (voice, bg):
            if reader.getsampwidth() != 2 or reader.getnchannels() not in (1, 2) or reader.getcomptype() != "NONE":
                raise ValueError("请输入单声道或双声道的 16-bit PCM WAV")
        # Align window ends in time, even for different sample rates or a short tail.
        duration = min(Fraction(r.getnframes(), r.getframerate()) for r in (voice, bg))
        step = Fraction(str(window_ms)) / 1000
        if any(step * r.getframerate() < 1 for r in (voice, bg)):
            raise ValueError("每个时间窗须至少包含一个采样帧")
        start = 0
        active = None
        while start < duration:
            end = min(duration, start + step)
            voice_db, bg_db = (_window_db(r, math.ceil(end * r.getframerate())) for r in (voice, bg))
            if voice_db >= voice_threshold_db and bg_db - voice_db > max_bg_rel_db:
                if active is None:
                    active = dict(code="audio_masking", severity="error", start_sec=float(start),
                                  max_rel_db=bg_db - voice_db, reason="音效/伴奏可能盖过人声，请降低该段背景音量")
                    issues.append(active)
                active.update(end_sec=float(end), max_rel_db=max(active["max_rel_db"], bg_db - voice_db))
            else:
                active = None
            start = end
    return dict(ok=not issues, issues=issues)
