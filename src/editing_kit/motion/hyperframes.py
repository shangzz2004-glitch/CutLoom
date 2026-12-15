from fractions import Fraction

from editing_kit.motion.adapters import LocalAdapter


class HyperFramesAdapter(LocalAdapter):
    name = "hyperframes"

    def commands(self, spec, cli, source, artifact):
        return [
            [
                cli,
                "render",
                str(source.parent),
                "--composition",
                source.name,
                "--output",
                str(artifact),
                "--fps",
                str(Fraction(str(spec["fps"]))),
                "--format",
                artifact.suffix[1:],
            ]
        ]
