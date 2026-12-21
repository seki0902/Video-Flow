"""Synthetic tests for supplementary stable-page OCR and empty-frame repair.

No OCR model, real source video, network or credentials are used.
"""
import tempfile
import unittest
from pathlib import Path

import local_inpaint
import local_refine


def _need_cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


def _src():
    return dict(width=640, height=360, display_width=640, display_height=360,
                fps=10.0, duration=2.0, rotation=0)


class LineRefinement(unittest.TestCase):
    def test_groups_multiline_and_splits_embedded_newline(self):
        items = [
            dict(bbox_px=[20, 20, 200, 26], text='第一行正文', confidence=0.9),
            dict(bbox_px=[20, 48, 180, 26], text='第二行补充', confidence=0.8),
            dict(bbox_px=[20, 200, 160, 50], text='上行文字\n下行文字', confidence=0.85),
        ]
        blocks = local_refine.group_ocr_lines(items, 640, 360)
        self.assertEqual(len(blocks), 2)
        self.assertEqual([ln['text'] for ln in blocks[0]['lines']],
                         ['第一行正文', '第二行补充'])
        self.assertEqual([ln['text'] for ln in blocks[1]['lines']],
                         ['上行文字', '下行文字'])

    def test_adaptive_scan_picks_clear_stable_frames(self):
        cv2, np = _need_cv()
        if cv2 is None:
            self.skipTest('OpenCV/numpy 未安装')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pages.avi'
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'),
                                     10, (320, 180))
            if not writer.isOpened():
                self.skipTest('无法创建合成测试视频')
            for i in range(20):
                fr = np.full((180, 320, 3), 40, dtype=np.uint8)
                if i < 8:
                    cv2.putText(fr, 'PAGE ONE BODY', (30, 90), cv2.FONT_HERSHEY_SIMPLEX,
                                0.8, (240, 240, 240), 2, cv2.LINE_AA)
                elif i == 8:
                    pass  # single transition clean frame
                else:
                    cv2.putText(fr, 'PAGE TWO BODY', (30, 110), cv2.FONT_HERSHEY_SIMPLEX,
                                0.8, (240, 240, 240), 2, cv2.LINE_AA)
                writer.write(fr)
            writer.release()
            scan = local_refine.scan_stable_pages(path, _src())
            self.assertTrue(scan['ok'])
            self.assertGreaterEqual(len(scan['pages']), 1)
            self.assertTrue(any(abs(p['clear_s'] - 0.8) < 0.35 for p in scan['pages']))
            self.assertTrue(any(c['index'] == 8 for c in scan['clean_frames']))


class SupplementCues(unittest.TestCase):
    def _norm(self):
        return dict(source=_src(), cues=[
            dict(id='t1', text='标题', lines=['标题'], t0_s=0.0, t1_s=2.0,
                 bbox=[0.05, 0.05, 0.25, 0.12], bbox_median=[0.05, 0.05, 0.25, 0.12],
                 line_h=0.1, n_lines=1, kind='title', style={'fill': '#ffffff'}),
            dict(id='t2', text='正文/第二行', lines=['正文', '第二行'], t0_s=0.0, t1_s=2.0,
                 bbox=[0.05, 0.40, 0.50, 0.18], bbox_median=[0.05, 0.40, 0.50, 0.18],
                 line_h=0.08, n_lines=2, kind='subtitle', style={'fill': '#ffffff'}),
            dict(id='t3', text='画面内固定字', lines=['画面内固定字'], t0_s=0.0, t1_s=2.0,
                 bbox=[0.70, 0.20, 0.25, 0.10], bbox_median=[0.70, 0.20, 0.25, 0.10],
                 line_h=0.07, n_lines=1, kind='scene', style={}),
        ])

    def test_injected_runner_adds_missed_lines_and_reconciles_markers(self):
        scan = dict(ok=True, pages=[dict(index=0, start_s=0.0, end_s=2.0,
                                         clear_frame=0, alternative_frames=[])])
        # Existing lines + scene marker must not be duplicated; two page
        # observations of the same missed paragraph merge to one aligned span.
        def runner(video, info, scan):
            boxes = [
                dict(bbox_px=[32, 18, 160, 43], text='标题', confidence=0.98),
                dict(bbox_px=[32, 144, 320, 29], text='正文', confidence=0.97),
                dict(bbox_px=[32, 176, 240, 29], text='第二行', confidence=0.96),
                dict(bbox_px=[448, 72, 160, 36], text='画面内固定字', confidence=0.95),
                dict(bbox_px=[32, 280, 360, 30], text='漏掉的整段正文第一行', confidence=0.94),
                dict(bbox_px=[32, 314, 300, 30], text='漏掉的整段正文第二行', confidence=0.93),
            ]
            return [
                dict(page_index=0, t0_s=0.5, t1_s=1.2, frame_w=640, frame_h=360, boxes=boxes),
                dict(page_index=0, t0_s=1.0, t1_s=2.0, frame_w=640, frame_h=360, boxes=boxes),
            ]

        norm, report = local_refine.supplement_norm_cues(
            'synthetic.mp4', _src(), self._norm(), ocr_runner=runner, scan=scan)
        self.assertEqual(report['status'], 'added')
        self.assertEqual(report['engine'], 'injected')
        self.assertEqual(report['scene_markers'], 2)
        self.assertGreaterEqual(report['matched_existing'], 6)
        added = [c for c in norm['cues'] if c.get('source') == 'supplement_ocr']
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]['lines'],
                         ['漏掉的整段正文第一行', '漏掉的整段正文第二行'])
        self.assertEqual(added[0]['t0_s'], 0.5)
        self.assertEqual(added[0]['t1_s'], 2.0)
        self.assertEqual(added[0]['kind'], 'text')
        self.assertTrue(all(c['id'] != 't3' for c in added))

    def test_scene_marker_only_region_is_not_turned_editable(self):
        scan = dict(ok=True, pages=[dict(index=0, start_s=0.0, end_s=2.0, clear_frame=0)])
        def runner(video, info, scan):
            return [dict(page_index=0, t0_s=0.0, t1_s=2.0, frame_w=640, frame_h=360,
                         boxes=[dict(bbox_px=[448, 72, 160, 36], text='画面内固定字',
                                     confidence=0.99)])]
        norm, report = local_refine.supplement_norm_cues(
            'synthetic.mp4', _src(), self._norm(), ocr_runner=runner, scan=scan)
        self.assertEqual(report['added_cues'], 0)
        self.assertEqual(report['scene_markers'], 1)
        self.assertEqual(len(norm['cues']), 3)

    def test_disabled_and_failed_ocr_keep_existing_path(self):
        norm, report = local_refine.supplement_norm_cues(
            'synthetic.mp4', _src(), self._norm(),
            cfg={'conversion': {'supplement_ocr': False}})
        self.assertEqual(report['status'], 'disabled')
        self.assertEqual(len(norm['cues']), 3)
        def boom(video, info, scan):
            raise RuntimeError('synthetic failure')
        norm2, report2 = local_refine.supplement_norm_cues(
            'synthetic.mp4', _src(), self._norm(), ocr_runner=boom,
            scan=dict(ok=False, pages=[]))
        self.assertEqual(report2['status'], 'failed')
        self.assertEqual(len(norm2['cues']), 3)


class CleanFrameRepair(unittest.TestCase):
    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_gradient_background_patched_from_clean_frame_keeps_color_block(self):
        cv2, np = _need_cv()
        h, w = 240, 360
        xs = np.linspace(40, 120, w, dtype=np.float32)[None, :]
        ys = np.linspace(0, 40, h, dtype=np.float32)[:, None]
        base = np.zeros((h, w, 3), dtype=np.uint8)
        base[:, :, 0] = np.clip(xs + ys * 0.5, 0, 255)
        base[:, :, 1] = np.clip(90 + ys, 0, 255)
        base[:, :, 2] = np.clip(200 - xs * 0.5, 0, 255)
        # Existing colored block must remain byte-identical.
        cv2.rectangle(base, (250, 40), (345, 150), (30, 220, 230), -1)
        donor = base.copy()
        target = base.copy()
        cv2.putText(target, 'BODY TEXT', (35, 145),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (250, 250, 250), 2, cv2.LINE_AA)
        before_block = target[40:151, 250:346].copy()
        box = [35, 110, 190, 45]
        self.assertTrue(local_inpaint._repair_from_clean_frame(
            target, box, donor, cv2, np, pad=4))
        # Text must be gone; gradient and untouched coloured block preserved.
        self.assertTrue(np.array_equal(target[40:151, 250:346], before_block))
        patch = target[100:175, 20:230]
        ref = donor[100:175, 20:230]
        diff = np.max(np.abs(patch.astype(np.int16) - ref.astype(np.int16)), axis=2)
        self.assertLess(int((diff > 20).sum()), 8)

    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_background_mismatch_is_rejected_without_changes(self):
        cv2, np = _need_cv()
        target = np.zeros((180, 320, 3), dtype=np.uint8)
        target[:, :] = (90, 90, 90)
        for y in range(180):
            target[y, :, 0] = 60 + (y % 40) * 3
        donor = np.zeros_like(target)
        donor[:, :] = (180, 40, 120)  # different complex/coloured background
        cv2.putText(target, 'TEXT', (60, 105), cv2.FONT_HERSHEY_SIMPLEX,
                    1.3, (250, 250, 250), 3, cv2.LINE_AA)
        original = target.copy()
        self.assertFalse(local_inpaint._repair_from_clean_frame(
            target, [55, 70, 160, 50], donor, cv2, np, pad=4))
        self.assertTrue(np.array_equal(target, original))

    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_color_block_missing_from_donor_is_not_replaced(self):
        cv2, np = _need_cv()
        target = np.full((220, 360, 3), 80, dtype=np.uint8)
        donor = target.copy()
        cv2.rectangle(target, (90, 70), (230, 140), (40, 190, 235), -1)
        cv2.putText(target, 'LABEL', (110, 112), cv2.FONT_HERSHEY_SIMPLEX,
                    0.9, (250, 250, 250), 2, cv2.LINE_AA)
        original = target.copy()
        self.assertFalse(local_inpaint._repair_from_clean_frame(
            target, [95, 75, 130, 60], donor, cv2, np, pad=4))
        self.assertTrue(np.array_equal(target, original))

    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_finds_single_transition_empty_frame(self):
        cv2, np = _need_cv()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'frames.avi'
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'),
                                     10, (320, 180))
            if not writer.isOpened():
                self.skipTest('无法创建合成测试视频')
            base = np.full((180, 320, 3), 70, dtype=np.uint8)
            for i in range(10):
                fr = base.copy()
                if i != 5:
                    cv2.putText(fr, 'PAGE TEXT', (40, 95),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                                (245, 245, 245), 2, cv2.LINE_AA)
                writer.write(fr)
            writer.release()
            cands = local_inpaint._find_clean_frame_candidates(path, cv2, np, _src())
            self.assertTrue(any(c['index'] == 5 for c in cands))


class PipelineIntegration(unittest.TestCase):
    def test_injected_ocr_supplements_real_scene_fields_without_model(self):
        import json
        import local_pipeline
        from _test_support import temp_root, fake_jy
        from test_local_rebuild import sample_breakdown
        with temp_root() as root:
            src = root / 'source.mp4'
            src.write_bytes(b'synthetic-not-decoded-with-injected-interfaces')
            project, assets = root / 'project', root / 'assets'

            def rea_runner(video, out_dir, timeout):
                return dict(breakdown=sample_breakdown(),
                            info=dict(module_path='injected', commit_verified=False))

            def ocr_runner(video, info, scan):
                return [dict(page_index=0, t0_s=0.0, t1_s=1.0,
                             frame_w=640, frame_h=360, boxes=[
                                 dict(bbox_px=[64, 260, 300, 30],
                                      text='补充漏字正文', confidence=0.95)])]

            def tracking_fn(video, info, cues):
                return {c['slot_id']: dict(available=True, method='injected',
                                           points=[], stable_box=None, coverage=0.0,
                                           keys=[], anim={}, gaps=[])
                        for c in cues}

            def inpaint_runner(video, assets_dir, cues, tracking, info):
                assets_dir.mkdir(parents=True, exist_ok=True)
                clean = assets_dir / 'clean_video.mp4'
                clean.write_bytes(b'fake')
                mask = assets_dir / 'mask.json'
                mask.write_text(json.dumps({'version': 1, 'cues': cues}), encoding='utf-8')
                return dict(video_path=str(clean), audio_path=None, with_audio_path=None,
                            mask_path=str(mask), engine='local', method='injected',
                            audio_method='none', audio_lossless=False)

            built = local_pipeline.build_local_original(
                src, project, assets, job_id='ocr-job', jy=fake_jy(),
                cfg={'conversion': {'mode': 'local'}}, rea_runner=rea_runner,
                ocr_runner=ocr_runner, tracking_fn=tracking_fn,
                inpaint_runner=inpaint_runner)
            scene = built['scene']
            texts = [s['source_text'] for s in scene['slots']]
            self.assertIn('补充漏字正文', texts)
            self.assertEqual(built['report']['ocr_supplement']['status'], 'added')
            ocr_slot = next(s for s in scene['slots']
                            if s['source_text'] == '补充漏字正文')
            self.assertEqual(ocr_slot['evidence']['source'], 'supplement_ocr')
            self.assertEqual(ocr_slot['span_us'], [0, 1000000])
            self.assertTrue(any(g.get('field') == 'analysis.ocr_supplement' and
                                g.get('slot_id') == ocr_slot['slot_id']
                                for g in built['gaps']))
