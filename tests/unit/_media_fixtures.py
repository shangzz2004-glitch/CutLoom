"""Real media fixtures and fault injection; every output belongs to caller's test root."""

import copy
import json
import shutil
import subprocess
from pathlib import Path


def video(
    path,
    *,
    duration=1,
    fps="30",
    width=320,
    height=180,
    bad=False,
    audio=False,
    codec="libx264",
):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-n",
        "-f",
        "lavfi",
        "-i",
        f"color=c=gray:s={width}x{height}:r={fps}:d={duration}",
    ]
    if audio:
        cmd += [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration}",
            "-c:a",
            "aac",
        ]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", codec]
    if codec == "libx264":
        cmd += [
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv444p10le" if bad else "yuv420p",
            "-profile:v",
            "high444" if bad else "high",
            "-g",
            str(max(1, round(float(__import__("fractions").Fraction(fps))))),
        ]
    cmd += [
        "-movflags",
        "+faststart",
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_primaries",
        "bt709",
        "-x264-params",
        "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        str(path),
    ]
    subprocess.run(cmd, check=True)
    return path


def mutation_cases(draft, root, verify, *, final_draft_dir=None):
    """Verify each new assertion directly, not merely overall failure."""
    root = Path(root)
    root.mkdir()
    draft = Path(draft)
    baseline = json.loads((draft / "draft_info.json").read_text())
    results = []
    names = (
        "shared_material_id",
        "one_microsecond",
        "bad_444_10bit",
        "mixed_Timelines",
        "locked",
        "encrypted_sibling",
        "source_out_of_bounds",
    )
    expected = (0, 2, 1, 3, 3, 3, 2)
    for name, index in zip(names, expected):
        case = root / name
        shutil.copytree(draft, case)
        d = copy.deepcopy(baseline)
        mats = d["materials"]["videos"]
        byid = {m["id"]: m for m in mats}
        vis = [s for t in d["tracks"] if t["type"] == "video" for s in t["segments"]]
        s = vis[0]
        if name == "shared_material_id":
            tr = next(t for t in d["tracks"] if t["type"] == "video")
            dup = copy.deepcopy(s)
            dup["id"] = "fault-duplicate"
            tr["segments"].append(dup)
        elif name == "one_microsecond":
            s["source_timerange"]["duration"] += 1
        elif name == "bad_444_10bit":
            video(case / "media/fault_444.mp4", bad=True)
            m = byid[s["material_id"]]
            base = Path(final_draft_dir or draft)
            m["path"] = str(base / "media/fault_444.mp4")
        elif name == "mixed_Timelines":
            (case / "Timelines").mkdir()
        elif name == "locked":
            (case / ".locked").write_text("synthetic stale lock")
        elif name == "encrypted_sibling":
            (case / "draft_content.json").write_bytes(b"ENCRYPTED\x00\xff")
        elif name == "source_out_of_bounds":
            s["source_timerange"]["start"] = byid[s["material_id"]]["duration"]
        for filename in ("draft_info.json", "draft_content.json"):
            if filename == "draft_content.json" and name == "encrypted_sibling":
                continue
            (case / filename).write_text(json.dumps(d, ensure_ascii=False))
        r = verify(case, final_draft_dir=final_draft_dir or draft)
        target = next(
            c
            for c in r["checks"]
            if c["name"]
            == (
                "unique_visual_material_ids",
                "macos_8bit_h264_media",
                "exact_source_target_microseconds",
                "clean_independent_draft",
            )[index]
        )
        assert not target["passed"], name + " escaped targeted assertion"
        results.append(
            {
                "fault": name,
                "assertion": target["name"],
                "rejected": True,
                "errors": target["errors"],
            }
        )
    return results
