import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from _media_fixtures import video
from _support import ROOT
from test_jianying_writer_verify import fixture
from editing_kit.editorial.qa_gates import check_plan_pacing_qa
from editing_kit.jianying import compile_draft, make_bg_fade_out_keyframes, verify_draft
from editing_kit.jianying.native import make_media_segment
from editing_kit.jianying.verify import _has_opening_hook
from editing_kit.jianying.keyframes import make_slow_camera_drift_keyframes
from editing_kit.media.person_matting import BG_TRACK, FG_TRACK, verify_alpha_video


def alpha_movie(path, mask):
    source = f"nullsrc=s=160x90:r=25:d=1,format=yuva444p,geq=lum=100:cb=128:cr=128:a='{mask}'"
    subprocess.run(['ffmpeg', '-v', 'error', '-n', '-f', 'lavfi', '-i', source, '-an',
                    '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le',
                    '-bsf:v', 'prores_metadata=color_primaries=bt709:color_trc=bt709:colorspace=bt709',
                    '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', path],
                   check=True)


from editing_kit.media import visual_timeline as vt
from editing_kit.jianying.verify import _state


class VisualTimelineCases(unittest.TestCase):
    def test_frame_aligned_handoffs_and_staircase(self):
        def shot(a, b, material):
            return dict(material_id=material, target_timerange=dict(start=a, duration=b-a))
        def layer(name, *segments):
            return dict(type="video", name=name, segments=list(segments))
        a, cut, end = 1_000_000, 3_000_000, 6_000_000
        first, second = shot(a, cut, "stock"), shot(cut, end, "plate")
        main = layer("main", shot(0, cut, "speaker"), shot(cut, end, "speaker"))
        main["segments"][1]["clip"] = dict(transform=dict(x=.2))
        atmosphere = layer(vt.ATM, shot(0, cut, "lower"), shot(cut, end, "left"))
        overlay = layer(vt.OVERLAY, first, second)
        draft = dict(fps=25, tracks=[main, atmosphere, overlay], materials={})
        def reports():
            layers = vt.coverage_tracks(draft["tracks"], main)
            return vt.no_staircase_tracks(layers), vt.no_handoff_flash_gap(draft, layers, main, _state)
        self.assertEqual(reports(), ([], []))
        overlay["segments"].pop()
        html = layer("HTML青绿宣墨 · 代码解说底片（纯图无字）", second)
        draft["tracks"].append(html)
        staircase, gaps = reports()
        self.assertIn(html["name"], staircase[0])
        self.assertIn(vt.OVERLAY, staircase[0])
        self.assertEqual(gaps, [])
        draft["tracks"].pop()
        overlay["segments"].append(second)
        for delta in (1, 200_000, 799_999, 800_000):
            first["target_timerange"]["duration"] = cut-a-delta
            errors = reports()[1]
            self.assertEqual(bool(errors), delta < 800_000)
            if delta == 200_000:
                self.assertIn("200ms（5.00 帧）", " ".join(errors))
                self.assertIn("与切点", " ".join(errors))
        first["target_timerange"]["duration"] = cut-a
        atmosphere["segments"][0]["target_timerange"]["duration"] -= 200_000
        self.assertIn(vt.ATM, " ".join(reports()[1]))

    def handoff_issues(self, spans, cuts):
        def shot(a, b, x=0):
            return dict(target_timerange=dict(start=a, duration=b-a), clip=dict(transform=dict(x=x)))
        times = [0, *cuts, 6_000_000]
        main = dict(type="video", segments=[shot(a, b, i*.1)
                    for i, (a, b) in enumerate(zip(times, times[1:]))])
        overlay = dict(type="video", name=vt.OVERLAY, segments=[shot(a, b) for a, b in spans])
        draft = dict(fps=25, tracks=[main, overlay], materials={})
        return vt.no_handoff_flash_gap(draft, [overlay], main, _state)

    def test_opaque_handoff_hides_camera_cuts(self):
        for cut, boundary in [(1_800_000, 2_000_000), (800_000, 1_000_000)]:
            with self.subTest(boundary=boundary):
                self.assertEqual(self.handoff_issues([(0, boundary), (boundary, 4_000_000)],
                                                     [cut, boundary]), [])

    def test_exposed_cuts_on_both_sides_of_overlay(self):
        issues = self.handoff_issues([(2_000_000, 4_000_000)], [1_800_000, 4_200_000])
        self.assertEqual(len(issues), 2)
        for issue, interval in zip(issues, ["1.800000s ↔ 2.000000s", "4.000000s ↔ 4.200000s"]):
            self.assertIn(interval, issue)
            self.assertIn("200ms（5.00 帧）", issue)

    def test_opening_counts_displayed_beats_and_empty_windows(self):
        def cue(a, b, **kw):
            return dict(target_timerange=dict(start=round(a*1e6), duration=round((b-a)*1e6)), **kw)
        main = dict(type="video", name="main", segments=[cue(0,60)])
        flower = dict(type="text", name="flower|破题", segments=[cue(0,5.4)])
        pair = dict(type="text", name="flower_mid|中景背后主标", segments=[cue(0,5.4)])
        overlay = dict(type="video", name=vt.OVERLAY, segments=[cue(55.6,60)])
        draft = dict(duration=60_000_000, fps=25, tracks=[main, flower, pair, overlay])
        def issues():
            return vt.opening_density(draft["duration"], vt.visible_packaging(draft, [overlay], main, _state))
        self.assertEqual([r[0] for r in issues()], ["opening_15s_beats", "opening_45s_gap"])
        self.assertEqual(issues()[1][1:3], (5_400_000, 45_000_000))
        overlay["segments"].append(cue(10,23, clip=dict(alpha=0)))
        self.assertEqual(len(issues()), 2)
        overlay["segments"][-1]["clip"]["alpha"] = 1
        self.assertEqual(issues(), [])
        overlay["segments"][-1]["target_timerange"]["duration"] -= 40_000
        self.assertEqual([r[0] for r in issues()], ["opening_45s_gap"])


class Opening(unittest.TestCase):
    def test_strict_long_opening_and_pacing_plan(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            video(root/'long.mp4', duration=59, fps='25')
            assets['sources']['s0']['path'] = 'long.mp4'
            plan['decisions'][0]['end_us'] = 59_000_000
            assets['audio'][0]['end_us'] = 2_000_000
            plan['output_duration_us'] = 60_000_000
            stage, final = root/'stage', root/'final'
            compile_draft(plan, assets, 'macos-11x', stage, final)
            draft = json.loads((stage/'draft_info.json').read_text())
            for seg in draft['tracks'][0]['segments']:
                seg['common_keyframes'] = []
            flowers = [t['segments'][0] for t in draft['tracks'] if t['name'].startswith('flower|')]
            def check():
                for name in ('draft_info.json','draft_content.json'):
                    (stage/name).write_text(json.dumps(draft))
                return verify_draft(stage, 'strict', final)
            failures = {c['name'] for c in check()['checks'] if not c['passed']}
            self.assertEqual(failures, {'opening_15s_beats','opening_45s_gap'})
            flowers[-1]['target_timerange'].update(start=10_000_000,duration=13_000_000)
            report = check()
            self.assertTrue(report['ok'], report['errors'])
        plan = dict(profile='editorial-landscape', editorial_tone=dict(pacing='breathing'),
                    output_duration_us=60_000_000,sentences=[],packaging=[
                        dict(layout='flower_mid',start_us=0,end_us=5_400_000)])
        self.assertEqual([r['code'] for r in check_plan_pacing_qa(plan)['issues']],
                         ['opening_15s_beats','opening_45s_gap'])
        plan['packaging'].append(dict(layout='破题横幅',start_us=10_000_000,end_us=23_000_000))
        self.assertTrue(check_plan_pacing_qa(plan)['ok'])

    def test_two_or_three_opacity_points(self):
        for mid, expected in [(None, [0,6000000]), (.55, [0,3320000,6000000])]:
            channel, = make_bg_fade_out_keyframes(duration_us=6000000, mid_alpha=mid)
            self.assertEqual(channel['property_type'], 'KFTypeGlobalAlpha')
            self.assertEqual([k['time_offset'] for k in channel['keyframe_list']], expected)
        for kwargs in ({'end_alpha':1}, {'mid_alpha':-.1}, {'mid_ratio':1}, {'fps':0}):
            with self.assertRaises(ValueError):
                make_bg_fade_out_keyframes(6, **kwargs)

    def test_opening_boundary_in_breathing_mode(self):
        plan = dict(editorial_tone=dict(pacing='breathing'), output_duration_us=15000000,
                    sentences=[], packaging=[])
        package = dict(layout='subtitle',start_us=0,end_us=15000000)
        plan['packaging'].append(package)
        self.assertEqual(check_plan_pacing_qa(plan)['issues'][0]['code'],'opening_hook')
        package.update(layout='broll_bg', start_us=10000000)
        self.assertFalse(check_plan_pacing_qa(plan)['ok'])
        package.update(start_us=9000000)
        self.assertTrue(check_plan_pacing_qa(plan)['ok'])
        plan.update(output_duration_us=6000000,packaging=[])
        self.assertTrue(check_plan_pacing_qa(plan)['ok'])


    def test_only_displayed_opening_frames_count(self):
        base = make_media_segment('speaker',0,15,0,15,fps=25)
        main = dict(type='video', name='主画面', segments=[base])
        shot = make_media_segment('overlay',9.96,10,0,.04,fps=25)
        layer = dict(segments=[shot])
        for kind,name in [('text','flower|题目'),('video','broll_video|空镜画面'),
                          ('video',BG_TRACK),('video','motion|diagram'),
                          ('video','HTML青绿宣墨 · 代码解说底片（纯图无字）')]:
            with self.subTest(name=name):
                layer.update(type=kind,name=name)
                self.assertTrue(_has_opening_hook([main,layer],main,25))
        for layer in (dict(layer,attribute=1),dict(layer,segments=[dict(shot,visible=False)]),
                      dict(layer,segments=[dict(shot,clip={'alpha':0})]),
                      dict(layer,segments=[dict(shot,target_timerange={'start':9990000,'duration':40000})]),
                      dict(layer,type='text',name='broll|空镜素材标注')):
            self.assertFalse(_has_opening_hook([main,layer],main,25))
        base['target_timerange']['duration'] = 5_000_000
        closer = make_media_segment('speaker',5,15,0,10,fps=25)
        main['segments'].append(closer)
        self.assertFalse(_has_opening_hook([main],main,25))
        closer['clip']['scale'] = dict(x=1.2,y=1.2)
        self.assertTrue(_has_opening_hook([main],main,25))

    def test_strict_draft_blocks_plain_fifteen_second_opening(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan, assets = fixture(root)
            video(root/'long.mp4', duration=14, fps='25')
            assets['sources']['s0']['path'] = 'long.mp4'
            plan['decisions'][0]['end_us'] = 14_000_000
            assets['audio'][0]['end_us'] = 2_000_000
            plan['output_duration_us'] = 15_000_000
            stage, final = root/'stage', root/'final'
            compile_draft(plan, assets, 'macos-11x', stage, final)
            draft = json.loads((stage/'draft_info.json').read_text())
            main = draft['tracks'][0]
            for seg in main['segments']:
                seg['common_keyframes'] = []

            def check(mode):
                for name in ('draft_info.json','draft_content.json'):
                    (stage/name).write_text(json.dumps(draft))
                return verify_draft(stage, mode, final)

            flowers = [t for t in draft['tracks'] if t['name'].startswith('flower|')]
            self.assertTrue(flowers)
            self.assertTrue(check('strict')['ok'])
            for track in flowers:
                for seg in track['segments']:
                    seg['target_timerange']['start'] = 10_000_000
            for mode in ('strict','profile'):
                with self.subTest(mode=mode):
                    report = check(mode)
                    self.assertFalse(report['ok'])
                    self.assertIn('前 10 秒', str(report['errors']))
            self.assertTrue(check('legacy')['ok'])
            # Motion starting at the first frame counts, even with the flowers at 10s.
            main['segments'][0]['common_keyframes'] = make_slow_camera_drift_keyframes(14)
            self.assertTrue(check('strict')['ok'])


class TransparentMedia(unittest.TestCase):
    def test_flat_alpha_rate_duration_and_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'good.mov'
            alpha_movie(path, 'if(lt(X,W/2),255,0)')
            report = verify_alpha_video(path,fps=25,duration_us=1000000)
            self.assertEqual(report['frames'],25)
            for args in [dict(fps=30),dict(duration_us=960000)]:
                with self.assertRaises(ValueError):
                    verify_alpha_video(path,**args)
            for alpha in ('0','255'):
                flat = root/(alpha+'.mov')
                alpha_movie(flat,alpha)
                with self.assertRaisesRegex(ValueError,'透明背景或不透明人物'):
                    verify_alpha_video(flat)
            sound = root/'sound.mov'
            subprocess.run(['ffmpeg','-v','error','-i',path,'-f','lavfi','-i','anullsrc',
                            '-t','1','-c:v','copy','-c:a','pcm_s16le',sound],check=True)
            with self.assertRaisesRegex(ValueError,'无音轨'):
                verify_alpha_video(sound)

    def test_native_track_exception_and_order(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            plan,assets = fixture(root)
            stage,final = root/'stage',root/'final'
            compile_draft(plan,assets,'macos-11x',stage,final)
            data = json.loads((stage/'draft_info.json').read_text())
            bg = stage/'behind.mp4'
            video(bg,fps='25')
            alpha_movie(stage/'person.mov','if(lt(X,W/2),255,0)')
            for index,name,path,w,h in [(1,BG_TRACK,bg,320,180),(2,FG_TRACK,stage/'person.mov',160,90)]:
                mid = 'sandwich-material-'+str(index)
                m = dict(id=mid,type='video',duration=1000000,width=w,height=h,path=str(final/path.name))
                data['materials']['videos'].append(m)
                seg = make_media_segment(mid,0,1,0,1,fps=25,render_index=index)
                if index == 1:
                    seg['common_keyframes']=make_bg_fade_out_keyframes(1)
                data['tracks'].insert(index,dict(type='video',id='track-'+str(index),name=name,segments=[seg]))

            def report(draft):
                for name in ('draft_info.json','draft_content.json'):
                    (stage/name).write_text(json.dumps(draft))
                return verify_draft(stage,'strict',final)

            good = report(data)
            self.assertTrue(good['ok'],good['errors'])
            # Both the strict and profile entry points reject disjoint full-screen lanes.
            split = copy.deepcopy(data)
            stock = copy.deepcopy(split['tracks'][1])
            stock['name'], stock['id'] = 'broll_video|空镜画面', 'stock-track'
            shot = stock['segments'][0]
            shot.update(id='stock-segment', target_timerange=dict(start=1_000_000, duration=1_000_000))
            split['tracks'].insert(2, stock)
            for mode in ('strict', 'profile'):
                for name in ('draft_info.json','draft_content.json'):
                    (stage/name).write_text(json.dumps(split))
                check = verify_draft(stage,mode,final)
                self.assertFalse(check['ok'])
                self.assertIn('阶梯式轨道结构', str(check['errors']))
            shot['target_timerange']['start'] += 200_000
            gap = report(split)
            self.assertIn('200ms（5.00 帧）', str(gap['errors']))

            # The same physical foreground can occlude an editable title on the unified track.
            flat = copy.deepcopy(data)
            flat['tracks'][1]['name'] = vt.OVERLAY
            title = next(t for t in flat['tracks'] if t['name'].startswith('flower|'))
            flat['tracks'].remove(title)
            flat['tracks'].insert(2, title)
            title['name'] = 'flower_mid|中景背后主标'
            seg = title['segments'][0]
            seg['target_timerange']['start'] = 0
            seg['render_index'] = 2
            flat['tracks'][3]['segments'][0]['render_index'] = 3
            meta_path = stage/'draft_meta_info.json'
            meta = json.loads(meta_path.read_text())
            meta['editing_kit']['text_segments'][seg['id']]['person_protection'] = [
                dict(x=0, y=0, width=1, height=1)]
            meta_path.write_text(json.dumps(meta))
            checked = report(flat)
            self.assertTrue(checked['ok'], checked['errors'])
            seg['render_index'] = 3
            self.assertIn('render_index', str(report(flat)['errors']))
            seg['render_index'] = 2
            seg['target_timerange']['start'] = 40_000
            self.assertFalse(report(flat)['ok'])
            for main_index,bg_index,fg_index in [(0,3,2),(0,2,2),(2,2,3),(4,2,3)]:
                with self.subTest(indices=(main_index,bg_index,fg_index)):
                    bad = copy.deepcopy(data)
                    for track,layer in zip(bad['tracks'][:3],(main_index,bg_index,fg_index)):
                        track['segments'][0]['render_index'] = layer
                    self.assertIn('render_index',str(report(bad)['errors']))
            bad = copy.deepcopy(data)
            bad['tracks'][1:3] = reversed(bad['tracks'][1:3])
            self.assertIn('从下往上',str(report(bad)['errors']))
            bad = copy.deepcopy(data)
            bad['tracks'][2]['name'] = 'ordinary-video'
            self.assertIn('h264',str(report(bad)['errors']))
            bad = copy.deepcopy(data)
            bad['tracks'][2]['segments'][0]['target_timerange']['duration'] -= 40000
            self.assertFalse(report(bad)['ok'])
