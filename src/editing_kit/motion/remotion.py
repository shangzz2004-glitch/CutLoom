import os
import re
import shutil
from pathlib import Path

from editing_kit.motion.adapters import LocalAdapter


class RemotionAdapter(LocalAdapter):
    name = "remotion"

    version_args = ("help",)

    def version_commands(self):
        return (("versions",), ("--version",), self.version_args)

    def version_detail(self, path, version, args, output):
        scope = "项目 CLI 已就绪" if args == ("versions",) else "全局 CLI 已就绪"
        resolved = Path(path).resolve()
        if args != ("versions",) and (resolved.is_relative_to(Path.cwd() / "node_modules")
                                     or "_npx" in resolved.parts):
            scope = "本地 CLI 已就绪"
        return f"@remotion/cli {version} {scope}，项目渲染时需本地或项目 node_modules 依赖"

    def parse_version(self, output):
        for version, packages in re.findall(
            r"On version:\s*(\S+)(.*?)(?=On version:|\Z)", output, re.S
        ):
            if re.search(r"(?m)^\s*- @remotion/cli\s*$", packages):
                return version
        header = re.fullmatch(
            r"@remotion/cli v?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)",
            next(iter(output.splitlines()), "").strip(),
        )
        return header[1] if header else None

    def project_root(self, source):
        return next(
            (p for p in source.parents if (p / "package.json").is_file()), source.parent
        )

    def commands(self, spec, cli, source, artifact):
        args = [cli, "render", str(source), spec["spec_id"], str(artifact), "--muted"]
        browsers = [
            os.environ.get("REMOTION_BROWSER_EXECUTABLE"),
            shutil.which("chromium"),
            shutil.which("google-chrome"),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        ]
        browser = next(
            (p for p in browsers if p and Path(p).is_file() and os.access(p, os.X_OK)),
            None,
        )
        if not browser:
            raise ValueError(
                "离线渲染需要本地 Chromium，可用 REMOTION_BROWSER_EXECUTABLE 指定"
            )
        args.append("--browser-executable=" + browser)
        if spec.get("requires_alpha", True):
            args.extend(
                [
                    "--codec=prores",
                    "--prores-profile=4444",
                    "--pixel-format=yuva444p10le",
                    "--image-format=png",
                ]
            )
        return [args]
