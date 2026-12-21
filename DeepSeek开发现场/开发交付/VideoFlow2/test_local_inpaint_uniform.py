"""Regression tests for uniform-background de-texting residue in local_inpaint."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import local_inpaint


def _need_cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


class UniformRepairUnit(unittest.TestCase):
    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_uniform_blue_text_removed_with_tight_moving_box(self):
        cv2, np = _need_cv()
        bg = (200, 90, 30)  # BGR blue
        frame = np.zeros((240, 360, 3), dtype=np.uint8)
        frame[:, :] = bg
        # Yellow moving title and white body, antialiased via putText.
        font = cv2.FONT_HERSHEY_SIMPLEX
        tw, th = cv2.getTextSize('MOVING TITLE', font, 1.1, 3)[0]
        bw, bh = cv2.getTextSize('white body text', font, 0.9, 2)[0]
        cv2.putText(frame, 'MOVING TITLE', (40, 90), font,
                    1.1, (30, 210, 240), 3, cv2.LINE_AA)
        cv2.putText(frame, 'white body text', (55, 160), font,
                    0.9, (245, 245, 245), 2, cv2.LINE_AA)
        # Deliberately tight boxes that miss glyph edges; expansion must cover them.
        handled_title = local_inpaint._repair_uniform_text(
            frame, [40, 90 - th, tw, th], cv2, np, pad=4)
        handled_body = local_inpaint._repair_uniform_text(
            frame, [55, 160 - bh, bw, bh], cv2, np, pad=4)
        self.assertTrue(handled_title and handled_body)
        diff = np.max(np.abs(frame.astype(np.int16) - np.array(bg, dtype=np.int16)), axis=2)
        self.assertEqual(int((diff > 5).sum()), 0)

    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_complex_background_not_flat_filled(self):
        cv2, np = _need_cv()
        frame = np.zeros((200, 320, 3), dtype=np.uint8)
        for y in range(200):
            for x in range(0, 320, 20):
                val = 40 + ((x // 20 + y // 20) % 2) * 110
                frame[y:y + 1, x:x + 20] = (val, val // 2 + 20, 255 - val)
        cv2.putText(frame, 'TEXT', (90, 115), cv2.FONT_HERSHEY_SIMPLEX,
                    1.4, (255, 255, 255), 3, cv2.LINE_AA)
        original = frame.copy()
        handled = local_inpaint._repair_uniform_text(frame, [85, 70, 160, 55], cv2, np, pad=4)
        self.assertFalse(handled)
        self.assertTrue(np.array_equal(frame, original))


class UniformRepairVideo(unittest.TestCase):
    @unittest.skipUnless(_need_cv()[0], 'OpenCV/numpy 未安装')
    def test_moving_text_on_solid_blue_video_leaves_no_residue(self):
        cv2, np = _need_cv()
        ffmpeg = local_inpaint.find_ffmpeg()
        if not ffmpeg:
            self.skipTest('ffmpeg 未安装')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / 'blue.mp4'
            w, h, fps, n = 540, 960, 10, 12
            bg = (200, 90, 30)  # BGR blue
            title, body = 'MOVING TITLE', 'WHITE BODY TEXT'
            font = cv2.FONT_HERSHEY_SIMPLEX
            proc = subprocess.Popen(
                [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
                 '-s', f'{w}x{h}', '-r', str(fps), '-i', '-', '-an', '-c:v', 'mpeg4',
                 '-pix_fmt', 'yuv420p', str(video)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            boxes = {}
            for i in range(n):
                fr = np.zeros((h, w, 3), dtype=np.uint8)
                fr[:, :] = bg
                tx = 40 + i * 14
                bx = 50 + i * 9
                cv2.putText(fr, title, (tx, 170), font, 1.4, (30, 210, 240), 3, cv2.LINE_AA)
                cv2.putText(fr, body, (bx, 260), font, 1.0, (245, 245, 245), 2, cv2.LINE_AA)
                proc.stdin.write(fr.tobytes())
                if i == 0:
                    tw, th = cv2.getTextSize(title, font, 1.4, 3)[0]
                    bw, bh = cv2.getTextSize(body, font, 1.0, 2)[0]
                    boxes['S001'] = ('title', tx, 170 - th, tw, th)
                    boxes['S002'] = ('body', bx, 260 - bh, bw, bh)
            proc.stdin.close()
            if proc.wait() != 0 or not video.is_file():
                self.skipTest('无法生成合成测试视频')
            cues, tracking = [], {}
            for slot, (name, x0, y0, bw, bh) in boxes.items():
                step = 14 if slot == 'S001' else 9
                cues.append(dict(slot_id=slot, t0_us=0, t1_us=int(1e6),
                                 bbox_px=[x0, y0, bw, bh]))
                tracking[slot] = dict(points=[
                    dict(t=i / float(fps), cx=x0 + bw / 2.0 + i * step,
                         cy=y0 + bh / 2.0, w=bw, h=bh, valid=True)
                    for i in range(n)])
            info = {'width': w, 'height': h, 'display_width': w, 'display_height': h,
                    'fps': float(fps), 'duration': n / float(fps), 'rotation': 0}
            out = root / 'assets'
            res = local_inpaint.run_inpaint(
                video, out, cues, tracking, info,
                cfg={'conversion': {'inpaint': {'engine': 'local'}}}, source_hash='blue')
            cap = cv2.VideoCapture(res['video_path'])
            frames = 0
            residue = 0
            bg_arr = np.array(bg, dtype=np.int16)
            while True:
                ok, fr = cap.read()
                if not ok:
                    break
                frames += 1
                diff = np.max(np.abs(fr.astype(np.int16) - bg_arr), axis=2)
                residue += int((diff > 50).sum())
            cap.release()
            self.assertEqual(frames, n)
            self.assertLess(residue / float(frames), 5.0)


if __name__ == '__main__':
    unittest.main()
