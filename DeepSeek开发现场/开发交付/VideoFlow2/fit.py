"""Pre-write text fit measurement against frozen slot geometry.

No automatic font shrinking, wrapping or timing change is allowed.  Overflow
issues are reported with slot, overflow pixels and available width.  Real
measurement uses the original font when Pillow/font files are available; if
they are missing the caller receives a diagnosable pending error.
"""
from pathlib import Path


class FitEngineUnavailable(RuntimeError):
    pass


def default_measure(slot, text, style):
    """Measure width/height in pixels at style size/letter spacing via Pillow."""
    try:
        from PIL import ImageFont
    except ImportError as exc:
        raise FitEngineUnavailable('Pillow 未安装，无法实测原字号宽高') from exc
    font_ref = style.get('font_ref', '')
    size = max(1, round(float(style.get('size_jy', 8)) * 10))
    path = None
    if isinstance(font_ref, str) and font_ref:
        p = Path(font_ref)
        if p.is_file():
            path = p
        else:
            windir = Path(__import__('os').environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
            for candidate in (windir / font_ref, Path('/usr/share/fonts') / font_ref):
                if candidate.is_file():
                    path = candidate
                    break
    if path is None:
        windir = Path(__import__('os').environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        candidate = windir / ('msyhbd.ttc' if style.get('bold') else 'msyh.ttc')
        if candidate.is_file():
            path = candidate
    if path is None:
        raise FitEngineUnavailable('找不到原字体文件 ' + str(font_ref) + '，禁止改用默认字体假装修正')
    font = ImageFont.truetype(str(path), size)
    spacing = float(style.get('letter_spacing', 0) or 0)
    line_spacing = float(style.get('line_spacing', 0) or 0)
    lines = text.split('\n')
    widths = [font.getlength(line) + max(0, len(line) - 1) * spacing for line in lines]
    line_h = size + max(0, line_spacing)
    return dict(width_px=max(widths) if widths else 0.0,
                height_px=line_h * max(1, len(lines)),
                lines=len(lines))


def check_fit(scene, copy, measure_fn=None):
    """Return overflow issues; empty list means measured fit passed."""
    measure_fn = measure_fn or default_measure
    styles = scene['styles']
    slots = {s['slot_id']: s for s in scene['slots']}
    by_slot = {e['id']: {r['id']: r['text'] for r in e['runs']} for e in copy['slots']}
    issues = []
    for slot in scene['slots']:
        sid = slot['slot_id']
        texts = [by_slot[sid][r['id']] for r in slot['runs']]
        full_text = ''.join(texts)
        try:
            if len(slot['runs']) == 1:
                style = styles[slot['runs'][0]['style_id']]
                measured = measure_fn(slot, full_text, style)
                width = float(measured.get('width_px', 0))
                height = float(measured.get('height_px', 0))
                lines = int(measured.get('lines', len(full_text.split('\n'))))
            else:
                # Measure each style run with its own style and combine line widths/heights.
                line_widths = []
                line_heights = []
                current_w, current_h = 0.0, 0.0
                for run, text in zip(slot['runs'], texts):
                    style = styles[run['style_id']]
                    parts = text.split('\n')
                    for idx, piece in enumerate(parts):
                        if piece:
                            m = measure_fn(slot, piece, style)
                            current_w += float(m.get('width_px', 0))
                            current_h = max(current_h, float(m.get('height_px', 0)))
                        if idx < len(parts) - 1:
                            line_widths.append(current_w)
                            line_heights.append(current_h)
                            current_w, current_h = 0.0, 0.0
                line_widths.append(current_w)
                line_heights.append(current_h)
                width = max(line_widths) if line_widths else 0.0
                height = sum(h for h in line_heights if h > 0)
                lines = len(line_widths)
        except FitEngineUnavailable:
            raise
        except Exception as exc:
            raise FitEngineUnavailable('字体测量失败: ' + str(exc)[:120]) from exc
        safe_w = float(slot['safe_width_px'])
        box = slot['box_px']
        box_h = float(box[3] - box[1])
        overflow_w = max(0.0, width - safe_w)
        overflow_h = max(0.0, height - box_h)
        overflow_lines = max(0, lines - slot['max_lines'])
        if overflow_w > 0 or overflow_h > 0 or overflow_lines > 0:
            issues.append(dict(
                slot_id=sid, overflow_px=round(max(overflow_w, overflow_h), 1),
                overflow_width_px=round(overflow_w, 1), overflow_height_px=round(overflow_h, 1),
                available_width_px=safe_w, available_height_px=box_h,
                used_width_px=round(width, 1), used_height_px=round(height, 1),
                lines=lines, max_lines=slot['max_lines'],
                message=(f'文字位 {sid} 超出可用范围：宽 {width:.1f}/{safe_w:.1f}px，'
                         f'高 {height:.1f}/{box_h:.1f}px，行数 {lines}/{slot["max_lines"]}')))
    return issues


def format_issues(issues):
    return '\n'.join(i['message'] for i in issues)
