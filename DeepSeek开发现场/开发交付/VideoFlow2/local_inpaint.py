"""Real de-subtitling / clean-plate path.

Priority:
  1. Video Subtitle Remover (VSR) when configured and available
     (``conversion.vsr_root`` / ``VF2_VSR_ROOT``, fixed upstream commit
     66241f64c1be5ea6673bb33d10862324258e97ad).  It is called as a subprocess
     with the measured subtitle regions; its output is then stripped of audio
     and the original source audio is extracted separately.
  2. Local OpenCV inpainting fallback (``cv2.inpaint``) using the exact
     per-frame text boxes derived from rea-video cues and tracking.  This is a
     geometric repair, not an AI generative restoration; its limits are
     reported in mask.json / the reconstruction report.

The original audio is always extracted from the original source and never
replaced by a vendor or model track.  Frames are re-encoded unless VSR output
already provides the video stream.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

VSR_COMMIT = '66241f64c1be5ea6673bb33d10862324258e97ad'


class LocalInpaintError(RuntimeError):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


def find_ffmpeg():
    exe = shutil.which('ffmpeg')
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _run(cmd, timeout=3600, cwd=None):
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout)


def find_vsr(cfg):
    conv = cfg.get('conversion') if isinstance(cfg.get('conversion'), dict) else {}
    inp = conv.get('inpaint') if isinstance(conv.get('inpaint'), dict) else {}
    root = ''
    for source in (conv.get('vsr_root'), inp.get('vsr_root'),
                   os.environ.get('VF2_VSR_ROOT', '')):
        if source:
            root = str(source).strip()
            break
    if not root:
        return None
    root_path = Path(root)
    if (root_path / 'backend' / 'main.py').is_file():
        return dict(root=str(root_path.resolve()), entry=str((root_path / 'backend' / 'main.py').resolve()),
                    python=str(conv.get('vsr_python') or inp.get('vsr_python')
                               or os.environ.get('VF2_VSR_PYTHON') or sys.executable),
                    mode=str(conv.get('vsr_mode') or inp.get('vsr_mode') or 'opencv'),
                    commit=VSR_COMMIT)
    return None


def _interp_box(track_points, t_sec, fallback):
    """Interpolate a tracked (cx, cy, w, h) box at t_sec."""
    pts = sorted([p for p in (track_points or []) if p.get('valid', True)],
                 key=lambda p: p['t'])
    if len(pts) < 2:
        return list(fallback)
    if t_sec <= pts[0]['t']:
        p = pts[0]
        cx, cy, w, h = p['cx'], p['cy'], p['w'], p['h']
    elif t_sec >= pts[-1]['t']:
        p = pts[-1]
        cx, cy, w, h = p['cx'], p['cy'], p['w'], p['h']
    else:
        for a, b in zip(pts, pts[1:]):
            if a['t'] <= t_sec <= b['t']:
                span = max(1e-6, b['t'] - a['t'])
                k = (t_sec - a['t']) / span
                cx = a['cx'] + (b['cx'] - a['cx']) * k
                cy = a['cy'] + (b['cy'] - a['cy']) * k
                w = a['w'] + (b['w'] - a['w']) * k
                h = a['h'] + (b['h'] - a['h']) * k
                break
        else:
            p = pts[-1]
            cx, cy, w, h = p['cx'], p['cy'], p['w'], p['h']
    return [cx - w / 2.0, cy - h / 2.0, w, h]


def _frame_boxes(cues, tracking, t_sec, t_us, pad):
    boxes = []
    for cue in cues:
        if not (cue['t0_us'] <= t_us < cue['t1_us']):
            continue
        tr = tracking.get(cue['slot_id']) if tracking else None
        if tr and tr.get('points'):
            b = _interp_box(tr['points'], t_sec, cue['bbox_px'])
        else:
            b = list(cue['bbox_px'])
        x, y, w, h = b
        boxes.append([int(math.floor(x - pad)), int(math.floor(y - pad)),
                      int(math.ceil(x + w + pad)), int(math.ceil(y + h + pad))])
    return boxes


def _merge_ranges(frames):
    ranges = []
    for f in sorted(frames):
        if ranges and f <= ranges[-1][1] + 1:
            ranges[-1][1] = f
        else:
            ranges.append([f, f])
    return ranges


def _merge_areas(boxes, width, height):
    """Merge pixel boxes into VSR -c (ymin ymax xmin xmax) regions."""
    rects = []
    for x, y, w, h in boxes:
        x0 = max(0, min(width - 1, int(math.floor(x))))
        y0 = max(0, min(height - 1, int(math.floor(y))))
        x1 = max(x0 + 1, min(width, int(math.ceil(x + w))))
        y1 = max(y0 + 1, min(height, int(math.ceil(y + h))))
        rects.append([x0, y0, x1, y1])
    rects.sort(key=lambda r: (r[1], r[0]))
    merged = []
    for r in rects:
        placed = False
        for m in merged:
            if not (r[2] < m[0] - 8 or r[0] > m[2] + 8 or r[3] < m[1] - 8 or r[1] > m[3] + 8):
                m[0], m[1] = min(m[0], r[0]), min(m[1], r[1])
                m[2], m[3] = max(m[2], r[2]), max(m[3], r[3])
                placed = True
                break
        if not placed:
            merged.append(list(r))
    return [[r[1], r[3], r[0], r[2]] for r in merged]


def _ffmpeg_extract_video(raw_video, out_video, ffmpeg):
    cmd = [ffmpeg, '-y', '-loglevel', 'error', '-i', str(raw_video),
           '-map', '0:v:0', '-an', '-c:v', 'copy', str(out_video)]
    res = _run(cmd, timeout=1800)
    if res.returncode != 0 or not Path(out_video).is_file() or Path(out_video).stat().st_size == 0:
        raise LocalInpaintError('INPAINT_REMUX_FAILED', '去除音轨失败: '
                                + (res.stderr or b'').decode('utf-8', 'replace')[-300:])


def extract_original_audio(source, out_dir, ffmpeg):
    """Extract the original audio stream without video and report the method."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    attempts = [
        ('m4a_copy', out_dir / 'original_audio.m4a',
         ['-vn', '-map', '0:a:0', '-c:a', 'copy', '-movflags', '+faststart'], False),
        ('m4a_aac', out_dir / 'original_audio.m4a',
         ['-vn', '-map', '0:a:0', '-c:a', 'aac', '-b:a', '192k'], True),
        ('wav_pcm', out_dir / 'original_audio.wav',
         ['-vn', '-map', '0:a:0', '-c:a', 'pcm_s16le'], False),
    ]
    errors = []
    for name, target, args, lossy in attempts:
        cmd = [ffmpeg, '-y', '-loglevel', 'error', '-i', str(source)] + args + [str(target)]
        try:
            res = _run(cmd, timeout=1200)
        except Exception as exc:
            errors.append(name + ': ' + type(exc).__name__)
            continue
        if res.returncode == 0 and target.is_file() and target.stat().st_size > 0:
            return dict(path=str(target), method=name, lossy=lossy,
                        lossless=(name == 'm4a_copy'), notes=[])
        target.unlink(missing_ok=True)
        errors.append(name + ': ' + (res.stderr or b'').decode('utf-8', 'replace').strip()[-160:])
    return dict(path=None, method='none', lossy=False, lossless=False, notes=errors)


def _mux_audio(video_path, audio_path, out_path, ffmpeg):
    audio_cmd = ['-c:a', 'copy']
    if str(audio_path).lower().endswith('.wav'):
        audio_cmd = ['-c:a', 'aac', '-b:a', '192k']
    cmd = [ffmpeg, '-y', '-loglevel', 'error', '-i', str(video_path), '-i', str(audio_path),
           '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy'] + audio_cmd + [str(out_path)]
    res = _run(cmd, timeout=1800)
    return res.returncode == 0 and Path(out_path).is_file() and Path(out_path).stat().st_size > 0


def _write_mask_json(assets_dir, info):
    path = Path(assets_dir) / 'mask.json'
    path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def _local_inpaint(source, out_video, cues, tracking, info, ffmpeg):
    if int(info.get('rotation') or 0) in (90, 270):
        raise LocalInpaintError('INPAINT_ROTATION_UNSUPPORTED',
                                '原视频带 90/270 度旋转元数据，本地补底未处理旋转坐标；请先转正或配置 VSR')
    cv2, np = _cv()
    if cv2 is None:
        raise LocalInpaintError('INPAINT_OPENCV_MISSING',
                                '未安装 OpenCV/numpy，无法执行本地补底；请安装 VSR 或 opencv-python-headless')
    if not ffmpeg:
        raise LocalInpaintError('INPAINT_FFMPEG_MISSING', '找不到 ffmpeg，无法写出本地补底视频')
    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        raise LocalInpaintError('INPAINT_SOURCE_UNREADABLE', 'OpenCV 无法打开原视频')
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = float(cap.get(cv2.CAP_PROP_FPS) or info.get('fps') or 30.0)
    if width <= 0 or height <= 0 or fps <= 0:
        cap.release()
        raise LocalInpaintError('INPAINT_SOURCE_UNREADABLE', '无法读取视频画幅/帧率')
    pad = int(info.get('mask_pad_px') or 4)
    out_video = Path(out_video)
    out_video.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
           '-s', '%dx%d' % (width, height), '-r', '%.6f' % fps, '-i', '-', '-an',
           '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p',
           '-movflags', '+faststart', str(out_video)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE)
    frames_log = []
    masked_frames = 0
    total = 0
    try:
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t_sec = idx / fps
            t_us = int(round(t_sec * 1e6))
            boxes = _frame_boxes(cues, tracking, t_sec, t_us, pad)
            if boxes:
                mask = np.zeros((height, width), dtype=np.uint8)
                use = []
                for x0, y0, x1, y1 in boxes:
                    x0, y0 = max(0, x0), max(0, y0)
                    x1, y1 = min(width, x1), min(height, y1)
                    if x1 <= x0 or y1 <= y0:
                        continue
                    mask[y0:y1, x0:x1] = 255
                    use.append([x0, y0, x1, y1])
                if use:
                    frame = cv2.inpaint(frame, mask, 3, cv2.INPAINT_TELEA)
                    masked_frames += 1
                    frames_log.append(dict(frame=idx, t_us=t_us, boxes=use))
            if proc.stdin is not None:
                proc.stdin.write(frame.tobytes())
            total += 1
            idx += 1
    except Exception:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
        proc.kill()
        raise
    finally:
        cap.release()
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
    stderr = proc.stderr.read() if proc.stderr is not None else b''
    rc = proc.wait()
    if rc != 0 or not out_video.is_file() or out_video.stat().st_size == 0:
        raise LocalInpaintError('INPAINT_ENCODE_FAILED', '本地补底编码失败: '
                                + stderr.decode('utf-8', 'replace')[-300:])
    return dict(method='local_opencv_telea', frames_total=total, frames_masked=masked_frames,
                frame_boxes=frames_log, ab_ranges=_merge_ranges([f['frame'] for f in frames_log]),
                width=width, height=height, fps=fps)


def _run_vsr(vsr, source, raw_out, areas, timeout=7200, runner=None):
    cmd = [vsr['python'], vsr['entry'], '-i', str(source), '-o', str(raw_out),
           '--inpaint-mode', vsr['mode']]
    for area in areas:
        cmd.extend(['-c'] + [str(int(v)) for v in area])
    started = time.time()
    if runner is not None:
        res = runner(cmd)
    else:
        res = _run(cmd, timeout=timeout, cwd=vsr['root'])
    rc = getattr(res, 'returncode', 0)
    stderr = getattr(res, 'stderr', b'') or b''
    stdout = getattr(res, 'stdout', b'') or b''
    log = dict(command=cmd, returncode=rc, elapsed_s=round(time.time() - started, 2),
               stderr_tail=stderr.decode('utf-8', 'replace')[-1200:],
               stdout_tail=stdout.decode('utf-8', 'replace')[-1200:])
    if rc != 0 or not Path(raw_out).is_file() or Path(raw_out).stat().st_size == 0:
        raise LocalInpaintError('VSR_FAILED', 'VSR 去字失败（退出码 %s）: %s' % (
            rc, log['stderr_tail'][-240:]), log)
    return log


def run_inpaint(source, out_dir, cues, tracking, info, *, cfg=None, source_hash='', runner=None):
    """Produce clean video (no audio), original audio, muxed preview and mask.json."""
    source = Path(source)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    conv = (cfg or {}).get('conversion') if isinstance(cfg, dict) and isinstance(cfg.get('conversion'), dict) else {}
    inp = conv.get('inpaint') if isinstance(conv.get('inpaint'), dict) else {}
    engine = str(inp.get('engine') or conv.get('inpaint_engine') or 'auto').strip().lower()
    if engine in ('本地', 'local', 'cv2', 'opencv', 'telea'):
        engine = 'local'
    elif engine in ('vsr', 'video-subtitle-remover'):
        engine = 'vsr'
    else:
        engine = 'auto'
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise LocalInpaintError('INPAINT_FFMPEG_MISSING',
                                '找不到 ffmpeg（可通过 imageio-ffmpeg 安装）')
    width = int(info.get('display_width') or info.get('width') or 0)
    height = int(info.get('display_height') or info.get('height') or 0)
    vsr = find_vsr(cfg or {})
    chosen = 'local'
    if engine == 'vsr':
        if not vsr:
            raise LocalInpaintError('VSR_NOT_CONFIGURED',
                                    '配置要求优先 VSR，但未找到 VSR 安装（conversion.vsr_root / VF2_VSR_ROOT）')
        chosen = 'vsr'
    elif engine == 'auto' and vsr:
        chosen = 'vsr'
    mask_info = dict(version=1, source_hash=source_hash, engine=chosen, requested_engine=engine,
                     vsr_commit=VSR_COMMIT if chosen == 'vsr' else None,
                     created_at=time.time(), cues=[], notes=[])
    raw_video = out_dir / ('.raw_clean.mp4' if chosen == 'vsr' else 'clean_video.mp4')
    stats = {}
    try:
        if chosen == 'vsr':
            areas = _merge_areas([c['bbox_px'] for c in cues], width, height)
            mask_info['vsr_areas'] = areas
            mask_info['vsr_mode'] = vsr['mode']
            mask_info['vsr_command'] = None
            log = _run_vsr(vsr, source, raw_video, areas, runner=runner)
            mask_info['vsr_command'] = log.get('command')
            mask_info['vsr_returncode'] = log.get('returncode')
            stats = dict(method='vsr_' + vsr['mode'], frames_total=None, frames_masked=None)
            mask_info['notes'].append('VSR 输出的蒙版/逐帧坐标未由上游单独导出；这里保留本次输入给 VSR 的区域与 rea-video 观测。')
        else:
            stats = _local_inpaint(source, raw_video, cues, tracking, info, ffmpeg)
            mask_info['frames'] = stats.pop('frame_boxes', [])
            mask_info['ab_ranges'] = stats.pop('ab_ranges', [])
            mask_info['notes'].append('本地补底为 OpenCV Telea 几何修补（矩形蒙版），不等同于生成式修复；复杂背景/遮挡运动可能残留或涂抹。')
        clean_video = out_dir / 'clean_video.mp4'
        if Path(raw_video).resolve() != clean_video.resolve():
            _ffmpeg_extract_video(raw_video, clean_video, ffmpeg)
            try:
                raw_video.unlink()
            except OSError:
                pass
        else:
            # Local encoder already wrote video-only output; ensure no audio stream.
            probe = _run([ffmpeg, '-y', '-loglevel', 'error', '-i', str(clean_video),
                          '-map', '0:v:0', '-an', '-c:v', 'copy', str(out_dir / '.strip_audio.mp4')])
            if probe.returncode == 0 and (out_dir / '.strip_audio.mp4').is_file():
                os.replace(out_dir / '.strip_audio.mp4', clean_video)
    except LocalInpaintError:
        raise
    except Exception as exc:
        raise LocalInpaintError('INPAINT_FAILED', '去字处理异常: ' + str(exc)[:200]) from exc

    audio = extract_original_audio(source, out_dir, ffmpeg)
    with_audio = None
    if audio.get('path'):
        candidate = out_dir / 'clean_with_audio.mp4'
        if _mux_audio(clean_video, audio['path'], candidate, ffmpeg):
            with_audio = str(candidate)
        else:
            mask_info['notes'].append('干净底片与原音的预览封装失败；草稿仍使用独立原音轨。')
    mask_info.update(
        version=1, source=str(source), source_hash=source_hash, created_at=time.time(),
        engine=chosen, method=stats.get('method'),
        output_video=str(clean_video), output_with_audio=with_audio,
        original_audio=audio.get('path'), audio_method=audio.get('method'),
        audio_lossless=audio.get('lossless'),
        cues=[dict(slot_id=c['slot_id'], t0_us=c['t0_us'], t1_us=c['t1_us'],
                   bbox_px=list(c['bbox_px'])) for c in cues],
        stats=stats, width=width, height=height,
        notes=mask_info['notes'] + ([] if audio.get('path') else ['原片未检测到可用音轨或提取失败：' + '; '.join(audio.get('notes') or [])]))
    mask_path = _write_mask_json(out_dir, mask_info)
    return dict(video_path=str(clean_video), with_audio_path=with_audio,
                audio_path=audio.get('path'), audio_method=audio.get('method'),
                audio_lossless=bool(audio.get('lossless')),
                mask_path=str(mask_path), mask=mask_info,
                engine=chosen, method=stats.get('method'))
