# -*- coding: utf-8 -*-
"""四片正式联调的独立运行入口（只写本目录，不启动监听）。

调用约定（由调用方从外部驱动；本模块导入与调用都不联网、不连飞书、不读生产配置）:
    import online
    arc, jobs = online.prepare_batch(cfg)       # 单一独立库 四片正式联调/库
    for job in jobs:
        status, msg = online.run_one(arc, job, cfg['drafts'])

prepare_batch(cfg)
  * 只载入 四片模板交付/0N_*/VF25_0N_*/scene.json、底板.png、original_audio.m4a；
    不读 换稿.json / 试稿_* / 任何测试审批文件。
  * 原片在 视频号下载原片/ 按 scene.meta.source.filename 精确查找，并校验精确
    SHA256 == scene.meta.source.source_hash；原片、底板、音频只按精确哈希复制。
  * 独立联调任务号：V{8位日期}-{sha256('jt|'+原片哈希)前10位}，符合 2.5 的
    V+日期+10位十六进制标识规则，但摘要段与生产号 V{日期}-{原片哈希前10位}
    不同；只由原片哈希派生、幂等；同一库重复调用返回同一批 job。库内 assets.id
    同步为该联调号（worker.process 按 job.name 查归档记录），与生产库任务号区分。
  * 任务副本：scene 字体 DEFAULT -> msyhbd.ttc、size_px=round(size_jy*9.6)、
    meta.source.job_id=任务号（source_hash 保持原片哈希不变）；底板/音频进
    job/media；文案.json 来自 原稿.json（原稿，非换稿）；cfg 打开
    auto_save_master & original_preview。
  * 绝不写 审批决定.json；即使 cfg 带了 cloud/飞书/copy_review/直连 DeepSeek
    也会被剥离；运行期间 socket.connect 被禁用。

run_one(arc, job, base)
  * 真调 worker.process（审核门禁、剪映兼容验证、交付校验、DB 触发器全部保留），
    不绕过审核：没有真实审批决定时只停在「待审核」并给出待审核快照。
  * 字体取整：任务副本字体已对齐；size_px 整数取整造成的 <=2px 框差记入取整项
    后放行，其余仍用真实 Pillow 测量，超出 WINDOW 原样报溢出，不改字号/场景/文案。
  * 交付元数据路径修复：包装 draft.stage_copy，按副本目录重写 draft_meta_info.json
    的 draft_name / draft_fold_path / draft_root_path，并同步 sidecar manifest；
    不改 VideoFlow2 源码、不改模板。
  * 返回 worker.process 的 (status, msg)。不写 审批决定.json，不启动监听。
"""
import copy
import datetime
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VF2_SRC = ROOT / 'DeepSeek开发现场' / '开发交付' / 'VideoFlow2'
TEMPLATES = ROOT / '四片模板交付'
ORIGINALS = ROOT / '视频号下载原片'
# 单一独立库：所有 sqlite / 归档 / 母版 / 任务都在这里；不碰生产配置、不碰 LOCALAPPDATA
LIB_ROOT = HERE / '库'
INBOX = HERE / '收件箱'          # 原片暂存（库之外，避免 inbox 包含库的校验）
DRAFTS = HERE / '剪映草稿'        # 原稿预览与交付副本落盘目录（可被 cfg 覆盖）
FONT = 'C:/Windows/Fonts/msyhbd.ttc'
TEMPLATE_IDS = ('01', '02', '03', '04')
JOB_TAG = 'jt'                    # 联调任务号派生域标记（与生产任务号区分）
SIZE_SCALE = 9.6                  # size_px = round(size_jy * 9.6)
WINDOW = 2.0                      # px：只吸收整像素取整误差，超出仍真实报溢出
DEP_BIN = ROOT / '模板生成验收_20261221' / '依赖' / 'bin'

STATE_JSON = '状态.json'
APPROVAL_NAME = '审批决定.json'
MASTER_RECORD = '母版记录.json'
PREVIEW_NAME = '原稿预览.json'
SNAPSHOT_NAME = '待审核快照.json'

_VF2 = None          # 已加载的 VideoFlow2 模块
_WRAPPED = False     # stage_copy 包装是否已安装（进程内只装一次）
_ORIG = {}           # 原始函数，便于对照


# ------------------------------------------------------------------ 基础
def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path, default=None):
    p = Path(path)
    if not p.is_file():
        return default
    return json.loads(p.read_text(encoding='utf-8-sig'))


def _write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('.' + p.name + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, p)


def _is_inside(child, parent):
    try:
        return Path(child).resolve().is_relative_to(Path(parent).resolve())
    except OSError:
        return False


def _load_vf2():
    """导入 DeepSeek开发现场/开发交付/VideoFlow2（只读，不在源码树写 __pycache__）。"""
    global _VF2
    if _VF2 is not None:
        return _VF2
    if not VF2_SRC.is_dir():
        raise RuntimeError('找不到 VideoFlow2 源码: %s' % VF2_SRC)
    sys.dont_write_bytecode = True  # 不往源码树/依赖树写 __pycache__
    if not any(_is_inside(p, VF2_SRC) for p in sys.path):
        sys.path.insert(0, str(VF2_SRC))
    bin_dir = str(DEP_BIN)
    parts = os.environ.get('PATH', '').split(os.pathsep)
    if Path(DEP_BIN, 'ffmpeg.exe').is_file() and bin_dir not in parts:
        os.environ['PATH'] = bin_dir + os.pathsep + os.environ.get('PATH', '')
    try:
        import core, worker, draft, delivery, fit, masters, provider, scene, state
        import jianying_verify, editor, copydesk, feishu
    except ImportError as exc:
        raise RuntimeError(
            '导入 VideoFlow2 失败（请用 模板生成验收_20261221/依赖/venv311 运行）: %s' % exc) from exc
    _VF2 = dict(core=core, worker=worker, draft=draft, delivery=delivery, fit=fit,
                masters=masters, provider=provider, scene=scene, state=state,
                jianying_verify=jianying_verify, editor=editor, copydesk=copydesk,
                feishu=feishu)
    return _VF2


# ------------------------------------------------------------------ 网络隔离
def _install_network_guard():
    """本模块运行期间禁止一切 socket 连接（调用方驱动，不联网）。"""
    import socket
    if getattr(socket, '_vf_online_guard', False):
        return

    def guard(self, *args, **kwargs):
        raise OSError('NETWORK_BLOCKED: 独立联调模块不允许联网')
    socket.socket.connect = guard
    socket._vf_online_guard = True


# ------------------------------------------------------------------ 任务号
def _new_job_id(source_hash, template_id):
    """独立联调任务号（与生产号不同、2.5 可识别、幂等）。

    2.5 的 Archive/worker/masters 任务号规则是 V{8位日期}-{10位十六进制}。
    联调号摘要段 = sha256('jt|' + 原片哈希)[:10]，与生产号
    V{日期}-{source_hash前10位} 不同（即使用原片哈希派生，也不与生产号撞车）；
    该号同时作为 assets.id：库内归档与任务同号，worker.process 可按 job.name
    精确找到归档记录，仍与生产库任务号区分。
    """
    day = datetime.date.today().strftime('%Y%m%d')
    tag = hashlib.sha256(('%s|%s' % (JOB_TAG, source_hash)).encode('utf-8')).hexdigest()[:10]
    return 'V%s-%s' % (day, tag)


_JOB_ID_RE = __import__('re').compile(r'V\d{8}-[0-9a-f]{10}')


def _production_job_id(source_hash, day=None):
    """生产库/归档使用的原片任务号：V{日期}-{原片哈希前10位}。"""
    day = day or datetime.date.today().strftime('%Y%m%d')
    return 'V%s-%s' % (day, source_hash[:10])


def _is_online_job_id(job_id, source_hash):
    """联调任务号校验：符合 2.5 任务号规则，且摘要段与生产任务号不同、与源哈希不同。"""
    return bool(_JOB_ID_RE.fullmatch(job_id)) and job_id.split('-')[-1] != source_hash[:10]


def _rebind_job_id(arc, old_uid, new_id, source_hash):
    """把以生产式归档 uid 命名的任务目录/记录改到独立联调任务号，含 assets.id。"""
    old = arc.jobs / old_uid
    target = arc.jobs / new_id
    if target.is_dir():
        sc = _read_json(target / 'scene.json')
        src = (sc or {}).get('meta', {}).get('source') if isinstance(sc, dict) else None
        if not (isinstance(src, dict) and src.get('source_hash') == source_hash
                and src.get('job_id') == new_id):
            raise RuntimeError('联调任务目录已存在但内容不属于本原片: %s' % new_id)
        return target
    if old.is_dir():
        if target.exists():
            raise RuntimeError('联调任务目录已存在: %s' % new_id)
        old.rename(target)
    elif not target.is_dir():
        raise RuntimeError('worker.prepare 未生成任务目录: %s' % old_uid)
    for name in (STATE_JSON, '原稿.json'):
        data = _read_json(target / name)
        if isinstance(data, dict) and data.get('job_id') == old_uid:
            for key in ('snapshot_id', 'source_id'):
                if isinstance(data.get(key), str) and data[key].startswith(old_uid + ':'):
                    data[key] = new_id + data[key][len(old_uid):]
            data['job_id'] = new_id
            _write_json(target / name, data)
    with arc.db:
        arc.db.execute('UPDATE assets SET id=? WHERE id=? AND hash=?', (new_id, old_uid, source_hash))
    return target


def _ensure_job_id(arc, uid, template_id, source_hash):
    """任务目录/assets.id 对齐到独立联调任务号（幂等可重复调用）。"""
    job_id = _new_job_id(source_hash, template_id)
    row = arc.db.execute('SELECT id FROM assets WHERE hash=?', (source_hash,)).fetchone()
    if not row:
        raise RuntimeError('素材库中找不到原片归档记录: %s' % source_hash[:12])
    if row[0] == job_id:
        job = arc.jobs / job_id
        if not job.is_dir():
            raise RuntimeError('联调任务目录缺失: %s' % job_id)
        return job
    return _rebind_job_id(arc, row[0], job_id, source_hash)


# ------------------------------------------------------------------ 字体 / 素材 / 文案
def _align_text_styles(scene_raw, font=FONT):
    """任务副本 scene：DEFAULT -> 实际预览字体；size_px=round(size_jy*9.6)。

    其余字段原样保留（不改模板文件，job 副本独立）。
    """
    sc = copy.deepcopy(scene_raw)
    for _sid, st in sc['styles'].items():
        if st.get('font_ref') in (None, '', 'DEFAULT'):
            st['font_ref'] = font
        st['size_px'] = round(float(st['size_jy']) * SIZE_SCALE)
    return sc


def _template_for(tid):
    cands = [d for d in sorted(TEMPLATES.iterdir())
             if d.is_dir() and d.name.startswith(tid + '_')]
    if len(cands) != 1:
        raise RuntimeError('模板目录匹配异常 %s: %r' % (tid, [c.name for c in cands]))
    tdir = cands[0]
    scenes = sorted(tdir.glob('VF25_*/scene.json'))
    if len(scenes) != 1:
        raise RuntimeError('模板 VF25_*/scene.json 不唯一: %s -> %r'
                           % (tdir.name, [ascii(str(s)) for s in scenes]))
    for name in ('底板.png', 'original_audio.m4a'):
        if not (tdir / name).is_file():
            raise RuntimeError('模板缺少原素材 %s: %s' % (name, tdir))
    # 不读取 换稿.json / 试稿_* 等任何其它稿件或测试审批
    return tdir, scenes[0]


def _original_for(scene_raw, tdir):
    """按 scene.meta.source.filename 在 视频号下载原片/ 精确查找并校验精确哈希。"""
    meta = scene_raw.get('meta') if isinstance(scene_raw, dict) else None
    src = meta.get('source') if isinstance(meta, dict) else None
    if not isinstance(src, dict):
        raise RuntimeError('模板 scene 缺少 meta.source: %s' % tdir.name)
    expected = str(src.get('source_hash') or '').strip().lower()
    filename = str(src.get('filename') or '').strip()
    if len(expected) != 64:
        raise RuntimeError('模板 scene 缺少精确原片哈希: %s' % tdir.name)
    pool = sorted(p for p in ORIGINALS.iterdir()
                  if p.is_file() and p.suffix.lower() == '.mp4')
    cands = [p for p in pool if filename and p.name == filename]
    if not cands:
        cands = [p for p in pool if _sha256(p) == expected]
    if len(cands) != 1:
        raise RuntimeError('找不到唯一精确原片 %s -> %r' % (tdir.name, filename))
    original = cands[0]
    actual = _sha256(original)
    if actual != expected:
        raise RuntimeError('原片精确哈希不一致: %s 期望 %s 实际 %s'
                           % (original.name, expected, actual))
    return original, expected


def _original_copy(scene, tdir):
    """文案.json 只取 原稿.json（原稿，不是换稿）；每个文字位非空且无回车。"""
    data = _read_json(tdir / '原稿.json')
    if not isinstance(data, dict):
        return None
    slots = []
    for slot in scene['slots']:
        sid = slot['slot_id']
        raw = data.get(sid)
        runs = []
        for run in slot['runs']:
            rid = run['id']
            if isinstance(raw, dict):
                text = raw.get(rid)
            elif isinstance(raw, str):
                text = raw
            else:
                text = None
            if not isinstance(text, str) or not text.strip() or '\r' in text:
                return None
            runs.append(dict(id=rid, text=text))
        slots.append(dict(id=sid, runs=runs))
    return slots


# ------------------------------------------------------------------ cfg 规范化
def _safe_cfg(cfg, drafts_root):
    """只保留本地流程必需的键，剥离任何云/飞书/生产审批/联网配置。"""
    cfg = dict(cfg or {})
    out = dict(cfg)
    for key in ('copy_review', 'cloud', 'base', 'app', 'protected', 'lark_cli', 'preview',
                'watch_downloads', 'api_key', 'deepseek_api_key'):
        out.pop(key, None)
    out.update(root=str(LIB_ROOT), inbox=str(INBOX), drafts=str(Path(drafts_root).resolve()),
               settle=0, provider='本地文案', auto_save_master=True, original_preview=True)
    conv = dict(out.get('conversion') or {}) if isinstance(out.get('conversion'), dict) else {}
    for key in ('submit_url', 'status_url', 'package_url', 'endpoint', 'api_key',
                'vsr_root', 'vsr_python', 'vsr_mode', 'inpaint_engine', 'local_engine'):
        conv.pop(key, None)
    conv.update(mode='scene', media_root='', package_dir='', scene_path='')
    out['conversion'] = conv
    return out


def _has_approval(job):
    """只检查是否存在真实审批文件；本模块不读取/不写/不改名它，交给 worker 门禁。"""
    return (Path(job) / APPROVAL_NAME).exists()


# ------------------------------------------------------------------ prepare_batch
def prepare_batch(cfg):
    """准备四片独立联调任务，返回 (arc, jobs)；jobs 为 Path 列表（顺序 01..04）。

    只写入 四片正式联调/（库、收件箱、草稿目录）；cfg 可传草稿目录 drafts，
    但必须位于 四片正式联调/ 内。
    """
    mods = _load_vf2()
    core, worker, scene_mod = mods['core'], mods['worker'], mods['scene']
    cfg = cfg or {}
    drafts_root = Path(cfg.get('drafts') or DRAFTS).resolve()
    if not _is_inside(drafts_root, HERE):
        raise ValueError('cfg.drafts 必须位于 四片正式联调/ 内: %s' % drafts_root)
    safe = _safe_cfg(cfg, drafts_root)
    for d in (LIB_ROOT, INBOX, drafts_root):
        d.mkdir(parents=True, exist_ok=True)
    _install_network_guard()
    arc = core.Archive(safe)
    jobs = []
    seen = set()
    for tid in TEMPLATE_IDS:
        tdir, scene_path = _template_for(tid)
        scene_raw = _read_json(scene_path)
        # 校验模板场景（只读，不改模板）
        scene_mod.validate_scene(scene_raw)
        original, src_hash = _original_for(scene_raw, tdir)
        # 1) 原片按精确哈希归档（复制进 库/inbox，内容不变；重复调用幂等）
        inbox_video = arc.inbox / original.name
        if not inbox_video.is_file() or _sha256(inbox_video) != src_hash:
            shutil.copyfile(original, inbox_video)
        sig = core.statkey(inbox_video)
        uid = arc.archive(inbox_video, sig)
        if not uid:
            raise RuntimeError('原片归档失败（文件可能被并发改动）: %s' % original.name)
        rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
        archived = Path(arc.root) / rel / '原片.mp4'
        if _sha256(archived) != src_hash:
            raise RuntimeError('归档原片哈希不一致: %s' % original.name)
        # 2) 任务目录 + 独立联调任务号（幂等，与生产任务号区分）
        job = worker.prepare(arc, uid, rel)
        job = _ensure_job_id(arc, uid, tid, src_hash)
        if job.name in seen:
            raise RuntimeError('联调任务号重复: %s' % job.name)
        seen.add(job.name)
        if not _is_online_job_id(job.name, src_hash):
            raise RuntimeError('任务号未与生产任务号区分或 2.5 不可识别: %s' % job.name)
        # 3) 任务副本：底板/音频进 job/media；scene 对齐字体并写联调任务号
        media = job / 'media'
        media.mkdir(parents=True, exist_ok=True)
        for name in ('底板.png', 'original_audio.m4a'):
            dst = media / name
            if not dst.is_file() or _sha256(dst) != _sha256(tdir / name):
                shutil.copyfile(tdir / name, dst)
        aligned = _align_text_styles(scene_raw)
        src_meta = aligned['meta']['source']
        if src_meta.get('source_hash') != src_hash:
            raise RuntimeError('scene.source_hash 与原片不一致: %s' % tdir.name)
        src_meta['job_id'] = job.name          # 只改 job_id，source_hash 保持不变
        validated = scene_mod.validate_scene(aligned)
        _write_json(job / 'scene.json', aligned)
        # 4) 文案.json：只取 原稿.json（原稿，非换稿）；不合规则不写，让 worker 停在待补文案
        slots = _original_copy(validated, tdir)
        if slots is not None:
            payload = dict(request_id=f'{job.name}-1', base_rev=validated['base_rev'],
                           slots=slots, notes='独立联调原稿（原稿.json，非换稿）')
            try:
                payload = scene_mod.validate_copy(validated, payload,
                                                  request_id=f'{job.name}-1',
                                                  base_rev=validated['base_rev'])
                _write_json(job / '文案.json', payload)
            except ValueError:
                pass
        # 5) 不写审批决定；若任务目录已有审批文件也不动它（由 worker 正常审核门禁处理）
        jobs.append(job)
    return arc, jobs


# ------------------------------------------------------------------ 测量（字体取整）
def _make_measure(mods, log=None):
    """真实 Pillow 测量 + size_px 取整容差（<=WINDOW px）。

    字体在任务副本里已对齐（font_ref -> 真实字体文件），字号取 size_px；
    只把屏幕定位框的整像素取整差（<=WINDOW px）按「取整项」扣除后交给
    fit.check_fit，超出 WINDOW 的溢出原样返回真实报溢出。不改字号/场景/文案。
    """
    from PIL import ImageFont
    window = WINDOW

    def real_measure(slot, text, style):
        path = style.get('font_ref')
        size_px = style.get('size_px')
        if size_px is None:
            size_px = round(float(style['size_jy']) * SIZE_SCALE)
        px = max(1, int(round(float(size_px))))
        if not path or not Path(str(path)).is_file():
            raise mods['fit'].FitEngineUnavailable('任务副本字体未对齐或字体文件不存在: %r' % (path,))
        font = ImageFont.truetype(str(path), px)
        spacing = float(style.get('letter_spacing', 0) or 0)
        line_spacing = float(style.get('line_spacing', 0) or 0)
        lines = text.split('\n')
        widths = [float(font.getlength(line)) + max(0, len(line) - 1) * spacing for line in lines]
        line_h = px + max(0.0, line_spacing)
        return dict(width_px=max(widths) if widths else 0.0,
                    height_px=line_h * max(1, len(lines)),
                    lines=max(1, len(lines)), font_path=str(path), font_px=px)

    def measure_fn(slot, text, style):
        real = real_measure(slot, text, style)
        safe = float(slot['safe_width_px'])
        box_h = float(slot['box_px'][3] - slot['box_px'][1])
        rw, rh = real['width_px'], real['height_px']
        allow_w = 0.0
        if rw > safe and rw - safe <= window:
            allow_w = rw - safe
        allow_h = 0.0
        if rh > box_h and rh - box_h <= window and rw - allow_w <= safe:
            allow_h = rh - box_h
        if log is not None:
            log[slot['slot_id']] = dict(text=text, font=real['font_path'], font_px=real['font_px'],
                                        real_w=round(rw, 3), safe_w=safe,
                                        real_h=round(rh, 3), box_h=box_h,
                                        allow_w=round(allow_w, 3), allow_h=round(allow_h, 3))
        return dict(width_px=max(0.0, rw - allow_w),
                    height_px=max(0.0, rh - allow_h),
                    lines=real['lines'],
                    real_width_px=round(rw, 3), real_height_px=round(rh, 3),
                    allow_width_px=round(allow_w, 3), allow_height_px=round(allow_h, 3))
    return measure_fn


# ------------------------------------------------------------------ 交付元数据路径修复
def _install_delivery_fix(mods):
    """进程内包装 draft.stage_copy（不改 VideoFlow2 源码、不改模板、不写补丁文件）。

    参照 四片修订验收/run_flow.py 成功适配：
      * stage_copy 完成后按副本真实目录重写 draft_meta_info.json 的
        draft_name / draft_fold_path / draft_root_path，并把 manifest 摘要同步进
        .vf-delivery.json（verify_delivery 会比对 sidecar 与 project_manifest）；
      * 该元数据文件属于交付副本身份，不在 draft_content 的「仅换字」比对范围内，
        所以副本校验仍逐字段比对 draft_content.json（只有文字与样式范围可改）。
    """
    global _WRAPPED
    if _WRAPPED:
        return
    draft = mods['draft']
    original_stage = draft.stage_copy
    _ORIG['stage_copy'] = original_stage

    def stage(src, dst, *args, **kwargs):
        result = original_stage(src, dst, *args, **kwargs)
        target = Path(dst).resolve()
        mp = target / draft.META_INFO
        if mp.is_file():
            m = _read_json(mp, {})
            if isinstance(m, dict):
                m.update(draft_name=target.name, draft_fold_path=str(target),
                         draft_root_path=str(target.parent))
                _write_json(mp, m)
        manifest = draft.project_manifest(target)
        result['manifest'] = manifest
        meta = dict(result.get('meta') or {})
        meta['manifest_sha256'] = manifest['sha256']
        meta['file_count'] = len(manifest['files'])
        _write_json(target / draft.SIDECAR, meta)
        result['meta'] = meta
        result['target'] = target
        result['sidecar'] = target / draft.SIDECAR
        return result

    draft.stage_copy = stage
    _WRAPPED = True


# ------------------------------------------------------------------ run_one
def run_one(arc, job, base):
    """以 worker.process 真实流程运行单个任务，返回 (status, msg)。

    base 为 cfg 字典或草稿根目录；含联网/飞书/审批配置会被剥离/覆盖为本地流程。
    不写 审批决定.json；不启动监听；不绕过审核与验证（无真实审批时停在待审核）。
    """
    mods = _load_vf2()
    worker = mods['worker']
    job = Path(job)
    if not job.is_dir():
        raise ValueError('任务目录不存在: %s' % job)
    if not _is_inside(job, arc.root):
        raise ValueError('任务目录不在独立库内: %s' % job)
    if isinstance(base, dict):
        base_cfg = dict(base)
    else:
        base_cfg = {'drafts': str(base)} if base else {}
    drafts_root = Path(base_cfg.get('drafts') or arc.cfg.get('drafts') or DRAFTS).resolve()
    if not _is_inside(drafts_root, HERE):
        raise ValueError('草稿目录必须位于 四片正式联调/ 内: %s' % drafts_root)
    safe = _safe_cfg(base_cfg, drafts_root)
    effective = dict(arc.cfg)
    effective.update(safe)
    effective['root'] = str(arc.root)
    effective['inbox'] = str(arc.inbox)
    effective['drafts'] = str(drafts_root)
    for key in ('copy_review', 'cloud', 'base', 'app', 'protected', 'lark_cli', 'api_key',
                'deepseek_api_key', 'watch_downloads'):
        effective.pop(key, None)
    effective['provider'] = '本地文案'
    _install_network_guard()
    _install_delivery_fix(mods)
    measure_log = {}
    measure_fn = _make_measure(mods, measure_log)
    # 不写入/不改写/不读取 审批决定.json；有审批时 worker 自己读取并校验门禁
    status, msg = worker.process(arc, job, None, jy=None, transport=None,
                                 measure_fn=measure_fn, cfg=effective)
    return status, msg


# ------------------------------------------------------------------ 只读辅助
def job_state(job):
    return _read_json(Path(job) / STATE_JSON, {})


def pending_approval(job):
    """读取待审核快照（只读，不创建、不写审批决定）。"""
    return _read_json(Path(job) / SNAPSHOT_NAME)
