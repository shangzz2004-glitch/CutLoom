import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import ENV
from editing_kit.jianying.harvest import FILES, harvest_path, kb_stats, query_kb


def draft(name):
    return {"name": name, "tracks": [], "materials": {}, "fps": 30,
            "canvas_config": {"width": 1920, "height": 1080}}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))
    return path


class Harvest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kb = self.root / "library"

    def run_cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "editing_kit.cli", *args,
                               "--kb-dir", self.kb, "--json"], env=ENV, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return json.loads(proc.stdout)

    def rows(self, kind):
        return query_kb(kind, kb_dir=self.kb)["items"][kind]

    def test_plaintext_observations_and_idempotence(self):
        d = draft("参考")
        private = "整段口播不可以留在知识库里"
        style = {"font": {"path": "/private/font.ttf"}, "size": 12, "fill": {"color": [1, 1, 0]}}
        text = {"id": "txt", "alignment": 1, "content": json.dumps({"text": private, "styles": [style]})}
        anim = {"resource_id": "new", "type": "in", "name": "弹入", "duration": 400}
        d["materials"] = {"material_animations": [{"animations": [anim, dict(anim, duration=100)]}],
                          "transitions": [{"effect_id": "fx", "is_overlap": True, "duration": 700}],
                          "lut_effects": [{"resource_id": "lut", "adjust_params": [{"name": "浓度", "value": 0.5}]}],
                          "texts": [text], "speeds": [{"mode": 1, "curve_speed": {"points": [[0, 1]]}}],
                          "audio_fades": [{"fade_in_duration": 300, "fade_out_duration": 200}]}
        points = [{"time_offset": 0, "values": [0]}, {"time_offset": 10, "values": [0.8]}]
        d["tracks"] = [{"type": "audio", "segments": [{"volume": 0.3, "common_keyframes": [
            {"property_type": "KFTypeVolume", "keyframe_list": points}]}]},
            {"type": "text", "segments": [{"material_id": "txt", "clip": {"transform": {"y": -0.5},
                                                                         "scale": {"x": 1.3}}}]}]
        entry = write(self.root / "project/draft_info.json", d)
        original = entry.read_bytes()
        result = harvest_path(entry.parent, "标签", self.kb)
        self.assertEqual(result["stats"], dict(animations=25, transitions=1, effects=1,
                                               text_styles=1, keyframes=2, audio=2, drafts=1))
        self.assertEqual(self.rows("drafts")[0]["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(self.rows("drafts")[0]["status"], "plaintext")
        self.assertEqual(self.run_cli("kb-query", "--q", "弹入")["items"]["animations"][0]["observed_durations_us"], [100, 400])
        self.assertEqual(self.rows("effects")[0]["adjust_params"], {"浓度": [0.5]})
        self.assertEqual(self.rows("transitions")[0]["observed_durations_us"], [700])
        layout = self.rows("text_styles")[0]
        self.assertEqual(layout["length_range"], [len(private)] * 2)
        self.assertEqual(layout["transform_y"], [-0.5, -0.5])
        self.assertEqual(layout["scale_x"], [1.3, 1.3])
        self.assertEqual(layout["styles"][0]["font"]["path"], "font.ttf")
        keyframes, speed = self.rows("keyframes")
        self.assertEqual(keyframes["value_range"], [0, 0.8])
        self.assertEqual(keyframes["endpoint_count_range"], [2, 2])
        self.assertTrue(speed["plaintext_curve_observed"])
        track, fade = self.rows("audio")
        self.assertEqual(track["volume_histogram"], {"0.3": 1})
        self.assertEqual(fade["fade_out_duration_us"], [200])
        snapshot = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.kb.iterdir()}
        self.assertFalse(any(private.encode() in data for data, _ in snapshot.values()))
        again = harvest_path(entry, "新标签", self.kb)
        self.assertEqual(len(again["skipped"]), 1)
        self.assertFalse(any(again["updated"].values()))
        self.assertEqual(snapshot, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.kb.iterdir()})
        self.assertEqual(entry.read_bytes(), original)
        self.assertEqual(list(entry.parent.iterdir()), [entry])

    def test_nested_batch_and_increment(self):
        collection = self.root / "projects"
        top, middle, inner = (draft(s) for s in ("top", "middle", "inner"))
        inner["materials"]["transitions"] = [{"effect_id": "e", "duration": 200}]
        middle["materials"]["drafts"] = [{"draft": inner}]
        top["materials"]["drafts"] = [{"draft": middle}]
        write(collection / "one/draft_content.json", top)
        disk = draft("disk")
        disk["materials"]["effects"] = [{"resource_id": "disk-filter"}]
        write(collection / "one/Timelines/sub/draft_info.json", disk)
        two = write(collection / "two/draft_info.json", draft("two"))
        result = harvest_path(collection, kb_dir=self.kb)
        self.assertEqual(result["added"]["drafts"], 3)
        self.assertEqual(result["added"]["effects"], 1)
        self.assertEqual(sorted(r["status"] for r in self.rows("drafts")), ["nested", "nested", "plaintext"])
        self.assertEqual(self.rows("transitions")[0]["observed_durations_us"], [200])
        extra = draft("extra")
        extra["materials"]["transitions"] = [{"effect_id": "e", "duration": 450}]
        write(two, extra)
        result = harvest_path(two, kb_dir=self.kb)
        self.assertEqual(result["updated"]["transitions"], 1)
        self.assertEqual(self.rows("transitions")[0]["sources"], ["extra", "top"])

    def test_encrypted_meta_and_meta_only(self):
        project = self.root / "locked"
        meta = {"draft_name": "加密案例", "tm_duration": 900, "draft_materials": [
            {"type": 0, "value": [{"file_Path": "/private/片段.mp4", "metetype": "video"}]}]}
        write(project / "draft_meta_info.json", meta)
        (project / "draft_info.json").write_bytes(b"\xffencrypted")
        write(project / "Timelines/ignored/draft_info.json", draft("ignored"))
        result = harvest_path(project, kb_dir=self.kb)
        row, = result["encrypted"]
        self.assertEqual(row["status"], "encrypted_meta_only")
        self.assertEqual(row["draft_name"], meta["draft_name"])
        self.assertEqual(row["meta_summary"]["duration_us"], 900)
        self.assertEqual(row["meta_summary"]["materials"], [{"name": "片段.mp4", "type": "video"}])
        self.assertEqual(sum(result["added"].values()), 1)
        meta_path = write(self.root / "only/draft_meta_info.json", meta)
        self.assertEqual(harvest_path(meta_path.parent, kb_dir=self.kb)["encrypted"][0]["status"], "encrypted_meta_only")

    def test_dry_run_single_json_and_search(self):
        path = write(self.root / "reference.json", draft("独立文件"))
        self.assertEqual(self.run_cli("harvest", path, "--dry-run")["added"]["drafts"], 1)
        self.assertFalse(self.kb.exists())
        self.assertEqual(kb_stats(self.kb)["animations"], 24)
        self.assertEqual(len(self.run_cli("kb-query", "--kind", "animations", "--q", "fade_in")["items"]["animations"]), 1)
        self.assertFalse(self.kb.exists())
        self.run_cli("harvest", path, "--label", "参考标签")
        self.assertEqual(len(self.run_cli("kb-query", "--q", "参考标签")["items"]["drafts"]), 1)
        self.assertEqual({p.name for p in self.kb.iterdir()}, set(FILES.values()))

    def test_shared_adjustment_resource_preserves_types_and_values(self):
        d = draft("adjustments")
        d["materials"]["effects"] = [
            {"resource_id": "adjust", "type": kind, "value": value}
            for kind, value in [("contrast", .1), ("brightness", .2), ("contrast", .3)]]
        harvest_path(write(self.root / "settings.json", d), kb_dir=self.kb)
        self.assertEqual({row["type"]: row["observed_values"] for row in self.rows("effects")},
                         {"contrast": [.1, .3], "brightness": [.2]})

    def test_sparse_curve_boundaries(self):
        for index, (times, gains, fps, prop, keep) in enumerate([
            (range(0, 7_000_000, 1_000_000), [1]*7, 30, "scale", False),
            ([0, 500000, 1000000, 1500000], [1]*4, 3, "scale", False),
            ([0, 2000000, 2500000, 3000000, 3499999], [1]*5, 30, "scale", False),
            (range(0, 3000000, 1000000), [.2, .28, .36], 30, "KFTypeVolume", False),
            (range(0, 4000000, 1000000), [.2, .28, .28, .36], 30, "KFTypeVolume", True),
            (range(0, 3000000, 500000), [1]*6, 30, "scale", True),
        ]):
            with self.subTest(index=index):
                d = draft(str(index))
                d["fps"] = fps
                points = [{"time_offset": t, "values": [v]} for t, v in zip(times, gains)]
                channel = {"property_type": prop, "keyframe_list": points}
                d["tracks"] = [{"segments": [{"common_keyframes": [channel]}]}]
                entry = write(self.root / "case.json", d)
                kb = self.kb / str(index)
                result = harvest_path(entry, kb_dir=kb)
                self.assertEqual(result["added"]["keyframes"], int(keep))
                if keep:
                    row, = query_kb("keyframes", kb_dir=kb)["items"]["keyframes"]
                    self.assertEqual(row["example"]["keyframe_list"], points)

    def test_encrypted_project_discovers_incremental_plaintext_subdrafts(self):
        entry = write(self.root / "project/draft_info.json", {})
        entry.write_bytes(b"encrypted")
        harvest_path(entry, kb_dir=self.kb)
        folder = entry.parent / "subdraft"
        child, inner = draft("child"), draft("inner")
        inner["materials"]["transitions"] = [{"resource_id": "nested"}]
        child["materials"]["drafts"] = [{"draft": inner}]
        write(folder / "one/draft_content.json", child)
        write(folder / "bad/draft_content.json", {}).write_bytes(b"encrypted")
        result = harvest_path(entry.parent, "reference", self.kb)
        self.assertEqual(result["subdrafts_harvested"], 1)
        self.assertEqual(result["added"]["drafts"], 1)
        self.assertEqual(self.rows("transitions")[0]["sources"], ["reference"])
        self.assertEqual(harvest_path(entry.parent, kb_dir=self.kb)["subdrafts_harvested"], 0)
        self.assertEqual(entry.read_bytes(), b"encrypted")

    def test_read_only_input(self):
        entry = write(self.root / "input/draft_info.json", draft("输入"))
        with self.assertRaises(ValueError):
            harvest_path(entry.parent, kb_dir=entry.parent / "kb")
        self.assertEqual(list(entry.parent.iterdir()), [entry])
