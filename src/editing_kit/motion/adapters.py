"""Local CLI bridge. Probe only executes an already installed version command."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..editorial.validation import load_json
from ..media.safety import rename_exclusive
from ..paths import local_path
from .alpha_verify import verify_alpha
from .contracts import ProbeResult, render_result, spec_errors


def executable(name):
    command = shutil.which(name)
    if command:
        return command
    local = Path.cwd() / "node_modules" / ".bin" / name
    candidates = [local]
    cache = Path(os.environ.get("npm_config_cache", Path.home() / ".npm"))
    candidates.extend(sorted(cache.glob(f"_npx/*/node_modules/.bin/{name}")))
    return next(
        (str(p.resolve()) for p in candidates if p.is_file() and os.access(p, os.X_OK)),
        None,
    )


class LocalAdapter:
    name: str
    version_args = ("--version",)

    def parse_version(self, output):
        match = re.search(
            r"(?m)^\s*(?:(?:openfilm|hyperframes)\s+)?v?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)\s*$",
            output,
            re.I,
        )
        return match[1] if match else None

    def version_commands(self):
        return (self.version_args,)

    def version_detail(self, path, version, args, output):
        return output[:400]

    def probe(self) -> ProbeResult:
        path = executable(self.name)
        version = None
        detail = "在 PATH、项目和本地 npm 缓存中未找到 CLI"
        if path:
            for args in self.version_commands():
                try:
                    run = subprocess.run(
                        [path, *args], capture_output=True, text=True, timeout=10,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    detail = str(exc)
                    continue
                output = (run.stdout + "\n" + run.stderr).strip()
                detail = output[:400] or f"版本探测退出码 {run.returncode}"
                if run.returncode == 0:
                    version = self.parse_version(output)
                    if version:
                        detail = self.version_detail(path, version, args, output)
                        break
        return ProbeResult(
            engine=self.name,
            available=version is not None,
            version=version,
            path=path,
            detail=detail,
        )

    def validate(self, spec):
        errors = spec_errors(spec, self.name)
        if not errors and not Path(spec["source_path"]).is_file():
            errors.append("source_path 须引用本地工程入口文件")
        return errors

    def project_root(self, source):
        return source.parent

    def commands(self, spec, cli, source, artifact):
        raise NotImplementedError

    def render(self, spec, out_dir):
        errors = self.validate(spec)
        if errors:
            raise ValueError("\n".join(errors))
        probe = self.probe()
        if not probe["available"]:
            raise ValueError(f"unresolved：{self.name} {probe['detail']}")
        out = Path(out_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        source = Path(spec["source_path"]).resolve(strict=True)
        suffix = ".mov" if spec.get("requires_alpha", True) else ".mp4"
        final = out / ("motion" + suffix)
        if final.exists():
            raise FileExistsError(final)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            artifact = Path(tmp) / final.name
            # Some CLIs create a project cache beside the entry. Render a private copy.
            project = Path(tmp) / "project"
            root = self.project_root(source)
            if root == out:
                raise ValueError("输出目录须与源码工程根目录分开")

            def ignore(directory, names):
                return [
                    name
                    for name in names
                    if Path(directory) / name == out
                    or name == ".git"
                    or (Path(directory).name == ".film" and name == "cache")
                ]

            shutil.copytree(root, project, ignore=ignore)
            entry = project / source.relative_to(root)
            for args in self.commands(spec, probe["path"], entry, artifact):
                run = subprocess.run(args, cwd=project, capture_output=True, text=True)
                if run.returncode:
                    raise ValueError(
                        f"{self.name} 退出码 {run.returncode}：{run.stderr[-1500:]}"
                    )
            inspection = verify_alpha(artifact, spec)
            result = render_result(spec, final, probe["version"], inspection)
            rename_exclusive(artifact, final)
        return result


class NativeAdapter:
    name = "native"

    def probe(self):
        from ..roughcut.core import PROTOCOL

        entry = PROTOCOL / "jianying-base-1920x1080.json"
        try:
            template = load_json(entry)
            version = str(template["version"])
            ready = isinstance(template["tracks"], list) and isinstance(
                template["materials"], dict
            )
        except (OSError, KeyError, ValueError, TypeError):
            version, ready = None, False
        return ProbeResult(
            engine=self.name,
            available=ready,
            version=version,
            path=str(entry),
            detail="剪映原生草稿协议版本",
        )

    def validate(self, spec):
        errors = spec_errors(spec, self.name)
        if not errors and spec.get("requires_alpha", False):
            errors.append("native 输出可编辑草稿；像素透明渲染件需要外部适配器")
        if not errors and not Path(spec["source_path"]).is_file():
            errors.append("source_path 须引用 EditPlan 文件")
        return errors

    def render(self, spec, out_dir):
        from ..jianying.writer import compile_draft, install_draft, verify_draft

        errors = self.validate(spec)
        if errors:
            raise ValueError("\n".join(errors))
        source = Path(spec["source_path"]).resolve(strict=True)
        plan = load_json(source)
        assets = load_json(source.with_suffix(".assets.json"))
        assets["base_dir"] = str(local_path(assets.get("base_dir", "."), source.parent))
        if (spec["fps"], spec["canvas"]) != (plan["fps"], plan["canvas"]):
            raise ValueError("原生方案画布或帧率不匹配")
        out = Path(out_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        final = out / "draft"
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            stage = Path(tmp) / "stage"
            compile_draft(plan, assets, "macos-11x", stage, final)
            report = verify_draft(stage, "strict", final)
            if not report["ok"]:
                raise ValueError("\n".join(report["errors"]))
            draft = load_json(stage / "draft_info.json")
            active = {
                s["material_id"]
                for t in draft["tracks"]
                if t["type"] == "text" and not t["attribute"]
                for s in t["segments"]
                if s["visible"]
            }
            texts = [
                json.loads(m["content"])["text"]
                for m in draft["materials"]["texts"]
                if m["id"] in active
            ]
            for slot in spec["text_slots"]:
                if slot["text"] not in texts:
                    raise ValueError("草稿缺少声明的原生文字槽")
                texts.remove(slot["text"])
            boundary = dict(first_frame_ok=True, last_frame_ok=True)
            result = render_result(
                spec,
                final,
                self.probe()["version"],
                dict(
                    actual_frames=round(draft["duration"] * draft["fps"] / 1e6),
                    alpha_check=dict(
                        required=False,
                        light_background="not_applicable",
                        dark_background="not_applicable",
                    ),
                    boundary_check=boundary,
                    **boundary,
                ),
            )
            install_draft(stage, final)
        return result
