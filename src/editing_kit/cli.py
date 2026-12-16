"""Offline diagnostics, plan validation and exclusive native draft publication."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .editorial.safe_zones import PLATFORMS
from .editorial.validation import load_json, plan_errors
from .jianying.writer import (
    DirectorApprovalRequired,
    compile_draft,
    install_draft,
    verify_draft,
)
from .media.safety import file_sha256
from .paths import local_path
from .roughcut.core import PROTOCOL
from .motion.router import ADAPTERS
from .templates.studio import DEFAULT_THEME, THEMES

ASSET_HASHES = {
    "asr-model.json": "a94bf5d14508e4f5951cf410a70a35c19b0990e17ccb326ec9009350888132e6",
    "jianying-base-1920x1080.json": "b30e830f46d1385ee3e15abf32c4d164cf41094c1f9e0084562972dbb6d6dba9",
    "jianying-base-1080x1920.json": "1e1bfae60cd266081aa58eed709bb78ceefe0ebd38113995389ca9177bac4a31",
    "jianying-base-talking-head.json": "83d617ede0894abf8781d0014db5132d7effb574a9c638fb1b5e381995a7af3d",
}


def doctor():
    checks = [
        {
            "name": "python",
            "required": True,
            "ok": sys.version_info >= (3, 10),
            "detail": platform.python_version() + " " + sys.executable,
        }
    ]
    engines = {name: adapter.probe() for name, adapter in ADAPTERS.items()}
    for name in ("ffmpeg", "ffprobe", "node", "hyperframes", "remotion", "openfilm"):
        if name in engines:
            row = engines[name]
            checks.append(
                dict(
                    name=name, required=False, ok=row["available"], detail=row["detail"]
                )
            )
            continue
        path = shutil.which(name)
        detail = path or "PATH 中未找到"
        ok = bool(path)
        # Engine discovery is read-only: npx and renderers may install or cache on launch.
        if path and name in ("ffmpeg", "ffprobe", "node"):
            try:
                probe = subprocess.run(
                    [path, "--version" if name == "node" else "-version"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                ok = probe.returncode == 0
                detail += " " + next(
                    iter((probe.stdout or probe.stderr).splitlines()), ""
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                ok, detail = False, str(exc)
        checks.append(
            {
                "name": name,
                "required": name in ("ffmpeg", "ffprobe"),
                "ok": ok,
                "detail": detail,
            }
        )
    for name, expected in ASSET_HASHES.items():
        try:
            digest = file_sha256(PROTOCOL / name)
            ok = digest == expected
            detail = digest if ok else "与原模板 SHA-256 不符，请恢复归档副本。"
        except OSError as exc:
            ok, detail = False, str(exc)
        checks.append({"name": name, "required": True, "ok": ok, "detail": detail})
    return {
        "ok": all(row["ok"] for row in checks if row["required"]),
        "checks": checks,
        "engines": engines,
    }


def _build(args):
    plan = load_json(args.plan)
    if args.profile:
        plan["profile"] = args.profile
    manifest = args.plan.with_suffix(".assets.json")
    assets = load_json(manifest) if manifest.exists() else {}
    if not assets and (errors := plan_errors(plan)):
        raise ValueError("\n".join(errors))
    if not assets and plan.get("mode") == "director":
        raise DirectorApprovalRequired(f"导演确认需要实际资产清单 {manifest.name}")
    if not assets:
        raise ValueError(
            f"资产不足，请提供 {manifest}，在 sources 中按 source_id 绑定本地素材"
        )
    assets["base_dir"] = local_path(
        assets.get("base_dir", "."), manifest.resolve().parent
    )
    final = args.out.parent.resolve() / args.out.name
    with tempfile.TemporaryDirectory(dir=final.parent, prefix=".editing-kit-") as tmp:
        stage = Path(tmp) / "draft"
        compile_draft(plan, assets, "macos-11x", stage, final, policy=args.policy)
        result = (
            verify_draft(stage, args.policy, final)
            if args.dry_run
            else install_draft(stage, final, args.policy)
        )
        result.update(
            dry_run=args.dry_run,
            destination=str(final),
            installed=result["ok"] and not args.dry_run,
        )
        result.pop("draft", None)
        return result


def _framework_command(commands):
    cmd = commands.add_parser("select-framework", help="按内容选择包装框架")
    source = cmd.add_mutually_exclusive_group()
    source.add_argument("--plan", type=Path)
    source.add_argument("--input", type=Path)
    cmd.add_argument("--profile")
    cmd.add_argument("--check-availability", action="store_true")
    cmd.add_argument("--json", action="store_true")
    fields = cmd.add_argument_group("单条包装内容")
    for name in ("content-type", "layout", "level", "density", "emotion", "engine"):
        fields.add_argument("--" + name)
    fields.add_argument("--relation", dest="relation_to_prev")
    fields.add_argument("--anchor-count", type=int)
    fields.add_argument("--editable", action=argparse.BooleanOptionalAction)
    for flag, dest in (("over-person", "over_person"), ("multi-element", "multi_element"),
                       ("has-metrics", "has_data_metrics"), ("non-speech", "non_speech_driven"),
                       ("standalone-fullscreen", "standalone_fullscreen"),
                       ("needs-typography-measure", "needs_typography_measure"),
                       ("measured-native", "measured_native")):
        fields.add_argument("--" + flag, dest=dest, action="store_true", default=None)


def _select_framework(args, parser):
    from .motion.selector import recommend_for_plan, select_framework

    common = {"command", "plan", "input", "json", "profile", "check_availability"}
    content = {k: v for k, v in vars(args).items() if k not in common and v is not None}
    if content and (args.plan or args.input):
        parser.error("文件输入与直接内容参数只能选一种")
    options = dict(profile=args.profile, check_availability=args.check_availability)
    try:
        if args.plan:
            result = recommend_for_plan(load_json(args.plan), **options)
            rows = result["items"]
        else:
            result = select_framework(load_json(args.input) if args.input else content, **options)
            rows = [result]
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(json.dumps({"errors": [str(exc)]}, ensure_ascii=False) if args.json else str(exc))
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if args.plan:
            print(f"共 {len(rows)} 条包装，降级 {result['summary']['fallback_count']} 条")
        for row in rows:
            label = f"包装[{row['index']}] " if args.plan else ""
            print(f"{label}推荐 {row['ideal_engine']}，选用 {row['selected_engine'] or '无可用框架'}")
            if row["recommended_template"]:
                print("图解母版", row["recommended_template"])
            print("；".join(row["reasons"] + row["constraints"] + row["warnings"]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="editing-kit")
    commands = parser.add_subparsers(dest="command", required=True)
    from .jianying.harvest import FILES, harvest_path, query_kb
    harvest = commands.add_parser("harvest", help="收割参考草稿元数据")
    harvest.add_argument("path", type=Path)
    harvest.add_argument("--label")
    harvest.add_argument("--dry-run", action="store_true")
    query = commands.add_parser("kb-query", help="检索剪映元数据")
    query.add_argument("--kind", choices=["all", *FILES], default="all")
    query.add_argument("--q")
    for command in (harvest, query):
        command.add_argument("--kb-dir", type=Path)
        command.add_argument("--json", action="store_true")
    diag = commands.add_parser("doctor", help="检查本机工具与资产指纹")
    plan = commands.add_parser("plan-check", help="校验剪辑方案")
    plan.add_argument("plan", type=Path)
    verify = commands.add_parser("verify", help="验收本地明文草稿")
    verify.add_argument("draft_dir", type=Path)
    verify.add_argument("--final-dir", type=Path)
    verify.add_argument("--require-shot-handles", action="store_true", help="要求草稿带有实拍镜头及可验证的双向余量")
    verify.add_argument(
        "--policy", choices=("legacy", "strict", "profile"), default="strict"
    )
    build = commands.add_parser("build", help="读取方案及同目录的 <方案名>.assets.json")
    build.add_argument("plan", type=Path)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--profile")
    build.add_argument("--policy", choices=("strict", "profile"), default="strict")
    build.add_argument(
        "--dry-run", action="store_true", help="在临时目录实际编译和验收"
    )
    align = commands.add_parser("align-audio", help="按声学包络校准词级稿")
    align.add_argument("--audio", type=Path, required=True)
    align.add_argument("--transcript", type=Path, required=True)
    align.add_argument("--fps", type=float, required=True)
    align.add_argument(
        "--out", type=Path, required=True, help="新的 .json 文件或输出目录"
    )
    preview = commands.add_parser("style-preview", help="绘制离线候选风格板")
    preview.add_argument("candidates", type=Path)
    preview.add_argument("--out", required=True, type=Path)
    preview.add_argument("--frame", type=Path)
    preview.add_argument("--time", default="1.0")
    init = commands.add_parser("profile-init", help="固化选定风格")
    init.add_argument("spec", type=Path)
    init.add_argument("--out-dir", required=True, type=Path)
    init.add_argument("--force", action="store_true")
    init.add_argument("--reference-draft", action="append", type=Path, default=None,
                      help="参考剪映草稿路径，可重复传入以同步收割 6 类元数据")
    init.add_argument("--kb-dir", type=Path, default=None,
                      help="可选，指定元数据知识库目录；默认写入新建 Profile 下的 metadata-kb")
    check = commands.add_parser("profile-check", help="校验 Profile 目录")
    check.add_argument("directory", type=Path)
    qa = commands.add_parser("qa-check", help="检查剪辑节奏与音频遮蔽")
    qa.add_argument("--plan", type=Path)
    qa.add_argument("--voice", type=Path)
    qa.add_argument("--bg", type=Path)
    qa.add_argument("--max-static-sec", type=float)
    qa.add_argument("--max-plain-sentences", type=int)
    qa.add_argument("--max-bg-rel-db", type=float, default=-6.0)
    council = commands.add_parser("council-review", help="逐项裁决创意提案并保存可回放记录")
    council.add_argument("proposals", type=Path, help="含 context 与 proposals 的 JSON")
    council.add_argument("--profile", required=True, help="Profile 标识、目录或 profile.json")
    council.add_argument("--platform", choices=[*PLATFORMS, "bilibili"])
    council.add_argument("--out", type=Path, help="排他写入新的裁决记录 JSON")
    council.add_argument("--json", action="store_true", help="在标准输出显示完整记录")
    catalog = commands.add_parser("template-list", help="查看图解母版与必填参数")
    presets = commands.add_parser("preset-list", help="查看八类句间关系的执行预设")
    resolve = commands.add_parser("resolve-preset", help="按时长和 Profile 解析语义预设")
    resolve.add_argument("relation")
    resolve.add_argument("--profile")
    resolve.add_argument("--duration-us", type=int)
    resolve.add_argument("--prev-heavy-packaging", action="store_true")
    resolve.add_argument("--content", type=Path, help="句子上下文 JSON，可含 words、fps、emotional_low")
    studio = commands.add_parser("template-studio", help="生成离线图解调试页")
    studio.add_argument("template_id")
    studio.add_argument("--profile", required=True)
    studio.add_argument("--out", required=True, type=Path)
    studio.add_argument("--props", type=Path)
    studio.add_argument("--cues", type=Path)
    studio.add_argument("--theme", choices=THEMES, default=DEFAULT_THEME, help="图解美学皮肤")
    regress = commands.add_parser("template-regress", help="检查母版极端文案与词级绑定")
    regress.add_argument("--profile", default="all")
    regress.add_argument("--template", default="all")
    regress.add_argument("--out", type=Path)
    for cmd in (diag, plan, build, verify, align, preview, init, check, qa, catalog, presets, resolve, studio, regress):
        cmd.add_argument("--json", action="store_true")
    for cmd in (qa, verify, studio):
        cmd.add_argument("--platform", choices=[*PLATFORMS, "bilibili"])
    _framework_command(commands)
    args = parser.parse_args(argv)
    if args.command in ("harvest", "kb-query"):
        try:
            if args.command == "harvest":
                result = harvest_path(args.path, args.label, args.kb_dir, args.dry_run)
            else:
                result = query_kb(args.kind, args.q, args.kb_dir)
        except (OSError, ValueError) as exc:
            result = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            for key, value in result.items():
                print(key, json.dumps(value, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if args.command == "select-framework":
        return _select_framework(args, parser)
    if args.command == "council-review":
        from .editorial.creative_council import review_proposals

        try:
            bundle = load_json(args.proposals)
            if not isinstance(bundle, dict) or set(bundle) != {"context", "proposals"}:
                raise ValueError("输入须包含 context 和 proposals 两个字段")
            record = review_proposals(bundle["context"], bundle["proposals"], args.profile, args.platform)
            payload = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False)
            if args.out:
                with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
                    staged = Path(temp) / "record.json"
                    staged.write_text(payload + "\n", encoding="utf-8")
                    os.link(staged, args.out)
            if args.json or not args.out:
                print(payload)
            else:
                print(args.out.resolve(), record["final_decision"]["reason"])
            return 0 if record["final_decision"]["proposal_id"] is not None else 1
        except (ValueError, OSError, TypeError, KeyError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False) if args.json else str(exc), file=sys.stderr)
            return 1
    exit_code = 1
    if args.command == "qa-check":
        import wave
        from .editorial.qa_gates import check_audio_masking, check_plan_pacing_qa

        result = {"pacing": None, "audio_masking": None, "issues": []}
        try:
            if not (args.plan or args.voice or args.bg) or bool(args.voice) != bool(args.bg):
                raise ValueError("请指定 --plan 或同时提供 --voice 与 --bg")
            if args.plan:
                result["pacing"] = check_plan_pacing_qa(
                    load_json(args.plan), max_static_sec=args.max_static_sec,
                    max_consecutive_plain_sentences=args.max_plain_sentences, platform=args.platform,
                    assets_path=args.plan.with_suffix(".assets.json"),
                )
                result["issues"].extend(result["pacing"]["issues"])
            if args.voice:
                result["audio_masking"] = check_audio_masking(args.voice, args.bg, max_bg_rel_db=args.max_bg_rel_db)
                result["issues"].extend(result["audio_masking"]["issues"])
        except (OSError, EOFError, wave.Error, KeyError, ValueError, TypeError, AttributeError) as exc:
            result["issues"].append(dict(code="invalid_input", severity="error", reason=f"请检查质检输入 {exc}"))
        result["ok"] = not result["issues"]
    elif args.command in ("preset-list", "resolve-preset"):
        from .editorial.semantic_presets import list_semantic_presets, resolve_semantic_preset

        try:
            if args.command == "preset-list":
                result = dict(ok=True, presets=list_semantic_presets())
            else:
                result = dict(ok=True, **resolve_semantic_preset(
                    args.relation, profile=args.profile, duration_us=args.duration_us,
                    prev_heavy_packaging=args.prev_heavy_packaging,
                    content=load_json(args.content) if args.content else None))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result = {"ok": False, "errors": [str(exc)]}
    elif args.command == "template-list":
        from .templates import template_list

        result = {"ok": True, "templates": template_list()}
    elif args.command in ("template-studio", "template-regress"):
        from .templates.regression import run_regression
        from .templates.studio import write_studio

        try:
            if args.command == "template-studio":
                result = write_studio(args.template_id, args.profile, args.out, args.props, args.cues,
                                      theme=args.theme, platform=args.platform)
            else:
                result = run_regression(args.profile, args.template, args.out)
        except (OSError, ValueError) as exc:
            result = {"ok": False, "errors": [str(exc)]}
    elif args.command == "doctor":
        result = doctor()
    elif args.command in ("style-preview", "profile-init", "profile-check"):
        from .editorial.style_design import profile_init, profile_check

        try:
            if args.command == "style-preview":
                from .editorial.style_preview import style_preview

                result = style_preview(
                    args.candidates, args.out, args.frame, float(args.time)
                )
            elif args.command == "profile-init":
                result = profile_init(
                    args.spec, args.out_dir, args.force,
                    reference_drafts=args.reference_draft, kb_dir=args.kb_dir,
                )
            else:
                result = profile_check(args.directory)
        except (
            ValueError,
            OSError,
            TypeError,
            KeyError,
            IndexError,
            ImportError,
        ) as exc:
            result = {"ok": False, "errors": [str(exc)]}
    elif args.command == "verify":
        result = verify_draft(args.draft_dir, args.policy, args.final_dir, platform=args.platform,
                              require_shot_handles=args.require_shot_handles)
    elif args.command == "align-audio":
        from .roughcut.acoustic_align import Envelope, align_transcript, read_audio

        try:
            transcript = align_transcript(
                load_json(args.transcript), Envelope(read_audio(args.audio)), args.fps
            )
            out = args.out
            if out.is_dir() or out.suffix.lower() != ".json":
                out.mkdir(exist_ok=True, parents=True)
                out = out / "aligned_transcript.json"
            payload = json.dumps(
                transcript, ensure_ascii=False, indent=2, allow_nan=False
            )
            with out.open("x", encoding="utf-8") as dest:
                dest.write(payload + "\n")
            result = dict(
                ok=True, output=str(out.resolve()), **transcript["acoustic_alignment"]
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result = {"ok": False, "errors": [str(exc)]}
    elif args.command == "build":
        try:
            result = _build(args)
        except DirectorApprovalRequired as exc:
            exit_code = 3
            result = {"ok": False, "errors": [str(exc)]}
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            ImportError,
        ) as exc:
            result = {"ok": False, "errors": [str(exc)]}
    else:
        try:
            errors = plan_errors(load_json(args.plan))
        except (OSError, ValueError, UnicodeError) as exc:
            errors = [f"请检查方案路径、UTF-8 编码及 JSON 语法。{exc}"]
        result = {"ok": not errors, "errors": errors}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "qa-check":
        print("\n".join(issue["reason"] for issue in result["issues"]) or "质检通过")
    elif args.command in ("preset-list", "resolve-preset"):
        if not result["ok"]:
            print("\n".join(result["errors"]))
        elif args.command == "preset-list":
            for row in result["presets"]:
                print(row["relation"], row["preset_id"], row["intent"])
        else:
            print(result["relation"], result["action"], result["template_id"] or "", result["reason"])
    elif args.command == "template-list":
        for row in result["templates"]:
            print(row["template_id"], row["title"], "必填", ", ".join(row["required"]))
    elif args.command in ("template-studio", "template-regress"):
        if not result["ok"]:
            print("\n".join(result["errors"]))
        elif args.command == "template-studio":
            print(result["output"])
        else:
            print(f"{result['passed']}/{result['total']} 通过", result.get("output", ""))
    elif args.command == "doctor":
        for row in result["checks"]:
            label = (
                "通过"
                if row["ok"]
                else ("缺失或异常" if row["required"] else "可选工具未就绪")
            )
            print(f"{row['name']}  {label}  {row['detail']}")
    elif args.command in ("profile-check", "profile-init", "style-preview"):
        print(
            result.get("output")
            or ("Profile 校验通过" if result["ok"] else "\n".join(result["errors"]))
        )
    elif args.command == "align-audio":
        print(result.get("output") or "\n".join(result["errors"]))
    elif args.command in ("build", "verify"):
        success = (
            f"草稿已安装至 {args.out}" if result.get("installed") else "草稿通过验收。"
        )
        print("\n".join(result["errors"]) or success)
    else:
        print("\n".join(result["errors"]) or "剪辑方案通过校验。")
    return 0 if result["ok"] else exit_code


if __name__ == "__main__":
    raise SystemExit(main())
