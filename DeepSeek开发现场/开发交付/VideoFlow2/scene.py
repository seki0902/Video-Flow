"""Structured source scene contract and slot-based copy validation.

No third-party modules are required at import time.  Geometry/coordinate
conversion follows 附件/draft_contract.py and scene.example.json.
"""
from copy import deepcopy
import hashlib
import json
import math
import re
import unicodedata

SLOT_ID = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,23}')
RUN_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_\-]{0,23}')
HEX = re.compile(r'#[0-9a-fA-F]{6}')
STYLE_KEYS = {
    'font_ref', 'size_jy', 'bold', 'fill', 'letter_spacing', 'line_spacing',
    # Extended measured style fields (all optional, backward compatible).
    'italic', 'underline', 'alpha', 'font_family', 'font_resource_id',
    'font_confidence', 'size_px', 'stroke_fill', 'stroke_width',
    'stroke_ratio', 'box', 'box_color', 'box_alpha', 'box_round_radius',
    'weight', 'gradient', 'multicolor', 'highlight', 'highlight_color',
    'align', 'vertical', 'auto_wrapping', 'max_line_width', 'line_h_px',
    'calibration', 'shadow',
}
KEY_PROPS = {'position_x', 'position_y', 'scale_x', 'scale_y', 'uniform_scale',
             'rotation', 'alpha', 'volume'}
ANIM_KINDS = {'cut', 'pop', 'fade', 'slide', 'reveal', 'cut_out', 'pop_out',
              'fade_out', 'slide_out', 'typewriter', 'wipe', 'none'}
HEX3 = re.compile(r'#[0-9a-fA-F]{6}')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def norm_xy(x, y, w, h):
    require(w > 0 and h > 0, 'canvas')
    return 2 * x / w - 1, 1 - 2 * y / h


def simplify_x(points, tolerance_px=1.0):
    """Vertical residual measured at the original time, not distance in (time, x)."""
    require(len(points) >= 2 and tolerance_px >= 0, 'points')
    require(all(a[0] < b[0] for a, b in zip(points, points[1:])), 'time order')
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        ti, xi = points[i]
        tj, xj = points[j]
        error, k = max((abs(points[t][1] - (xi + (xj - xi) * (points[t][0] - ti) / (tj - ti))), t)
                       for t in range(i + 1, j))
        if error > tolerance_px:
            keep.add(k)
            stack.extend([(i, k), (k, j)])
    return [points[k] for k in sorted(keep)]


def _int(value, name, minimum=None):
    require(type(value) is int, name + ' 必须是整数')
    if minimum is not None:
        require(value >= minimum, name + ' 超出范围')
    return value


def _number(value, name):
    require(type(value) in (int, float) and math.isfinite(value), name + ' 必须是有限数字')
    return value


def _str(value, name, allow_empty=False):
    require(isinstance(value, str), name + ' 必须是字符串')
    if not allow_empty:
        require(bool(value.strip()), name + ' 不能为空')
    return value


def validate_scene(scene):
    """Validate and return a deep copy of a structured scene document."""
    require(isinstance(scene, dict), '场景必须是 JSON 对象')
    allowed = {'version', 'base_rev', 'id', 'unit', 'canvas', 'styles', 'slots', 'media', 'audio', 'meta'}
    extra = set(scene) - allowed
    require(not extra, '场景包含未知字段 ' + ','.join(sorted(extra)))
    require(scene.get('version') == 1, '仅支持 version 1 场景')
    require(scene.get('unit') == 'us', '时间单位必须是 us')
    _str(scene.get('base_rev'), 'base_rev')
    _str(scene.get('id'), 'id')
    canvas = scene.get('canvas')
    require(isinstance(canvas, dict), 'canvas 缺失')
    c_extra = set(canvas) - {'w', 'h', 'duration_us', 'fps_num', 'fps_den'}
    require(not c_extra, 'canvas 包含未知字段')
    w = _int(canvas.get('w'), 'canvas.w', 1)
    h = _int(canvas.get('h'), 'canvas.h', 1)
    duration = _int(canvas.get('duration_us'), 'canvas.duration_us', 1)
    _int(canvas.get('fps_num'), 'canvas.fps_num', 1)
    _int(canvas.get('fps_den'), 'canvas.fps_den', 1)
    styles = scene.get('styles')
    require(isinstance(styles, dict) and styles, 'styles 缺失')
    for sid, style in styles.items():
        require(isinstance(sid, str) and sid, 'style id')
        require(isinstance(style, dict), 'style 必须是对象')
        require(not (set(style) - STYLE_KEYS), 'style 包含未知字段')
        tag_s = 'styles.' + sid + '.'
        _str(style.get('font_ref'), tag_s + 'font_ref')
        _number(style.get('size_jy'), tag_s + 'size_jy')
        require(style['size_jy'] > 0, '字号必须大于 0')
        require(type(style.get('bold')) is bool, 'bold 必须是布尔值')
        require(isinstance(style.get('fill'), str) and HEX.fullmatch(style['fill']), 'fill 颜色格式错误')
        for k in ('letter_spacing', 'line_spacing'):
            if k in style:
                _number(style[k], tag_s + k)
        for k in ('italic', 'underline', 'box', 'gradient', 'multicolor', 'vertical', 'auto_wrapping'):
            if k in style:
                require(type(style[k]) is bool, tag_s + k + ' 必须是布尔值')
        for k in ('alpha', 'font_confidence'):
            if k in style:
                _number(style[k], tag_s + k)
                require(0 <= style[k] <= 1, tag_s + k + ' 超出 [0,1]')
        for k in ('size_px', 'line_h_px'):
            if k in style:
                _number(style[k], tag_s + k)
                require(style[k] > 0, tag_s + k + ' 必须大于 0')
        for k in ('stroke_width',):
            if k in style:
                _number(style[k], tag_s + k)
                require(0 <= style[k] <= 100, tag_s + k + ' 超出 [0,100]')
        for k in ('stroke_ratio', 'weight'):
            if k in style:
                _number(style[k], tag_s + k)
                require(style[k] >= 0, tag_s + k + ' 不能为负')
        for k in ('box_alpha', 'box_round_radius', 'max_line_width'):
            if k in style:
                _number(style[k], tag_s + k)
                require(0 <= style[k] <= 1, tag_s + k + ' 超出 [0,1]')
        if 'align' in style:
            require(type(style['align']) is int and style['align'] in (0, 1, 2), tag_s + 'align 无效')
        for k in ('stroke_fill', 'box_color', 'highlight', 'highlight_color'):
            if style.get(k) is not None:
                require(isinstance(style[k], str) and HEX.fullmatch(style[k]), tag_s + k + ' 颜色格式错误')
        for k in ('font_family', 'font_resource_id', 'calibration'):
            if style.get(k) is not None:
                require(isinstance(style[k], str), tag_s + k + ' 必须是字符串')
        if 'shadow' in style and style['shadow'] is not None:
            require(isinstance(style['shadow'], dict), tag_s + 'shadow 必须是对象')
    slots = scene.get('slots')
    require(isinstance(slots, list) and slots, 'slots 不能为空')
    seen = set()
    for idx, slot in enumerate(slots):
        tag = f'slots[{idx}]'
        require(isinstance(slot, dict), tag + ' 必须是对象')
        s_extra = set(slot) - {'slot_id', 'role', 'source_text', 'z', 'span_us', 'box_px',
                               'anchor', 'max_lines', 'safe_width_px', 'runs', 'motion',
                               'group', 'keys', 'anim', 'rotation', 'evidence'}
        require(not s_extra, tag + ' 包含未知字段 ' + ','.join(sorted(s_extra)))
        sid = _str(slot.get('slot_id'), tag + '.slot_id')
        require(bool(SLOT_ID.fullmatch(sid)) and sid not in seen, 'slot_id 无效或重复 ' + sid)
        seen.add(sid)
        _str(slot.get('role'), tag + '.role')
        _int(slot.get('z', 0), tag + '.z')
        text = _str(slot.get('source_text'), tag + '.source_text')
        span = slot.get('span_us')
        require(isinstance(span, list) and len(span) == 2, tag + '.span_us')
        start = _int(span[0], tag + '.span_us[0]', 0)
        end = _int(span[1], tag + '.span_us[1]', 1)
        require(start < end <= duration, tag + '.span_us 超出画布时长')
        box = slot.get('box_px')
        require(isinstance(box, list) and len(box) == 4, tag + '.box_px')
        left, top, right, bottom = (_int(v, tag + '.box_px') for v in box)
        require(0 <= left < right <= w and 0 <= top < bottom <= h, tag + '.box_px 超出画布')
        require(slot.get('anchor') in ('left', 'center', 'right'), tag + '.anchor')
        _int(slot.get('max_lines'), tag + '.max_lines', 1)
        _int(slot.get('safe_width_px'), tag + '.safe_width_px', 1)
        require(slot['safe_width_px'] <= right - left, tag + '.safe_width_px 超出可用区域')
        runs = slot.get('runs')
        require(isinstance(runs, list) and runs, tag + '.runs 不能为空')
        cursor = 0
        run_ids = set()
        for ridx, run in enumerate(runs):
            rtag = f'{tag}.runs[{ridx}]'
            require(isinstance(run, dict), rtag)
            require(not (set(run) - {'id', 'range', 'style_id'}), rtag + ' 包含未知字段')
            run_id = _str(run.get('id'), rtag + '.id')
            require(bool(RUN_ID.fullmatch(run_id)) and run_id not in run_ids, rtag + '.id 无效或重复')
            run_ids.add(run_id)
            require(run.get('style_id') in styles, rtag + '.style_id 不存在')
            rng = run.get('range')
            require(isinstance(rng, list) and len(rng) == 2, rtag + '.range')
            require(type(rng[0]) is int and type(rng[1]) is int and rng[0] == cursor and rng[1] > rng[0],
                    rtag + '.range 不连续')
            cursor = rng[1]
        require(cursor == len(text), 'runs 范围必须完整覆盖 source_text')
        motion = slot.get('motion', [])
        require(isinstance(motion, list), tag + '.motion')
        prev_t = start - 1
        for midx, point in enumerate(motion):
            mtag = f'{tag}.motion[{midx}]'
            require(isinstance(point, dict), mtag)
            require(not (set(point) - {'t_us', 'cx', 'cy'}), mtag + ' 包含未知字段')
            t = _int(point.get('t_us'), mtag + '.t_us')
            require(start <= t <= end and t > prev_t, mtag + '.t_us 必须递增且在片段时间内')
            prev_t = t
            _number(point.get('cx'), mtag + '.cx')
            _number(point.get('cy'), mtag + '.cy')
            require(0 <= point['cx'] <= w and 0 <= point['cy'] <= h, mtag + ' 超出画布')
        if 'rotation' in slot:
            _number(slot['rotation'], tag + '.rotation')
        if 'evidence' in slot:
            require(isinstance(slot['evidence'], dict), tag + '.evidence 必须是对象')
        keys = slot.get('keys', [])
        require(isinstance(keys, list), tag + '.keys 必须是数组')
        last_t = {}
        for kidx, key in enumerate(keys):
            ktag = f'{tag}.keys[{kidx}]'
            require(isinstance(key, dict), ktag + ' 必须是对象')
            require(not (set(key) - {'prop', 't_us', 'value'}), ktag + ' 包含未知字段')
            prop = key.get('prop')
            require(prop in KEY_PROPS, ktag + '.prop 无效')
            t = _int(key.get('t_us'), ktag + '.t_us')
            require(start <= t <= end, ktag + '.t_us 超出片段时间')
            require(t >= last_t.get(prop, start - 1), ktag + '.t_us 必须按属性递增')
            last_t[prop] = t
            value = _number(key.get('value'), ktag + '.value')
            if prop in ('scale_x', 'scale_y', 'uniform_scale'):
                require(0.01 <= value <= 10, ktag + '.value 缩放超出范围')
            elif prop == 'alpha':
                require(0 <= value <= 1, ktag + '.value 透明度超出 [0,1]')
            elif prop in ('position_x', 'position_y'):
                require(-4 <= value <= 4, ktag + '.value 位置超出范围')
        anim = slot.get('anim')
        if anim is not None:
            require(isinstance(anim, dict), tag + '.anim 必须是对象')
            require(not (set(anim) - {'in', 'out', 'loop'}), tag + '.anim 包含未知字段')
            for side in ('in', 'out', 'loop'):
                entry = anim.get(side)
                if entry is None:
                    continue
                require(isinstance(entry, dict), tag + '.anim.' + side + ' 必须是对象')
                require(not (set(entry) - {'kind', 'duration_us', 't0_us', 'direction'}),
                        tag + '.anim.' + side + ' 包含未知字段')
                kind = entry.get('kind')
                require(isinstance(kind, str) and kind in ANIM_KINDS,
                        tag + '.anim.' + side + '.kind 无效')
                dur = _int(entry.get('duration_us'), tag + '.anim.' + side + '.duration_us')
                require(0 < dur <= end - start, tag + '.anim.' + side + '.duration_us 超出片段')
                if 't0_us' in entry:
                    t0 = _int(entry['t0_us'], tag + '.anim.' + side + '.t0_us')
                    require(start <= t0 <= end, tag + '.anim.' + side + '.t0_us 超出片段')
                if 'direction' in entry and entry['direction'] is not None:
                    require(entry['direction'] in ('up', 'down', 'left', 'right'),
                            tag + '.anim.' + side + '.direction 无效')
    for key in ('media', 'audio'):
        items = scene.get(key, [])
        require(isinstance(items, list), key + ' 必须是数组')
        for i, item in enumerate(items):
            require(isinstance(item, dict), f'{key}[{i}] 必须是对象')
            _str(item.get('path'), f'{key}[{i}].path')
            if 'start_us' in item:
                _int(item['start_us'], f'{key}[{i}].start_us', 0)
            if 'duration_us' in item:
                _int(item['duration_us'], f'{key}[{i}].duration_us', 1)
    return deepcopy(scene)


def slot_map(scene):
    return {slot['slot_id']: slot for slot in scene['slots']}


def ordered_refs(scene):
    """Stable (slot_id, run_id, style_id) order used by bindings and digests."""
    out = []
    for slot in scene['slots']:
        for run in slot['runs']:
            out.append((slot['slot_id'], run['id'], run['style_id']))
    return out


def validate_copy(scene, obj, *, base_rev=None, request_id=None):
    """Validate the model/editor slot copy object.

    Only request_id/base_rev/slots/notes are accepted.  Slots must match the
    scene's slot ID set and, for every slot, the run ID set.  Unknown or
    duplicate style/layout parameters are rejected.
    """
    require(isinstance(obj, dict), '文案必须是 JSON 对象')
    require(not (set(obj) - {'request_id', 'base_rev', 'slots', 'notes'}),
            '文案包含未允许字段（禁止版式或样式参数）')
    for key in ('request_id', 'base_rev', 'slots'):
        require(key in obj, '文案缺少 ' + key)
    _str(obj['request_id'], 'request_id')
    _str(obj['base_rev'], 'base_rev')
    if request_id is not None:
        require(obj['request_id'] == request_id, 'request_id 不匹配')
    expected_rev = base_rev if base_rev is not None else scene['base_rev']
    require(obj['base_rev'] == expected_rev, 'base_rev 已过期或不匹配')
    if 'notes' in obj:
        _str(obj['notes'], 'notes', allow_empty=True)
    slots = obj['slots']
    require(isinstance(slots, list), 'slots 必须是数组')
    scene_slots = slot_map(scene)
    seen = set()
    for idx, entry in enumerate(slots):
        require(isinstance(entry, dict), f'slots[{idx}] 必须是对象')
        require(not (set(entry) - {'id', 'runs'}), f'slots[{idx}] 包含未知字段（禁止版式参数）')
        sid = entry.get('id')
        require(isinstance(sid, str) and sid in scene_slots, '文字位不存在 ' + str(sid))
        require(sid not in seen, '重复文字位 ' + sid)
        seen.add(sid)
        runs = entry.get('runs')
        require(isinstance(runs, list) and runs, '文字位 ' + sid + ' 缺少 runs')
        expected_runs = [r['id'] for r in scene_slots[sid]['runs']]
        got = []
        for ridx, run in enumerate(runs):
            require(isinstance(run, dict), f'{sid}.runs[{ridx}] 必须是对象')
            require(not (set(run) - {'id', 'text'}), f'{sid}.runs[{ridx}] 包含未知字段或样式参数')
            _str(run.get('id'), f'{sid}.runs[{ridx}].id')
            got.append(run['id'])
            text = _str(run.get('text'), f'{sid}.runs[{ridx}].text')
            require(bool(text.strip()), f'{sid}.runs[{ridx}] 文案为空')
            require('\r' not in text, '不支持回车符，请使用换行符')
        require(len(got) == len(expected_runs) and set(got) == set(expected_runs),
                '文字位 ' + sid + ' 的 run_id 集合不匹配（禁止漏位、重复或新增）')
    require(seen == set(scene_slots), '文字位集合不完整或包含额外文字位')
    # Preserve original object but normalise order to scene mapping order.
    normal = dict(request_id=obj['request_id'], base_rev=obj['base_rev'], slots=[])
    for slot in scene['slots']:
        entry = next(e for e in slots if e['id'] == slot['slot_id'])
        runs = [dict(id=r['id'], text=next(x for x in entry['runs'] if x['id'] == r['id'])['text'])
                for r in slot['runs']]
        normal['slots'].append(dict(id=slot['slot_id'], runs=runs))
    if 'notes' in obj:
        normal['notes'] = obj['notes']
    return normal


def copy_texts(scene, copy):
    """Return ordered [(slot_id, run_id, style_id, text)] preserving whitespace."""
    by_slot = {e['id']: {r['id']: r['text'] for r in e['runs']} for e in copy['slots']}
    out = []
    for slot in scene['slots']:
        for run in slot['runs']:
            out.append((slot['slot_id'], run['id'], run['style_id'],
                        by_slot[slot['slot_id']][run['id']]))
    return out


def slot_joined_text(copy):
    return {e['id']: ''.join(r['text'] for r in e['runs']) for e in copy['slots']}


def compose_review_text(scene, copy):
    """Complete readable synthesized copy shown in Feishu for review."""
    joined = slot_joined_text(copy)
    return '\n'.join(joined[slot['slot_id']] for slot in scene['slots'])


def canonical_digest(job_id, turn, base_rev, ordered_texts):
    """Deterministic UTF-8 digest covering job, turn, revision and ordered texts.

    ordered_texts must be in scene mapping order.  Whitespace and explicit
    newlines are part of the serialized value and are never stripped.
    """
    payload = dict(job_id=job_id, turn=turn, base_rev=base_rev,
                   segments=[dict(slot_id=s, run_id=r, text=t) for s, r, t in ordered_texts])
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def unicode_range_supported(text):
    """Only BMP characters without combining marks use verified code-unit ranges."""
    for ch in text:
        if ord(ch) > 0xFFFF:
            return False
        if unicodedata.combining(ch) or unicodedata.category(ch) in ('Mn', 'Mc', 'Me'):
            return False
        if 0xD800 <= ord(ch) <= 0xDFFF:
            return False
    return True


def normalize_approved(scene, copy):
    """Map validated copy to {slot_id: {run_id: text}} without stripping."""
    return {e['id']: {r['id']: r['text'] for r in e['runs']} for e in copy['slots']}
