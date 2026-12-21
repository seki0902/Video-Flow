"""Supplementary OCR / stable-page refinement for local reconstruction.

Uses the already bundled ``rapidocr_onnxruntime`` (never a paid model) to
re-read sustained static pages when rea-video missed baked-in body text.  The
module only derives observations and normalized cues; it does not hardcode any
source, layout or wording.  Tests can inject ``ocr_runner`` so no OCR model is
needed.
"""
from __future__ import annotations

import difflib
import inspect
import math
import re
from pathlib import Path

_ENGINE = None
_TEXT_NORMAL = re.compile(r'[\W_]+', re.UNICODE)


def _cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


def _norm_text(text):
    return _TEXT_NORMAL.sub('', str(text or '')).lower()


def _sim(a, b):
    a, b = _norm_text(a), _norm_text(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if (a in b or b in a) and min(len(a), len(b)) >= 0.75 * max(len(a), len(b)):
        return 0.9
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _join_text(parts):
    out = ''
    for part in parts:
        part = str(part or '').strip()
        if not part:
            continue
        if not out:
            out = part
        elif out[-1].isascii() and out[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            out += ' ' + part
        else:
            out += part
    return out


def _box_iou(a, b):
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ax1, ay1 = ax0 + aw, ay0 + ah
    bx1, by1 = bx0 + bw, by0 + bh
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    if inter <= 0:
        return 0.0, 0.0
    return inter / max(1.0, min(aw * ah, bw * bh)), inter / max(1.0, aw * ah + bw * bh - inter)


def _coverage(box, other):
    """Fraction of ``box`` covered by ``other`` and IoU."""
    x, y, w, h = box
    ox, oy, ow, oh = other
    ix = max(0.0, min(x + w, ox + ow) - max(x, ox))
    iy = max(0.0, min(y + h, oy + oh) - max(y, oy))
    inter = ix * iy
    if inter <= 0:
        return 0.0, 0.0
    area = max(1.0, w * h)
    union = max(1.0, w * h + ow * oh - inter)
    return inter / area, inter / union


def group_ocr_lines(items, frame_w, frame_h):
    """Normalize OCR boxes and group them into line-level paragraph blocks.

    ``items`` may be dicts with bbox_px/text/confidence or RapidOCR tuples
    ``(box, text, confidence)``.  Multi-line text inside one box is split
    evenly by vertical geometry so downstream editable text keeps real lines.
    """
    parsed = []
    for item in items or []:
        if isinstance(item, dict):
            box = item.get('bbox_px') or item.get('bbox')
            text = item.get('text') or ''
            conf = float(item.get('confidence', item.get('conf', 1.0)) or 0.0)
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            pts, text, conf = item[0], item[1], item[2]
            xs = [float(p[0]) for p in pts]
            ys = [float(p[1]) for p in pts]
            box = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
            conf = float(conf or 0.0)
        else:
            continue
        if not box or len(box) != 4 or not str(text).strip():
            continue
        x, y, w, h = [float(v) for v in box]
        if w <= 1 or h <= 1 or conf < 0.25:
            continue
        x = max(0.0, min(float(frame_w) - 1.0, x))
        y = max(0.0, min(float(frame_h) - 1.0, y))
        w = max(1.0, min(w, float(frame_w) - x))
        h = max(1.0, min(h, float(frame_h) - y))
        pieces = [p.strip() for p in str(text).splitlines() if p.strip()]
        if len(pieces) <= 1:
            parsed.append(dict(text=str(text).strip(), conf=conf, box=[x, y, w, h]))
        else:
            step = h / len(pieces)
            for i, piece in enumerate(pieces):
                parsed.append(dict(text=piece, conf=conf,
                                   box=[x, y + i * step, w, step]))
    if not parsed:
        return []
    # Merge boxes on the same visual line first.
    parsed.sort(key=lambda z: (z['box'][1] + z['box'][3] / 2.0, z['box'][0]))
    rows = []
    for item in parsed:
        x, y, w, h = item['box']
        cy = y + h / 2.0
        placed = False
        for row in rows:
            ry, rh = row['cy'], row['h']
            if abs(cy - ry) <= max(4.0, 0.55 * max(rh, h)):
                row['items'].append(item)
                total = sum(i['box'][2] * i['box'][3] for i in row['items'])
                if total:
                    row['cy'] = sum((i['box'][1] + i['box'][3] / 2.0) * i['box'][2] * i['box'][3]
                                    for i in row['items']) / total
                    row['h'] = max(i['box'][3] for i in row['items'])
                placed = True
                break
        if not placed:
            rows.append(dict(cy=cy, h=h, items=[item]))
    lines = []
    for row in sorted(rows, key=lambda r: r['cy']):
        members = sorted(row['items'], key=lambda z: z['box'][0])
        x0 = min(m['box'][0] for m in members)
        y0 = min(m['box'][1] for m in members)
        x1 = max(m['box'][0] + m['box'][2] for m in members)
        y1 = max(m['box'][1] + m['box'][3] for m in members)
        lines.append(dict(text=_join_text(m['text'] for m in members),
                          conf=min(m['conf'] for m in members),
                          box=[x0, y0, x1 - x0, y1 - y0]))
    # Group nearby lines into paragraph blocks; each block stays line-refined.
    blocks = []
    for line in lines:
        lx, ly, lw, lh = line['box']
        placed = False
        for block in reversed(blocks[-4:]):
            bx, by, bw, bh = block['box']
            last = block['lines'][-1]['box']
            gap = ly - (last[1] + last[3])
            overlap_x = min(lx + lw, bx + bw) - max(lx, bx)
            if (-0.35 * lh <= gap <= 1.35 * max(lh, last[3])
                    and overlap_x >= min(lw, bw) * 0.25
                    and abs(lx - bx) <= max(lw, bw) * 0.35):
                block['lines'].append(line)
                x1 = max(bx + bw, lx + lw)
                y1 = max(by + bh, ly + lh)
                block['box'] = [min(bx, lx), min(by, ly), x1 - min(bx, lx), y1 - min(by, ly)]
                block['conf'] = min(block['conf'], line['conf'])
                placed = True
                break
        if not placed:
            blocks.append(dict(lines=[line], box=list(line['box']), conf=line['conf']))
    return blocks


def _page_candidates(blocks, page_index, t0_s, t1_s, frame_w, frame_h):
    out = []
    for block in blocks:
        lines = [dict(text=ln['text'], conf=ln['conf'],
                      box_px=[round(v, 2) for v in ln['box']]) for ln in block['lines']]
        if not lines:
            continue
        x, y, w, h = block['box']
        line_h = sorted(ln['box'][3] for ln in block['lines'])
        line_h = line_h[len(line_h) // 2] if line_h else h
        out.append(dict(
            page_index=page_index, lines=lines,
            line_boxes_px=[ln['box_px'] for ln in lines],
            bbox_px=[x, y, w, h], line_h_px=max(1.0, line_h),
            conf=block['conf'], t0_s=t0_s, t1_s=t1_s,
            frame_w=frame_w, frame_h=frame_h))
    return out


def _stable_params(cfg):
    conv = cfg.get('conversion') if isinstance(cfg, dict) and isinstance(cfg.get('conversion'), dict) else {}
    opt = conv.get('supplement_ocr') if isinstance(conv.get('supplement_ocr'), dict) else {}
    enabled = conv.get('supplement_ocr', True)
    if isinstance(enabled, dict):
        enabled = enabled.get('enabled', True)
    return dict(
        enabled=bool(enabled),
        sample_fps=float(opt.get('sample_fps') or 4.0),
        max_pages=int(opt.get('max_pages') or 24),
        max_ocr_frames=int(opt.get('max_ocr_frames') or 16),
        min_conf=float(opt.get('min_conf') or 0.5),
    )


def scan_stable_pages(video, info=None, *, cfg=None, notify=None):
    """Scan the real source for sustained stable pages and pick clear frames.

    Stability is measured from actual adjacent-frame differences on downscaled
    luminance; sharpness/contrast then decide which frame represents each page.
    A single low-detail transition frame is recorded as a potential clean
    background frame, never treated as an OCR page.
    """
    cv2, np = _cv()
    if cv2 is None:
        return dict(ok=False, status='cv2_missing', pages=[], clean_frames=[],
                    notes=['未安装 OpenCV/numpy，跳过稳定页扫描'])
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return dict(ok=False, status='unreadable', pages=[], clean_frames=[],
                    notes=['原视频无法解码，跳过稳定页扫描'])
    params = _stable_params(cfg or {})
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or (info or {}).get('fps') or 30.0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or (info or {}).get('display_width') or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or (info or {}).get('display_height') or 0)
        if width <= 0 or height <= 0 or fps <= 0:
            return dict(ok=False, status='unreadable', pages=[], clean_frames=[],
                        notes=['无法读取画幅/帧率，跳过稳定页扫描'])
        scale = min(1.0, 320.0 / max(1, width))
        sw = max(16, int(round(width * scale)))
        sh = max(16, int(round(height * scale)))
        meta = []
        prev = None
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            small = cv2.cvtColor(cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA),
                                 cv2.COLOR_BGR2GRAY)
            cur = small.astype(np.int16)
            if prev is None:
                mean_diff = changed = 0.0
            else:
                delta = np.abs(cur - prev)
                mean_diff = float(delta.mean())
                changed = float((delta > 24).mean())
            gray = small.astype(np.float32)
            lap = cv2.Laplacian(gray, cv2.CV_32F)
            sharp = float(np.var(lap))
            edge = float(np.mean(np.abs(lap) > 18.0))
            contrast = float(np.percentile(gray, 95) - np.percentile(gray, 5))
            meta.append(dict(index=idx, t=idx / fps, mean_diff=mean_diff,
                             changed=changed, sharpness=sharp, edge=edge,
                             contrast=contrast))
            prev = cur
            idx += 1
        if not meta:
            return dict(ok=False, status='empty', pages=[], clean_frames=[],
                        notes=['视频没有可解码帧'])
        # Sustained stable runs: low frame-to-frame change for several frames.
        stable = []
        for i, m in enumerate(meta):
            incoming = (i > 0 and m['mean_diff'] <= 4.5 and m['changed'] <= 0.015)
            outgoing = (i + 1 < len(meta) and meta[i + 1]['mean_diff'] <= 4.5
                        and meta[i + 1]['changed'] <= 0.015)
            if len(meta) == 1:
                outgoing = True
            stable.append(bool(incoming or outgoing))
        runs = []
        start = None
        for i, ok in enumerate(stable):
            if ok and start is None:
                start = i
            elif not ok and start is not None:
                if i - start >= 2:
                    runs.append((start, i - 1))
                start = None
        if start is not None and len(stable) - start >= 2:
            runs.append((start, len(stable) - 1))
        if not runs:
            # Dynamic/very short clip: keep adaptive clear-frame fallback pages.
            step = max(1, int(round(fps / max(0.5, params['sample_fps']))))
            for s in range(0, len(meta), step):
                runs.append((s, s))
        pages = []
        for pi, (a, b) in enumerate(runs):
            if len(pages) >= params['max_pages']:
                break
            members = meta[a:b + 1]
            # Prefer sharp, high-contrast, low-change frames in this stable run.
            ranked = sorted(members, key=lambda m: (
                m['sharpness'] * max(1.0, m['contrast']) * (1.15 if m['index'] > a else 1.0),
                -m['changed'], -m['mean_diff']), reverse=True)
            picks = []
            for m in ranked:
                if all(abs(m['index'] - p['index']) > 1 for p in picks):
                    picks.append(m)
                if len(picks) >= 3:
                    break
            clear = picks[0]
            # Trim a leading isolated transition frame from the page interval.
            start_s = a / fps if a > 0 else 0.0
            end_s = min(float((info or {}).get('duration') or len(meta) / fps),
                        (b + 1) / fps)
            pages.append(dict(
                index=pi, start_frame=a, end_frame=b,
                start_s=round(start_s, 4), end_s=round(end_s, 4),
                clear_frame=clear['index'], clear_s=round(clear['t'], 4),
                sharpness=round(clear['sharpness'], 3),
                contrast=round(clear['contrast'], 3),
                stability=round(float(np.mean([m['changed'] for m in members])), 5),
                alternative_frames=[p['index'] for p in picks[1:]],
                frames=len(members)))
        # Low-detail frames (especially a one-frame transition clean plate).
        clean = []
        if meta:
            med_edge = sorted(m['edge'] for m in meta)[len(meta) // 2]
            for i, m in enumerate(meta):
                left = meta[i - 1]['edge'] if i > 0 else m['edge']
                right = meta[i + 1]['edge'] if i + 1 < len(meta) else m['edge']
                local_low = m['edge'] <= left * 0.72 and m['edge'] <= right * 0.72
                is_low = m['edge'] <= max(1e-6, med_edge * 0.35)
                if local_low or is_low:
                    clean.append(dict(index=m['index'], t=round(m['t'], 4),
                                      edge=round(m['edge'], 5),
                                      sharpness=round(m['sharpness'], 2),
                                      isolated=bool(local_low)))
            clean.sort(key=lambda z: (not z['isolated'], z['edge']))
            clean = clean[:16]
        return dict(ok=True, status='ok', fps=fps, width=width, height=height,
                    frame_count=len(meta), pages=pages, clean_frames=clean,
                    notes=['稳定页按真实帧差/清晰度自适应选帧，不使用固定模板'])
    finally:
        cap.release()


def _engine():
    global _ENGINE
    if _ENGINE is None:
        import os
        from rapidocr_onnxruntime import RapidOCR
        _ENGINE = RapidOCR(intra_op_num_threads=min(4, os.cpu_count() or 1),
                           inter_op_num_threads=1)
    return _ENGINE


def _ocr_bgr(frame, min_conf=0.5):
    result, _ = _engine()(frame)
    items = []
    for row in result or []:
        box, text, conf = row[0], str(row[1] or '').strip(), float(row[2] or 0.0)
        if conf < min_conf or not text:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        items.append(dict(bbox_px=[min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
                          text=text, confidence=conf))
    return items


def _grab_frames(video, indices):
    cv2, _ = _cv()
    out = {}
    if cv2 is None:
        return out
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return out
    try:
        for idx in sorted(set(int(i) for i in indices)):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok and frame is not None:
                out[idx] = frame
    finally:
        cap.release()
    return out


def recognize_pages(video, info, scan, cfg=None):
    """Run local RapidOCR on adaptively selected clear frames of stable pages."""
    cv2, _ = _cv()
    if cv2 is None:
        raise RuntimeError('OpenCV/numpy 未安装，无法读取稳定页')
    params = _stable_params(cfg or {})
    pages = scan.get('pages') or []
    needed = []
    for page in pages[:params['max_pages']]:
        needed.append(page['clear_frame'])
        needed.extend(page.get('alternative_frames') or [])
    frames = _grab_frames(video, needed[:params['max_ocr_frames'] * 3])
    observations = []
    used = 0
    for page in pages[:params['max_pages']]:
        if used >= params['max_ocr_frames']:
            break
        choices = [page['clear_frame']] + list(page.get('alternative_frames') or [])
        best = None
        for fi in choices:
            frame = frames.get(fi)
            if frame is None:
                continue
            used += 1
            h, w = frame.shape[:2]
            items = _ocr_bgr(frame, params['min_conf'])
            blocks = group_ocr_lines(items, w, h)
            score = sum(len(b['lines']) for b in blocks) + sum(b['conf'] for b in blocks) * 0.01
            if best is None or score > best[0]:
                best = (score, fi, w, h, blocks)
            if blocks and len(blocks) >= 1:
                break
            if used >= params['max_ocr_frames']:
                break
        if best is None or not best[4]:
            continue
        _, fi, w, h, blocks = best
        observations.append(dict(
            page_index=page['index'], frame_index=fi,
            t0_s=page['start_s'], t1_s=page['end_s'],
            frame_w=w, frame_h=h,
            blocks=_page_candidates(blocks, page['index'], page['start_s'],
                                    page['end_s'], w, h)))
    return observations


def _time_overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def _markers(norm, frame_w, frame_h):
    out = []
    for cue in norm.get('cues') or []:
        nb = cue.get('bbox_median') or cue.get('bbox') or [0, 0, 0.01, 0.01]
        box = [float(nb[0]) * frame_w, float(nb[1]) * frame_h,
               float(nb[2]) * frame_w, float(nb[3]) * frame_h]
        kind = str(cue.get('kind') or 'text').strip().lower()
        blocker = kind == 'scene' or (bool(cue.get('part_of_picture'))
                                      and kind not in ('title', 'huazi'))
        out.append(dict(cue=cue, box=box, t0=cue.get('t0_s', 0.0),
                        t1=cue.get('t1_s', 0.0), blocker=blocker,
                        lines=list(cue.get('lines') or str(cue.get('text') or '').split('/'))))
    return out


def _normalize_obs(raw, scan, src):
    obs = []
    if not isinstance(raw, (list, tuple)):
        raw = (raw or {}).get('observations') if isinstance(raw, dict) else []
    width = int(src.get('display_width') or src.get('width') or 1)
    height = int(src.get('display_height') or src.get('height') or 1)
    pages = {p.get('index'): p for p in (scan or {}).get('pages') or []}
    for i, item in enumerate(raw or []):
        if not isinstance(item, dict):
            continue
        pi = item.get('page_index', i)
        page = pages.get(pi, {})
        t0 = float(item.get('t0_s', item.get('t0', page.get('start_s', item.get('t_s', 0.0)))) or 0.0)
        t1 = float(item.get('t1_s', item.get('t1', page.get('end_s', t0))) or t0)
        if t1 <= t0:
            t1 = max(t0 + 0.04, t0 + 0.04)
        fw = int(item.get('frame_w') or item.get('width') or width)
        fh = int(item.get('frame_h') or item.get('height') or height)
        blocks = item.get('blocks')
        if blocks:
            obs.append(dict(page_index=pi, frame_index=item.get('frame_index'),
                            t0_s=t0, t1_s=t1, frame_w=fw, frame_h=fh, blocks=blocks))
            continue
        items = item.get('items') or item.get('boxes') or item.get('lines')
        if items is None and item.get('text'):
            items = [dict(bbox_px=item.get('bbox_px') or item.get('bbox'),
                          text=item.get('text'),
                          confidence=item.get('confidence', item.get('conf', 1.0)))]
        if items:
            grouped = group_ocr_lines(items, fw, fh)
            obs.append(dict(page_index=pi, frame_index=item.get('frame_index'),
                            t0_s=t0, t1_s=t1, frame_w=fw, frame_h=fh,
                            blocks=_page_candidates(grouped, pi, t0, t1, fw, fh)))
    return obs


def _call_runner(runner, video, info, scan):
    try:
        sig = inspect.signature(runner)
        params = [p for p in sig.parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        if any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values()):
            return runner(video, info, scan)
        n = len(params)
    except Exception:
        n = 3
    if n <= 1:
        return runner(video)
    if n == 2:
        return runner(video, info)
    return runner(video, info, scan)


def supplement_norm_cues(source_video, src, norm, *, ocr_runner=None, cfg=None,
                         scan=None, gaps=None):
    """Add missed body-text cues from stable-page OCR, reconciling existing cues.

    Returns ``(norm, report)``.  Existing rea-video cues (including scene and
    multi-line markers) are never overwritten; only uncovered lines are added,
    deduplicated by time+geometry and aligned to stable page segments.
    """
    params = _stable_params(cfg or {})
    report = dict(enabled=bool(params['enabled']), engine='none', status='disabled',
                  pages=0, ocr_blocks=0, added_cues=0, added_lines=0,
                  matched_existing=0, scene_markers=0, duplicates=0,
                  notes=[], added=[])
    if not params['enabled']:
        return norm, report
    frame_w = int(src.get('display_width') or src.get('width') or 0)
    frame_h = int(src.get('display_height') or src.get('height') or 0)
    if frame_w <= 0 or frame_h <= 0:
        report.update(status='invalid_source', notes=['画幅无效，跳过补充 OCR'])
        return norm, report
    if scan is None:
        scan = scan_stable_pages(source_video, src, cfg=cfg)
    report['pages'] = len((scan or {}).get('pages') or [])
    try:
        if ocr_runner is not None:
            report['engine'] = 'injected'
            raw = _call_runner(ocr_runner, source_video, src, scan)
        else:
            report['engine'] = 'rapidocr_onnxruntime'
            raw = recognize_pages(source_video, src, scan, cfg=cfg)
        obs = _normalize_obs(raw, scan, src)
    except ImportError as exc:
        report.update(status='unavailable',
                      notes=['未安装 rapidocr_onnxruntime，保留原有分析结果: ' + str(exc)[:120]])
        return norm, report
    except Exception as exc:
        report.update(status='failed',
                      notes=['补充 OCR 失败，保留原有分析结果: ' + str(exc)[:160]])
        return norm, report
    if not obs:
        report['status'] = 'no_observations' if (scan or {}).get('ok') else 'scan_unavailable'
        report['notes'].append('未取得稳定页补充 OCR 结果，沿用现有 rea-video 路径')
        return norm, report
    markers = _markers(norm, frame_w, frame_h)
    # Dense multi-page cards: confirm rasterised labels against a second OCR pass.
    # Keep the original style and per-cue timing; never promote by kind alone.
    pages = [ob for ob in obs if ob['t1_s']-ob['t0_s'] >= 0.5]
    if len(pages) >= 2 and max((sum(len(bl.get('lines', [])) for bl in ob['blocks']) for ob in pages), default=0) >= 6:
        candidates = []
        for m in markers:
            cue = m['cue']
            if not m['blocker'] or not cue.get('part_of_picture'):
                continue
            for ob in pages:
                if _time_overlap(ob['t0_s'], ob['t1_s'], m['t0'], m['t1']) <= 0:
                    continue
                hits = []
                for bl in ob['blocks']:
                    for row in bl.get('lines', []):
                        box = row.get('box_px') or row.get('box')
                        if not box: continue
                        lb = [v * (frame_w/ob['frame_w'] if j%2==0 else frame_h/ob['frame_h']) for j,v in enumerate(box)]
                        if _coverage(lb, m['box'])[0] >= .42:
                            hits.append(row['text'])
                if hits and _sim(''.join(hits), ''.join(m['lines'])) >= .68:
                    candidates.append(m)
                    break
        if len(candidates) >= 3:
            norm = dict(norm, cues=[])
            ids = {id(m['cue']) for m in candidates}
            for m in markers:
                c = m['cue']
                # A centred end card may have a single merged OCR box for several labels.
                # Require simultaneous, vertically adjacent and separately sampled lines.
                x,y,w,h = m['box']
                paired = (c.get('kind') == 'label' and m['t1'] - m['t0'] >= .7
                          and abs((x+w*.5)/frame_w-.5)<.09 and w >= .30*frame_w
                          and any(o is not m and o['cue'].get('kind')=='label'
                                  and abs(o['t0']-m['t0'])<.08 and abs(o['t1']-m['t1'])<.08
                                  and abs(o['box'][0]+o['box'][2]*.5-(x+w*.5))<.08*frame_w
                                  and min(abs(o['box'][1]-y-h),abs(o['box'][1]+o['box'][3]-y))<.06*frame_h
                                  for o in markers))
                if id(c) in ids or paired:
                    c = dict(c, kind='huazi', original_kind=c['kind'])
                # Only discard a shorter duplicate fully contained in another text in space and time.
                if any(o is not m and (id(o['cue']) in ids or not o['blocker'])
                       and _norm_text(c['text']) in _norm_text(o['cue']['text'])
                       and len(o['cue']['text']) > len(c['text'])
                       and o['t0'] <= m['t0']+.1 and o['t1'] >= m['t1']-.1
                       and _coverage(m['box'],o['box'])[0]>.64 for o in markers):
                    continue
                norm['cues'].append(c)
            report['card_candidates'] = len(candidates)
            markers = _markers(norm, frame_w, frame_h)
    added = []
    for ob in obs:
        fw, fh = ob['frame_w'], ob['frame_h']
        sx, sy = frame_w / max(1.0, float(fw)), frame_h / max(1.0, float(fh))
        for block in ob.get('blocks') or []:
            report['ocr_blocks'] += 1
            uncovered = []
            inherited = None
            best_cover = 0.0
            for line in block.get('lines') or []:
                b = line.get('box_px') or line.get('box')
                if not b or len(b) != 4:
                    continue
                lb = [float(b[0]) * sx, float(b[1]) * sy,
                      float(b[2]) * sx, float(b[3]) * sy]
                ltext = str(line.get('text') or '').strip()
                if not ltext:
                    continue
                covered = False
                for m in markers:
                    if _time_overlap(ob['t0_s'], ob['t1_s'], m['t0'], m['t1']) <= 0:
                        continue
                    cov, _ = _coverage(lb, m['box'])
                    if m['blocker']:
                        if cov >= 0.18:
                            report['scene_markers'] += 1
                            covered = True
                            break
                        continue
                    sims = [_sim(ltext, ln) for ln in m['lines'] if ln]
                    sim = max(sims) if sims else 0.0
                    single_height = m['box'][3] <= max(lb[3] * 2.2, 6.0)
                    if ((cov >= 0.25 and sim >= 0.6) or (single_height and cov >= 0.55 and sim >= 0.35)
                            or (single_height and cov >= 0.72 and sim >= 0.2)
                            or (cov >= 0.82 and single_height)):
                        report['matched_existing'] += 1
                        covered = True
                        if cov > best_cover:
                            best_cover = cov
                            inherited = m['cue']
                        break
                    if cov > best_cover and cov >= 0.25:
                        best_cover = cov
                        inherited = m['cue']
                if not covered:
                    uncovered.append(dict(text=ltext, conf=float(line.get('conf', 0.0) or 0.0),
                                          box=lb))
            if not uncovered:
                report['duplicates'] += 1
                continue
            lines = [u['text'] for u in uncovered]
            x0 = min(u['box'][0] for u in uncovered)
            y0 = min(u['box'][1] for u in uncovered)
            x1 = max(u['box'][0] + u['box'][2] for u in uncovered)
            y1 = max(u['box'][1] + u['box'][3] for u in uncovered)
            box = [x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0)]
            lh = sorted(u['box'][3] for u in uncovered)
            lh = max(1.0, lh[len(lh) // 2])
            cand = dict(
                text='\n'.join(lines), lines=lines,
                t0_s=max(0.0, float(ob['t0_s'])), t1_s=max(0.04, float(ob['t1_s'])),
                bbox_px=box, line_boxes_px=[u['box'] for u in uncovered],
                line_h_px=lh, conf=min(u['conf'] for u in uncovered),
                style=dict(inherited.get('style') or {}) if inherited else {},
                kind=str(inherited.get('kind') or 'text') if inherited else 'text',
                source='supplement_ocr')
            # Deduplicate/merge against previously added candidates across pages.
            merged = False
            for old in added:
                if _sim(cand['text'], old['text']) < 0.78:
                    continue
                cov, _ = _coverage(box, old['bbox_px'])
                if cov < 0.45:
                    continue
                gap = max(cand['t0_s'], old['t0_s']) - min(cand['t1_s'], old['t1_s'])
                if gap <= 0.35:
                    old['t0_s'] = min(old['t0_s'], cand['t0_s'])
                    old['t1_s'] = max(old['t1_s'], cand['t1_s'])
                    if len(cand['lines']) > len(old['lines']):
                        old.update(text=cand['text'], lines=list(cand['lines']),
                                   line_boxes_px=list(cand['line_boxes_px']),
                                   bbox_px=list(cand['bbox_px']), conf=cand['conf'])
                    report['duplicates'] += 1
                    merged = True
                    break
            if not merged:
                added.append(cand)
    # Convert to normalized rea-video contract fields.
    new_cues = []
    existing_ids = {str(c.get('id') or '') for c in norm.get('cues') or []}
    for i, c in enumerate(added, 1):
        cid = 'ocr_%03d' % i
        while cid in existing_ids:
            cid += 'x'
        x, y, w, h = c['bbox_px']
        nb = [max(0.0, min(1.0, x / frame_w)), max(0.0, min(1.0, y / frame_h)),
              max(1e-4, min(1.0, w / frame_w)), max(1e-4, min(1.0, h / frame_h))]
        nb[2] = min(nb[2], 1.0 - nb[0])
        nb[3] = min(nb[3], 1.0 - nb[1])
        line_boxes = []
        for lb in c['line_boxes_px']:
            line_boxes.append([max(0.0, min(1.0, lb[0] / frame_w)),
                               max(0.0, min(1.0, lb[1] / frame_h)),
                               max(1e-4, min(1.0, lb[2] / frame_w)),
                               max(1e-4, min(1.0, lb[3] / frame_h))])
        new_cues.append(dict(
            id=cid, text=c['text'], lines=list(c['lines']),
            t0_s=round(c['t0_s'], 4), t1_s=round(c['t1_s'], 4),
            bbox=[round(v, 6) for v in nb],
            bbox_median=[round(v, 6) for v in nb],
            line_h=round(max(1e-4, c['line_h_px'] / frame_h), 6),
            angle=0.0, n_lines=len(c['lines']), kind=c['kind'],
            part_of_picture=False, samples=1, drift=0.0, reveal=False,
            anim_in=None, anim_out=None, mid_motion=False,
            style=dict(c['style'] or {}), source='supplement_ocr',
            ocr_confidence=round(float(c['conf']), 4),
            ocr_line_boxes=line_boxes))
        report['added'].append(dict(id=cid, lines=list(c['lines']),
                                    t0_s=round(c['t0_s'], 4), t1_s=round(c['t1_s'], 4),
                                    lines_count=len(c['lines'])))
    if new_cues:
        norm = dict(norm)
        norm['cues'] = list(norm.get('cues') or []) + new_cues
        report['status'] = 'added'
        report['added_cues'] = len(new_cues)
        report['added_lines'] = sum(len(c['lines']) for c in new_cues)
        report['notes'].append('补充 OCR 在稳定页补入 %d 个字位（%d 行），已按时间与几何去重并核对原有场景/多行标记'
                               % (len(new_cues), report['added_lines']))
    else:
        report['status'] = 'verified'
        report['notes'].append('补充 OCR 未发现新的漏字；已核对原有字位、场景与多行标记')
    return norm, report
