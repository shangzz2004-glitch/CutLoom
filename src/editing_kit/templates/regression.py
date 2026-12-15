"""Exercise the real compiler for each profile, template and copy fixture, without a browser."""

import html
import json
from html.parser import HTMLParser
from pathlib import Path

from ..motion.contracts import contract_errors
from .cases import CASES, stress_props
from .layout import build_plan, template_list
from .studio import publish_files, read_profile, studio_html

PROFILES = ("talking-head-vertical", "editorial-landscape", "commercial-montage")


class FilmCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.script = None
        self.payload = ""
        self.program = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.script = attrs.get("id", "program")
        if "src" in attrs or (tag == "link" and "href" in attrs):
            raise ValueError("film.html 请内联脚本、样式与素材。")

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = None

    def handle_data(self, data):
        if self.script == "plans":
            self.payload += data
        elif self.script == "program":
            self.program += data


def verify_page(page, plan, words):
    check = FilmCheck()
    check.feed(page)
    check.close()
    if "window.film =" not in check.program:
        raise ValueError("film.html 缺少 window.film。")
    actual = json.loads(check.payload)["initial"]
    if actual["text_slots"] != plan["text_slots"]:
        raise ValueError("film.html 的文字槽与母版不符。")
    spec = {
        key: actual[key]
        for key in (
            "canvas",
            "fps",
            "frame_count",
            "template_id",
            "template_props",
            "word_cues",
            "motion_tokens",
            "text_slots",
        )
    }
    errors = contract_errors(
        dict(spec, spec_id="regression", source_path="film.html", engine="openfilm"),
        "MotionSpec",
    )
    if errors:
        raise ValueError("\n".join(errors))
    safe = actual["safe_area"]

    def inside(x, y):
        return (
            safe["x"] <= x <= safe["x"] + safe["w"]
            and safe["y"] <= y <= safe["y"] + safe["h"]
        )

    for e, word in zip(actual["elements"], words, strict=True):
        element = e["id"]
        if (
            actual["timing"][element]["appear_frame"]
            != word["start_us"] * actual["fps"] // 1_000_000
        ):
            raise ValueError(f"{element} 入场帧与测试词不符。")
        points = list(e.get("arrow", [])) + e.get("leader", [])
        points += e.get("timeline_connector", []) + e.get("chapter_bar", [])
        for axis in e.get("axis_lines", []):
            points.extend(axis)
        if "milestone_dot" in e:
            x, y = e["milestone_dot"]
            r = 9 if e["last_node"] else 6
            points += [(x - r, y - r), (x + r, y + r)]
        if "structure" in e:
            x, y, r = e["structure"]
            points += [(x - r, y - r), (x + r, y + r)]
        if "text" in e:
            points += [(e["x"], e["y"]), (e["x"] + e["w"], e["y"] + e["h"])]
            if (
                "".join(e["lines"]) != e["text"]
                or len(e["lines"]) * e["size"] * 1.32 > e["h"] - 2 * e["pad"]
            ):
                raise ValueError(f"{element} 文字不完整或超出卡片。")
        if not all(inside(x, y) for x, y in points):
            raise ValueError(f"{element} 超出安全区。")


def run_regression(profile="all", template="all", out=None):
    ids = [r["template_id"] for r in template_list()]
    if template != "all" and template not in ids:
        raise ValueError(f"$.template 未知母版 {template}。")
    rows, files = [], {}
    for identifier in PROFILES if profile == "all" else [profile]:
        account = read_profile(identifier)
        for kind in ids if template == "all" else [template]:
            for case in CASES:
                row = {"profile": account["profile_id"], "template": kind, "case": case}
                try:
                    props = stress_props(kind, case)
                    plan = build_plan(kind, props, account)
                    ids_in_order = plan["element_ids"]
                    words = [
                        {
                            "word": "检查",
                            "start_us": i * 400000,
                            "end_us": i * 400000 + 120000,
                        }
                        for i in range(len(ids_in_order))
                    ]
                    bindings = [
                        {"element_id": k, "anchor_word": "检查", "occurrence": i + 1}
                        if i % 2
                        else {"element_id": k, "word_index": i}
                        for i, k in enumerate(ids_in_order)
                    ]
                    cues = {
                        "fps": 25,
                        "words": words,
                        "bindings": bindings,
                        "clip_start_us": 0,
                        "clip_end_us": words[-1]["end_us"] + 4_000_000,
                    }
                    page = studio_html(kind, props, account, cues)
                    verify_page(page, plan, words)
                    row["ok"] = True
                    if out is not None:
                        file = f"{len(rows) + 1:02d}-{kind}-{case}.html"
                        files[file] = page
                        row["film"] = file
                except (ValueError, KeyError, TypeError) as exc:
                    row.update(ok=False, error=str(exc))
                rows.append(row)
    errors = [
        f"{r['profile']} / {r['template']} / {r['case']} — {r['error']}"
        for r in rows
        if not r["ok"]
    ]
    result = {
        "ok": not errors,
        "total": len(rows),
        "passed": len(rows) - len(errors),
        "errors": errors,
        "cases": rows,
    }
    if out is not None:
        out = Path(out)
        files["regression-report.json"] = (
            json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        )
        items = []
        for r in rows:
            label = html.escape(f"{r['profile']} · {r['template']} · {r['case']}")
            detail = (
                f'<a href="{r["film"]}">通过 · {label}</a>'
                if r["ok"]
                else f"{label} · {html.escape(r['error'])}"
            )
            items.append(f"<li>{detail}</li>")
        files["index.html"] = (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>母版回归</title>'
            f"<h1>母版回归 · {result['passed']}/{len(rows)} 通过</h1><ul>"
            + "".join(items)
            + "</ul></html>"
        )
        publish_files(out, files)
        result["output"] = str((out / "index.html").resolve())
    return result
