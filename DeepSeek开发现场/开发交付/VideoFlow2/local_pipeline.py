"""Local source video -> real rea-video analysis -> clean plate -> editable Jianying draft.

This is the local replacement for the vendor-only intake.  It always reads
actual observations produced by rea-video for the specific source video; there
is no template, no fixed layout and no baked-text fallback.  Unrecoverable
details (font family, per-word highlight timing, occluded motion, exact
inpaint reconstruction) are recorded as explicit gaps in the report and scene
metadata instead of being silently invented.
"""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from fractions import Fraction
from pathlib import Path

import draft
import local_inpaint
import local_refine
import local_tracking
import rea_bridge
import scene as scene_mod

import re as _re
_HEX = _re.compile(r'^#[0-9a-fA-F]{6}$')
_SIZE_CALIBRATION = 'vf2-default-unverified-v1: size_jy = line_h_px / frame_h * 150'

ROLE_PRIORITY = {'title': 30, 'huazi': 25, 'counter': 20, 'label': 15,
                 'subtitle': 10, 'text': 8}


class LocalRebuildError(RuntimeError):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.name + uuid.uuid4().hex)
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _hex(value, default=None):
    if isinstance(value, str) and _HEX.fullmatch(value):
        return value.lower()
    return default


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _role_from_kind(kind):
    kind = str(kind or 'text')
    if kind in ('title', 'huazi', 'label', 'subtitle', 'counter'):
        return kind
    return 'text'


def _style_from_cue(cue, frame_h):
    raw = cue.get('style') if isinstance(cue.get('style'), dict) else {}
    line_h_px = max(4.0, float(cue.get('line_h_px') or 4.0))
    size_jy = _clamp(round(line_h_px / max(1.0, float(frame_h)) * 150.0, 2), 1.0, 300.0)
    bold = bool(raw.get('bold')) or float(raw.get('weight') or 0) > 0.2
    fill = _hex(raw.get('fill'), '#ffffff')
    stroke_fill = _hex(raw.get('stroke'))
    stroke_ratio = max(0.0, float(raw.get('stroke_ratio') or 0.0))
    stroke_width = 0.0
    if stroke_fill:
        # Border UI width is not calibrated by upstream; documented approx.
        stroke_width = _clamp(round(stroke_ratio * line_h_px * 5.0, 2), 1.0, 100.0)
        if stroke_width <= 0:
            stroke_width = 1.0
    style = dict(
        font_ref='DEFAULT', size_jy=size_jy, bold=bold, fill=fill,
        letter_spacing=0, line_spacing=0,
        italic=False, underline=False, alpha=1.0,
        font_family=None, font_confidence=0.0,
        size_px=round(line_h_px, 2), line_h_px=round(line_h_px, 2),
        stroke_fill=stroke_fill or None, stroke_ratio=round(stroke_ratio, 4),
        stroke_width=stroke_width,
        box=bool(raw.get('box')),
        box_color=_hex(raw.get('box_color'), '#000000') if raw.get('box') else None,
        box_alpha=1.0, box_round_radius=0.0,
        weight=float(raw.get('weight') or 0.0),
        gradient=bool(raw.get('gradient')),
        multicolor=bool(raw.get('multicolor')),
        highlight=_hex(raw.get('highlight')),
        align=1, vertical=False, auto_wrapping=False, max_line_width=0.82,
        calibration=_SIZE_CALIBRATION,
    )
    return style


def build_scene_from_observations(norm, *, job_id, source_hash, frame_w, frame_h,
                                   frame_fps, frame_fps_den, duration_us):
    """Map validated real rea-video observations to the editable scene contract.

    Returns (styles, slots, cues, gaps).  ``cues`` keeps internal pixel boxes as
    [x, y, w, h] for tracking/inpainting; slots use the scene contract's
    [left, top, right, bottom].
    """
    styles = {}
    slots = []
    cues = []
    gaps = []
    included = []
    for cue in sorted(norm['cues'], key=lambda c: (c['t0_s'], c['bbox'][1], c['bbox'][0])):
        raw_kind = str(cue.get('kind') or 'text')
        kind_norm = raw_kind.strip().lower()
        part_of_picture = bool(cue.get('part_of_picture'))
        # rea-video marks baked-in text as part_of_picture even on pure-colour
        # graphic cards whose cues are explicitly typed title/huazi.  Keep those
        # explicit graphic-card candidates as editable text, while scene text and
        # ordinary picture text (subtitle/text/label/... marked part_of_picture)
        # stay excluded.
        explicit_card = kind_norm in ('title', 'huazi')
        if kind_norm == 'scene' or (part_of_picture and not explicit_card):
            gaps.append(dict(slot_id=None, field='analysis.excluded_scene_text',
                             reason=('画面内文字（kind=scene）不是后期文字层，未生成独立文字轨'
                                     if kind_norm == 'scene' else
                                     '画面内文字（part_of_picture=true 且 kind=%s 非 title/huazi 图文候选）'
                                     '不是后期文字层，未生成独立文字轨' % raw_kind),
                             source_id=cue['id'], kind=cue.get('kind'),
                             part_of_picture=part_of_picture,
                             text=cue['text'], range_s=[cue['t0_s'], cue['t1_s']]))
            continue
        included.append(cue)
    for idx, cue in enumerate(included, 1):
        sid = 'S%03d' % idx
        role = _role_from_kind(cue.get('kind'))
        text = cue['text']
        # Cue rows are the OCR lines; keep the literal line breaks editable.
        lines = cue.get('lines') or text.split('/')
        text = '\n'.join(str(x) for x in lines if str(x) != '')
        if not text.strip():
            continue
        if cue.get('part_of_picture'):
            # Kept despite part_of_picture=true: record the classification
            # uncertainty explicitly so downstream report/review can see it.
            gaps.append(dict(slot_id=sid, field='analysis.part_of_picture_uncertainty',
                             level='manual', source_id=cue['id'], kind=cue.get('kind'),
                             part_of_picture=True, text=cue['text'],
                             range_s=[cue['t0_s'], cue['t1_s']],
                             reason='rea-video 将该 cue 标记为 part_of_picture=true（可能为画面内图文卡片），'
                                    '但 kind=%s 属于明确图文候选，已保留为独立文字层；'
                                    '是否为后期文字层及去字/拆分方式存在不确定性，需人工核对'
                                    % str(cue.get('kind') or 'text')))
        t0_us = int(round(cue['t0_s'] * 1e6))
        t1_us = int(round(cue['t1_s'] * 1e6))
        t0_us = max(0, min(duration_us - 1, t0_us))
        t1_us = max(t0_us + 1, min(duration_us, t1_us))
        # normalized bbox -> pixel [x, y, w, h]
        nb = cue['bbox']
        nm = cue.get('bbox_median') or nb
        x = int(round(nm[0] * frame_w))
        y = int(round(nm[1] * frame_h))
        w = int(round(nm[2] * frame_w))
        h = int(round(nm[3] * frame_h))
        x = _clamp(x, 0, max(0, frame_w - 1))
        y = _clamp(y, 0, max(0, frame_h - 1))
        w = max(1, min(w, frame_w - x))
        h = max(1, min(h, frame_h - y))
        ux = int(round(nb[0] * frame_w))
        uy = int(round(nb[1] * frame_h))
        uw = max(1, int(round(nb[2] * frame_w)))
        uh = max(1, int(round(nb[3] * frame_h)))
        line_h_px = _clamp(round(float(cue['line_h']) * frame_h, 2), 4.0, float(frame_h))
        style_id = 'st%03d' % idx
        style = _style_from_cue(dict(cue, line_h_px=line_h_px), frame_h)
        styles[style_id] = style
        slot = dict(
            slot_id=sid, role=role, source_text=text,
            z=ROLE_PRIORITY.get(role, 8) * 1000 + idx,
            span_us=[t0_us, t1_us],
            box_px=[x, y, x + w, y + h],
            anchor='center', max_lines=max(1, int(cue.get('n_lines') or len(lines))),
            safe_width_px=max(1, w),
            runs=[dict(id='r1', range=[0, len(text)], style_id=style_id)],
            motion=[], keys=[],
            evidence=dict(
                source=cue.get('source') or 'rea-video', cue_id=cue['id'], kind=cue.get('kind'),
                part_of_picture=bool(cue.get('part_of_picture')),
                selection_uncertain=bool(cue.get('part_of_picture')),
                raw_bbox_normalized=list(cue['bbox']),
                raw_bbox_median_normalized=list(nm),
                raw_line_h_normalized=cue['line_h'],
                angle=cue.get('angle', 0.0), samples=cue.get('samples', 0),
                drift=cue.get('drift', 0.0), reveal=bool(cue.get('reveal')),
                anim_in=cue.get('anim_in'), anim_out=cue.get('anim_out'),
                mid_motion=bool(cue.get('mid_motion')),
                lines=list(lines),
                **({'ocr_confidence': cue.get('ocr_confidence'),
                    'ocr_line_boxes_normalized': cue.get('ocr_line_boxes')}
                   if cue.get('source') == 'supplement_ocr' else {}),
            ),
        )
        if abs(float(cue.get('angle') or 0.0)) >= 0.5:
            slot['rotation'] = round(float(cue['angle']), 2)
        slots.append(slot)
        # Per-slot gaps: honest limits of upstream measurements.
        gaps.append(dict(slot_id=sid, field='font.family', level='manual',
                         reason='rea-video 的 text_style 不识别字体族，已使用系统默认字体，需在剪映手动核对'))
        if style.get('multicolor'):
            gaps.append(dict(slot_id=sid, field='style.highlight_ranges',
                             reason='仅测得存在多色/关键词高亮颜色，未测得逐字区间，未伪造高亮范围',
                             highlight=style.get('highlight')))
        if style.get('gradient'):
            gaps.append(dict(slot_id=sid, field='style.gradient',
                             reason='测得渐变标签，但剪映文字素材渐变需字体级参数，当前未写入'))
        if style.get('box'):
            gaps.append(dict(slot_id=sid, field='style.box_geometry',
                             reason='仅测得底框颜色，底框圆角/尺寸未测量'))
        if style.get('stroke_fill'):
            gaps.append(dict(slot_id=sid, field='style.stroke_width',
                             reason='描边宽度为由 stroke_ratio 估算的未标定近似值'))
        cues.append(dict(
            slot_id=sid, cue_id=cue['id'], kind=cue.get('kind'), role=role,
            text=text, lines=list(lines), t0_us=t0_us, t1_us=t1_us,
            bbox_px=[x, y, w, h], bbox_median_px=[x, y, w, h],
            bbox_union_px=[ux, uy, uw, uh],
            line_h_px=line_h_px, angle=float(cue.get('angle') or 0.0),
            style=dict(cue.get('style') or {}, fill=style['fill'],
                       **({'stroke': style['stroke_fill']} if style.get('stroke_fill') else {})),
            reveal=bool(cue.get('reveal')),
            anim_in=cue.get('anim_in'), anim_out=cue.get('anim_out'),
            mid_motion=bool(cue.get('mid_motion')),
            source=cue.get('source') or 'rea-video',
            **({'ocr_confidence': cue.get('ocr_confidence'),
                'ocr_line_boxes_px': [[int(round(lb[0] * frame_w)), int(round(lb[1] * frame_h)),
                                       max(1, int(round(lb[2] * frame_w))),
                                       max(1, int(round(lb[3] * frame_h)))]
                                      for lb in (cue.get('ocr_line_boxes') or [])]}
               if cue.get('source') == 'supplement_ocr' else {}),
        ))
    gaps.append(dict(slot_id=None, field='style.calibration',
                     reason='字号/描边/底框映射使用未在目标剪映实机标定的默认系数，需人工核对',
                     detail=_SIZE_CALIBRATION))
    return styles, slots, cues, gaps


def _fallback_anim(cue, gaps, slot_id, span_us=None):
    """Native animation is only a labeled fallback when no numeric keys exist."""
    out = {}
    duration = 500000
    if span_us and span_us[1] > span_us[0]:
        duration = max(1, min(500000, int(span_us[1] - span_us[0])))
    k_in = (cue.get('anim_in') or {}).get('kind')
    k_out = (cue.get('anim_out') or {}).get('kind')
    if k_in in ('pop', 'fade'):
        out['in'] = dict(kind=k_in, duration_us=duration)
        gaps.append(dict(slot_id=slot_id, field='anim.in',
                         reason='无可用数值运动曲线，使用剪映原生%s动画近似（时长取默认 0.5s 或片段长度）' % k_in))
    elif k_in in ('slide', 'reveal'):
        gaps.append(dict(slot_id=slot_id, field='anim.in',
                         reason='入场类型为 %s，但无可靠轨迹/方向，未写入动画' % k_in))
    if k_out in ('pop_out', 'fade_out'):
        kind = 'pop' if k_out == 'pop_out' else 'fade'
        out['out'] = dict(kind=kind, duration_us=duration)
        gaps.append(dict(slot_id=slot_id, field='anim.out',
                         reason='无可用数值运动曲线，使用剪映原生%s出场动画近似（0.5s 或片段长度）' % kind))
    elif k_out in ('slide_out',):
        gaps.append(dict(slot_id=slot_id, field='anim.out',
                         reason='出场类型为 slide_out，但无可靠轨迹/方向，未写入动画'))
    return out


def apply_tracking(slots, cues, tracking, gaps):
    """Attach measured trajectories/keys to slots, recording all gaps."""
    by_id = {s['slot_id']: s for s in slots}
    cue_by_id = {c['slot_id']: c for c in cues}
    for sid, slot in by_id.items():
        cue = cue_by_id[sid]
        tr = (tracking or {}).get(sid)
        if not tr:
            gaps.append(dict(slot_id=sid, field='motion.trajectory',
                             reason='未取得该文字位的逐帧跟踪结果'))
            tr = dict(available=False, stable_box=None, points=[], keys=[], coverage=0.0,
                      gaps=[], anim={}, method='unavailable')
        stable = tr.get('stable_box')
        if stable and len(stable) == 4:
            x0, y0, x1, y1 = [int(round(v)) for v in stable]
            x0, y0 = max(0, x0), max(0, y0)
            w = max(1, x1 - x0)
            h = max(1, y1 - y0)
            slot['box_px'] = [x0, y0, x0 + w, y0 + h]
            slot['safe_width_px'] = min(int(slot['safe_width_px']), w)
            cue['bbox_px'] = [x0, y0, w, h]
            cue['bbox_median_px'] = list(cue['bbox_px'])
        keys = tr.get('keys') or []
        if keys:
            # Keep within span; already validated by tracking.
            slot['keys'] = [dict(prop=k['prop'], t_us=int(_clamp(k['t_us'], slot['span_us'][0], slot['span_us'][1])),
                                 value=float(k['value'])) for k in keys]
            # Deduplicate (prop,t_us) keeping last.
            dedup = {}
            for k in slot['keys']:
                dedup[(k['prop'], k['t_us'])] = k
            order = {'position_x': 0, 'position_y': 1, 'scale_x': 2, 'scale_y': 3,
                     'rotation': 4, 'alpha': 5, 'uniform_scale': 6, 'volume': 7}
            slot['keys'] = sorted(dedup.values(), key=lambda k: (order.get(k['prop'], 9), k['t_us']))
            tr['anim'] = dict(in_=None, out=None, tracked=True)
        else:
            slot['keys'] = []
        # Animation only when no numeric keyframes (avoid double animation).
        anim = {}
        if not slot['keys']:
            raw_anim = _fallback_anim(cue, gaps, sid, span_us=slot['span_us'])
            anim = raw_anim
        slot['anim'] = anim
        slot['evidence']['tracking'] = dict(
            available=bool(tr.get('available')), method=tr.get('method'),
            coverage=tr.get('coverage'), observations=len([p for p in (tr.get('points') or []) if p.get('valid', True)]),
            stable_box_px=list(slot['box_px']), keys=len(slot['keys']))
        for g in tr.get('gaps') or []:
            g = dict(g)
            g.setdefault('slot_id', sid)
            gaps.append(g)
        if cue.get('mid_motion') and not slot['keys']:
            gaps.append(dict(slot_id=sid, field='motion.mid_motion',
                             reason='rea-video 标记句中有运动(mid_motion)，但未拟合出可靠关键帧'))
        if abs(float(cue.get('angle') or 0.0)) >= 2.0 and not any(
                g.get('field') == 'motion.rotation_curve' for g in gaps if g.get('slot_id') == sid):
            gaps.append(dict(slot_id=sid, field='motion.rotation_curve',
                             reason='仅写入静态旋转角度，未拟合逐帧旋转曲线',
                             angle=float(cue.get('angle') or 0.0)))


def _overlap_gap(slots, gaps):
    for i, a in enumerate(slots):
        for b in slots[i + 1:]:
            if min(a['span_us'][1], b['span_us'][1]) <= max(a['span_us'][0], b['span_us'][0]):
                continue
            ax0, ay0, ax1, ay1 = a['box_px']
            bx0, by0, bx1, by1 = b['box_px']
            if min(ax1, bx1) > max(ax0, bx0) and min(ay1, by1) > max(ay0, by0):
                gaps.append(dict(slot_id=a['slot_id'] + ',' + b['slot_id'],
                                 field='z.occlusion_order',
                                 reason='文字位在时间与空间上重叠，叠放顺序由分类优先级估计，遮挡/压字顺序需人工核对'))


def _fps_fraction(fps):
    try:
        frac = Fraction(float(fps)).limit_denominator(1001)
        if frac.numerator <= 0 or frac.denominator <= 0:
            raise ValueError
        return frac.numerator, frac.denominator
    except Exception:
        return max(1, int(round(float(fps or 30)))), 1


def build_local_original(source_video, project_dir, assets_dir, *, job_id, jy=None,
                         cfg=None, profile=None, analysis_dir=None, rea_runner=None,
                         inpaint_runner=None, tracking_fn=None, ocr_runner=None,
                         rea_timeout=3600, track_fps=10.0):
    """Build a full original project from one source video.

    Returns dict with root, scene, bindings, manifest, report, gaps, assets_dir.
    """
    source_video = Path(source_video)
    project_dir = Path(project_dir)
    assets_dir = Path(assets_dir)
    if not source_video.is_file():
        raise LocalRebuildError('LOCAL_SOURCE_MISSING', '原视频不存在: ' + str(source_video))
    if project_dir.exists():
        raise LocalRebuildError('LOCAL_PROJECT_EXISTS', '原稿输出目录已存在，禁止覆盖: ' + str(project_dir))
    assets_dir.mkdir(parents=True, exist_ok=True)
    analysis_dir = Path(analysis_dir) if analysis_dir else (assets_dir / 'analysis')
    rea_out = analysis_dir / 'rea'
    rea_out.mkdir(parents=True, exist_ok=True)
    source_hash = _file_sha256(source_video)
    # 1) real rea-video analysis
    try:
        if rea_runner is not None:
            res = rea_runner(source_video, rea_out, rea_timeout)
            if isinstance(res, dict) and 'breakdown' in res:
                rea_res = dict(res)
                if 'breakdown_path' not in rea_res:
                    p = rea_out / 'breakdown.json'
                    _write_json(p, rea_res['breakdown'])
                    rea_res['breakdown_path'] = str(p)
                if 'info' not in rea_res:
                    rea_res['info'] = dict(module_path='injected-test-runner',
                                           pinned_commit=rea_bridge.REA_COMMIT,
                                           commit_verified=False)
            elif isinstance(res, dict) and ('packaging' in res or 'source' in res):
                p = rea_out / 'breakdown.json'
                _write_json(p, res)
                rea_res = dict(breakdown=res, breakdown_path=str(p),
                               info=dict(module_path='injected-test-runner',
                                         pinned_commit=rea_bridge.REA_COMMIT,
                                         commit_verified=False))
            else:
                raise LocalRebuildError('LOCAL_ANALYSIS_FAILED', 'rea-video 返回结果结构无效')
        else:
            rea_res = rea_bridge.analyze_video(source_video, rea_out, timeout=rea_timeout,
                                               log_path=rea_out / 'rea.log')
    except rea_bridge.ReaUnavailable as exc:
        raise LocalRebuildError(exc.code, str(exc)) from exc
    except rea_bridge.ReaVersionMismatch as exc:
        raise LocalRebuildError(exc.code, str(exc)) from exc
    except rea_bridge.ReaAnalysisError as exc:
        raise LocalRebuildError(exc.code, str(exc), exc.detail) from exc
    except LocalRebuildError:
        raise
    except Exception as exc:
        raise LocalRebuildError('LOCAL_ANALYSIS_FAILED', '调用 rea-video 失败: ' + str(exc)[:240]) from exc
    breakdown = rea_res['breakdown']
    try:
        norm, diag = rea_bridge.validate_breakdown(breakdown)
    except rea_bridge.ReaAnalysisError as exc:
        raise LocalRebuildError('LOCAL_ANALYSIS_INVALID', str(exc)) from exc
    src = norm['source']
    frame_w = int(src['display_width'])
    frame_h = int(src['display_height'])
    fps_num, fps_den = _fps_fraction(src['fps'])
    duration_us = int(round(src['duration'] * 1e6))
    # 1b) supplementary stable-page OCR (production default; injectable in tests)
    norm, ocr_report = local_refine.supplement_norm_cues(
        source_video, src, norm, ocr_runner=ocr_runner, cfg=cfg or {})
    ocr_gaps = []
    if ocr_report.get('status') in ('unavailable', 'failed', 'invalid_source',
                                    'scan_unavailable'):
        ocr_gaps.append(dict(slot_id=None, field='analysis.supplement_ocr',
                             reason='稳定页补充 OCR 未生效，已沿用现有 rea-video 结果: '
                                    + '; '.join(ocr_report.get('notes') or [])[:240],
                             status=ocr_report.get('status')))
    if not norm.get('cues'):
        raise LocalRebuildError(
            'LOCAL_NO_TEXT_CUES',
            'rea-video 与补充 OCR 均未在该视频中检出可重建的文字层（OCR 可能未安装或画面无文字）',
            dict(diagnostics=diag, ocr=norm.get('ocr'), ocr_supplement=ocr_report))
    styles, slots, cues, gaps = build_scene_from_observations(
        norm, job_id=job_id, source_hash=source_hash,
        frame_w=frame_w, frame_h=frame_h, frame_fps=fps_num, frame_fps_den=fps_den,
        duration_us=duration_us)
    if not slots:
        raise LocalRebuildError('LOCAL_NO_TEXT_CUES', '所有检出文字都被排除（无语义文字层）',
                                dict(diagnostics=diag))
    gaps.extend(ocr_gaps)
    slot_by_cue = {s.get('evidence', {}).get('cue_id'): s['slot_id'] for s in slots}
    for item in ocr_report.get('added') or []:
        gaps.append(dict(slot_id=slot_by_cue.get(item.get('id')),
                         field='analysis.ocr_supplement',
                         reason='补充 OCR 从稳定页补入漏字字位，已按行细化并与原有多行/场景标记去重；'
                                '文字颜色/字体/精确出入场仍需人工核对',
                         added_lines=item.get('lines_count'),
                         range_s=[item.get('t0_s'), item.get('t1_s')]))
    # 2) real trajectory tracking on source frames
    try:
        if tracking_fn is not None:
            tracking = tracking_fn(source_video, src, cues)
        else:
            tracking = local_tracking.track_cues(
                source_video, src, cues,
                target_fps=float((cfg or {}).get('conversion', {}).get('track_fps') or track_fps)
                if isinstance((cfg or {}).get('conversion'), dict) else track_fps)
    except Exception as exc:
        tracking = {}
        gaps.append(dict(slot_id=None, field='motion.tracking',
                         reason='逐帧跟踪异常，未生成运动关键帧: ' + str(exc)[:160]))
    apply_tracking(slots, cues, tracking, gaps)
    _overlap_gap(slots, gaps)
    # 3) real clean plate + original audio
    try:
        if inpaint_runner is not None:
            clean = inpaint_runner(source_video, assets_dir, cues, tracking, src)
        else:
            clean = local_inpaint.run_inpaint(
                source_video, assets_dir, cues, tracking, src,
                cfg=cfg or {}, source_hash=source_hash)
    except local_inpaint.LocalInpaintError as exc:
        raise LocalRebuildError(exc.code, exc.message, exc.detail) from exc
    clean_video = Path(clean['video_path'])
    if not clean_video.is_file():
        raise LocalRebuildError('LOCAL_CLEAN_MISSING', '去字路径未产出干净视频')
    audio_path = clean.get('audio_path')
    if audio_path and not Path(audio_path).is_file():
        audio_path = None
    if clean.get('engine') == 'local':
        gaps.append(dict(slot_id=None, field='inpaint.local_fallback',
                         reason='未配置/未使用 VSR，采用本地 OpenCV 矩形蒙版修补；复杂背景与动态遮挡效果有限'))
    if clean.get('audio_path') and not clean.get('audio_lossless'):
        gaps.append(dict(slot_id=None, field='audio.lossless',
                         reason='原音无法无损复用，已回退为有损转码/重封装'))
    if not audio_path:
        gaps.append(dict(slot_id=None, field='audio.original',
                         reason='未取得原音轨（原视频可能无音轨或提取失败）'))
    # 4) assemble scene with clean plate as media and original audio separately
    def _rel(p):
        try:
            return Path(os.path.relpath(str(p), str(assets_dir))).as_posix()
        except Exception:
            return str(Path(p).resolve())
    media = [dict(path=_rel(clean_video), name='干净底片',
                  start_us=0, duration_us=duration_us)]
    audio = []
    if audio_path:
        audio.append(dict(path=_rel(audio_path), name='原音',
                          start_us=0, duration_us=duration_us))
    gap_id = 'local-' + uuid.uuid4().hex[:8]
    meta = dict(
        geometry_verified=True, style_calibrated=False,
        replication=dict(level='best_effort_partial', one_to_one_claim=False,
                         required_manual_checks=['font.family', 'style.calibration',
                                                 'z.occlusion_order', 'inpaint.quality']),
        source=dict(job_id=str(job_id), source_hash=source_hash,
                    filename=source_video.name, width=frame_w, height=frame_h,
                    fps=float(src['fps']), duration_us=duration_us,
                    rotation=int(src.get('rotation') or 0)),
        analyzer=dict(name='rea-video', pinned_commit=rea_bridge.REA_COMMIT,
                      installed=(rea_res.get('info') or {}),
                      breakdown_path=(rea_res.get('breakdown_path') or '')),
        rea_verification=dict(checked=diag.get('checked'), issues=diag.get('issues'),
                              warnings=diag.get('warnings'), cue_count=diag.get('cue_count'),
                              raw_cue_count=diag.get('raw_cue_count'),
                              motion_shots=diag.get('motion_shots')),
        ocr_supplement=ocr_report,
        inpaint=dict(engine=clean.get('engine'), method=clean.get('method'),
                     mask_file=_rel(clean['mask_path']) if clean.get('mask_path') else None,
                     with_audio=_rel(clean['with_audio_path']) if clean.get('with_audio_path') else None,
                     audio_method=clean.get('audio_method'),
                     audio_lossless=bool(clean.get('audio_lossless')),
                     clean_frame=clean.get('clean_frame')),
        styles=dict(calibration=_SIZE_CALIBRATION),
        gaps=gaps,
        provenance=dict(
            rea_video='https://github.com/JuneYaooo/rea-video @ ' + rea_bridge.REA_COMMIT,
            vsr='https://github.com/YaoFANGUK/video-subtitle-remover @ ' + local_inpaint.VSR_COMMIT,
            draft_writer='pyJianYingDraft==0.3.1',
            license='Apache-2.0 notices in THIRD_PARTY_NOTICES.md'),
        notes=[
            '本工程由原视频自动分析重建，文字为独立可编辑文本轨，底片已按测得文字区域去字并保留独立原音轨。',
            '未在目标剪映实机标定字号/描边/底框，也未验证打开/保存/重开；不代表 1:1 验收通过。',
        ],
    )
    scene_obj = dict(
        version=1, base_rev='local:' + str(job_id) + ':' + source_hash[:12],
        id=str(job_id), unit='us',
        canvas=dict(w=frame_w, h=frame_h, duration_us=duration_us,
                    fps_num=fps_num, fps_den=fps_den),
        styles=styles, slots=slots, media=media, audio=audio, meta=meta)
    scene_obj = scene_mod.validate_scene(scene_obj)
    try:
        built = draft.build_original(scene_obj, project_dir, jy=jy, profile=profile,
                                     media_root=assets_dir)
    except draft.DraftLibraryUnavailable as exc:
        raise LocalRebuildError('DRAFT_LIBRARY_UNAVAILABLE', str(exc)) from exc
    except Exception as exc:
        raise LocalRebuildError('LOCAL_DRAFT_BUILD_FAILED', '写入剪映草稿失败: ' + str(exc)[:240]) from exc
    _write_json(project_dir / 'scene.json', scene_obj)
    _write_json(project_dir / 'bindings.json', built['bindings'])
    writer_gaps = list(built.get('gaps') or [])
    if writer_gaps:
        gaps.extend(writer_gaps)
        scene_obj['meta']['gaps'] = gaps
        _write_json(project_dir / 'scene.json', scene_obj)
    report = dict(
        version=1, generated_at=time.time(), job_id=str(job_id),
        source=meta['source'], canvas=scene_obj['canvas'],
        analyzer=meta['analyzer'], rea_verification=meta['rea_verification'],
        tracking=dict(slots=[dict(slot_id=s['slot_id'], role=s['role'], text=s['source_text'],
                                  span_us=s['span_us'], box_px=s['box_px'],
                                  keys=len(s.get('keys') or []),
                                  tracking=s.get('evidence', {}).get('tracking'))
                             for s in scene_obj['slots']],
                      note='数值曲线仅来自逐帧跟踪；低置信/遮挡时段已列入 gaps'),
        inpaint=meta['inpaint'], audio=clean.get('audio_path'),
        ocr_supplement=ocr_report,
        gaps=gaps,
        writer=dict(library='pyJianYingDraft==0.3.1', gaps=writer_gaps),
        limits=[
            '字体族未识别，使用系统默认字体',
            '字号/描边/底框 UI 值使用未标定系数，需要目标剪映人工核对',
            '并非所有动画都能还原：遮挡、逐字颜色变化、复杂花字/渐变/多色区间、旋转曲线列为缺口',
            '补充 OCR 只在持续稳定页面生效，识别文字颜色/字体/精确出入场仍需人工核对；动态画面可能漏检',
            '本地 OpenCV 补底为几何矩形修补/经证据校验的空帧局部补底；复杂背景证据不足时回退，VSR 输出也不提供可逆证明',
            '未在目标剪映实机完成打开/改字/隐藏文字/保存重开验证，one_to_one_claim=false',
        ],
        replication=meta['replication'],
    )
    _write_json(project_dir / '复刻报告.json', report)
    manifest = draft.project_manifest(project_dir)
    _write_json(project_dir / draft.META, manifest)
    built['manifest'] = manifest
    built['scene'] = scene_obj
    built['report'] = report
    built['gaps'] = gaps
    built['assets_dir'] = str(assets_dir)
    built['analysis_dir'] = str(analysis_dir)
    built['source_hash'] = source_hash
    return built


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()
