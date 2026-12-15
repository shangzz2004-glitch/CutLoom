import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from _support import FIXTURES
from editing_kit.editorial.qa_gates import check_audio_masking, check_plan_pacing_qa
from test_cli import invoke


def timeline(pace):
    return dict(editorial_tone=dict(pacing=pace), output_duration_us=6_000_000,
                sentences=[dict(sentence_id=f"S{i}") for i in range(1, 6)], packaging=[])


def package(layout, start, end):
    return dict(sentence_id="S3", layout=layout, start_us=start, end_us=end, reading_us=1)


def stem(path, rate, channels, windows):
    with wave.open(str(path), "wb") as out:
        out.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        for value, ms in windows:
            # Opposite stereo polarity still carries energy in both channels.
            frame = struct.pack("<h", value)
            if channels == 2:
                frame += struct.pack("<h", -value)
            out.writeframes(frame * (rate * ms // 1000))


class QualityGates(unittest.TestCase):
    def test_sentence_cap_and_breathing(self):
        plan = timeline("tight")
        plan["packaging"] = [package("subtitle", 0, 6_000_000)]
        issue, = check_plan_pacing_qa(plan)["issues"]
        self.assertEqual((issue["start_sentence_id"], issue["end_sentence_id"]), ("S1", "S5"))
        plan["packaging"].append(package("evidence_cutaway", 1, 2))
        self.assertTrue(check_plan_pacing_qa(plan)["ok"])
        plan["packaging"].clear()
        plan["editorial_tone"]["pacing"] = "breathing"
        self.assertTrue(check_plan_pacing_qa(plan, max_static_sec=1)["ok"])
        del plan["editorial_tone"]
        self.assertTrue(check_plan_pacing_qa(plan)["ok"])
        self.assertFalse(check_plan_pacing_qa(plan, max_consecutive_plain_sentences=4)["ok"])

    def test_union_gaps_and_reading(self):
        plan = timeline("balanced")
        plan["output_duration_us"] = 30_000_000
        plan["packaging"] = [package("diagram", a*10**6, b*10**6)
                             for a, b in [(20, 21), (7, 11), (8, 9)]]
        issues = check_plan_pacing_qa(plan)["issues"]
        self.assertEqual([(i["start_us"], i["end_us"]) for i in issues],
                         [(0, 7_000_000), (11_000_000, 20_000_000), (21_000_000, 30_000_000)])
        plan["editorial_tone"]["pacing"] = "breathing"
        plan["packaging"] = [package("subtitle", 10, n) for n in (9, 10, 12)]
        plan["packaging"][-1]["reading_us"] = 3
        self.assertEqual([i["index"] for i in check_plan_pacing_qa(plan)["issues"]], [0, 1, 2])

    def test_audio_windows_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            voice, bg = (Path(tmp) / name for name in ("voice.wav", "bg.wav"))
            stem(voice, 8000, 1, [(0, 200), (8000, 850)])
            stem(bg, 44100, 2, [(16000, 600), (1000, 200), (8000, 250)])
            issues = check_audio_masking(voice, bg)["issues"]
            self.assertEqual([(i["start_sec"], i["end_sec"]) for i in issues], [(.2, .6), (.8, 1.05)])
            self.assertAlmostEqual(issues[0]["max_rel_db"], 6.0206, places=3)
            args = ("qa-check", "--voice", str(voice), "--bg", str(bg), "--json")
            p = invoke(*args, "--plan", str(FIXTURES / "plan-valid.json"))
            self.assertEqual(p.returncode, 1)
            report = json.loads(p.stdout)
            self.assertTrue(report["pacing"]["ok"])
            self.assertEqual(report["issues"], issues)
            stem(bg, 8000, 2, [(1000, 1050)])
            self.assertTrue(check_audio_masking(voice, bg)["ok"])
            p = invoke(*args)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(json.loads(p.stdout)["issues"], [])
