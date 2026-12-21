"""Best-effort real frame tracking for text layers and animation curves.

The tracker reads the source video frame by frame (never generated data) and
measures the on-screen text box for each cue.  It uses the measured fill /
stroke colours from rea-video when available (colour mask), otherwise an edge
template fallback.  Low-confidence or occluded frames are reported as gaps and
are never turned into invented keyframes.

Reused concepts (not code): coordinate normalisation and keyframe conventions
from the reference report; video-subtitle-remover's sampled/frame-range mask
handling (Apache-2.0, see THIRD_PARTY_NOTICES.md).
"""
from __future__ import annotations

import math
from pathlib import Path

import scene as scene_mod


def _cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except Exception:
        return None, None


def _hex_bgr(value):
    if not isinstance(value, str) or len(value) != 7 or not value.startswith('#'):
        return None
    try:
        r = int(value[1:3], 16)
        g = int(value[3:5], 16)
        b = int(value[5:7], 16)
    except ValueError:
        return None
    return (b, g, r)


def _color_mask(cv2, np, gray_or_bgr, colors, tol=68):
    """Return bool mask of pixels close to any target BGR colour."""
    if not colors:
        return None
    img = gray_or_bgr.astype(np.int16)
    mask = np.zeros(img.shape[:2], dtype=bool)
    for color in colors:
        if color is None:
            continue
        if img.ndim == 2:
            # Grayscale frame: compare luminance of the colour.
            lum = int(0.114 * color[0] + 0.587 * color[1] + 0.299 * color[2])
            mask |= np.abs(img - lum) <= tol
        else:
            diff = np.abs(img - np.array(color, dtype=np.int16)[None, None, :])
            # Euclidean distance with a generous tolerance for anti-aliasing.
            dist = np.sqrt((diff.astype(np.float32) ** 2).sum(axis=2))
            mask |= dist <= tol
    return mask


def _clamp_box(x0, y0, x1, y1, w, h):
    x0 = max(0, min(w - 1, int(round(x0))))
    y0 = max(0, min(h - 1, int(round(y0))))
    x1 = max(x0 + 1, min(w, int(round(x1))))
    y1 = max(y0 + 1, min(h, int(round(y1))))
    return x0, y0, x1, y1


def _measure_color(cv2, np, roi, colors, base_rect, prev_center, roi_origin, small_w, small_h,
                   ref_count, base_w, base_h, tol=68):
    """Measure one frame ROI using colour mask restricted around predicted centre."""
    x0r, y0r, x1r, y1r = base_rect
    mask = _color_mask(cv2, np, roi, colors, tol=tol)
    if mask is None:
        return None
    ph, pw = mask.shape[:2]
    cx_prev = prev_center[0] - roi_origin[0]
    cy_prev = prev_center[1] - roi_origin[1]
    margin_x = max(base_w * 1.1, 0.09 * small_w) + 8
    margin_y = max(base_h * 1.1, 0.09 * small_h) + 8
    win = np.zeros((ph, pw), dtype=bool)
    wx0 = max(0, int(math.floor(cx_prev - margin_x)))
    wx1 = min(pw, int(math.ceil(cx_prev + margin_x)))
    wy0 = max(0, int(math.floor(cy_prev - margin_y)))
    wy1 = min(ph, int(math.ceil(cy_prev + margin_y)))
    if wx1 - wx0 < 2 or wy1 - wy0 < 2:
        return None
    win[wy0:wy1, wx0:wx1] = True
    m = mask & win
    ys, xs = np.nonzero(m)
    count = int(len(xs))
    if count < 6:
        return None
    low = np.percentile(xs, 2)
    high = np.percentile(xs, 98)
    x0, x1 = int(math.floor(low)), int(math.ceil(high)) + 1
    low_y = np.percentile(ys, 2)
    high_y = np.percentile(ys, 98)
    y0, y1 = int(math.floor(low_y)), int(math.ceil(high_y)) + 1
    bw = max(1, x1 - x0)
    bh = max(1, y1 - y0)
    # Reject a sliver of background sharing the fill colour.
    if bw > 0.92 * small_w or bh > 0.92 * small_h:
        return None
    scale = bh / max(1.0, base_h)
    if scale < 0.25 or scale > 2.2:
        return None
    ratio = count / max(1.0, ref_count * (scale ** 2))
    score = max(0.0, min(1.0, ratio))
    cx_roi = (x0 + x1) / 2.0
    cy_roi = (y0 + y1) / 2.0
    clipped = (x0 <= wx0 + 1 or x1 >= wx1 - 1 or y0 <= wy0 + 1 or y1 >= wy1 - 1)
    if clipped:
        score *= 0.5
    return dict(cx=roi_origin[0] + cx_roi, cy=roi_origin[1] + cy_roi,
                w=bw, h=bh, scale=scale, score=score, count=count,
                x=roi_origin[0] + x0, y=roi_origin[1] + y0)


def _template_track(cv2, np, frames, ref_index, base_rect, roi_origin, small_w, small_h):
    """Edge-template multi-scale fallback when colours are unavailable."""
    ref = frames[ref_index][1]
    x0, y0, x1, y1 = [int(v) for v in base_rect]
    x0 = max(0, min(ref.shape[1] - 2, x0))
    y0 = max(0, min(ref.shape[0] - 2, y0))
    x1 = max(x0 + 2, min(ref.shape[1], x1))
    y1 = max(y0 + 2, min(ref.shape[0], y1))
    tpl = cv2.Canny(ref[y0:y1, x0:x1], 60, 160)
    if int((tpl > 0).sum()) < 8:
        return []
    base_h = max(1, y1 - y0)
    base_cx_small = roi_origin[0] + (x0 + x1) / 2.0
    base_cy_small = roi_origin[1] + (y0 + y1) / 2.0
    out = []
    scales = [0.55, 0.62, 0.7, 0.78, 0.86, 0.94, 1.0, 1.08, 1.18, 1.3, 1.45, 1.6]
    for t, roi in frames:
        edge = cv2.Canny(roi, 60, 160)
        best = None
        for s in scales:
            tw = int(round(tpl.shape[1] * s))
            th = int(round(tpl.shape[0] * s))
            if tw < 3 or th < 3 or tw >= roi.shape[1] or th >= roi.shape[0]:
                continue
            tp = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_NEAREST)
            if int((tp > 0).sum()) < 6:
                continue
            res = cv2.matchTemplate(edge, tp, cv2.TM_CCOEFF_NORMED)
            _, maxv, _, maxloc = cv2.minMaxLoc(res)
            if best is None or maxv > best[0]:
                best = (float(maxv), s, maxloc, tw, th)
            if maxv >= 0.72:
                break
        if best is None or best[0] < 0.18:
            out.append(dict(t=t, cx=base_cx_small, cy=base_cy_small,
                            w=tpl.shape[1], h=tpl.shape[0], scale=1.0,
                            score=0.0, count=0, x=x0 + roi_origin[0], y=y0 + roi_origin[1],
                            valid=False))
            continue
        maxv, s, loc, tw, th = best
        cx = roi_origin[0] + loc[0] + tw / 2.0
        cy = roi_origin[1] + loc[1] + th / 2.0
        out.append(dict(t=t, cx=cx, cy=cy, w=tw, h=th, scale=s,
                        score=max(0.0, min(1.0, maxv)),
                        count=int((tp > 0).sum()), x=roi_origin[0] + loc[0],
                        y=roi_origin[1] + loc[1], valid=maxv >= 0.35))
    return out


def _simplify(points, tolerance):
    """Ramer-Douglas-Peucker on [(t, value)] with vertical residual tolerance."""
    if len(points) <= 2:
        return list(points)
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        ti, vi = points[i]
        tj, vj = points[j]
        best_err, best_k = -1.0, None
        for k in range(i + 1, j):
            tk, vk = points[k]
            expect = vi + (vj - vi) * ((tk - ti) / (tj - ti) if tj != ti else 0)
            err = abs(vk - expect)
            if err > best_err:
                best_err, best_k = err, k
        if best_err > tolerance and best_k is not None:
            keep.add(best_k)
            stack.extend([(i, best_k), (best_k, j)])
    return [points[k] for k in sorted(keep)]


def _keys_with_endpoints(points, prop, t0_us, t1_us, tolerance):
    if len(points) < 2:
        return []
    # Keep one value per timestamp.
    dedup = {}
    for t, v in points:
        dedup[int(t)] = float(v)
    ordered = sorted(dedup.items())
    kept = _simplify(ordered, tolerance)
    if not kept:
        return []
    out = []
    if kept[0][0] > t0_us + 1000:
        out.append(dict(prop=prop, t_us=int(t0_us), value=kept[0][1]))
    for t, v in kept:
        out.append(dict(prop=prop, t_us=int(max(t0_us, min(t1_us, t))), value=v))
    if kept[-1][0] < t1_us - 1000:
        out.append(dict(prop=prop, t_us=int(t1_us), value=kept[-1][1]))
    return out


def _fit_motion(cue, points, stable_box, canvas_w, canvas_h, coverage):
    gaps = []
    keys = []
    anim = dict(cue.get('anim') or {})
    valid = [p for p in points if p.get('valid', True) and p.get('score', 0) >= 0.3]
    t0_us, t1_us = int(cue['t0_us']), int(cue['t1_us'])
    if len(valid) < 3 or coverage < 0.45:
        gaps.append(dict(slot_id=cue['slot_id'], field='motion.trajectory',
                         reason='逐帧文本轨迹观测不足，未生成运动关键帧',
                         coverage=round(coverage, 3), observations=len(valid),
                         range_us=[t0_us, t1_us]))
        return keys, anim, gaps
    base_cx = (stable_box[0] + stable_box[2]) / 2.0
    base_cy = (stable_box[1] + stable_box[3]) / 2.0
    # Position curves (half-canvas units, matching pyJianYingDraft conventions).
    xs = sorted((p['t'], 2.0 * p['cx'] / canvas_w - 1.0) for p in valid)
    ys = sorted((p['t'], 1.0 - 2.0 * p['cy'] / canvas_h) for p in valid)
    xs_px = [(t, 2.0 * p['cx']) for p in valid for t in [p['t']]]
    # Convert tolerance from 1.5 px into normalized units (1.0 == half canvas width).
    tol_x = 3.0 / max(1.0, canvas_w)
    tol_y = 3.0 / max(1.0, canvas_h)
    dx = max(p['cx'] for p in valid) - min(p['cx'] for p in valid)
    dy = max(p['cy'] for p in valid) - min(p['cy'] for p in valid)
    moved = False
    if dx > max(2.0, 0.002 * canvas_w):
        keys.extend(_keys_with_endpoints(
            [(p['t'] * 1e6, 2.0 * p['cx'] / canvas_w - 1.0) for p in valid],
            'position_x', t0_us, t1_us, tol_x))
        moved = True
    if dy > max(2.0, 0.002 * canvas_h):
        keys.extend(_keys_with_endpoints(
            [(p['t'] * 1e6, 1.0 - 2.0 * p['cy'] / canvas_h) for p in valid],
            'position_y', t0_us, t1_us, tol_y))
        moved = True
    # Scale curve from tracked height ratio relative to the stable box.
    scales = [p['scale'] for p in valid]
    if cue.get('reveal'):
        gaps.append(dict(slot_id=cue['slot_id'], field='motion.reveal',
                         reason='逐字显露的宽度变化被识别为 reveal，未用其拟合缩放曲线',
                         range_us=[t0_us, t1_us]))
    elif max(scales) - min(scales) > 0.04:
        pts = [(p['t'] * 1e6, max(0.05, min(4.0, float(p['scale'])))) for p in valid]
        skeys = _keys_with_endpoints(pts, 'scale_x', t0_us, t1_us, 0.012)
        for k in skeys:
            keys.append(dict(prop='scale_x', t_us=k['t_us'], value=k['value']))
            keys.append(dict(prop='scale_y', t_us=k['t_us'], value=k['value']))
    if moved or any(k['prop'].startswith('scale') for k in keys):
        # Numeric curves take precedence over label-derived native animation.
        anim = dict(in_=None, out=None, tracked=True)
    return keys, anim, gaps


def _merge_anim(raw):
    out = {}
    for side, key in (('in', 'anim_in'), ('out', 'anim_out')):
        a = raw.get(key) if isinstance(raw.get(key), dict) else None
        if a and a.get('kind'):
            out[side] = dict(kind=str(a['kind']),
                             duration_us=int(raw.get('duration_us') or 0))
    return out


def track_cues(video, info, cues, *, target_fps=10.0, max_width=640):
    """Track all cues on the source video.

    Returns ``{slot_id: track}`` where track holds points (pixels), stable box,
    coverage, keys, anim and gaps.  When OpenCV is missing or the video rotates
    metadata, an explicit unavailable result with gaps is returned.
    """
    cv2, np = _cv()
    result = {}
    if cv2 is None:
        for cue in cues:
            result[cue['slot_id']] = dict(
                available=False, points=[], stable_box=list(cue['bbox_median_px']),
                coverage=0.0, keys=[], anim={},
                gaps=[dict(slot_id=cue['slot_id'], field='motion.tracking',
                           reason='未安装 OpenCV/numpy，无法读取帧轨迹；仅保留静态框与标签')],
                method='unavailable')
        return result
    video = Path(video)
    if int(info.get('rotation') or 0) in (90, 270):
        for cue in cues:
            result[cue['slot_id']] = dict(
                available=False, points=[], stable_box=list(cue['bbox_median_px']),
                coverage=0.0, keys=[], anim={},
                gaps=[dict(slot_id=cue['slot_id'], field='motion.rotation_metadata',
                           reason='原视频带 90/270 度旋转元数据，OpenCV 跟踪未处理旋转，未生成轨迹关键帧')],
                method='unavailable')
        return result
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        for cue in cues:
            result[cue['slot_id']] = dict(
                available=False, points=[], stable_box=list(cue['bbox_median_px']),
                coverage=0.0, keys=[], anim={},
                gaps=[dict(slot_id=cue['slot_id'], field='motion.tracking',
                           reason='OpenCV 无法打开视频，未生成轨迹关键帧')],
                method='unavailable')
        return result
    try:
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or info.get('width') or 0)
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or info.get('height') or 0)
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or info.get('fps') or 30.0)
        if src_w <= 0 or src_h <= 0:
            raise ValueError('video dimensions unavailable')
        small_scale = min(1.0, float(max_width) / float(src_w))
        sw = max(16, int(round(src_w * small_scale)))
        sh = max(16, int(round(src_h * small_scale)))
        disp_w = float(info.get('display_width') or info.get('width') or src_w)
        disp_h = float(info.get('display_height') or info.get('height') or src_h)
        # Cue boxes are in display pixels; scale to actual frame then to small frame.
        ax = src_w / disp_w
        ay = src_h / disp_h
        sx = sw / float(src_w)
        sy = sh / float(src_h)
        step = max(1, int(round(src_fps / max(1.0, target_fps))))
        windows = []
        for cue in cues:
            t0 = cue['t0_us'] / 1e6
            t1 = cue['t1_us'] / 1e6
            x, y, w, h = cue['bbox_px']
            ux = (cue.get('bbox_union_px') or cue['bbox_px'])
            ux0 = min(x, ux[0]) * ax * sx
            uy0 = min(y, ux[1]) * ay * sy
            ux1 = (max(x + w, ux[0] + ux[2])) * ax * sx
            uy1 = (max(y + h, ux[1] + ux[3])) * ay * sy
            pad_x = max(6.0, (ux1 - ux0) * 0.35)
            pad_y = max(6.0, (uy1 - uy0) * 0.6)
            rx0, ry0, rx1, ry1 = _clamp_box(ux0 - pad_x, uy0 - pad_y,
                                            ux1 + pad_x, uy1 + pad_y, sw, sh)
            windows.append(dict(cue=cue, t0=t0, t1=t1,
                                roi_origin=(rx0, ry0), roi=(rx0, ry0, rx1, ry1)))
        frames = {w['cue']['slot_id']: [] for w in windows}
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % step == 0:
                t = idx / src_fps
                small = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                for w in windows:
                    if w['t0'] - 0.25 <= t <= w['t1'] + 0.25:
                        rx0, ry0, rx1, ry1 = w['roi']
                        crop_gray = gray[ry0:ry1, rx0:rx1].copy()
                        crop_bgr = small[ry0:ry1, rx0:rx1].copy()
                        frames[w['cue']['slot_id']].append((t, crop_gray, crop_bgr))
            idx += 1
    finally:
        cap.release()

    inv_sx = 1.0 / sx
    inv_sy = 1.0 / sy
    for w in windows:
        cue = w['cue']
        sid = cue['slot_id']
        roi_x0, roi_y0, roi_x1, roi_y1 = w['roi']
        flist = frames.get(sid) or []
        if not flist:
            result[sid] = dict(
                available=False, points=[], stable_box=list(cue['bbox_median_px']),
                coverage=0.0, keys=[], anim={},
                gaps=[dict(slot_id=sid, field='motion.tracking', reason='该时段未解出可用帧',
                           range_us=[cue['t0_us'], cue['t1_us']])],
                method='unavailable')
            continue
        t0, t1 = w['t0'], w['t1']
        mid = (t0 + t1) / 2.0
        ref_index = min(range(len(flist)), key=lambda i: abs(flist[i][0] - mid))
        # Stable base rect inside ROI (small coords), from rea bbox_median/bbox.
        bx, by, bw, bh = cue['bbox_px'] if not cue.get('bbox_median_px') else cue['bbox_median_px']
        base_sx0 = max(roi_x0, bx * ax * sx)
        base_sy0 = max(roi_y0, by * ay * sy)
        base_sx1 = min(roi_x1, (bx + bw) * ax * sx)
        base_sy1 = min(roi_y1, (by + bh) * ay * sy)
        if base_sx1 - base_sx0 < 3 or base_sy1 - base_sy0 < 3:
            base_sx0, base_sy0, base_sx1, base_sy1 = roi_x0, roi_y0, roi_x1, roi_y1
        base_rect = (int(base_sx0 - roi_x0), int(base_sy0 - roi_y0),
                     int(base_sx1 - roi_x0), int(base_sy1 - roi_y0))
        base_w = base_rect[2] - base_rect[0]
        base_h = base_rect[3] - base_rect[1]
        style = cue.get('style') or {}
        fill_bgr = _hex_bgr(style.get('fill'))
        stroke_bgr = _hex_bgr(style.get('stroke'))
        # Prefer the measured glyph fill; a dark stroke often matches the
        # background, so add it only when the fill alone finds no glyph pixels.
        colors = [fill_bgr] if fill_bgr else []
        ref_roi_bgr = flist[ref_index][2]
        ref_roi_gray = flist[ref_index][1]
        method = 'color_mask'
        roi_mask_rect = np.zeros(ref_roi_bgr.shape[:2], dtype=bool)
        roi_mask_rect[base_rect[1]:base_rect[3], base_rect[0]:base_rect[2]] = True

        def _ref_count_for(cols):
            if not cols:
                return 0, None
            mask = _color_mask(cv2, np, ref_roi_bgr, cols, tol=68)
            return int((mask & roi_mask_rect).sum()), mask

        ref_count, ref_mask = _ref_count_for(colors)
        if ref_count < 12 and stroke_bgr and stroke_bgr not in colors:
            colors = colors + [stroke_bgr]
            ref_count, ref_mask = _ref_count_for(colors)
        if ref_count < 12 and fill_bgr and stroke_bgr:
            # Try the stroke alone as a last colour-based chance.
            colors = [stroke_bgr]
            ref_count, ref_mask = _ref_count_for(colors)
        if ref_count < 12 or not colors:
            method = 'edge_template'
            # Convert base rect to ROI absolute small coords for _template_track.
            abs_rect = (roi_x0 + base_rect[0], roi_y0 + base_rect[1],
                        roi_x0 + base_rect[2], roi_y0 + base_rect[3])
            # _template_track expects base_rect relative to ROI? It indexes ref[y0:y1]
            # directly, so pass the relative rect but ROI-origin for coordinates.
            pts = _template_track(cv2, np, [(t, g) for t, g, _b in flist], ref_index,
                                  base_rect, (roi_x0, roi_y0), sw, sh)
            points = pts
        else:
            points = []
            center_small = (roi_x0 + (base_rect[0] + base_rect[2]) / 2.0,
                            roi_y0 + (base_rect[1] + base_rect[3]) / 2.0)
            ref_center_small = tuple(center_small)
            measured = {}
            for pass_order in (range(ref_index, len(flist)),
                               range(ref_index - 1, -1, -1)):
                center_small = ref_center_small
                for i in pass_order:
                    t, _g, roi_bgr = flist[i]
                    m = _measure_color(cv2, np, roi_bgr, colors, base_rect, center_small,
                                       (roi_x0, roi_y0), sw, sh, ref_count, base_w, base_h)
                    if m is None:
                        measured[i] = dict(t=t, cx=center_small[0], cy=center_small[1],
                                           w=base_w, h=base_h, scale=1.0, score=0.0,
                                           count=0, x=roi_x0 + base_rect[0],
                                           y=roi_y0 + base_rect[1], valid=False)
                    else:
                        # Convert small-frame coordinates back to actual frame pixels.
                        cx_actual = m['cx'] * inv_sx
                        cy_actual = m['cy'] * inv_sy
                        m = dict(t=t, cx=cx_actual, cy=cy_actual,
                                 w=m['w'] * inv_sx, h=m['h'] * inv_sy,
                                 scale=m['scale'], score=m['score'], count=m['count'],
                                 x=m['x'] * inv_sx, y=m['y'] * inv_sy,
                                 valid=m['score'] >= 0.28)
                        measured[i] = m
                        if m['valid']:
                            center_small = (m['cx'] * sx, m['cy'] * sy)
            points = [measured[i] for i in sorted(measured)]
        # Normalise points to actual pixels and clip to display canvas.
        norm_points = []
        for p in points:
            # color_mask already converted; template points are small coords.
            if method == 'edge_template':
                cx = p['cx'] * inv_sx
                cy = p['cy'] * inv_sy
                ww = p['w'] * inv_sx
                hh = p['h'] * inv_sy
                x = p['x'] * inv_sx
                y = p['y'] * inv_sy
                scale = p['scale']
            else:
                cx, cy, ww, hh, x, y, scale = p['cx'], p['cy'], p['w'], p['h'], p['x'], p['y'], p['scale']
            norm_points.append(dict(t=p['t'], cx=cx, cy=cy, w=ww, h=hh,
                                    scale=scale, score=p['score'], count=p['count'],
                                    x=x, y=y, valid=bool(p.get('valid'))))
        expected = max(1, int(round((t1 - t0) * target_fps)))
        valid_points = [p for p in norm_points if p['valid']]
        coverage = min(1.0, len(valid_points) / float(expected))
        # Stable box from observations around the middle of the cue.
        mid_lo, mid_hi = t0 + (t1 - t0) * 0.25, t0 + (t1 - t0) * 0.75
        mid_pts = [p for p in valid_points if mid_lo <= p['t'] <= mid_hi]
        if not mid_pts:
            mid_pts = valid_points
        if len(mid_pts) >= 2:
            cxs = sorted(p['cx'] for p in mid_pts)
            cys = sorted(p['cy'] for p in mid_pts)
            ws = sorted(p['w'] for p in mid_pts)
            hs = sorted(p['h'] for p in mid_pts)
            med = lambda a: a[len(a) // 2]
            scx, scy, sw_px, sh_px = med(cxs), med(cys), med(ws), med(hs)
            sx0 = max(0.0, scx - sw_px / 2.0)
            sy0 = max(0.0, scy - sh_px / 2.0)
            sx1 = min(disp_w, scx + sw_px / 2.0)
            sy1 = min(disp_h, scy + sh_px / 2.0)
            stable_box = [int(round(sx0)), int(round(sy0)), int(round(sx1)), int(round(sy1))]
            if stable_box[2] <= stable_box[0] or stable_box[3] <= stable_box[1]:
                stable_box = list(cue['bbox_median_px'])
        else:
            stable_box = list(cue['bbox_median_px'])
        # Keep stable box inside canvas.
        stable_box[0] = max(0, min(int(disp_w) - 1, int(stable_box[0])))
        stable_box[1] = max(0, min(int(disp_h) - 1, int(stable_box[1])))
        stable_box[2] = max(stable_box[0] + 1, min(int(disp_w), int(stable_box[2])))
        stable_box[3] = max(stable_box[1] + 1, min(int(disp_h), int(stable_box[3])))
        fit_cue = dict(cue, bbox_px=stable_box)
        keys, anim, gaps = _fit_motion(fit_cue, norm_points, stable_box, disp_w, disp_h, coverage)
        if cue.get('angle') and abs(float(cue['angle'])) >= 2.0:
            gaps.append(dict(slot_id=sid, field='motion.rotation_curve',
                             reason='检测到倾斜/旋转文字，仅写入静态旋转角度，未拟合逐帧旋转曲线',
                             angle=float(cue['angle'])))
        if len(valid_points) < max(2, 0.6 * len(norm_points)):
            gaps.append(dict(slot_id=sid, field='motion.occlusion_or_confidence',
                             reason='部分帧轨迹置信度低或可能被遮挡',
                             valid_frames=len(valid_points), total_frames=len(norm_points)))
        result[sid] = dict(available=True, points=norm_points, stable_box=stable_box,
                          coverage=round(coverage, 3), keys=keys, anim=anim,
                          gaps=gaps, method=method, ref_index=ref_index)
    return result
