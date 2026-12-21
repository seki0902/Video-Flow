"""Configurable source intake: real project package, structured scene or vendor.

Vendor endpoints are never invented here.  Without a local package/scene and
without explicitly configured, verified endpoints the worker reports a
diagnosable pending state and keeps the archived source untouched.
"""
from copy import deepcopy
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

from core import read, put, digest
import draft
import scene as scene_mod
import state
import jianying_verify


class ProviderPending(RuntimeError):
    """A diagnosable pending state; no fake success or template fallback."""

    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class PackageError(ValueError):
    pass


MODE_NAMES = {
    'auto': 'auto', '自动': 'auto', '': 'auto',
    'package': 'package', '本地工程包': 'package', '工程包': 'package',
    'scene': 'scene', '结构化数据': 'scene', '场景': 'scene',
    'local': 'local', '本地原片': 'local', '本地重建': 'local', '原片重建': 'local',
    'local_video': 'local', '本地原片重建': 'local',
    'vendor': 'vendor', '供应商接口': 'vendor', '供应商': 'vendor',
}

INTAKE_TABLE = """CREATE TABLE IF NOT EXISTS vf_intake_binding (
  fingerprint TEXT PRIMARY KEY NOT NULL,
  job_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  source_hash TEXT,
  created_at REAL NOT NULL
)"""


def conversion_config(cfg):
    raw = cfg.get('conversion') if isinstance(cfg, dict) else None
    if not isinstance(raw, dict):
        raw = {}
    mode = MODE_NAMES.get(str(raw.get('mode', cfg.get('provider_mode', 'auto'))).strip())
    if not mode:
        mode = 'auto'
    out = dict(raw)
    out['mode'] = mode
    for key in ('package_dir', 'scene_path', 'media_root', 'endpoint', 'submit_url',
                'status_url', 'package_url', 'api_key', 'vsr_root', 'vsr_python',
                'vsr_mode', 'inpaint_engine', 'local_engine'):
        out[key] = str(out.get(key) or '').strip()
    cli = out.get('vsr_root') or out.get('inpaint_engine') or out.get('local_engine')
    _ = cli
    out['poll_seconds'] = float(out.get('poll_seconds') or 2)
    out['timeout_seconds'] = float(out.get('timeout_seconds') or 120)
    out['rea_timeout'] = float(out.get('rea_timeout') or 3600)
    out['track_fps'] = float(out.get('track_fps') or 10.0)
    out['local_enabled'] = bool(out.get('local_enabled', True))
    # Trusted package download origins: explicit list or same origins as the
    # configured API endpoints.  Never accept an arbitrary origin returned by
    # the API.
    origins = []
    for candidate in (out.get('allowed_package_origins'), out.get('package_origins'),
                      out.get('trusted_origins')):
        if isinstance(candidate, str):
            origins.extend(x.strip() for x in candidate.split(',') if x.strip())
        elif isinstance(candidate, (list, tuple)):
            origins.extend(str(x).strip() for x in candidate if str(x).strip())
    for key in ('submit_url', 'status_url', 'package_url'):
        if out.get(key):
            origin = _origin(out[key])
            if origin and origin not in origins:
                origins.append(origin)
    out['trusted_package_origins'] = list(dict.fromkeys(origins))
    return out


def _origin(url):
    try:
        parts = urllib.parse.urlsplit(str(url))
    except Exception:
        return ''
    if parts.scheme != 'https' or not parts.netloc or parts.username or parts.password:
        return ''
    return parts.scheme + '://' + parts.netloc.lower()


def _safe_rel_path(path, base):
    try:
        return Path(path).resolve().is_relative_to(Path(base).resolve())
    except OSError:
        return False


def _looks_like_video(path):
    """Cheap container magic check used only to decide auto-mode local intake."""
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size < 64:
            return False
        with path.open('rb') as f:
            head = f.read(64)
        if len(head) >= 12 and head[4:8] == b'ftyp':
            return True
        if head.startswith(b'\x1a\x45\xdf\xa3'):
            return True
        if head.startswith(b'RIFF') and head[8:12] == b'AVI ':
            return True
        if head.startswith(b'FLV'):
            return True
        return False
    except OSError:
        return False


def _candidate_package_dir(job, conv):
    """Only task-scoped package directories are eligible.

    A configured base directory is never used directly as a shared package;
    only ``<package_dir>/<job_id>`` is accepted.
    """
    job = Path(job)
    names = ['工程包', '原稿工程', 'package']
    for name in names:
        p = job / name
        if p.is_dir() and (p / draft.DRAFT).is_file():
            return p
    if conv.get('package_dir'):
        base = Path(conv['package_dir'])
        candidate = base / job.name
        if candidate.is_dir() and (candidate / draft.DRAFT).is_file():
            return candidate
    return None


def _candidate_scene_path(job, conv):
    """Only task-local scenes are eligible; a shared global scene is rejected."""
    job = Path(job)
    for p in (job / 'scene.json', job / '原稿场景.json'):
        if p.is_file():
            return p
    if conv.get('scene_path'):
        p = Path(conv['scene_path'])
        if p.is_dir():
            candidate = p / job.name / 'scene.json'
            if candidate.is_file():
                return candidate
        elif p.is_file():
            # A single global scene file may only be used when it belongs to
            # this task directory; never another job's/shared scene.
            try:
                if Path(p).resolve().is_relative_to(job.resolve()):
                    return p
            except OSError:
                pass
    return None


def _safe_extract_zip(zip_path, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace('\\', '/')
            if name.startswith('/') or '..' in name.split('/') or ':' in name:
                raise PackageError('压缩包路径不安全')
            target = (dest / name).resolve()
            if not target.is_relative_to(dest.resolve()):
                raise PackageError('压缩包路径越界')
        zf.extractall(dest)
    roots = [p.parent for p in dest.rglob(draft.DRAFT)]
    if len(roots) == 1:
        return roots[0]
    if not roots:
        raise PackageError('压缩包内没有 draft_content.json')
    raise PackageError('压缩包内存在多个工程，无法确定取回目录')


def _segment_range(seg):
    tr = seg.get('target_timerange') if isinstance(seg, dict) else None
    if not isinstance(tr, dict):
        raise PackageError('片段缺少 target_timerange')
    start, duration = tr.get('start'), tr.get('duration')
    if type(start) is not int or type(duration) is not int or start < 0 or duration <= 0:
        raise PackageError('片段时长无效')
    return start, start + duration


def _text_content(mat):
    try:
        raw = json.loads(mat.get('content')) if isinstance(mat.get('content'), str) else mat.get('content')
    except (TypeError, ValueError):
        raise PackageError('文字素材 content 不是有效 JSON') from None
    if not isinstance(raw, dict) or not isinstance(raw.get('text'), str):
        raise PackageError('文字素材缺少 text')
    styles = raw.get('styles')
    if not isinstance(styles, list) or not styles:
        raise PackageError('文字素材缺少 styles')
    return raw


def _scene_from_document(doc, doc_root, package_scene=None):
    """Build/validate scene and bindings directly from draft_content.json IDs."""
    canvas_doc = doc.get('canvas_config') or doc.get('canvas') or {}
    w = canvas_doc.get('width') or canvas_doc.get('w') or 1080
    h = canvas_doc.get('height') or canvas_doc.get('h') or 1920
    fps = doc.get('fps') or 30
    if type(fps) is not int or fps <= 0:
        fps = 30
    tracks = doc.get('tracks')
    materials = doc.get('materials') or {}
    if not isinstance(tracks, list) or not isinstance(materials, dict):
        raise PackageError('草稿缺少 tracks/materials')
    texts = {m.get('id'): m for m in materials.get('texts', []) or [] if isinstance(m, dict)}
    if not texts:
        raise PackageError('工程包没有可编辑文字层（仅视频/字幕文件不算合格工程包）')
    max_end = 0
    extracted = []
    for track in tracks:
        if not isinstance(track, dict):
            raise PackageError('轨道格式无效')
        if track.get('type') != 'text':
            for seg in track.get('segments', []) or []:
                end = _segment_range(seg)[1]
                max_end = max(max_end, end)
            continue
        for seg in track.get('segments', []) or []:
            start, end = _segment_range(seg)
            max_end = max(max_end, end)
            mid = seg.get('material_id')
            if mid not in texts:
                raise PackageError('文字片段引用的素材不存在')
            same = sum(1 for t in tracks for s in t.get('segments', []) or []
                       if s.get('material_id') == mid)
            if same != 1:
                raise PackageError('文字素材被多个片段引用，需先在建稿阶段拆开')
            raw = _text_content(texts[mid])
            extracted.append(dict(track=track, seg=seg, mat=texts[mid], raw=raw,
                                  start=start, end=end))
    if not extracted:
        raise PackageError('工程包没有文字片段')
    missing = draft.missing_assets(doc, doc_root)
    if missing:
        raise PackageError('工程包素材缺失: ' + ','.join(missing[:5]))

    if package_scene is not None:
        sc = scene_mod.validate_scene(package_scene)
        # Validate bindings.json if present later; verify slot text set matches package in order
        if len(sc['slots']) != len(extracted):
            raise PackageError('scene.json 文字位数量与工程包文字片段不一致')
        for slot, item in zip(sc['slots'], extracted):
            if slot['source_text'] != item['raw']['text']:
                raise PackageError('scene.json 原文与工程包文字不一致: ' + slot['slot_id'])
        if max_end > sc['canvas']['duration_us']:
            raise PackageError('工程包片段时长超出声明画布时长')
    else:
        styles = {}
        slots = []
        for idx, item in enumerate(extracted, 1):
            raw = item['raw']
            text = raw['text']
            if not text.strip():
                raise PackageError('工程包包含空文字片段')
            style_list = raw['styles']
            ranges = []
            cursor = 0
            runs = []
            for j, st in enumerate(style_list, 1):
                rng = st.get('range')
                if not isinstance(rng, list) or len(rng) != 2 or type(rng[0]) is not int or type(rng[1]) is not int:
                    raise PackageError('文字样式范围格式无效')
                if rng[0] != cursor or rng[1] <= cursor or rng[1] > len(text):
                    raise PackageError('文字样式范围不连续或越界')
                cursor = rng[1]
                sid = f's{idx}_{j}'
                color = '#FFFFFF'
                raw_color = st.get('fill') or st.get('color')
                if isinstance(raw_color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', raw_color):
                    color = raw_color
                elif isinstance(raw_color, dict):
                    solid = ((raw_color.get('content') or {}).get('solid')
                             if isinstance(raw_color.get('content'), dict) else None)
                    rgb = solid.get('color') if isinstance(solid, dict) else None
                    if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                        try:
                            color = '#%02x%02x%02x' % tuple(
                                max(0, min(255, int(round(float(v) * 255)))) for v in rgb)
                        except (TypeError, ValueError):
                            pass
                size = st.get('size', 8)
                if not isinstance(size, (int, float)) or size <= 0:
                    size = 8
                font_obj = st.get('font')
                if isinstance(font_obj, dict):
                    font_ref = str(font_obj.get('id') or 'IMPORTED')
                else:
                    font_ref = str(font_obj or st.get('font_ref') or 'IMPORTED')
                strokes = st.get('strokes') if isinstance(st.get('strokes'), list) else []
                stroke_fill = None
                if strokes and isinstance(strokes[0], dict):
                    solid = ((strokes[0].get('content') or {}).get('solid')
                             if isinstance(strokes[0].get('content'), dict) else None)
                    srgb = solid.get('color') if isinstance(solid, dict) else None
                    if isinstance(srgb, (list, tuple)) and len(srgb) == 3:
                        try:
                            stroke_fill = '#%02x%02x%02x' % tuple(
                                max(0, min(255, int(round(float(v) * 255)))) for v in srgb)
                        except (TypeError, ValueError):
                            pass
                styles[sid] = dict(font_ref=font_ref,
                                   size_jy=float(size), bold=bool(st.get('bold', False)),
                                   fill=color, letter_spacing=0, line_spacing=0)
                if stroke_fill:
                    styles[sid]['stroke_fill'] = stroke_fill
                    styles[sid]['stroke_ratio'] = 0.05
                    styles[sid]['stroke_width'] = 10.0
                runs.append(dict(id=f'r{j}', range=[rng[0], rng[1]], style_id=sid))
            if cursor != len(text):
                raise PackageError('文字样式范围未覆盖全文')
            t0, t1 = item['start'], item['end']
            slot_id = f'S{idx:02d}'
            # Geometry is not recoverable from the binary pixels; placeholder
            # box records the canvas and is explicitly marked unverified.
            slots.append(dict(slot_id=slot_id, role='text', source_text=text,
                              z=idx, span_us=[t0, t1], box_px=[0, 0, int(w), int(h)],
                              anchor='center', max_lines=1, safe_width_px=int(w),
                              runs=runs, motion=[dict(t_us=t0, cx=w / 2, cy=h / 2)]))
        sc = dict(version=1, base_rev='package-import', id='package', unit='us',
                  canvas=dict(w=int(w), h=int(h), duration_us=int(max_end), fps_num=int(fps), fps_den=1),
                  styles=styles, slots=slots, media=[], audio=[],
                  meta=dict(geometry_verified=False))
    # Build bindings for every slot (from scene order aligned with extracted order).
    slots_by_id = scene_mod.slot_map(sc)
    bindings_slots = {}
    for slot, item in zip(sc['slots'], extracted):
        bindings_slots[slot['slot_id']] = dict(
            track_id=item['track'].get('id'), segment_id=item['seg'].get('id'),
            material_id=item['mat'].get('id'), source_text=item['raw']['text'],
            span_us=list(slot['span_us']),
            runs=[dict(id=r['id'], style_id=r['style_id'], range=list(r['range']))
                  for r in slot['runs']],
            role=slot['role'])
    # If the package supplied bindings.json, validate it matches scene IDs/contents.
    return sc, bindings_slots, extracted


def _validate_supplied_bindings(supplied, sc, bindings_slots):
    if not isinstance(supplied, dict) or not isinstance(supplied.get('slots'), dict):
        raise PackageError('bindings.json 结构无效')
    if set(supplied['slots']) != set(scene_mod.slot_map(sc)):
        raise PackageError('bindings.json 文字位集合与 scene.json 不一致')
    for sid, ref in supplied['slots'].items():
        ours = bindings_slots[sid]
        for key in ('track_id', 'segment_id', 'material_id'):
            if ref.get(key) != ours.get(key):
                raise PackageError(f'bindings.json {sid}.{key} 与工程包回读不一致')
        if ref.get('source_text') != ours.get('source_text'):
            raise PackageError(f'bindings.json {sid}.source_text 不一致')
        ref_runs = ref.get('runs', [])
        if ([(r.get('id'), r.get('range')) for r in ref_runs]
                != [(r['id'], r['range']) for r in ours['runs']]):
            raise PackageError(f'bindings.json {sid}.runs 与 scene/文字样式范围不一致')


def _next_source_rev(arc, job_id):
    row = arc.db.execute('SELECT COALESCE(MAX(rev),0) FROM vf_source WHERE job_id=?', (job_id,)).fetchone()
    return int(row[0]) + 1 if row else 1


def _claim_intake(arc, fingerprint, job_id, kind, source_hash=''):
    """Bind a package/result fingerprint to the first job that consumed it.

    Re-feeding the same package/result (from job A) to another job B is
    refused instead of silently registering a cross-video draft.
    """
    try:
        arc.db.executescript(INTAKE_TABLE)
    except Exception:
        pass
    fingerprint = str(fingerprint)
    job_id = str(job_id)
    row = arc.db.execute('SELECT job_id FROM vf_intake_binding WHERE fingerprint=?',
                         (fingerprint,)).fetchone()
    if row:
        if str(row[0]) != job_id:
            raise ProviderPending(
                'CONVERSION_SOURCE_BELONGS_TO_OTHER_JOB',
                '该工程包/结果清单已绑定到其他任务（' + str(row[0]) + '），拒绝用于当前任务 ' + job_id)
        return
    with arc.db:
        arc.db.execute(
            'INSERT OR IGNORE INTO vf_intake_binding(fingerprint,job_id,kind,source_hash,created_at) '
            'VALUES(?,?,?,?,?)', (fingerprint, job_id, kind, source_hash, time.time()))
    row = arc.db.execute('SELECT job_id FROM vf_intake_binding WHERE fingerprint=?',
                         (fingerprint,)).fetchone()
    if row and str(row[0]) != job_id:
        raise ProviderPending(
            'CONVERSION_SOURCE_BELONGS_TO_OTHER_JOB',
            '该工程包/结果清单已绑定到其他任务（' + str(row[0]) + '），拒绝用于当前任务 ' + job_id)


def _package_fingerprint(package_dir):
    """Deterministic digest over the files that identify a package result."""
    import tempfile
    root = Path(package_dir)
    rows = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel in (draft.META, draft.SIDECAR, 'manifest.json', '复刻报告.json'):
            continue
        try:
            import hashlib as _h
            h = _h.sha256()
            with path.open('rb') as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b''):
                    h.update(chunk)
            rows.append([rel, path.stat().st_size, h.hexdigest()])
        except OSError:
            continue
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _validate_scene_binding(sc, job_id, source_hash):
    meta = sc.get('meta') if isinstance(sc.get('meta'), dict) else {}
    bound_job = meta.get('job_id')
    if bound_job is None and isinstance(meta.get('source'), dict):
        bound_job = meta['source'].get('job_id')
    if bound_job and str(bound_job) != str(job_id):
        raise ProviderPending('CONVERSION_SOURCE_MISMATCH',
                              f'场景绑定的任务号为 {bound_job}，与当前任务 {job_id} 不一致，拒绝串片')
    bound_hash = meta.get('source_hash')
    if bound_hash is None and isinstance(meta.get('source'), dict):
        bound_hash = meta['source'].get('source_hash')
    if bound_hash and source_hash and str(bound_hash) != str(source_hash):
        raise ProviderPending('CONVERSION_SOURCE_MISMATCH',
                              '场景绑定的原片摘要与当前任务原片不一致，拒绝串片')


def _validate_manifest(manifest, job_id, source_hash, task_id=None):
    """Validate a supplier/local result manifest against this job and source."""
    detail = dict(job_id=str(job_id), source_hash=source_hash, task_id=task_id)
    if not isinstance(manifest, dict):
        raise ProviderPending('CONVERSION_RESULT_MANIFEST_INVALID', '结果清单不是 JSON 对象', detail)
    m_job = manifest.get('job_id') or manifest.get('任务编号')
    if m_job is None:
        raise ProviderPending('CONVERSION_RESULT_MANIFEST_INVALID', '结果清单缺少 job_id', detail)
    if str(m_job) != str(job_id):
        raise ProviderPending('CONVERSION_RESULT_MISMATCH',
                              f'结果清单 job_id={m_job} 与当前任务 {job_id} 不一致，拒绝串片', detail)
    m_hash = manifest.get('source_hash') or manifest.get('原片摘要') or manifest.get('source_sha256')
    if source_hash:
        if not m_hash:
            raise ProviderPending('CONVERSION_RESULT_MANIFEST_INVALID', '结果清单缺少 source_hash', detail)
        if str(m_hash) != str(source_hash):
            raise ProviderPending('CONVERSION_RESULT_MISMATCH',
                                  '结果清单的原片摘要与当前任务原片不一致，拒绝串片', detail)
    m_task = manifest.get('task_id') or manifest.get('vendor_task_id')
    if task_id is not None and m_task is not None and str(m_task) != str(task_id):
        raise ProviderPending('CONVERSION_RESULT_MISMATCH',
                              f'结果清单任务号 {m_task} 与供应商返回任务号 {task_id} 不一致', detail)
    return detail


def _find_result_manifest(directory):
    root = Path(directory)
    for name in ('result_manifest.json', '来源清单.json', 'source_manifest.json'):
        p = root / name
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                raise ProviderPending('CONVERSION_RESULT_MANIFEST_INVALID', name + ' 无法解析')
    return None


def _freeze_source(arc, job_id, stage_dir, scene_obj, bindings, base_rev,
                   provider_info, geometry_verified=True, source_hash=None, extra=None):
    """Write scene/bindings/manifest into a unique source revision folder."""
    stage_dir = Path(stage_dir)
    put(stage_dir / 'scene.json', scene_obj)
    put(stage_dir / 'bindings.json', bindings)
    manifest = draft.project_manifest(stage_dir)
    put(stage_dir / draft.META, manifest)
    rev = _next_source_rev(arc, job_id)
    root = arc.jobs / job_id / '原稿' / f'rev-{rev}'
    root.parent.mkdir(parents=True, exist_ok=True)
    if root.exists():
        raise ValueError('原稿修订目录已存在')
    os.replace(stage_dir, root)
    source_id = f'{job_id}:{base_rev}:rev{rev}'
    state.register_source(arc.db, source_id, job_id, rev, manifest['sha256'], str(root))
    verification = dict(structural=True, assets=True, duration=True, text_layers=True,
                        geometry=geometry_verified, jianying_open='UNVERIFIED',
                        jianying_state='JY_VERIFY_PENDING')
    if isinstance(provider_info, dict) and provider_info.get('style_calibrated') is not None:
        verification['style_calibrated'] = bool(provider_info.get('style_calibrated'))
    info = dict(source_id=source_id, job_id=job_id, rev=rev, base_rev=base_rev,
                root_path=str(root), manifest_sha256=manifest['sha256'],
                scene_path=str(root / 'scene.json'), bindings_path=str(root / 'bindings.json'),
                draft_path=str(root / draft.DRAFT), provider=provider_info,
                verification=verification, frozen=True)
    if source_hash:
        info['source_hash'] = source_hash
    if isinstance(extra, dict):
        info.update(extra)
    put(arc.jobs / job_id / '原稿.json', info)
    return info


def import_package(arc, job_id, package_dir, *, provider_info=None, scene_obj=None,
                   source_video=None, expected_manifest=None, task_id=None,
                   package_kind='package'):
    """Validate a real project package, copy it into a frozen source revision.

    Task isolation: a configured/global shared folder is never accepted;
    result manifests, scene bindings and the package fingerprint are checked
    against the current job and source video.
    """
    job_id = str(job_id)
    package_dir = Path(package_dir)
    source_hash = digest(Path(source_video)) if source_video and Path(source_video).is_file() else ''
    if package_dir.is_file() and package_dir.suffix.lower() == '.zip':
        work = Path(arc.jobs / job_id / ('.package-' + uuid.uuid4().hex + '.partial'))
        try:
            root = _safe_extract_zip(package_dir, work)
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise
        package_dir = root
        cleanup = work
    else:
        cleanup = None
    try:
        if not package_dir.is_dir():
            raise ProviderPending('CONVERSION_PACKAGE_MISSING', '未找到真实工程包目录')
        if not (package_dir / draft.DRAFT).is_file():
            raise ProviderPending('CONVERSION_INVALID_PACKAGE',
                                  '工程包缺少 draft_content.json；仅有 MP4/SRT/网页项目不能进入整包路线')
        if not (package_dir / draft.META_INFO).is_file():
            raise ProviderPending('CONVERSION_INVALID_PACKAGE',
                                  '工程包缺少 draft_meta_info.json，不是完整可识别草稿')
        try:
            doc = json.loads((package_dir / draft.DRAFT).read_text(encoding='utf-8-sig'))
        except (ValueError, OSError):
            raise ProviderPending('CONVERSION_INVALID_PACKAGE', 'draft_content.json 无法解析') from None
        supplied_scene = scene_obj
        if supplied_scene is None and (package_dir / 'scene.json').is_file():
            try:
                supplied_scene = json.loads((package_dir / 'scene.json').read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                raise ProviderPending('CONVERSION_INVALID_PACKAGE', 'scene.json 无法解析') from None
        try:
            sc, bindings_slots, extracted = _scene_from_document(doc, package_dir, supplied_scene)
        except PackageError as exc:
            raise ProviderPending('CONVERSION_INVALID_PACKAGE', str(exc)) from exc
        # Validate task/source bindings carried by scene or result manifest.
        _validate_scene_binding(sc, job_id, source_hash)
        result_manifest = _find_result_manifest(package_dir)
        if expected_manifest is not None:
            _validate_manifest(expected_manifest, job_id, source_hash, task_id=task_id)
            if result_manifest is not None:
                _validate_manifest(result_manifest, job_id, source_hash, task_id=task_id)
                for key in ('job_id', 'source_hash', 'task_id', 'vendor_task_id'):
                    if key in expected_manifest and key in result_manifest:
                        if str(expected_manifest[key]) != str(result_manifest[key]):
                            raise ProviderPending('CONVERSION_RESULT_MISMATCH',
                                                  f'接口返回的结果清单与包内结果清单 {key} 不一致')
            result_manifest = result_manifest or expected_manifest
        elif result_manifest is not None:
            _validate_manifest(result_manifest, job_id, source_hash, task_id=task_id)
        fingerprint = _package_fingerprint(package_dir)
        _claim_intake(arc, fingerprint, job_id, package_kind, source_hash=source_hash)
        bindings = dict(version=1, scene_id=sc['id'], base_rev=sc['base_rev'],
                        draft_file=draft.DRAFT, slots=bindings_slots)
        if (package_dir / 'bindings.json').is_file():
            try:
                supplied = json.loads((package_dir / 'bindings.json').read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                raise ProviderPending('CONVERSION_INVALID_PACKAGE', 'bindings.json 无法解析') from None
            try:
                _validate_supplied_bindings(supplied, sc, bindings_slots)
            except PackageError as exc:
                raise ProviderPending('CONVERSION_INVALID_PACKAGE', str(exc)) from exc
            # Preserve supplied run ids while keeping verified ID references.
            for sid, ref in supplied['slots'].items():
                bindings['slots'][sid]['runs'] = deepcopy(ref['runs'])
        geometry = bool((sc.get('meta') or {}).get('geometry_verified', supplied_scene is not None))
        if supplied_scene is None:
            sc['meta'] = dict(geometry_verified=False,
                              note='由工程包回读文字层；几何与安全宽度未从原片标定，改稿前需提供 scene.json 或完成标定')
        info_provider = dict(provider_info or dict(mode=package_kind, interface_verified=False))
        info_provider['source_hash'] = source_hash
        info_provider['package_fingerprint'] = fingerprint
        info_provider['manifest_verified'] = bool(result_manifest is not None)
        if task_id is not None:
            info_provider['task_id'] = str(task_id)
        stage = Path(arc.jobs / job_id / ('原稿-暂存-' + uuid.uuid4().hex))
        stage.mkdir(parents=True, exist_ok=True)
        try:
            # Copy package payload into stage without symlinks; keep input package read-only.
            for child in package_dir.iterdir():
                if child.name in ('scene.json', 'bindings.json', draft.META):
                    continue
                dest = stage / child.name
                if child.is_dir():
                    shutil.copytree(child, dest, symlinks=False)
                elif child.is_file() and not child.is_symlink():
                    shutil.copyfile(child, dest)
            info = _freeze_source(arc, job_id, stage, sc, bindings, sc['base_rev'],
                                  info_provider, geometry_verified=geometry,
                                  source_hash=source_hash)
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
        return info
    finally:
        if cleanup and cleanup.exists():
            shutil.rmtree(cleanup, ignore_errors=True)


def build_from_scene(arc, job_id, scene_path_or_obj, *, media_root=None, jy=None,
                     profile=None, provider_info=None, source_video=None):
    """Build first original draft from structured scene data via pyJianYingDraft."""
    job_id = str(job_id)
    source_hash = digest(Path(source_video)) if source_video and Path(source_video).is_file() else ''
    if isinstance(scene_path_or_obj, (str, os.PathLike)):
        scene_path = Path(scene_path_or_obj)
        try:
            sc_raw = json.loads(scene_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            raise ProviderPending('CONVERSION_SCENE_INVALID', 'scene.json 无法读取或不是有效 JSON') from None
        if media_root is None:
            media_root = scene_path.parent
    else:
        sc_raw = scene_path_or_obj
        scene_path = None
    try:
        sc = scene_mod.validate_scene(sc_raw)
    except ValueError as exc:
        raise ProviderPending('CONVERSION_SCENE_INVALID', '结构化场景校验失败: ' + str(exc)) from exc
    _validate_scene_binding(sc, job_id, source_hash)
    stage = Path(arc.jobs / job_id / ('原稿-暂存-' + uuid.uuid4().hex))
    stage.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:
            built = draft.build_original(sc, stage, jy=jy, profile=profile, media_root=media_root)
        except draft.DraftLibraryUnavailable as exc:
            raise ProviderPending('DRAFT_LIBRARY_UNAVAILABLE', str(exc)) from exc
        elif_gaps = built.get('gaps') or []
        info_provider = dict(provider_info or dict(mode='scene', interface_verified=False))
        info_provider['source_hash'] = source_hash
        info_provider['writer_gaps'] = elif_gaps
        info = _freeze_source(arc, job_id, built['root'], sc, built['bindings'], sc['base_rev'],
                              info_provider, geometry_verified=True, source_hash=source_hash)
        return info
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that restricts domains and never forwards credentials
    to a different origin."""

    def __init__(self, allowed_origins):
        super().__init__()
        self.allowed_origins = set(allowed_origins or [])

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target_origin = _origin(newurl)
        source_origin = _origin(req.full_url)
        if not target_origin or target_origin not in self.allowed_origins:
            raise urllib.error.URLError('redirect target origin not trusted: ' + str(newurl))
        new_headers = {}
        for k, v in req.headers.items():
            if k.lower() == 'authorization' and target_origin != source_origin:
                continue
            new_headers[k] = v
        return urllib.request.Request(newurl, data=req.data, headers=new_headers,
                                      method=req.get_method())


def _safe_fetch(url, method='GET', headers=None, data=None, timeout=30, allowed_origins=None):
    if not re.fullmatch(r'https://[^\s]+', str(url)):
        raise urllib.error.URLError('only https URLs are allowed')
    origin = _origin(url)
    allowed = set(allowed_origins or [])
    if origin:
        allowed.add(origin)
    if not origin or origin not in allowed:
        raise urllib.error.URLError('origin not trusted')
    opener = urllib.request.build_opener(_SafeRedirectHandler(allowed))
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _default_transport(url, method='GET', headers=None, data=None, timeout=30):
    try:
        return _safe_fetch(url, method, headers, data, timeout, [_origin(url)])
    except urllib.error.URLError:
        return 0, b''


def _default_download(url, headers=None, timeout=60, allowed_origins=None):
    return _safe_fetch(url, 'GET', headers, None, timeout, allowed_origins or [_origin(url)])


def _validate_package_url(package_url, trusted_origins):
    if not isinstance(package_url, str) or not re.fullmatch(r'https://[^\s]+', package_url):
        raise ProviderPending('CONVERSION_VENDOR_NO_PACKAGE', '工程包地址格式无效')
    origin = _origin(package_url)
    if not origin or origin not in set(trusted_origins or []):
        raise ProviderPending('CONVERSION_VENDOR_UNTRUSTED_ORIGIN',
                              '工程包下载地址不在可信域内，拒绝下载/不发送凭据: ' + str(origin or package_url))
    return origin


def _vendor_convert(arc, job_id, source_path, conv, transport=None, now=time.monotonic):
    endpoint_fields = {k: conv.get(k) for k in ('submit_url', 'status_url', 'package_url')}
    if not endpoint_fields['submit_url'] or not endpoint_fields['status_url']:
        raise ProviderPending(
            'CONVERSION_VENDOR_NOT_CONFIGURED',
            '尚未配置供应商接口（submit_url/status_url/package_url 及项目包取回方式）；'
            '不编造端点，原片已保留。')
    for key, value in endpoint_fields.items():
        if value and (not re.fullmatch(r'https://[^\s]+', value) or not _origin(value)):
            raise ProviderPending('CONVERSION_VENDOR_NOT_CONFIGURED',
                                  f'{key} 必须是配置中明确给出的 HTTPS 地址')
    trusted = list(conv.get('trusted_package_origins') or [])
    api_origins = list(dict.fromkeys([o for o in (_origin(conv['submit_url']), _origin(conv['status_url'])) if o]))
    if not trusted:
        trusted = list(api_origins)
    headers = {'Content-Type': 'application/json; charset=utf-8'}
    if conv.get('api_key'):
        headers['Authorization'] = 'Bearer ' + conv['api_key']
    download_headers = {'Accept': 'application/zip, application/octet-stream, */*'}
    source_path = Path(source_path)
    source_hash = digest(source_path)

    def api_call(url, method, body, timeout):
        if transport is not None:
            return transport(url, method, headers, body, timeout)
        return _safe_fetch(url, method, headers, body, timeout, api_origins)

    def download_call(url, timeout):
        # Download never carries submit API credentials.
        if transport is not None:
            return transport(url, 'GET', download_headers, None, timeout)
        return _default_download(url, download_headers, timeout, trusted)

    payload = dict(job_id=job_id, source_hash=source_hash, filename=source_path.name)
    try:
        status, body = api_call(conv['submit_url'], 'POST',
                                json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                                min(30, conv['timeout_seconds']))
        if status < 200 or status >= 300:
            raise ProviderPending('CONVERSION_VENDOR_UNAVAILABLE',
                                  f'供应商提交失败 HTTP {status}，原片已保留。')
        result = json.loads(body.decode('utf-8'))
        if not isinstance(result, dict):
            raise ProviderPending('CONVERSION_VENDOR_UNAVAILABLE', '供应商提交响应不是 JSON 对象')
        if result.get('job_id') not in (None, '', job_id):
            raise ProviderPending('CONVERSION_VENDOR_TASK_MISMATCH',
                                  '供应商提交响应任务号与当前任务不一致，原片已保留')
        if result.get('source_hash') not in (None, '') and str(result['source_hash']) != source_hash:
            raise ProviderPending('CONVERSION_VENDOR_TASK_MISMATCH',
                                  '供应商提交响应原片摘要与当前原片不一致，原片已保留')
        task_id = result.get('task_id') or result.get('id')
        if not task_id:
            raise ProviderPending('CONVERSION_VENDOR_UNAVAILABLE',
                                  '供应商响应缺少 task_id，不视为已提交成功。')
        deadline = now() + conv['timeout_seconds']
        package_url = conv.get('package_url') or result.get('package_url', '')
        if package_url:
            _validate_package_url(package_url, trusted)
        final = None
        while now() < deadline:
            status_url = conv['status_url']
            if '{task_id}' in status_url:
                status_url = status_url.replace('{task_id}', str(task_id))
            method = 'GET'
            data = None
            if '{task_id}' not in conv['status_url']:
                data = json.dumps(dict(task_id=task_id), ensure_ascii=False).encode('utf-8')
                method = 'POST'
            code, raw = api_call(status_url, method, data, 30)
            if code < 200 or code >= 300:
                raise ProviderPending('CONVERSION_VENDOR_UNAVAILABLE',
                                      f'供应商状态查询失败 HTTP {code}，原片已保留。')
            state_obj = json.loads(raw.decode('utf-8'))
            if not isinstance(state_obj, dict):
                raise ProviderPending('CONVERSION_VENDOR_UNAVAILABLE', '供应商状态响应不是 JSON 对象')
            if state_obj.get('job_id') not in (None, '', job_id):
                raise ProviderPending('CONVERSION_VENDOR_TASK_MISMATCH',
                                      '供应商状态响应任务号与当前任务不一致，原片已保留')
            if state_obj.get('source_hash') not in (None, '') and str(state_obj['source_hash']) != source_hash:
                raise ProviderPending('CONVERSION_VENDOR_TASK_MISMATCH',
                                      '供应商状态响应原片摘要与当前原片不一致，原片已保留')
            if state_obj.get('task_id') not in (None, '') and str(state_obj['task_id']) != str(task_id):
                raise ProviderPending('CONVERSION_VENDOR_TASK_MISMATCH',
                                      '供应商状态响应任务号与提交任务号不一致，原片已保留')
            state_name = str(state_obj.get('status', '')).lower()
            if state_name in ('failed', 'error', 'cancelled'):
                raise ProviderPending('CONVERSION_VENDOR_FAILED',
                                      '供应商任务失败，原片已保留。')
            if state_name in ('done', 'completed', 'succeeded', 'success'):
                final = state_obj
                if state_obj.get('package_url'):
                    _validate_package_url(state_obj['package_url'], trusted)
                    package_url = state_obj['package_url']
                break
            time.sleep(min(conv['poll_seconds'], max(0, deadline - now())))
        if final is None:
            raise ProviderPending('CONVERSION_VENDOR_TIMEOUT',
                                  '供应商转换等待超时，原片已保留，联网后可续跑。')
        if not package_url:
            raise ProviderPending('CONVERSION_VENDOR_NO_PACKAGE',
                                  '供应商未返回工程包下载地址，不按 MP4/SRT 降级。')
        _validate_package_url(package_url, trusted)
        code, raw = download_call(package_url, 60)
        if code < 200 or code >= 300 or not raw:
            raise ProviderPending('CONVERSION_VENDOR_NO_PACKAGE',
                                  f'工程包下载失败 HTTP {code}，原片已保留。')
        incoming = Path(arc.jobs / job_id) / ('供应商包-' + uuid.uuid4().hex + '.zip')
        incoming.parent.mkdir(parents=True, exist_ok=True)
        incoming.write_bytes(raw)
        expected_manifest = None
        if isinstance(final.get('result_manifest'), dict):
            expected_manifest = final['result_manifest']
        elif isinstance(final.get('manifest'), dict):
            expected_manifest = final['manifest']
        elif any(k in final for k in ('job_id', 'source_hash')):
            expected_manifest = dict(job_id=final.get('job_id', job_id),
                                     source_hash=final.get('source_hash', source_hash),
                                     task_id=final.get('task_id', task_id))
        try:
            return import_package(
                arc, job_id, incoming, source_video=source_path,
                expected_manifest=expected_manifest, task_id=str(task_id),
                package_kind='vendor',
                provider_info=dict(mode='vendor', interface_verified=False,
                                   endpoint_configured=True,
                                   vendor_task_id=str(task_id),
                                   submission_key_present=bool(conv.get('api_key')),
                                   trusted_package_origins=trusted))
        finally:
            if incoming.exists():
                incoming.unlink()
    except ProviderPending:
        raise
    except urllib.error.URLError as exc:
        raise ProviderPending('CONVERSION_OFFLINE_RETAINED',
                              '供应商接口暂不可用或域名不受信任，原片已保留: ' + str(exc)[:160]) from exc
    except (OSError, ValueError) as exc:
        raise ProviderPending('CONVERSION_OFFLINE_RETAINED',
                              '供应商接口暂不可用，原片已保留: ' + type(exc).__name__) from exc


def _local_convert(arc, job_id, source_video, conv, *, jy=None, profile=None):
    """Run the real local analysis/clean-plate/draft pipeline for one job."""
    import local_pipeline
    job_id = str(job_id)
    source_video = Path(source_video)
    if not source_video.is_file():
        raise ProviderPending('CONVERSION_SOURCE_MISSING', '缺少已归档原片')
    source_hash = digest(source_video)
    assets_dir = Path(arc.jobs / job_id) / '素材' / ('local-' + source_hash[:12] + '-' + uuid.uuid4().hex[:6])
    stage = Path(arc.jobs / job_id) / ('原稿-暂存-' + uuid.uuid4().hex)
    try:
        built = local_pipeline.build_local_original(
            source_video, stage, assets_dir, job_id=job_id, jy=jy, profile=profile,
            cfg=dict(conversion=conv), rea_timeout=conv.get('rea_timeout', 3600),
            track_fps=conv.get('track_fps', 10.0))
    except local_pipeline.LocalRebuildError as exc:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        code = exc.code
        if code == 'LOCAL_NO_TEXT_CUES':
            code = 'CONVERSION_NO_TEXT_CUES'
        raise ProviderPending(code, exc.message, exc.detail) from exc
    except draft.DraftLibraryUnavailable as exc:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise ProviderPending('DRAFT_LIBRARY_UNAVAILABLE', str(exc)) from exc
    except Exception as exc:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise ProviderPending('CONVERSION_LOCAL_FAILED',
                              '本地重建失败: ' + type(exc).__name__ + ': ' + str(exc)[:200]) from exc
    sc = built['scene']
    provider_info = dict(
        mode='local', interface_verified=False, engine='rea-video',
        rea_commit=rea_bridge_commit(), inpaint=built.get('report', {}).get('inpaint'),
        source_hash=source_hash, style_calibrated=False,
        replication=sc.get('meta', {}).get('replication'))
    try:
        info = _freeze_source(
            arc, job_id, built['root'], sc, built['bindings'], sc['base_rev'],
            provider_info, geometry_verified=True, source_hash=source_hash,
            extra=dict(assets_dir=str(assets_dir),
                       analysis_dir=str(built.get('analysis_dir') or ''),
                       gaps_count=len(built.get('gaps') or []),
                       replication=(sc.get('meta') or {}).get('replication')))
        info['report_path'] = str(Path(info['root_path']) / '复刻报告.json')
        put(arc.jobs / job_id / '原稿.json', info)
        return info
    except Exception:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        raise


def rea_bridge_commit():
    try:
        import rea_bridge
        return rea_bridge.REA_COMMIT
    except Exception:
        return ''


def ensure_original(arc, job_id, source_video=None, *, cfg=None, jy=None, profile=None,
                    transport=None):
    """Return frozen source info or raise ProviderPending with diagnostics."""
    job_id = str(job_id)
    job = Path(arc.jobs / job_id)
    info_path = job / '原稿.json'
    existing = read(info_path)
    if existing:
        root = Path(existing.get('root_path', ''))
        if not root.is_dir() or not (root / draft.DRAFT).is_file():
            raise ProviderPending('SOURCE_MISSING', '已登记原稿目录缺失，请恢复冻结原稿')
        manifest = draft.project_manifest(root)
        if manifest['sha256'] != existing.get('manifest_sha256'):
            raise ProviderPending('SOURCE_CHANGED', '冻结原稿摘要已变化，已停止改稿并保留现场')
        if source_video is not None and Path(source_video).is_file() and existing.get('source_hash'):
            if digest(Path(source_video)) != existing['source_hash']:
                raise ProviderPending('CONVERSION_SOURCE_MISMATCH',
                                      '当前任务原片与已登记原稿绑定的原片摘要不一致，拒绝串片')
        return existing
    conv = conversion_config(cfg or {})
    mode = conv['mode']
    package_dir = _candidate_package_dir(job, conv)
    scene_path = _candidate_scene_path(job, conv)
    pending = []

    def try_package():
        if not package_dir:
            pending.append('未发现任务目录工程包（draft_content.json + draft_meta_info.json）')
            return None
        return import_package(
            arc, job_id, package_dir, source_video=source_video,
            provider_info=dict(mode='package', interface_verified=False))

    def try_scene():
        if not scene_path:
            pending.append('未发现任务本地 scene.json 结构化数据')
            return None
        media_root = conv.get('media_root') or None
        if not media_root:
            media_root = job / 'media' if (job / 'media').is_dir() else scene_path.parent
        return build_from_scene(arc, job_id, scene_path, media_root=media_root, jy=jy,
                                profile=profile, source_video=source_video,
                                provider_info=dict(mode='scene', interface_verified=False))

    def try_local():
        if source_video is None or not Path(source_video).is_file():
            pending.append('缺少已归档原片，无法本地重建')
            return None
        return _local_convert(arc, job_id, source_video, conv, jy=jy, profile=profile)

    if mode == 'package':
        info = try_package()
        if info:
            return info
        raise ProviderPending('CONVERSION_PACKAGE_MISSING', '；'.join(pending))
    if mode == 'scene':
        info = try_scene()
        if info:
            return info
        raise ProviderPending('CONVERSION_SCENE_MISSING', '；'.join(pending))
    if mode == 'local':
        info = try_local()
        if info:
            return info
        raise ProviderPending('CONVERSION_SOURCE_MISSING', '；'.join(pending))
    if mode == 'vendor':
        if source_video is None:
            raise ProviderPending('CONVERSION_SOURCE_MISSING', '缺少已归档原片')
        return _vendor_convert(arc, job_id, source_video, conv, transport=transport)
    # auto: task-local package, task-local scene, real local video rebuild,
    # then explicitly configured vendor endpoints.
    errors = []
    for fn in (try_package, try_scene):
        try:
            info = fn()
        except ProviderPending as exc:
            if exc.code not in ('CONVERSION_INVALID_PACKAGE', 'CONVERSION_SCENE_INVALID',
                                'CONVERSION_SOURCE_MISMATCH'):
                raise
            pending.append(exc.message)
            errors.append(exc)
            info = None
        if info:
            return info
    local_error = None
    if conv.get('local_enabled') and source_video is not None and _looks_like_video(source_video):
        try:
            info = try_local()
        except ProviderPending as exc:
            local_error = exc
            pending.append(exc.code + ': ' + exc.message)
            info = None
        if info:
            return info
    if conv.get('submit_url') and conv.get('status_url'):
        if source_video is None:
            raise ProviderPending('CONVERSION_SOURCE_MISSING', '缺少已归档原片')
        return _vendor_convert(arc, job_id, source_video, conv, transport=transport)
    if local_error is not None:
        raise ProviderPending(local_error.code, local_error.message, local_error.detail)
    if errors:
        last = errors[-1]
        raise ProviderPending(last.code, last.message + '；' + '；'.join(pending))
    raise ProviderPending(
        'CONVERSION_NOT_CONFIGURED',
        '尚未接入真实工程包、结构化场景或供应商接口；原片已保留在素材库。'
        + (' 当前检查：' + '；'.join(pending) if pending else ''))
