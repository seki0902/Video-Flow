# -*- coding: utf-8 -*-
"""四片正式联调 live 入口：真实 core.settings() 生产飞书配置、真实 feishu.Base、真实 worker.process。

用法：模板生成验收_20261221\\依赖\\venv311\\Scripts\\python.exe -X utf8 live.py 01 02 03 04
  * 独立库 四片正式联调/库；联调号 = V+原片归档日的8位日期-+sha256('vf25live'+原片hash)[:10]（与生产号不同；跨午夜仍幂等）。
  * 先真实 archive 原片；assets.id / record.json / job 目录名统一为联调号；source_hash 保持真实原片哈希。
  * 复制四片模板交付/0N_*/ 的 底板.png、original_audio.m4a、VF25_*/scene.json，核验哈希后绑定 job。
  * 不写 文案.json；不创建审批决定；不触碰既有飞书行；飞书只看 DS文案；只对本轮新行；不启动监听。
  * 审核提醒按生产逻辑真实发送给 copy_review.recipient；只涉及本轮新建的任务与快照。
  * 改稿要求（写入 输入.json 并随飞书行字段下发）：只输出 request_id/base_rev/slots/notes JSON，
    所有 slots 各含 id、runs:[{id:r1,text:...}]，不得超原长度，保留分行，按原稿精简润色，过期日期标注历史，不虚构。
"""
import copy
import datetime
import hashlib
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VF2 = ROOT / 'DeepSeek开发现场' / '开发交付' / 'VideoFlow2'
TEMPLATES = ROOT / '四片模板交付'
ORIGINALS = ROOT / '视频号下载原片'
LIB = HERE / '库'
DRAFTS = HERE / '剪映草稿'
FONT = 'C:/Windows/Fonts/msyhbd.ttc'
WINDOW = 2.0
TAG = '【2.5联调】'
TIDS = ('01', '02', '03', '04')
PROGRESS = HERE / '进度.txt'

sys.path.insert(0, str(VF2))
sys.dont_write_bytecode = True
os.environ['PATH'] = str(ROOT / '模板生成验收_20261221' / '依赖' / 'bin') + os.pathsep + os.environ.get('PATH', '')

BRIEF = (
    '本轮为 2.5 正式联调（来源' + TAG + '）。改稿要求：只输出 JSON 对象，字段仅限 request_id、base_rev、slots、notes；'
    '全部 slots 含 id 与 runs:[{id:"r1",text:"..."}]；每个文字位不超原长度（字符数≤原稿）；保留原稿分行；按原稿精简润色；'
    '过期日期标“历史”；不虚构事实、机构、岗位、人数。notes 必须是单个字符串（不能是数组），最多 2 句核实说明。'
    '只输出紧凑、完整、可解析的 JSON：不要 Markdown 代码块，不要缩进，不要多余换行，不要任何 JSON 之外的解释。')


def log(msg):
    line = '[%s] %s' % (datetime.datetime.now().strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    with PROGRESS.open('a', encoding='utf-8') as f:
        f.write(line + '\n')


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def put_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name('.' + p.name + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, p)


def rjson(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'))


def load():
    import core, worker, draft, delivery, fit, masters, provider, scene, state, copydesk, editor, feishu
    import pyJianYingDraft as jy
    from PIL import ImageFont
    return dict(core=core, worker=worker, draft=draft, delivery=delivery, fit=fit, masters=masters,
                provider=provider, scene=scene, state=state, copydesk=copydesk, editor=editor,
                feishu=feishu, jy=jy, ImageFont=ImageFont)


def config(M):
    """真实 core.settings() 生产飞书配置 + 独立库/剪映目录/开关；watch_downloads 关闭。"""
    prod = M['core'].settings()
    review = prod.get('copy_review')
    if not review:
        raise RuntimeError('真实 core.settings() 未返回生产 copy_review（飞书审核表绑定），不能启用')
    cfg = copy.deepcopy(prod)
    cfg.update(root=str(LIB), inbox=str(LIB / 'inbox'), drafts=str(DRAFTS), settle=0,
               provider='飞书字段', auto_save_master=True, original_preview=True,
               watch_downloads=None, preview=False)
    conv = dict(cfg.get('conversion') or {})
    conv.update(mode='scene', media_root='', package_dir='', scene_path='')
    for k in ('submit_url', 'status_url', 'package_url', 'endpoint', 'api_key'):
        conv[k] = ''
    cfg['conversion'] = conv
    cfg['copy_review'] = dict(review)
    cfg['drafts'] = prod['drafts']
    if cfg.get('watch_downloads'):
        raise RuntimeError('watch_downloads 未关闭')
    LIB.mkdir(parents=True, exist_ok=True)
    DRAFTS.mkdir(parents=True, exist_ok=True)
    return cfg


# ---------------------------------------------------------------- 字体/测量/交付（同 四片修订验收/run_flow.py 已验证修复）
def align_text_styles(M, scene_raw):
    sc = copy.deepcopy(scene_raw)
    for _sid, st in sc['styles'].items():
        if st.get('font_ref') in (None, '', 'DEFAULT'):
            st['font_ref'] = FONT
        st['size_px'] = round(float(st['size_jy']) * 9.6)
    return sc


def real_measure(M, slot, text, style):
    ImageFont = M['ImageFont']
    path = style.get('font_ref')
    px = int(style.get('size_px'))
    font = ImageFont.truetype(str(path), px)
    spacing = float(style.get('letter_spacing', 0) or 0)
    line_spacing = float(style.get('line_spacing', 0) or 0)
    lines = text.split('\n')
    widths = [float(font.getlength(line)) + max(0, len(line) - 1) * spacing for line in lines]
    line_h = px + max(0.0, line_spacing)
    return dict(width_px=max(widths) if widths else 0.0, height_px=line_h * max(1, len(lines)),
                lines=max(1, len(lines)), font_path=str(path), font_px=px)


def measure_with_tolerance(M, raw_log):
    def fn(slot, text, style):
        real = real_measure(M, slot, text, style)
        sid = slot['slot_id']
        safe = float(slot['safe_width_px'])
        box_h = float(slot['box_px'][3] - slot['box_px'][1])
        rw, rh = real['width_px'], real['height_px']
        allow_w = 0.0
        if rw > safe and rw - safe <= WINDOW:
            allow_w = rw - safe
        allow_h = 0.0
        if rh > box_h and rh - box_h <= WINDOW and rw - allow_w <= safe:
            allow_h = rh - box_h
        raw_log[sid] = dict(text=text, font=real['font_path'], font_px=real['font_px'],
                            real_w=round(rw, 3), safe_w=safe, real_h=round(rh, 3), box_h=box_h,
                            allow_w=round(allow_w, 3), allow_h=round(allow_h, 3))
        return dict(width_px=max(0.0, rw - allow_w), height_px=max(0.0, rh - allow_h),
                    lines=real['lines'], real_width_px=round(rw, 3), real_height_px=round(rh, 3),
                    allow_width_px=round(allow_w, 3), allow_height_px=round(allow_h, 3))
    return fn


def install_delivery_fix(M):
    writer = M['draft']
    if getattr(writer.stage_copy, '_vf25_live_fix', False):
        return
    original_stage = writer.stage_copy

    def stage(src, dst, *args, **kwargs):
        result = original_stage(src, dst, *args, **kwargs)
        dst = Path(dst)
        mp = dst / 'draft_meta_info.json'
        m = rjson(mp)
        m.update(draft_name=dst.name, draft_fold_path=str(dst), draft_root_path=str(dst.parent))
        put_json(mp, m)
        result['manifest'] = writer.project_manifest(dst)
        result['meta']['manifest_sha256'] = result['manifest']['sha256']
        put_json(dst / writer.SIDECAR, result['meta'])
        return result

    stage._vf25_live_fix = True
    writer.stage_copy = stage


def fix_jy(M):
    """pyJianYingDraft 0.3.1 真实草稿库：provider.build_from_scene -> draft.build_original 调用
    `sc.add_track(TrackType, track_name=)` 与 `sc.add_segment(seg, track_name)`；
    0.3.1 实际 API 是 append_track(TrackSpec) -> TrackRef 与 add_segment(seg, TrackRef)。进程内适配。"""
    jy = M['jy']
    sf = getattr(jy, 'ScriptFile', None)
    if sf is None or getattr(sf, '_vf25_live_track', False):
        return
    ref_to_name = {}
    real_add_segment = sf.add_segment

    def add_track(self, track_type, track_name=None):
        tt = track_type if isinstance(track_type, jy.TrackType) else jy.TrackType(track_type)
        for i in range(0, 1000):
            nm = (track_name or 'track') if i == 0 else '%s_%d' % (track_name or 'track', i)
            try:
                ref = self.append_track(jy.TrackSpec(tt, nm))
            except NameError:
                continue
            except Exception:
                continue
            ref_to_name[id(ref)] = nm
            return nm
        raise RuntimeError('添加轨道已无可用名称: %s' % track_name)

    def add_segment(self, segment, track=None):
        if track is not None and not isinstance(track, str):
            track = ref_to_name.get(id(track), track)
        return real_add_segment(self, segment, track)

    sf.add_track = add_track
    sf.add_segment = add_segment
    sf._vf25_live_track = True


# ---------------------------------------------------------------- 模板/原片/任务号
def find_template(tid):
    ds = [d for d in sorted(TEMPLATES.iterdir()) if d.is_dir() and d.name.startswith(tid + '_')]
    assert len(ds) == 1, (tid, [d.name for d in ds])
    tdir = ds[0]
    scs = sorted(tdir.glob('VF25_*/scene.json'))
    assert len(scs) == 1, scs
    return tdir, scs[0]


def archive_day(rel, arch_name='', stamp=''):
    """联调号的日期取原片归档日，不取运行当天；跨午夜仍保持幂等。"""
    for part in Path(rel).parts:
        compact = part.replace('-', '')
        if len(part) == 10 and part.count('-') == 2 and compact.isdigit():
            return compact
    token = str(arch_name or '')
    if len(token) >= 9 and token[0] == 'V' and token[1:9].isdigit():
        return token[1:9]
    digits = ''.join(ch for ch in str(stamp or '')[:10] if ch.isdigit())
    if len(digits) >= 8:
        return digits[:8]
    raise RuntimeError('归档信息缺少日期，无法生成稳定联调号: rel=%r name=%r' % (rel, arch_name))


def job_id_for(src_hash, day):
    tag = hashlib.sha256(('vf25live' + src_hash).encode('utf-8')).hexdigest()[:10]
    return 'V%s-%s' % (day, tag)


# ---------------------------------------------------------------- 准备任务（真实归档 + 独立库联调号）
def prepare_one(M, cfg, tid):
    core, worker, scene_mod = M['core'], M['worker'], M['scene']
    tdir, scene_path = find_template(tid)
    raw = rjson(scene_path)
    scene_mod.validate_scene(raw)
    src = raw['meta']['source']
    src_hash = str(src['source_hash']).lower()
    fname = str(src.get('filename') or '')
    cands = [p for p in ORIGINALS.iterdir() if p.is_file() and p.name == fname]
    if not cands:
        cands = [p for p in ORIGINALS.iterdir() if p.is_file() and sha(p) == src_hash]
    assert len(cands) == 1, ('原片不唯一', fname)
    orig = cands[0]
    assert sha(orig) == src_hash, '原片哈希与模板 scene 不一致: %s' % orig.name

    arc = core.Archive(cfg)

    # 1) 真实 archive 原片（复制进独立 inbox 再 archive，不碰生产库）
    inbox_video = arc.inbox / orig.name
    if not inbox_video.is_file() or sha(inbox_video) != src_hash:
        shutil.copyfile(orig, inbox_video)
    uid = arc.archive(inbox_video, core.statkey(inbox_video))
    assert uid, 'archive 返回空'
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    arch_dir = Path(arc.root) / rel
    rec_path = arch_dir / 'record.json'
    rec = rjson(rec_path)
    if rec.get('hash') != src_hash:
        raise RuntimeError('归档 record.json hash 与原片不一致: %s' % rel)
    day = archive_day(rel, arch_dir.name, rec.get('time', ''))
    jid = job_id_for(src_hash, day)
    prod_id = arch_dir.name
    assert jid != prod_id, '联调号与生产号相同: %s' % jid
    # 2) 独立库内任务号：assets.id / record.json / 任务目录一致；source_hash 保持真实原片哈希
    if uid != jid:
        with arc.db:
            arc.db.execute('update assets set id=? where id=? and hash=?', (jid, uid, src_hash))
        rec['id'] = jid
        put_json(rec_path, rec)
    rec = rjson(rec_path)
    assert rec.get('id') == jid and rec.get('hash') == src_hash, 'record.json 未对齐联调号'
    row = arc.db.execute('select id,hash,rel from assets where id=?', (jid,)).fetchone()
    assert row and row[1] == src_hash, 'assets.id 未对齐联调号'
    archived = arch_dir / rec.get('video', '原片.mp4')
    assert sha(archived) == src_hash, '归档原片哈希不一致'

    # 3) 任务目录 = 联调号；如旧名目录有产物则改名为联调号（幂等）
    job = arc.jobs / jid
    if not job.is_dir() and (arc.jobs / uid).is_dir():
        (arc.jobs / uid).rename(job)
    worker.prepare(arc, jid, rel)

    # 4) 复制四片模板交付的底板/音频 + VF25_*/scene.json，核验哈希后绑定 job
    media = job / 'media'
    media.mkdir(parents=True, exist_ok=True)
    for n in ('底板.png', 'original_audio.m4a'):
        dst = media / n
        want = sha(tdir / n)
        if not dst.is_file() or sha(dst) != want:
            shutil.copyfile(tdir / n, dst)
        assert sha(dst) == want, '模板素材复制哈希不一致: %s' % n
    aligned = align_text_styles(M, raw)
    for key in ('media', 'audio'):
        for item in aligned.get(key, []) or []:
            p = Path(item['path'])
            if not p.is_absolute():
                cand = media / p.name
                if cand.is_file():
                    item['path'] = cand.name
    a_src = aligned['meta']['source']
    a_src['job_id'] = jid
    a_src['origin'] = TAG
    scene_mod.validate_scene(aligned)
    scene_copy = job / 'scene.json'
    if not scene_copy.is_file() or rjson(scene_copy) != aligned:
        put_json(scene_copy, aligned)
    assert rjson(scene_copy) == aligned, 'scene.json 副本不一致'
    # 模板原始 scene 副本留档（不改模板）
    tpl_scene = job / 'template_scene.json'
    if not tpl_scene.is_file() or sha(tpl_scene) != sha(scene_path):
        shutil.copyfile(scene_path, tpl_scene)

    # 5) 输入.json：任务号/来源【2.5联调】/改稿要求；不写 文案.json
    inp = job / '输入.json'
    fields = rjson(inp) if inp.is_file() else {}
    fields['任务编号'] = jid
    if not str(fields.get('来源', '')).startswith(TAG):
        fields['来源'] = TAG + str(fields.get('来源', ''))
    fields['改稿要求'] = BRIEF
    fields.setdefault('参考原文', '')
    fields.setdefault('事实依据', '')
    put_json(inp, fields)
    # 不写 文案.json（本入口从不创建它）
    return arc, job, dict(tid=tid, jid=jid, src_hash=src_hash, orig=orig, tdir=tdir,
                          scene_path=scene_path, scene_copy=scene_copy, aligned=aligned,
                          prod_id=prod_id)


# ---------------------------------------------------------------- 运行一片
def run_one(M, cfg, tid):
    worker, feishu = M['worker'], M['feishu']
    arc, job, info = prepare_one(M, cfg, tid)
    try:
        # 真实 feishu.Base（真实生产 base/app/lark_cli；不 create）
        base = feishu.Base(cfg)
        base.init(create=False)
        # 审核提醒保留生产行为：待审核快照会给绑定审核人发飞书私信
        raw_log = {}
        status, msg = worker.process(arc, job, base, jy=M['jy'], transport=None,
                                     measure_fn=measure_with_tolerance(M, raw_log), cfg=cfg)
        st = rjson(job / '状态.json') if (job / '状态.json').is_file() else {}
        snap = ''
        if (job / '待审核快照.json').is_file():
            s = rjson(job / '待审核快照.json')
            snap = ' 快照=%s' % s.get('snapshot_id', '')
        log('%s %s: 状态=%s | %s%s | 任务号=%s 源hash=%s 生产号=%s 草稿=%s' % (
            tid, job.name, status, (msg or '')[:220], snap,
            info['jid'], info['src_hash'][:16], info['prod_id'], st.get('草稿位置', '') or '（待审核，未生成）'))
        return dict(tid=tid, job=info['jid'], status=status, msg=msg,
                    snapshot=st.get('snapshot_id', ''), draft=st.get('草稿位置', ''), ok=True)
    finally:
        try:
            arc.db.close()
        except Exception:  # noqa: BLE001
            pass


def main(argv):
    M = load()
    install_delivery_fix(M)
    tids = []
    for a in argv[1:]:
        a = str(a).strip()
        if a not in TIDS:
            raise SystemExit('只接受 01/02/03/04，收到: %r' % a)
        if a not in tids:
            tids.append(a)
    if not tids:
        tids = list(TIDS)
    cfg = config(M)
    out = []
    for tid in tids:
        try:
            out.append(run_one(M, cfg, tid))
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc()
            log('%s 失败 %s: %s' % (tid, type(exc).__name__, exc))
            print(tb[-2000:], flush=True)
            out.append(dict(tid=tid, ok=False, error='%s: %s' % (type(exc).__name__, exc)))
    print(json.dumps(dict(tids=tids, results=out), ensure_ascii=False, indent=2), flush=True)
    return 0 if all(r.get('ok') for r in out) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
