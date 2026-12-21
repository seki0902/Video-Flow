"""Isolated tests for the real local reconstruction pieces.

Only synthetic geometric frames/JSON are used.  No real video, network, Jianying
app or Feishu data is touched.  Tests needing OpenCV/numpy or pyJianYingDraft
skip cleanly when those libraries are absent in the development environment.
"""
import json
import math
import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import draft
import local_inpaint
import local_pipeline
import local_tracking
import provider
import rea_bridge
import scene as scene_mod
from core import Archive, put, read
from _test_support import temp_root, sample_scene, fake_jy


def _need_cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


def sample_breakdown():
    return {
        'schema': 'test', 'tool': {'name': 'rea-video', 'version': '0.1.0'},
        'source': {'path': 'synthetic.mp4', 'filename': 'synthetic.mp4',
                   'sha256_head': 'abc', 'width': 640, 'height': 360,
                   'fps': 10.0, 'duration': 2.0, 'has_audio': True, 'rotation': 0},
        'packaging': {
            'ocr': {'step_s': 0.5},
            'counts': {'text': {'title': 1, 'subtitle': 1, 'scene': 1}},
            'text_cues': [
                {'id': 'text_001', 'kind': 'title', 't0': 0.0, 't1': 1.5,
                 'text': '标题', 'lines': ['标题'], 'conf': 0.95,
                 'bbox': [0.1, 0.1, 0.3, 0.15], 'bbox_median': [0.1, 0.1, 0.3, 0.15],
                 'line_h': 0.12, 'n_lines': 1, 'angle': 0.0, 'drift': 0.1,
                 'samples': 6, 'reveal': False,
                 'style': {'fill': '#ffffff', 'fill_name': 'white',
                           'stroke': '#000000', 'stroke_name': 'black',
                           'stroke_ratio': 0.06, 'weight': 0.3},
                 'anim_in': {'kind': 'pop', 'kind_zh': '缩放弹出'},
                 'anim_out': {'kind': 'cut_out'}, 'mid_motion': False},
                {'id': 'text_002', 'kind': 'subtitle', 't0': 0.2, 't1': 1.8,
                 'text': '正文/第二行', 'lines': ['正文', '第二行'], 'conf': 0.92,
                 'bbox': [0.2, 0.72, 0.5, 0.2], 'bbox_median': [0.2, 0.72, 0.5, 0.2],
                 'line_h': 0.09, 'n_lines': 2, 'angle': 0.0, 'drift': 0.0,
                 'samples': 7, 'reveal': False,
                 'style': {'fill': '#ffff00', 'fill_name': 'yellow',
                           'multicolor': True, 'highlight': '#ff0000',
                           'highlight_name': 'red', 'weight': 0.1},
                 'anim_in': {'kind': 'fade'}, 'anim_out': None, 'mid_motion': False},
                {'id': 'text_003', 'kind': 'scene', 't0': 0.5, 't1': 1.0,
                 'text': '画面字', 'lines': ['画面字'], 'conf': 0.9,
                 'bbox': [0.6, 0.4, 0.2, 0.1], 'bbox_median': [0.6, 0.4, 0.2, 0.1],
                 'line_h': 0.08, 'n_lines': 1, 'angle': 0.0, 'drift': 0.0,
                 'samples': 2, 'reveal': False,
                 'style': {'fill': '#ffffff'}, 'anim_in': None, 'anim_out': None},
            ],
            'stickers': [],
        },
        'shots': [
            {'index': 1, 'start': 0.0, 'end': 2.0,
             'motion': {'events': [
                 {'t0': 0.1, 't1': 1.2, 'box': [0.1, 0.1, 0.3, 0.15], 'area': 0.01,
                  'kind': 'appear', 'easing': 'ease_out', 'sweep': None,
                  'slide': None, 'scale': True, 'colour': '#ffffff', 'text': ['标题']},
             ], 'static': [], 'layer': None}},
        ],
    }


class ObservationChecks(unittest.TestCase):
    def test_validate_and_map_real_schema_fields(self):
        raw = sample_breakdown()
        norm, diag = rea_bridge.validate_breakdown(raw)
        self.assertTrue(diag['ok'])
        self.assertEqual(len(norm['cues']), 3)
        self.assertEqual(norm['source']['display_width'], 640)
        self.assertEqual(norm['source']['display_height'], 360)
        self.assertEqual(norm['motion_summary'][0]['events'], 1)
        styles, slots, cues, gaps = local_pipeline.build_scene_from_observations(
            norm, job_id='job1', source_hash='hash1', frame_w=640, frame_h=360,
            frame_fps=10, frame_fps_den=1, duration_us=2000000)
        self.assertEqual(len(slots), 2)  # scene text excluded
        self.assertEqual(slots[0]['source_text'], '标题')
        self.assertEqual(slots[0]['span_us'], [0, 1500000])
        self.assertEqual(slots[0]['box_px'], [64, 36, 64 + 192, 36 + 54])
        self.assertEqual(slots[1]['source_text'], '正文\n第二行')
        st0 = styles[slots[0]['runs'][0]['style_id']]
        self.assertEqual(st0['fill'], '#ffffff')
        self.assertTrue(st0['bold'])
        self.assertEqual(st0['stroke_fill'], '#000000')
        self.assertGreater(st0['stroke_width'], 0)
        self.assertAlmostEqual(st0['size_jy'], round(0.12 * 360 / 360 * 150, 2), places=1)
        self.assertTrue(any(g.get('field') == 'font.family' and g.get('slot_id') == 'S001' for g in gaps))
        self.assertTrue(any(g.get('field') == 'style.highlight_ranges' and g.get('slot_id') == 'S002' for g in gaps))
        self.assertTrue(any(g.get('field') == 'analysis.excluded_scene_text' for g in gaps))
        self.assertTrue(any(g.get('field') == 'style.calibration' for g in gaps))

    def test_graphic_card_title_huazi_kept_with_uncertainty_diagnostic(self):
        raw = sample_breakdown()
        raw['source'].update({'width': 540, 'height': 960, 'fps': 30.0,
                              'duration': 3.2})
        raw['packaging']['counts'] = {'text': {'title': 1, 'huazi': 1,
                                               'subtitle': 1, 'scene': 1}}
        raw['packaging']['text_cues'] = [
            {'id': 'text_001', 'kind': 'title', 't0': 0.0, 't1': 3.2,
             'text': '图文标题', 'lines': ['图文标题'], 'conf': 0.95,
             'bbox': [0.1, 0.1, 0.8, 0.15], 'bbox_median': [0.1, 0.1, 0.8, 0.15],
             'line_h': 0.12, 'n_lines': 1, 'angle': 0.0, 'drift': 0.0,
             'samples': 6, 'reveal': False, 'part_of_picture': True,
             'style': {'fill': '#ffffff'}, 'anim_in': None, 'anim_out': None},
            {'id': 'text_002', 'kind': 'huazi', 't0': 0.4, 't1': 3.2,
             'text': '花字文案', 'lines': ['花字文案'], 'conf': 0.93,
             'bbox': [0.1, 0.8, 0.8, 0.1], 'bbox_median': [0.1, 0.8, 0.8, 0.1],
             'line_h': 0.08, 'n_lines': 1, 'angle': 0.0, 'drift': 0.0,
             'samples': 6, 'reveal': False, 'part_of_picture': True,
             'style': {'fill': '#ffee00'}, 'anim_in': None, 'anim_out': None},
            # Ordinary picture text marked part_of_picture must still be excluded.
            {'id': 'text_003', 'kind': 'subtitle', 't0': 0.0, 't1': 3.2,
             'text': '普通画面字', 'lines': ['普通画面字'], 'conf': 0.9,
             'bbox': [0.1, 0.5, 0.5, 0.08], 'bbox_median': [0.1, 0.5, 0.5, 0.08],
             'line_h': 0.06, 'n_lines': 1, 'angle': 0.0, 'drift': 0.0,
             'samples': 3, 'reveal': False, 'part_of_picture': True,
             'style': {'fill': '#ffffff'}, 'anim_in': None, 'anim_out': None},
            {'id': 'text_004', 'kind': 'scene', 't0': 0.0, 't1': 3.2,
             'text': '场景字', 'lines': ['场景字'], 'conf': 0.9,
             'bbox': [0.1, 0.6, 0.3, 0.08], 'bbox_median': [0.1, 0.6, 0.3, 0.08],
             'line_h': 0.06, 'n_lines': 1, 'angle': 0.0, 'drift': 0.0,
             'samples': 3, 'reveal': False,
             'style': {'fill': '#ffffff'}, 'anim_in': None, 'anim_out': None},
        ]
        norm, diag = rea_bridge.validate_breakdown(raw)
        self.assertTrue(diag['ok'])
        styles, slots, cues, gaps = local_pipeline.build_scene_from_observations(
            norm, job_id='job_card', source_hash='hash_card', frame_w=540, frame_h=960,
            frame_fps=30, frame_fps_den=1, duration_us=3200000)
        self.assertEqual([s['role'] for s in slots], ['title', 'huazi'])
        self.assertEqual([s['source_text'] for s in slots], ['图文标题', '花字文案'])
        self.assertEqual(slots[0]['span_us'], [0, 3200000])
        self.assertEqual(slots[1]['span_us'], [400000, 3200000])
        self.assertEqual([c['text'] for c in cues], ['图文标题', '花字文案'])
        self.assertTrue(all(c['kind'] in ('title', 'huazi') for c in cues))
        self.assertTrue(all(s['evidence']['part_of_picture'] for s in slots))
        self.assertTrue(all(s['evidence']['selection_uncertain'] for s in slots))
        uncertain = [g for g in gaps
                     if g.get('field') == 'analysis.part_of_picture_uncertainty']
        self.assertEqual(len(uncertain), 2)
        self.assertEqual({g['source_id'] for g in uncertain}, {'text_001', 'text_002'})
        self.assertEqual({g['slot_id'] for g in uncertain}, {'S001', 'S002'})
        for g in uncertain:
            self.assertIn('part_of_picture', g['reason'])
            self.assertIn('不确定', g['reason'])
        excluded = [g for g in gaps if g.get('field') == 'analysis.excluded_scene_text']
        self.assertEqual({g['source_id'] for g in excluded}, {'text_003', 'text_004'})

    def test_rejects_invalid_normalized_geometry_and_seconds(self):
        raw = sample_breakdown()
        raw['packaging']['text_cues'].append({
            'id': 'bad_box', 't0': 0.1, 't1': 1.0, 'text': '坏框',
            'bbox': [0.9, 0.1, 0.3, 0.1], 'bbox_median': [0.9, 0.1, 0.3, 0.1],
            'line_h': 0.1, 'style': {}})
        raw['packaging']['text_cues'].append({
            'id': 'bad_time', 't0': 2.5, 't1': 3.0, 'text': '超时',
            'bbox': [0.1, 0.1, 0.2, 0.1], 'bbox_median': [0.1, 0.1, 0.2, 0.1],
            'line_h': 0.1, 'style': {}})
        norm, diag = rea_bridge.validate_breakdown(raw)
        self.assertEqual(len(norm['cues']), 3)
        fields = [i['field'] for i in diag['issues']]
        self.assertIn('bad_box.bbox', fields)
        self.assertIn('bad_time.time', fields)
        raw2 = sample_breakdown()
        raw2['source']['duration'] = 0
        with self.assertRaises(rea_bridge.ReaAnalysisError):
            rea_bridge.validate_breakdown(raw2)


class DraftExtendedContract(unittest.TestCase):
    def _extended_scene(self):
        sc = sample_scene()
        sc['styles']['s1'].update({
            'bold': True,
            'italic': False, 'underline': False, 'alpha': 1.0, 'size_px': 100.0,
            'stroke_fill': '#000000', 'stroke_ratio': 0.05, 'stroke_width': 12.0,
            'box': True, 'box_color': '#112233', 'box_alpha': 0.8, 'box_round_radius': 0.1,
            'weight': 0.35, 'calibration': 'unit-test'})
        sc['slots'][0]['keys'] = [
            {'prop': 'position_x', 't_us': 0, 'value': -0.2},
            {'prop': 'scale_x', 't_us': 0, 'value': 0.7},
            {'prop': 'scale_x', 't_us': 180000, 'value': 1.1},
            {'prop': 'scale_y', 't_us': 0, 'value': 0.7},
            {'prop': 'scale_y', 't_us': 180000, 'value': 1.1},
            {'prop': 'alpha', 't_us': 0, 'value': 0.2},
        ]
        sc['slots'][0]['anim'] = {'in': {'kind': 'fade', 'duration_us': 200000}}
        sc['slots'][0]['rotation'] = 3.5
        return scene_mod.validate_scene(sc)

    def test_extended_scene_validates_with_fake_lib(self):
        sc = self._extended_scene()
        with temp_root() as root:
            built = draft.build_original(sc, root / 'd', jy=fake_jy())
            self.assertTrue((root / 'd' / 'draft_content.json').is_file())
            raw = json.loads(draft._material(built['document'], built['bindings']['slots']['T01'])['content'])
            self.assertEqual(raw['styles'][0]['fill']['content']['solid']['color'], [1.0, 1.0, 1.0])
            self.assertEqual(raw['styles'][0]['bold'], True)
            # fake_jy lacks scale properties: they are reported as gaps, not faked.
            self.assertTrue(any(g.get('field') == 'keys.scale_x' for g in built['gaps']))
            # anim is intentionally not stacked on top of numeric keyframes.
            self.assertFalse(any(g.get('field') == 'anim.in' for g in built['gaps']))

    def test_extended_scene_real_draft_library_if_installed(self):
        try:
            import pyJianYingDraft  # noqa: F401
        except Exception:
            self.skipTest('pyJianYingDraft 未安装')
        sc = self._extended_scene()
        with temp_root() as root:
            built = draft.build_original(sc, root / 'd')
            doc = read(root / 'd' / 'draft_content.json')
            mat = json.loads(draft._material(doc, built['bindings']['slots']['T01'])['content'])
            self.assertEqual(mat['styles'][0]['strokes'][0]['content']['solid']['color'],
                             [0.0, 0.0, 0.0])
            self.assertEqual(mat['styles'][0]['size'], 8.0)
            self.assertTrue(mat['styles'][0]['bold'])
            seg = next(s for t in doc['tracks'] if t['id'] == built['bindings']['slots']['T01']['track_id']
                       for s in t['segments'])
            props = {kl.get('property_type') for kl in seg.get('common_keyframes', [])}
            self.assertIn('KFTypePositionX', props)
            self.assertIn('KFTypeScaleX', props)
            self.assertIn('KFTypeScaleY', props)
            self.assertIn('KFTypeAlpha', props)
            # keyframe time offsets stay inside the segment
            dur = seg['target_timerange']['duration']
            for kl in seg.get('common_keyframes', []):
                for kf in kl.get('keyframe_list', []):
                    self.assertGreaterEqual(kf['time_offset'], 0)
                    self.assertLessEqual(kf['time_offset'], dur)


@unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
class SyntheticTrajectory(unittest.TestCase):
    def test_fit_motion_and_color_measurement(self):
        cv2, np = _need_cv()
        # Pure rectangle "glyph" moving right; synthetic geometry only.
        frame = np.zeros((100, 300, 3), dtype=np.uint8)
        frame[:, :] = (30, 30, 30)
        cv2.rectangle(frame, (10, 30), (70, 70), (255, 255, 255), -1)
        colors = [local_tracking._hex_bgr('#ffffff')]
        m1 = local_tracking._measure_color(cv2, np, frame, colors, (10, 30, 70, 70),
                                           (40, 50), (0, 0), 300, 100, 2000, 60, 40)
        self.assertIsNotNone(m1)
        self.assertAlmostEqual(m1['cx'], 40, delta=2)
        frame2 = np.zeros_like(frame)
        frame2[:, :] = (30, 30, 30)
        cv2.rectangle(frame2, (110, 30), (170, 70), (255, 255, 255), -1)
        m2 = local_tracking._measure_color(cv2, np, frame2, colors, (10, 30, 70, 70),
                                           (40, 50), (0, 0), 300, 100, 2000, 60, 40)
        # Text moved far outside the local search window: must not claim a confident hit.
        self.assertTrue(m2 is None or m2['score'] < 0.5)
        cue = {'slot_id': 'S001', 't0_us': 0, 't1_us': 1000000, 'reveal': False, 'angle': 0}
        pts = [dict(t=i / 10.0, cx=140 + 10 * i, cy=50, w=60, h=40, scale=1.0,
                    score=0.9, valid=True) for i in range(11)]
        keys, anim, gaps = local_tracking._fit_motion(cue, pts, [110, 30, 170, 70], 300, 100, 1.0)
        self.assertTrue(any(k['prop'] == 'position_x' for k in keys))
        self.assertTrue(anim.get('tracked'))
        self.assertFalse(any(g['field'] == 'motion.trajectory' for g in gaps))

    def test_track_cues_on_synthetic_video(self):
        cv2, np = _need_cv()
        ffmpeg = local_inpaint.find_ffmpeg()
        if not ffmpeg:
            self.skipTest('ffmpeg 未安装')
        import subprocess
        with temp_root() as root:
            video = root / 'geo.mp4'
            w, h, fps, n = 320, 180, 10, 11
            proc = subprocess.Popen(
                [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
                 '-s', f'{w}x{h}', '-r', str(fps), '-i', '-', '-an', '-c:v', 'mpeg4',
                 '-pix_fmt', 'yuv420p', str(video)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            for i in range(n):
                fr = np.full((h, w, 3), 20, dtype=np.uint8)
                x = 20 + i * 18
                cv2.rectangle(fr, (x, 80), (x + 40, 100), (255, 255, 255), -1)
                proc.stdin.write(fr.tobytes())
            proc.stdin.close()
            rc = proc.wait()
            if rc != 0 or not video.is_file():
                self.skipTest('无法生成合成测试视频')
            info = {'width': w, 'height': h, 'display_width': w, 'display_height': h,
                    'fps': float(fps), 'duration': 1.1, 'rotation': 0}
            cues = [dict(slot_id='S001', t0_us=0, t1_us=1000000,
                         bbox_px=[110, 80, 40, 20], bbox_median_px=[110, 80, 40, 20],
                         bbox_union_px=[20, 80, 200, 20], reveal=False, angle=0.0,
                         style={'fill': '#ffffff'})]
            res = local_tracking.track_cues(video, info, cues, target_fps=10.0, max_width=320)
            tr = res['S001']
            self.assertTrue(tr['available'])
            xs = [p['cx'] for p in tr['points'] if p['valid']]
            self.assertGreater(max(xs) - min(xs), 100)


@unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
class SyntheticInpaint(unittest.TestCase):
    def test_local_inpaint_removes_rectangle_and_writes_mask(self):
        cv2, np = _need_cv()
        ffmpeg = local_inpaint.find_ffmpeg()
        if not ffmpeg:
            self.skipTest('ffmpeg 未安装')
        import subprocess
        with temp_root() as root:
            video = root / 'src.mp4'
            w, h, fps, n = 320, 180, 10, 8
            proc = subprocess.Popen(
                [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
                 '-s', f'{w}x{h}', '-r', str(fps), '-i', '-', '-an', '-c:v', 'mpeg4',
                 '-pix_fmt', 'yuv420p', str(video)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            for i in range(n):
                fr = np.full((h, w, 3), 60, dtype=np.uint8)
                cv2.rectangle(fr, (90, 130), (220, 160), (250, 250, 250), -1)
                proc.stdin.write(fr.tobytes())
            proc.stdin.close()
            if proc.wait() != 0 or not video.is_file():
                self.skipTest('无法生成合成测试视频')
            cues = [dict(slot_id='S001', t0_us=0, t1_us=800000,
                         bbox_px=[88, 128, 134, 34])]
            info = {'width': w, 'height': h, 'display_width': w, 'display_height': h,
                    'fps': float(fps), 'duration': 0.8, 'rotation': 0}
            out = root / 'assets'
            res = local_inpaint.run_inpaint(video, out, cues, {}, info,
                                            cfg={'conversion': {'inpaint': {'engine': 'local'}}},
                                            source_hash='synthetic')
            self.assertEqual(res['engine'], 'local')
            self.assertTrue(Path(res['video_path']).is_file())
            mask = json.loads(Path(res['mask_path']).read_text(encoding='utf-8'))
            self.assertGreater(len(mask.get('frames', [])), 0)
            self.assertTrue(mask.get('ab_ranges'))
            cap = cv2.VideoCapture(res['video_path'])
            ok, fr = cap.read()
            cap.release()
            self.assertTrue(ok)
            patch = fr[132:158, 92:218]
            # White rectangle must be gone; background around 60 remains.
            self.assertLess(float(patch.mean()), 160.0)

class VsrInvocation(unittest.TestCase):
    def test_vsr_command_and_no_api_credentials(self):
        with temp_root() as root:
            vsr = root / 'vsr'
            (vsr / 'backend').mkdir(parents=True)
            entry = vsr / 'backend' / 'main.py'
            entry.write_text('# stub', encoding='utf-8')
            src = root / 'src.mp4'
            src.write_bytes(b'x')
            out = root / 'raw.mp4'
            calls = []

            def runner(cmd):
                calls.append(cmd)
                out.write_bytes(b'%PDF-fake-output')
                return SimpleNamespace(returncode=0, stdout=b'ok', stderr=b'')

            cfg = {'root': str(root / 'lib'), 'inbox': str(root / 'inbox'),
                   'drafts': str(root / 'jy'),
                   'conversion': {'mode': 'local', 'vsr_root': str(vsr), 'vsr_mode': 'opencv'}}
            # find_vsr accepts the explicit root without requiring 技术参考.
            found = local_inpaint.find_vsr(cfg)
            self.assertIsNotNone(found)
            log = local_inpaint._run_vsr(found, src, out, [[10, 40, 20, 100]], runner=runner)
            self.assertEqual(log['returncode'], 0)
            cmd = calls[0]
            self.assertIn('backend', cmd[1].replace('\\', '/'))
            self.assertIn('--inpaint-mode', cmd)
            self.assertEqual(cmd[-5:], ['-c', '10', '40', '20', '100'])
            self.assertNotIn('Authorization', ' '.join(cmd))


class LocalPipelineOrchestration(unittest.TestCase):
    def test_build_local_original_with_injected_real_interfaces(self):
        with temp_root() as root:
            src = root / 'source.mp4'
            src.write_bytes(b'synthetic-source-bytes-not-read-by-fake-jy')
            project = root / 'project'
            assets = root / 'assets'

            def rea_runner(video, out_dir, timeout):
                return dict(breakdown=sample_breakdown(),
                            breakdown_path=str(out_dir / 'breakdown.json'),
                            info=dict(module_path='injected', commit_verified=False))

            def tracking_fn(video, info, cues):
                out = {}
                for cue in cues:
                    c0 = cue['bbox_px']
                    x, y, w, h = c0
                    if cue['slot_id'] == 'S001':
                        pts = []
                        for i in range(6):
                            t = i / 10.0
                            cx = x + w / 2 + i * 6
                            pts.append(dict(t=t, cx=cx, cy=y + h / 2, w=w, h=h, scale=1.0,
                                            score=0.9, valid=True, x=x + i * 6, y=y))
                        t0, t1 = cue['t0_us'], cue['t1_us']
                        keys = [
                            dict(prop='position_x', t_us=t0, value=2 * x / 640 - 1),
                            dict(prop='position_x', t_us=t1, value=2 * (x + w) / 640 - 1),
                        ]
                        out[cue['slot_id']] = dict(
                            available=True, method='injected', points=pts,
                            stable_box=[x, y, x + w, y + h], coverage=1.0, keys=keys,
                            anim={}, gaps=[])
                    else:
                        out[cue['slot_id']] = dict(
                            available=True, method='injected', points=[], stable_box=[x, y, x + w, y + h],
                            coverage=0.0, keys=[], anim={},
                            gaps=[dict(slot_id=cue['slot_id'], field='motion.trajectory',
                                       reason='合成测试低置信')])
                return out

            def inpaint_runner(video, assets_dir, cues, tracking, info):
                assets_dir.mkdir(parents=True, exist_ok=True)
                clean = assets_dir / 'clean_video.mp4'
                clean.write_bytes(b'fake-clean-video')
                mask = assets_dir / 'mask.json'
                mask.write_text(json.dumps({'version': 1, 'cues': cues}), encoding='utf-8')
                return dict(video_path=str(clean), audio_path=None, with_audio_path=None,
                            mask_path=str(mask), engine='local', method='injected',
                            audio_method='none', audio_lossless=False)

            built = local_pipeline.build_local_original(
                src, project, assets, job_id='jobX', jy=fake_jy(),
                cfg={'conversion': {'mode': 'local'}}, rea_runner=rea_runner,
                tracking_fn=tracking_fn, inpaint_runner=inpaint_runner)
            scene_obj = built['scene']
            self.assertEqual(len(scene_obj['slots']), 2)
            self.assertEqual(scene_obj['media'][0]['path'], 'clean_video.mp4')
            self.assertEqual(scene_obj['meta']['source']['source_hash'], built['source_hash'])
            self.assertTrue(scene_obj['meta']['replication']['one_to_one_claim'] is False)
            self.assertTrue((project / 'scene.json').is_file())
            self.assertTrue((project / 'bindings.json').is_file())
            self.assertTrue((project / '复刻报告.json').is_file())
            self.assertTrue((project / 'draft_content.json').is_file())
            report = built['report']
            self.assertGreater(len(report['gaps']), 0)
            self.assertEqual(report['replication']['level'], 'best_effort_partial')
            # source binds to job id for cross-video rejection
            self.assertEqual(scene_obj['meta']['source']['job_id'], 'jobX')


class ProviderLocalIntake(unittest.TestCase):
    def _archive(self, root):
        cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'),
                   drafts=str(root / 'jy'), settle=0, provider='本地文案',
                   conversion=dict(mode='local'))
        for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
            Path(d).mkdir(parents=True, exist_ok=True)
        return Archive(cfg), cfg

    def test_local_mode_pending_is_diagnosable_when_analyzer_unavailable(self):
        with temp_root() as root:
            arc, cfg = self._archive(root)
            self.addCleanup(arc.db.close)
            src = root / 'src.mp4'
            src.write_bytes(b'\x00\x00\x00\x18ftypmp42' + b'0' * 200)
            with patch('local_pipeline.build_local_original',
                       side_effect=local_pipeline.LocalRebuildError(
                           'REA_VIDEO_UNAVAILABLE', 'rea-video 未安装')):
                with self.assertRaises(provider.ProviderPending) as ctx:
                    provider.ensure_original(arc, 'job1', src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'REA_VIDEO_UNAVAILABLE')
            self.assertFalse((arc.jobs / 'job1' / '原稿.json').exists())

    def test_auto_mode_ignores_non_video_bytes_without_local_attempt(self):
        with temp_root() as root:
            arc, cfg = self._archive(root)
            cfg['conversion'] = dict(mode='自动')
            self.addCleanup(arc.db.close)
            src = root / 'src.mp4'
            src.write_bytes(b'synthetic-bytes-not-video')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, 'job1', src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_NOT_CONFIGURED')


if __name__ == '__main__':
    unittest.main()
