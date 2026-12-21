"""Original draft building and copy-only text replacement for Jianying drafts.

Two explicit entry points:
  * build_original(scene, stage_dir, ...) - first build from structured scene
    via the existing pyJianYingDraft library and writes bindings.json.
  * stage_copy(...) - copy an existing verified project, change only bound
    text content (and style ranges), verify the diff and rename atomically.

No built-in templates, no text-baked rendering, no fallback by name/order.
"""
from copy import deepcopy
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from core import read, put, digest
import scene as scene_mod

BINDINGS = 'bindings.json'
META = 'manifest.json'
SIDECAR = '.vf-delivery.json'
SIDECAR_IGNORE = {SIDECAR, 'manifest.json'}
DRAFT = 'draft_content.json'
META_INFO = 'draft_meta_info.json'


class DraftLibraryUnavailable(RuntimeError):
    """pyJianYingDraft is not installed/importable in the current environment."""


class QuarantineError(RuntimeError):
    def __init__(self, message, quarantined_path=None):
        super().__init__(message)
        self.quarantined_path = quarantined_path


def _import_jy():
    try:
        import pyJianYingDraft as jy
    except ImportError as exc:
        raise DraftLibraryUnavailable(
            '未安装 pyJianYingDraft 0.3.1，无法写入剪映草稿；已保留原稿与结构化数据。') from exc
    return jy


def file_manifest(root):
    """Deterministic manifest of all files in a project folder."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError('工程目录不存在')
    rows = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel in SIDECAR_IGNORE:
            continue
        rows.append(dict(path=rel, size=path.stat().st_size, sha256=digest(path)))
    return rows


def manifest_digest(rows):
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def project_manifest(root):
    rows = file_manifest(root)
    return dict(files=rows, sha256=manifest_digest(rows))


def missing_assets(doc, root):
    """Return referenced media paths that do not exist."""
    root = Path(root)
    missing = []
    materials = doc.get('materials') or {}
    for kind in ('videos', 'audios'):
        for item in materials.get(kind, []) or []:
            path = item.get('path') if isinstance(item, dict) else None
            if not isinstance(path, str) or not path:
                continue
            p = Path(path)
            if not p.is_absolute():
                p = root / p
            if not p.is_file():
                missing.append(str(path))
    return missing


def _one(items, reason):
    seq = list(items)
    if len(seq) != 1:
        raise ValueError(reason)
    return seq[0]


def _material(doc, ref):
    track = _one((t for t in doc.get('tracks', []) if t.get('id') == ref['track_id']),
                 '轨道绑定缺失或重复')
    if track.get('type') != 'text':
        raise ValueError('绑定轨道不是文字轨')
    seg = _one((s for s in track.get('segments', []) if s.get('id') == ref['segment_id']),
               '片段绑定缺失或重复')
    mid = ref['material_id']
    if seg.get('material_id') != mid:
        raise ValueError('素材绑定已变化')
    refs = sum(1 for t in doc.get('tracks', []) for s in t.get('segments', [])
               if s.get('material_id') == mid)
    if refs != 1:
        raise ValueError('文字素材被多个片段共享')
    mat = _one((m for m in doc.get('materials', {}).get('texts', []) if m.get('id') == mid),
               '文字素材缺失或重复')
    return mat


def _load_bindings(bindings):
    if isinstance(bindings, (str, os.PathLike)):
        bindings = read(Path(bindings))
    if not isinstance(bindings, dict) or not isinstance(bindings.get('slots'), dict) or not bindings['slots']:
        raise ValueError('bindings.json 结构无效')
    return bindings


def _approved_runs(ref, approved_slot):
    """Return ordered (run_id, new_text) pairs for a slot binding."""
    runs = ref.get('runs')
    if not isinstance(runs, list) or not runs:
        raise ValueError('绑定缺少样式段')
    if not isinstance(approved_slot, dict):
        raise ValueError('审批文案结构无效')
    expected = [r['id'] for r in runs]
    if set(approved_slot) != set(expected):
        raise ValueError('审批 run_id 集合不匹配')
    return [(rid, approved_slot[rid]) for rid in expected]


def _validate_text(old, new, rid):
    if not isinstance(new, str) or not new.strip():
        raise ValueError('文案为空: ' + rid)
    if '\r' in new:
        raise ValueError('不支持回车符')
    if not scene_mod.unicode_range_supported(old + new):
        raise ValueError('emoji/组合字符的计数单位尚未实测校准，拒绝盲用 len 改写范围')
    return new


def patch_copy_document(original, bindings, approved):
    """Return a deep-copied draft document with only bound text updated.

    approved: {slot_id: {run_id: exact_text}}.  IDs alone locate tracks,
    segments and materials; track names and array order are never used.
    """
    bindings = _load_bindings(bindings)
    if not isinstance(approved, dict) or set(approved) != set(bindings['slots']):
        raise ValueError('审批文字位集合与绑定不一致')
    if len({r['material_id'] for r in bindings['slots'].values()}) != len(bindings['slots']):
        raise ValueError('不同文字位共享素材 ID，禁止换字')
    out = deepcopy(original)
    for slot_id, ref in bindings['slots'].items():
        mat = _material(out, ref)
        try:
            raw = json.loads(mat['content'])
        except (TypeError, ValueError):
            raise ValueError('文字素材 content 不是有效 JSON') from None
        if not isinstance(raw, dict) or 'text' not in raw or not isinstance(raw.get('styles'), list):
            raise ValueError('文字素材缺少 text/styles')
        old = raw['text']
        if old != ref.get('source_text'):
            raise ValueError('源工程文字与绑定 source_text 不一致（stale）')
        styles = raw['styles']
        run_refs = ref['runs']
        pairs = _approved_runs(ref, approved[slot_id])
        for rid, text in pairs:
            _validate_text(old, text, rid)
        if len(run_refs) == 1:
            if len(styles) != 1:
                raise ValueError('单样式文字位出现多段样式，未验证的适配器拒绝修改')
            style = styles[0]
            if style.get('range') != [0, len(old)] or run_refs[0].get('range') != [0, len(old)]:
                raise ValueError('样式范围并非完整覆盖，未验证的适配器拒绝修改')
            new_text = pairs[0][1]
            raw['text'] = new_text
            style['range'] = [0, len(new_text)]
        else:
            if len(styles) != len(run_refs):
                raise ValueError('多段样式数量与绑定 runs 不一致')
            # Order styles by range start and require exact match with binding ranges.
            ordered = sorted(styles, key=lambda s: tuple(s.get('range', [])))
            old_ranges = [tuple(r.get('range', [])) for r in run_refs]
            if [tuple(s.get('range', [])) for s in ordered] != old_ranges:
                raise ValueError('样式范围与绑定 runs 不一致')
            cursor = 0
            for run_ref in run_refs:
                if run_ref['range'][0] != cursor or run_ref['range'][1] <= cursor:
                    raise ValueError('源文字范围不连续')
                cursor = run_ref['range'][1]
            if cursor != len(old):
                raise ValueError('源文字范围未完整覆盖原文')
            texts = [text for _, text in pairs]
            new_text = ''.join(texts)
            cursor = 0
            for style, text in zip(ordered, texts):
                style['range'] = [cursor, cursor + len(text)]
                cursor += len(text)
            raw['text'] = new_text
        mat['content'] = json.dumps(raw, ensure_ascii=False, separators=(',', ':'))
    verify_patched(original, out, bindings, approved)
    return out


def verify_patched(original, out, bindings, approved):
    """Verify only content.text and style range endpoints changed."""
    bindings = _load_bindings(bindings)
    if not isinstance(approved, dict) or set(approved) != set(bindings['slots']):
        raise ValueError('审批文字位集合与绑定不一致')
    clone = deepcopy(out)
    for slot_id, ref in bindings['slots'].items():
        orig_mat = _material(original, ref)
        new_mat = _material(clone, ref)
        orig_raw = json.loads(orig_mat['content'])
        new_raw = json.loads(new_mat['content'])
        pairs = _approved_runs(ref, approved[slot_id])
        expected_raw = deepcopy(orig_raw)
        styles = expected_raw['styles']
        run_refs = ref['runs']
        if len(run_refs) == 1:
            if len(styles) != 1:
                raise ValueError('样式结构异常')
            expected_raw['text'] = pairs[0][1]
            styles[0]['range'] = [0, len(pairs[0][1])]
        else:
            if len(styles) != len(run_refs):
                raise ValueError('样式结构异常')
            ordered = sorted(styles, key=lambda s: tuple(s.get('range', [])))
            expected_raw['text'] = ''.join(t for _, t in pairs)
            cursor = 0
            for style, (_, text) in zip(ordered, pairs):
                style['range'] = [cursor, cursor + len(text)]
                cursor += len(text)
        if new_raw != expected_raw:
            raise ValueError('副本内容出现文字或样式范围之外的改动')
        # Restore original content string and require the rest of the document equal.
        new_mat['content'] = orig_mat['content']
    if clone != original:
        raise ValueError('副本出现文字、样式范围之外的结构或外观改动')


def _style_color(hex_color):
    h = hex_color.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _align(anchor):
    return {'left': 0, 'center': 1, 'right': 2}.get(anchor, 1)


def _fill_json(hex_color, alpha=1.0):
    """pyJianYingDraft 0.3.1 text material fill representation."""
    color = _style_color(hex_color)
    return {'alpha': alpha, 'content': {'render_type': 'solid',
                                        'solid': {'alpha': alpha, 'color': list(color)}}}


def _stroke_json(hex_color, width_ui, alpha=1.0):
    return {'content': {'solid': {'alpha': alpha, 'color': list(_style_color(hex_color))}},
            'width': float(width_ui) / 100.0 * 0.2}


def _keyframe_prop(jy, name):
    props = getattr(jy, 'KeyframeProperty', None)
    if props is None:
        return None
    return getattr(props, name, None)


_ANIM_NAMES = {
    ('in', 'pop'): '弹入',
    ('in', 'fade'): '渐显',
    ('in', 'slide', 'up'): '向上滑动',
    ('in', 'slide', 'down'): '向下滑动',
    ('in', 'slide', 'left'): '向左滑动',
    ('in', 'slide', 'right'): '向右滑动',
    ('out', 'pop'): '弹出',
    ('out', 'fade'): '渐隐',
    ('out', 'slide', 'up'): '向上滑动',
    ('out', 'slide', 'down'): '向下滑动',
    ('out', 'slide', 'left'): '向左滑动',
    ('out', 'slide', 'right'): '向右滑动',
}


def _animation_enum(jy, side, entry, gaps, sid):
    kind = entry.get('kind')
    if kind in ('cut', 'none', 'cut_out'):
        return None
    enum_cls = getattr(jy, 'TextIntro' if side == 'in' else 'TextOutro', None)
    if enum_cls is None:
        gaps.append(dict(slot_id=sid, field='anim.' + side,
                         reason='当前 pyJianYingDraft 版本缺少文字动画枚举'))
        return None
    key = None
    if kind in ('pop', 'fade'):
        key = _ANIM_NAMES.get((side, kind))
    elif kind == 'slide':
        direction = entry.get('direction')
        key = _ANIM_NAMES.get((side, 'slide', direction)) if direction else None
    if key is None:
        gaps.append(dict(slot_id=sid, field='anim.' + side,
                         reason='动画类型无法映射为剪映原生动画: ' + str(kind)))
        return None
    member = getattr(enum_cls, key, None)
    if member is None:
        gaps.append(dict(slot_id=sid, field='anim.' + side,
                         reason='目标草稿库缺少动画 ' + key))
        return None
    return member


def _apply_run_styles(raw, slot, styles_map):
    """Rewrite material content styles for every run with real style values."""
    text = raw.get('text')
    if text != slot['source_text']:
        raise ValueError('构建后文字回读不一致')
    if not isinstance(raw.get('styles'), list) or not raw['styles']:
        raise ValueError('文字素材缺少 styles')
    base = deepcopy(raw['styles'][0])
    runs = slot['runs']
    if len(runs) == 1 and len(raw['styles']) == 1:
        base['range'] = [runs[0]['range'][0], runs[0]['range'][1]]
    new_styles = []
    for run in runs:
        style = styles_map[run['style_id']]
        st = deepcopy(base)
        st['range'] = [run['range'][0], run['range'][1]]
        st['size'] = float(style['size_jy'])
        st['bold'] = bool(style.get('bold', False))
        st['italic'] = bool(style.get('italic', False))
        st['underline'] = bool(style.get('underline', False))
        alpha = float(style.get('alpha', 1.0))
        st['fill'] = _fill_json(style['fill'], alpha)
        stroke_fill = style.get('stroke_fill')
        if stroke_fill:
            width = float(style.get('stroke_width') or 0.0)
            if width <= 0:
                width = max(1.0, float(style.get('stroke_ratio') or 0.0) * float(style.get('size_px') or 100.0) * 5.0)
            st['strokes'] = [_stroke_json(stroke_fill, width)]
        else:
            st['strokes'] = []
        if style.get('font_resource_id'):
            st['font'] = {'id': str(style['font_resource_id']), 'path': 'D:'}
        elif st.get('font'):
            # keep a template font only when it was explicitly supplied
            pass
        new_styles.append(st)
    raw['styles'] = new_styles
    # Background box is material-level in Jianying drafts.  Apply when the
    # first run (or any run) asked for it; per-run differing boxes are a gap.
    boxes = [styles_map[r['style_id']] for r in runs if styles_map[r['style_id']].get('box')]
    if boxes:
        bx = boxes[0]
        raw.setdefault('background_color', bx.get('box_color') or '#000000')
        raw.setdefault('background_alpha', float(bx.get('box_alpha', 1.0)))
        raw.setdefault('background_style', 1)
        raw.setdefault('background_round_radius', float(bx.get('box_round_radius', 0.0)))
        raw.setdefault('background_height', 0.14)
        raw.setdefault('background_width', 0.14)
        raw.setdefault('background_horizontal_offset', -0.5)
        raw.setdefault('background_vertical_offset', -0.5)
    return raw


def _add_text_track(sc, jy, name):
    if hasattr(sc, 'append_track') and hasattr(jy, 'TrackSpec'):
        return sc.append_track(jy.TrackSpec(jy.TrackType.text, name))
    sc.add_track(jy.TrackType.text, track_name=name)
    return None


def _add_video_track(sc, jy, name):
    if hasattr(sc, 'append_track') and hasattr(jy, 'TrackSpec'):
        return sc.append_track(jy.TrackSpec(jy.TrackType.video, name))
    sc.add_track(jy.TrackType.video, track_name=name)
    return None


def _add_audio_track(sc, jy, name):
    if hasattr(sc, 'append_track') and hasattr(jy, 'TrackSpec'):
        return sc.append_track(jy.TrackSpec(jy.TrackType.audio, name))
    sc.add_track(jy.TrackType.audio, track_name=name)
    return None


def _resolve_media(path, media_root):
    p = Path(path)
    if not p.is_absolute():
        if media_root is None:
            raise ValueError('相对素材路径缺少媒体根目录')
        p = Path(media_root) / p
    p = p.resolve()
    if media_root is not None and not p.is_relative_to(Path(media_root).resolve()):
        raise ValueError('素材路径越出授权媒体目录')
    if not p.is_file():
        raise ValueError('素材文件缺失 ' + str(path))
    return p


def _apply_built_style_ranges(doc, bindings, scene):
    """Apply measured per-run styles (size/colour/border/font) to a fresh draft."""
    slots = scene_mod.slot_map(scene)
    for slot_id, ref in bindings['slots'].items():
        slot = slots[slot_id]
        mat = _material(doc, ref)
        raw = json.loads(mat['content'])
        if raw.get('text') != slot['source_text']:
            raise ValueError('构建后文字回读不一致')
        raw = _apply_run_styles(raw, slot, scene['styles'])
        mat['content'] = json.dumps(raw, ensure_ascii=False, separators=(',', ':'))
    return doc


def _finalize_draft_identity(stage_dir, duration_us):
    """Write unique draft identity and real folder/duration into draft metadata."""
    stage_dir = Path(stage_dir)
    meta_path = stage_dir / META_INFO
    if not meta_path.is_file():
        return None
    try:
        meta = read(meta_path)
    except ValueError:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    draft_id = str(uuid.uuid4()).upper()
    resolved = stage_dir.resolve()
    meta['draft_id'] = draft_id
    meta['draft_name'] = stage_dir.name
    meta['draft_fold_path'] = str(resolved)
    meta['draft_root_path'] = str(resolved.parent)
    meta['tm_duration'] = int(duration_us)
    put(meta_path, meta)
    doc_path = stage_dir / DRAFT
    doc = read(doc_path)
    if isinstance(doc, dict):
        doc['id'] = draft_id
        if 'draft_id' in doc:
            doc['draft_id'] = draft_id
        if 'name' in doc:
            doc['name'] = stage_dir.name
        put(doc_path, doc)
    return draft_id


def build_original(scene, stage_dir, *, jy=None, profile=None, media_root=None):
    """Build a first original draft from a validated structured scene.

    Returns {'root', 'bindings', 'manifest', 'document'}.  The caller moves it
    into a source revision directory; this function never overwrites a folder.
    """
    scene = scene_mod.validate_scene(scene)
    jy = jy or _import_jy()
    stage_dir = Path(stage_dir)
    if stage_dir.exists():
        raise FileExistsError('草稿暂存目录已存在')
    stage_dir.parent.mkdir(parents=True, exist_ok=True)
    canvas = scene['canvas']
    w, h = canvas['w'], canvas['h']
    fps = max(1, round(canvas['fps_num'] / canvas['fps_den']))
    profiles = (profile or {}).get('styles', {}) if isinstance(profile, dict) else {}
    profile_base = profile or {}

    if hasattr(jy, 'DraftFolder'):
        folder = jy.DraftFolder(str(stage_dir.parent))
        sc = folder.create_draft(stage_dir.name, w, h, fps, allow_replace=False)
    elif hasattr(jy, 'ScriptFile'):
        stage_dir.mkdir(parents=True)
        sc = jy.ScriptFile(w, h, fps, False)
    else:
        raise DraftLibraryUnavailable('pyJianYingDraft 缺少 DraftFolder/ScriptFile 接口')

    # Video/audio layers first, then each text slot on its own independent track.
    for item in scene.get('media', []):
        path = _resolve_media(item['path'], media_root)
        start = item.get('start_us', 0)
        dur = item.get('duration_us', canvas['duration_us'] - start)
        track = _add_video_track(sc, jy, item.get('name', '素材'))
        seg = jy.VideoSegment(str(path), jy.trange(start, dur))
        if hasattr(sc, 'add_segment'):
            sc.add_segment(seg, track if track is not None else item.get('name', '素材'))
    for item in scene.get('audio', []):
        path = _resolve_media(item['path'], media_root)
        start = item.get('start_us', 0)
        dur = item.get('duration_us', canvas['duration_us'] - start)
        track = _add_audio_track(sc, jy, item.get('name', '音频'))
        mat = jy.AudioMaterial(str(path))
        seg = jy.AudioSegment(mat, jy.trange(start, dur))
        if hasattr(sc, 'add_segment'):
            sc.add_segment(seg, track if track is not None else item.get('name', '音频'))

    created = []
    styles_map = scene['styles']
    gaps = []
    for slot in sorted(scene['slots'], key=lambda s: (s.get('z', 0), s['slot_id'])):
        sid = slot['slot_id']
        start, end = slot['span_us']
        name = f'{sid} {slot["role"]}'
        track = _add_text_track(sc, jy, name)
        style0 = styles_map[slot['runs'][0]['style_id']]
        prof = profiles.get(slot['runs'][0]['style_id'], {})
        style_kwargs = dict(size=style0['size_jy'], bold=bool(style0.get('bold')),
                            align=_align(slot['anchor']), color=_style_color(style0['fill']),
                            italic=bool(style0.get('italic', False)),
                            underline=bool(style0.get('underline', False)),
                            alpha=float(style0.get('alpha', 1.0)),
                            vertical=bool(style0.get('vertical', False)),
                            letter_spacing=int(style0.get('letter_spacing', 0)),
                            line_spacing=int(style0.get('line_spacing', 0)),
                            auto_wrapping=bool(style0.get('auto_wrapping', False)))
        try:
            style_obj = jy.TextStyle(**style_kwargs)
        except TypeError:
            # Older/stub libraries may not accept every optional keyword.
            minimal = {k: v for k, v in style_kwargs.items()
                       if k in ('size', 'bold', 'align', 'color')}
            style_obj = jy.TextStyle(**minimal)
        if prof.get('style_kwargs'):
            for key, value in prof['style_kwargs'].items():
                try:
                    setattr(style_obj, key, value)
                except Exception:
                    pass
        clip_kwargs = {}
        motion = slot.get('motion') or []
        keys = slot.get('keys') or []
        if motion:
            tx, ty = scene_mod.norm_xy(motion[0]['cx'], motion[0]['cy'], w, h)
        else:
            box = slot['box_px']
            tx, ty = scene_mod.norm_xy((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, w, h)
        clip_kwargs['transform_x'] = tx
        clip_kwargs['transform_y'] = ty
        clip_kwargs['rotation'] = float(slot.get('rotation', 0.0))
        clip_kwargs['alpha'] = float(style0.get('alpha', 1.0))
        clip_kwargs['scale_x'] = 1.0
        clip_kwargs['scale_y'] = 1.0
        clip_kwargs.update(prof.get('clip_kwargs', {}))
        seg_kwargs = dict(style=style_obj,
                          clip_settings=jy.ClipSettings(**clip_kwargs))
        if prof.get('font') is not None:
            seg_kwargs['font'] = prof['font']
        elif profile_base.get('font') is not None:
            seg_kwargs['font'] = profile_base['font']
        # Border from measured style unless the calibration profile overrides.
        if prof.get('border') is not None:
            seg_kwargs['border'] = prof['border']
        elif style0.get('stroke_fill') and hasattr(jy, 'TextBorder'):
            border_kwargs = dict(color=_style_color(style0['stroke_fill']),
                                 alpha=float(style0.get('alpha', 1.0)))
            width_ui = float(style0.get('stroke_width') or 0.0)
            if width_ui <= 0:
                width_ui = float(style0.get('stroke_ratio') or 0.0) * float(style0.get('size_px') or 100.0) * 5.0
            border_kwargs['width'] = max(1.0, min(100.0, width_ui))
            try:
                seg_kwargs['border'] = jy.TextBorder(**border_kwargs)
            except Exception:
                gaps.append(dict(slot_id=sid, field='style.border',
                                 reason='草稿库不支持带参数的 TextBorder，描边未写入'))
        if prof.get('shadow') is not None:
            seg_kwargs['shadow'] = prof['shadow']
        elif style0.get('shadow') and hasattr(jy, 'TextShadow'):
            try:
                seg_kwargs['shadow'] = jy.TextShadow(**style0['shadow'])
            except Exception:
                gaps.append(dict(slot_id=sid, field='style.shadow',
                                 reason='阴影参数无法写入草稿库'))
        else:
            seg_kwargs.pop('shadow', None)
        if style0.get('box'):
            if hasattr(jy, 'TextBackground'):
                try:
                    seg_kwargs['background'] = jy.TextBackground(
                        color=style0.get('box_color') or '#000000',
                        alpha=float(style0.get('box_alpha', 1.0)),
                        round_radius=float(style0.get('box_round_radius', 0.0)))
                except Exception:
                    gaps.append(dict(slot_id=sid, field='style.box',
                                     reason='草稿库不支持 TextBackground，底框未写入'))
            else:
                gaps.append(dict(slot_id=sid, field='style.box',
                                 reason='当前草稿库没有 TextBackground，底框未写入'))
        try:
            seg = jy.TextSegment(slot['source_text'], jy.trange(start, end - start), **seg_kwargs)
        except TypeError:
            seg_kwargs.pop('background', None)
            seg_kwargs.pop('shadow', None)
            seg_kwargs.pop('border', None)
            gaps.append(dict(slot_id=sid, field='style.segment_kwargs',
                             reason='草稿库 TextSegment 不接受部分样式参数，已降级基础样式'))
            seg = jy.TextSegment(slot['source_text'], jy.trange(start, end - start), **seg_kwargs)
        duration = end - start
        if keys:
            seen = set()
            for key in keys:
                prop_name = key['prop']
                prop = _keyframe_prop(jy, prop_name)
                if prop is None:
                    gaps.append(dict(slot_id=sid, field='keys.' + prop_name,
                                     reason='当前草稿库缺少关键帧属性，未写入'))
                    continue
                t_local = max(0, min(duration, int(key['t_us']) - start))
                token = (prop_name, t_local)
                if token in seen:
                    continue
                seen.add(token)
                try:
                    seg.add_keyframe(prop, t_local, float(key['value']))
                except (ValueError, TypeError, AttributeError) as exc:
                    gaps.append(dict(slot_id=sid, field='keys.' + prop_name,
                                     reason='关键帧写入失败: ' + str(exc)[:120]))
        elif motion:
            xs = [(p['t_us'], p['cx']) for p in motion]
            ys = [(p['t_us'], p['cy']) for p in motion]
            for t, x in scene_mod.simplify_x(xs):
                seg.add_keyframe(jy.KeyframeProperty.position_x,
                                 max(0, min(duration, t - start)), 2 * x / w - 1)
            for t, y in scene_mod.simplify_x(ys):
                seg.add_keyframe(jy.KeyframeProperty.position_y,
                                 max(0, min(duration, t - start)), 1 - 2 * y / h)
        anim = slot.get('anim') or {}
        if not keys and anim and hasattr(seg, 'add_animation'):
            for side in ('in', 'out'):
                entry = anim.get(side)
                if not isinstance(entry, dict):
                    continue
                member = _animation_enum(jy, side, entry, gaps, sid)
                if member is None:
                    continue
                dur = int(entry.get('duration_us') or 500000)
                dur = max(1, min(duration, dur))
                try:
                    seg.add_animation(member, duration=dur)
                except Exception as exc:
                    gaps.append(dict(slot_id=sid, field='anim.' + side,
                                     reason='原生动画写入失败: ' + str(exc)[:120]))
        sc.add_segment(seg, track if track is not None else name)
        created.append((slot, track, seg, name))

    if hasattr(sc, 'save'):
        sc.save()
    elif hasattr(sc, 'dumps'):
        data = json.loads(sc.dumps())
        put(stage_dir / DRAFT, data)
        put(stage_dir / META_INFO, dict(draft_name=stage_dir.name, draft_id=str(uuid.uuid4()),
                                        draft_fold_path=str(stage_dir), platform='windows'))
    if not (stage_dir / DRAFT).is_file():
        raise ValueError('草稿库未写出 draft_content.json')
    # pyJianYingDraft copies a blank draft_meta_info template (fixed draft_id,
    # empty name/fold path/duration).  Give every new draft its own identity
    # so multiple drafts coexist and Jianying can locate the folder.
    _finalize_draft_identity(stage_dir, canvas['duration_us'])

    doc = read(stage_dir / DRAFT)
    if not isinstance(doc, dict) or not doc.get('tracks'):
        raise ValueError('草稿轨道写入失败')

    # Resolve IDs.  Prefer object IDs assigned by the library; fall back to
    # locating by the unique track name assigned above during this first build.
    bindings_slots = {}
    for slot, track, seg, name in created:
        track_id = getattr(track, 'track_id', None) if track is not None else None
        if not track_id:
            matches = [t for t in doc.get('tracks', []) if t.get('name') == name]
            if len(matches) != 1:
                raise ValueError('无法唯一回读轨道 ' + name)
            track_obj = matches[0]
            track_id = track_obj.get('id')
        segment_id = getattr(seg, 'segment_id', None)
        material_id = getattr(seg, 'material_id', None)
        if not segment_id or not material_id:
            track_obj = next(t for t in doc.get('tracks', []) if t.get('id') == track_id)
            segs = track_obj.get('segments', [])
            if len(segs) != 1:
                raise ValueError('无法唯一回读文字片段 ' + slot['slot_id'])
            segment_id = segs[0].get('id')
            material_id = segs[0].get('material_id')
        bindings_slots[slot['slot_id']] = dict(
            track_id=track_id, segment_id=segment_id, material_id=material_id,
            source_text=slot['source_text'], span_us=list(slot['span_us']),
            runs=[dict(id=r['id'], style_id=r['style_id'], range=list(r['range']))
                  for r in slot['runs']],
            role=slot['role'])

    bindings = dict(version=1, scene_id=scene['id'], base_rev=scene['base_rev'],
                    draft_file=DRAFT, slots=bindings_slots)
    # Apply/verify multi-run style ranges before freezing.
    doc = _apply_built_style_ranges(doc, bindings, scene)
    # Verify material content and save patched document atomically.
    tmp = stage_dir / ('.' + DRAFT + '.' + uuid.uuid4().hex)
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, stage_dir / DRAFT)
    for sid, ref in bindings['slots'].items():
        mat = _material(doc, ref)
        raw = json.loads(mat['content'])
        slot = scene_mod.slot_map(scene)[sid]
        if raw.get('text') != slot['source_text']:
            raise ValueError('文字回读未通过，未提交草稿')
        if len(slot['runs']) == 1:
            if len(raw['styles']) != 1 or raw['styles'][0].get('range') != [0, len(slot['source_text'])]:
                raise ValueError('样式范围回读未通过')
    put(stage_dir / BINDINGS, bindings)
    manifest = project_manifest(stage_dir)
    put(stage_dir / META, manifest)
    return dict(root=stage_dir, bindings=bindings, manifest=manifest, document=doc,
                gaps=gaps)


def _require_source_unchanged(source_dir, before):
    after = project_manifest(source_dir)
    if before['sha256'] != after['sha256']:
        raise ValueError('源工程在操作期间发生变化，已停止并保留现场')


def stage_copy(source_dir, target_dir, bindings, approved, *, expected_source_manifest=None,
               delivery_meta=None):
    """Copy source project to a same-disk staging dir, patch text, atomic rename.

    source_dir stays untouched.  target_dir must not exist.  Returns dict with
    target, manifest, sidecar path and metadata.
    """
    source_dir = Path(source_dir).resolve()
    target_dir = Path(target_dir).resolve()
    if not source_dir.is_dir():
        raise ValueError('源工程目录不存在')
    if target_dir.exists():
        raise FileExistsError('目标工程已存在，禁止覆盖: ' + str(target_dir))
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if source_dir == target_dir or target_dir.is_relative_to(source_dir):
        raise ValueError('目标不能位于源工程内部')
    before = project_manifest(source_dir)
    if expected_source_manifest is not None:
        expected = expected_source_manifest['sha256'] if isinstance(expected_source_manifest, dict) else expected_source_manifest
        if before['sha256'] != expected:
            raise ValueError('源工程摘要与冻结版本不一致（stale）')
    bindings = _load_bindings(bindings)
    original = read(source_dir / DRAFT)
    if not isinstance(original, dict):
        raise ValueError('源工程缺少有效 draft_content.json')
    missing = missing_assets(original, source_dir)
    if missing:
        raise ValueError('源工程存在缺失素材: ' + ','.join(missing[:3]))
    patched = patch_copy_document(original, bindings, approved)
    stage = target_dir.parent / ('.vf-stage-' + uuid.uuid4().hex + '.partial')
    if stage.exists():
        shutil.rmtree(stage)
    try:
        shutil.copytree(source_dir, stage, symlinks=False)
        tmp = stage / ('.' + DRAFT + '.' + uuid.uuid4().hex)
        tmp.write_text(json.dumps(patched, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, stage / DRAFT)
        # Verify written JSON against original via bindings one more time.
        written = read(stage / DRAFT)
        verify_patched(original, written, bindings, approved)
        if missing_assets(written, stage):
            raise ValueError('副本素材引用缺失')
        manifest = project_manifest(stage)
        meta = dict(delivery_meta or {})
        meta.update(manifest_sha256=manifest['sha256'], file_count=len(manifest['files']),
                    source_manifest_sha256=before['sha256'], jianying_open='UNVERIFIED',
                    jianying_state='JY_VERIFY_PENDING',
                    note='剪映能打开与无缺失素材的实机检查需在目标环境完成')
        put(stage / SIDECAR, meta)
        _require_source_unchanged(source_dir, before)
        if target_dir.exists():
            raise FileExistsError('目标工程已存在，禁止覆盖: ' + str(target_dir))
        os.replace(stage, target_dir)
        return dict(target=target_dir, manifest=manifest, meta=meta,
                    sidecar=target_dir / SIDECAR)
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def reconcile_target(target_dir, expected_meta=None):
    """Crash recovery after rename-before-register.

    Returns sidecar metadata when the target directory manifest matches the
    recorded frozen manifest.  Otherwise quarantines the directory and raises
    QuarantineError.  Never overwrites an existing directory.
    """
    target_dir = Path(target_dir)
    if not target_dir.exists():
        raise FileNotFoundError('目标工程不存在')
    sidecar_path = target_dir / SIDECAR
    sidecar = read(sidecar_path) if sidecar_path.is_file() else None
    ok = isinstance(sidecar, dict) and sidecar.get('manifest_sha256')
    if ok:
        try:
            current = project_manifest(target_dir)
            ok = current['sha256'] == sidecar['manifest_sha256']
        except (OSError, ValueError):
            ok = False
    if ok and expected_meta:
        for key in ('delivery_key', 'snapshot_id'):
            if expected_meta.get(key) and sidecar.get(key) != expected_meta[key]:
                ok = False
    if ok:
        return sidecar
    quarantine = target_dir.parent / (target_dir.name + '.quarantine-' + uuid.uuid4().hex[:8])
    os.replace(target_dir, quarantine)
    raise QuarantineError('副本目录与冻结清单不一致，已隔离: ' + quarantine.name, quarantine)
