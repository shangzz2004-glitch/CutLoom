"""Frame-visible packaging and full-screen track handoffs, in timeline microseconds."""
from itertools import combinations
from math import ceil

OVERLAY = "overlay_visual|全屏视觉覆盖轨"
MID = "flower_mid|"
ATM = "书斋氛围柔光衬底 · 透明叠层"
PIP = "人物小窗 · 同步原片半身（独立可调色）"
RIM = "小窗双金画框 · 透明叠层"


def interval(segment):
    target = segment["target_timerange"]
    return target["start"], target["start"] + target["duration"]


def active(track):
    if track.get("attribute", 0) & 1:
        return []
    return sorted((s for s in track["segments"] if s.get("visible", True)), key=interval)


def coverage_tracks(tracks, main):
    layers = []
    for track in tracks:
        name = track.get("name", "")
        if (track is main or track["type"] != "video" or name in (ATM, PIP, RIM, "古金托线")
                or name.startswith(("motion|", "foreground_matting|"))):
            continue
        shots = active(track)
        if not shots:
            continue
        if name in (OVERLAY, "broll_bg|人物背后空镜", "broll_video|空镜画面") or name.startswith("HTML"):
            layers.append(track)
            continue
        # An unclassified insert only replaces the picture when its geometry covers the canvas.
        for shot in shots:
            clip = shot.get("clip") or {}
            scale, position = clip.get("scale", {}), clip.get("transform", {})
            if (clip.get("alpha", 1) >= 1 and all(scale.get(axis, 1) >= 1 + abs(position.get(axis, 0))
                                                  for axis in ("x", "y"))):
                layers.append(track)
                break
    return layers


def no_staircase_tracks(layers):
    issues = []
    for left, right in combinations(layers, 2):
        a = list(map(interval, active(left)))
        b = list(map(interval, active(right)))
        if not any(x < v and u < y for x, y in a for u, v in b):
            issues.append(f"检测到阶梯式轨道结构（{left.get('name') or left.get('id')} 与 {right.get('name') or right.get('id')} 时间不重叠），"
                          f"请将同级全屏空镜与解说底片合并至单条 {OVERLAY}，避免跨轨交接错位与跳帧")
    return issues


def camera_cuts(main, state, minimum=1e-8):
    shots = active(main)
    cuts = []
    for prev, nxt in zip(shots, shots[1:]):
        before = state(prev, prev["target_timerange"]["duration"])[:4]
        after = state(nxt, 0)[:4]
        if max(abs(a-b) for a, b in zip(before, after)) >= minimum:
            cuts.append(interval(nxt)[0])
    return cuts


def no_handoff_flash_gap(draft, layers, main, state):
    issues = []
    def compare(a, b, label):
        if 0 < b-a < 800_000:
            frames = (b-a) * draft["fps"] / 1e6
            issues.append(f"{label} {a/1e6:.6f}s ↔ {b/1e6:.6f}s，相差 {(b-a)/1000:g}ms"
                          f"（{frames:.2f} 帧），将覆盖段边界帧精确贴齐至切点，首尾帧精确贴齐")

    spans, opaque, translucent = [], [], []
    for track in layers:
        name = track.get("name") or track.get("id", "未命名视频轨")
        for shot in active(track):
            span = (*interval(shot), name)
            spans.append(span)
            clip = shot.get("clip") or {}
            scale, position = clip.get("scale", {}), clip.get("transform", {})
            full_screen = all(scale.get(axis, 1) >= 1 + abs(position.get(axis, 0))
                              for axis in ("x", "y"))
            fades = any(key["values"][0] < 1 for channel in shot.get("common_keyframes", [])
                        if channel.get("property_type") == "KFTypeGlobalAlpha"
                        for key in channel.get("keyframe_list", []))
            if full_screen and clip.get("alpha", 1) >= 1 and not fades:
                opaque.append(span)
            else:
                translucent.append(span)

    merged = []
    for a, b, name in sorted(opaque):
        if not merged or a > merged[-1][1]:
            merged.append((a, b, name, name))
        elif b > merged[-1][1]:
            start, _, first, _ = merged[-1]
            merged[-1] = (start, b, first, name)
    spans.sort()
    end = None
    for a, b, name in spans:
        if end is not None:
            compare(end, a, f"{last} → {name}")
        if end is None or b > end:
            end, last = b, name
    cuts = set(camera_cuts(main, state))
    paths = {m["id"]: m.get("path") or m["id"] for m in draft["materials"].get("videos", [])}
    for track in [main] + [t for t in draft["tracks"] if t.get("name", "") == ATM]:
        segments = active(track)
        for prev, nxt in zip(segments, segments[1:]):
            end, start = interval(prev)[1], interval(nxt)[0]
            compare(end, start, track.get("name") or track.get("id", "主轨"))
            if track is not main and paths.get(prev["material_id"], prev["material_id"]) != paths.get(nxt["material_id"], nxt["material_id"]):
                cuts.update((end, start))
    visible_cuts = sorted(cut for cut in cuts if not any(a < cut < b for a, b, _, _ in merged))
    for a, b, first, last in merged:
        for cut in visible_cuts:
            compare(cut, a, f"{first} 边界 {a/1e6:g}s 与切点 {cut/1e6:g}s")
            compare(b, cut, f"{last} 边界 {b/1e6:g}s 与切点 {cut/1e6:g}s")
    for a, b, name in translucent:
        for edge in (a, b):
            if any(start < edge < end for start, end, _, _ in merged):
                continue
            for cut in visible_cuts:
                compare(min(edge, cut), max(edge, cut), f"{name} 边界 {edge/1e6:g}s 与切点 {cut/1e6:g}s")
    return issues


def opening_density(duration, spans):
    """A simultaneous stack has one onset. Static framing cuts are point events."""
    issues = []
    if duration >= 30_000_000 and len({a for a, _ in spans if 0 <= a < 15_000_000}) < 2:
        issues.append(("opening_15s_beats", 0, 15_000_000,
                       "前 15 秒须有两个独立包装节拍，可在分层主标后接破题横幅或分栏"))
    if duration >= 60_000_000:
        end = 45_000_000
        cursor = 0
        for a, b in sorted((a, min(end, b)) for a, b in spans if a < end) + [(end, end)]:
            if a-cursor > 22_000_000:
                issues.append(("opening_45s_gap", cursor, a, f"{cursor/1e6:g}–{a/1e6:g}s 零包装超过 22 秒，"
                               "可按句意补入花字、全屏空镜或明确景别变化"))
            cursor = max(cursor, b)
    return issues


def visible_packaging(draft, layers, main, state):
    """Count onsets and occupied intervals only on displayed frames."""
    fps = draft["fps"]
    limit = min(45_000_000, draft["duration"])
    spans = []
    def frames(s):
        a, b = interval(s)
        for i in range(max(0, ceil(a*fps/1e6-1e-8)), ceil(min(limit, b)*fps/1e6-1e-8)):
            t = round(i*1e6/fps)
            yield t, min(b, round((i+1)*1e6/fps)), state(s, t-a)

    for track in draft["tracks"]:
        name = track.get("name", "")
        if track not in layers and not (track["type"] == "text" and name.startswith(("flower|", MID))):
            continue
        for s in active(track):
            start = None
            for t, end, values in frames(s):
                if values[-1] > .05:
                    if start is None:
                        start = t
                    stop = end
                elif start is not None:
                    spans.append((start, stop))
                    start = None
            if start is not None:
                spans.append((start, stop))
    spans.extend((t, t) for t in camera_cuts(main, state, .02-1e-8) if t < limit)
    for s in active(main):
        start = prev = None
        for t, _, values in frames(s):
            current = values[:4] if values[-1] > .05 else None
            moving = prev is not None and current is not None and current != prev
            if moving and start is None:
                start, origin = previous_time, prev
                excursion = 0
            if moving:
                excursion = max(excursion, *(abs(a-b) for a, b in zip(origin, current)))
            if not moving and start is not None:
                if excursion >= .02-1e-8:
                    spans.append((start, previous_time))
                start = None
            previous_time, prev = t, current
        if start is not None and excursion >= .02-1e-8:
            spans.append((start, previous_time))
    return spans


def overlay_protocol(draft, main, resolve):
    """Resolve mixed-track roles by synchronized target ranges, not filenames."""
    tracks = draft["tracks"]
    unified = [t for t in tracks if t.get("name", "") == OVERLAY]
    pairs = [t for t in tracks if t.get("name", "") in (PIP, RIM)]
    if not unified and not pairs:
        return
    def one(rows):
        if len(rows) != 1 or rows[0]["type"] != "video" or not active(rows[0]):
            raise ValueError("请独立建立并启用对应视频轨")
        return rows[0]
    if unified:
        layer = one(unified)
        if (tracks.index(layer) <= tracks.index(main)
                or any(tracks.index(t) >= tracks.index(layer) for t in tracks if t.get("name", "") == ATM)
                or any(tracks.index(t) <= tracks.index(layer) for t in tracks
                       if t.get("name", "") in (PIP, RIM, "古金托线", "foreground_matting|前景抠像人物"))):
            raise ValueError("全屏覆盖轨须位于主轨与 ATM 之上，人物小窗、前景与古金托线之下")
    if not pairs:
        return
    pip, rim = (one([t for t in pairs if t.get("name", "") == n]) for n in (PIP, RIM))
    plates = [t for t in tracks if t["type"] == "video" and t.get("name", "").startswith("HTML")
              and "代码解说底片" in t["name"]]
    layer = one(plates or unified)
    if not tracks.index(layer) < tracks.index(pip) < tracks.index(rim):
        raise ValueError("请从下往上放置 HTML 底片、人物小窗与双金框")
    cuts = list(map(interval, active(pip)))
    shots = active(layer)
    shot_cuts = list(map(interval, shots))
    synchronized = shot_cuts == cuts if plates else all(shot_cuts.count(cut) == 1 for cut in cuts)
    if list(map(interval, active(rim))) != cuts or not synchronized:
        raise ValueError("请将 HTML、小窗、画框按解说切点逐段同步")
    if layer["name"] == OVERLAY:
        for box in active(pip):
            plate = next(s for s in shots if interval(s) == interval(box))
            if plate.get("render_index", 0) >= box.get("render_index", 0):
                raise ValueError("全屏覆盖底片 render_index 须低于同步人物小窗")
    paths = {m["id"]: resolve(m["path"]) for m in draft["materials"]["videos"]}
    groups = [{paths[s["material_id"]] for s in active(t)} for t in (main, layer, pip, rim)]
    if any(a & b for a,b in combinations(groups, 2)):
        raise ValueError("请将主轨、底片、小窗及画框素材完全独立分离")


def mid_text_error(rich):
    text = rich["text"]
    if any(ch.isspace() for ch in text) or len({s["size"] for s in rich["styles"]}) != 1:
        return "中景背后主标须整行等大、单行且无多余空格"


def standalone_cutaways(tracks):
    """A cutaway still excludes foreground flower text after flattening the track."""
    masks = [interval(s) for t in tracks if t.get("name", "") in (PIP, "foreground_matting|前景抠像人物")
             for s in active(t)]
    return {s["id"] for t in tracks if t.get("name", "") == OVERLAY for s in active(t)
            if not any(interval(s)[0] < b and a < interval(s)[1] for a, b in masks)}
