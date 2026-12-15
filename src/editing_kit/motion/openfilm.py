from editing_kit.motion.adapters import LocalAdapter


class OpenFilmAdapter(LocalAdapter):
    name = "openfilm"

    def validate(self, spec):
        from pathlib import Path

        errors = super().validate(spec)
        if not errors and Path(spec["source_path"]).name != "film.html":
            errors.append("OpenFilm 工程入口须为 film.html")
        return errors

    def commands(self, spec, cli, source, artifact):
        render = [cli, "render", "--out", str(artifact), "--fps", str(spec["fps"])]
        if spec.get("requires_alpha", True):
            render.append("--alpha")
        last_time = (spec["frame_count"] - 1) / spec["fps"]
        return [[cli, "look", str(source), "0", str(last_time)], render]
