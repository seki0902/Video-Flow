"""Worker: source intake -> configurable slot copy -> Feishu snapshot approval ->
copy-only draft replacement -> persistent notification/outbox.

No built-in layout templates, no MP4 render before draft, no text-baked copy,
no cache based on preview files and no forced second audit.  When a provider or
real source is not available the task stays in a diagnosable pending state.
"""
import json
import logging
import os
import sys
import threading
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core import Archive, lock, settings, read, put, short, HOME
import copydesk
import delivery
import draft
import editor
import fit as fit_mod
import masters
import provider
import scene as scene_mod
import state
from feishu import Base, TASK, EDIT, SNAPSHOT, col, col_raw, ai_copy


def prepare(arc, uid, rel):
    folder = arc.root / rel
    job = arc.jobs / uid
    job.mkdir(parents=True, exist_ok=True)
    meta = read(folder / 'record.json', {})
    if not (job / '输入.json').exists():
        fields = {
            '任务编号': uid,
            '来源': meta.get('source') or meta.get('filename', ''),
            '转发': meta.get('shareText', ''),
            '评论': meta.get('commentText', ''),
            '参考原文': '',
            '事实依据': meta.get('evidence', ''),
            '改稿要求': copydesk.brief() if arc.cfg.get('copy_review') else '',
        }
        put(job / '输入.json', fields)
    return job


def connect(base, job, fields, arc):
    if not base.ids:
        base.init()
    link = job / ('同步_' + short(base.b + base.ids[TASK]) + '.json')
    rid = read(link)
    if not rid:
        rid = base.ensure(TASK, {k: v for k, v in fields.items() if v not in ('', None)}, None)
        put(link, rid)
    return rid


def sig(x):
    return short(json.dumps(x, ensure_ascii=False, sort_keys=True), 16)


def _task_url(conf, task_rid):
    if not conf or not task_rid:
        return ''
    from urllib.parse import urlencode, urlsplit
    url = urlsplit(conf.get('url', ''))
    if url.scheme != 'https' or not url.netloc or url.path != '/base/' + str(conf.get('base', '')):
        return ''
    return url._replace(query=urlencode(dict(table=conf.get('task_table', conf.get('table', '')),
                                              view=conf.get('view', ''), record=task_rid)),
                        fragment='').geturl()


def _wait_for_ai(base, rid, job, row, st, req, snapshot_fields):
    """Wait for the configured Feishu DS文案 field; never treat submit as result."""
    if time.time() - st.get('waiting', time.time()) <= 120:
        return '待改稿', '等待飞书 DS文案 返回文字位稿。'
    timeout = ('待补文案', '飞书两分钟未返回新稿。请检查 DS文案 或填写人工稿/本机文案.json。')
    if not rid or not hasattr(base, 'trigger_field'):
        return timeout
    try:
        field = base.trigger_field()
    except ValueError as exc:
        return '待补文案', str(exc)
    if not field:
        return timeout
    marker = job / ('飞书单行_' + sig([base.b, base.ids[TASK], rid, req]) + '.json')
    if marker.exists():
        try:
            attempt = read(marker, {})
        except ValueError:
            attempt = {}
        if attempt.get('accepted') and time.time() - attempt.get('at', 0) <= 120:
            return '待改稿', '已请求飞书生成本行，等待结果。'
        return '待补文案', '本轮已尝试单行生成，不会重复请求。请检查飞书捷径和额度，或填写人工稿。'
    if col(row, '进度') != '待改稿':
        return timeout
    fresh = base.get(rid)
    if (fresh.get('record_id') != rid or col(fresh, '任务编号') != job.name or
        col(fresh, '写作轮次') != col(row, '写作轮次') or
        ai_copy(fresh) != ai_copy(row)):
        return '重读最新版本', ''
    try:
        marker.touch(exist_ok=False)
    except FileExistsError:
        return '重读最新版本', ''
    put(marker, dict(at=time.time(), accepted=False))
    try:
        base.cli.trigger_row(base.b, base.ids[TASK], field, rid)
    except (RuntimeError, ValueError) as exc:
        logging.warning('%s 飞书单行生成未确认 %s', job.name, exc)
        return '待补文案', '单行请求未确认，本轮不自动重试。请检查飞书捷径和额度。'
    put(marker, dict(at=time.time(), accepted=True))
    return '待改稿', '已请求飞书生成本行，等待结果。'


def _local_decision(job, snap, digest):
    path = job / '审批决定.json'
    if not path.is_file():
        return None
    try:
        data = read(path, {})
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get('snapshot_id') != snap['snapshot_id'] or data.get('digest') != digest:
        return dict(status='STALE', problem='本地审批决定与当前快照不一致，需重新确认')
    reviewer = str(data.get('reviewer') or '').strip()
    status = str(data.get('status') or '').strip()
    if not reviewer:
        return dict(status='DENIED', problem='本地审批缺少审核人')
    if status in ('通过', 'APPROVED', '已通过'):
        return dict(status='APPROVED', reviewer=reviewer)
    if status in ('退回', 'REJECTED', '退回重写'):
        return dict(status='REJECTED', reviewer=reviewer, problem='审核退回重写')
    return dict(status='PENDING', problem='等待审核决定')


def _notify_pending(base, conf, job, record_id, st, snap, title):
    if not (base and conf and conf.get('recipient')):
        return ''
    gate = st.get('review_gate') or {}
    if gate.get('snapshot_id') != snap['snapshot_id']:
        gate = dict(snapshot_id=snap['snapshot_id'], notice=str(uuid.uuid4()),
                    headline=title or '', attempts=0, retry=0)
    st['review_gate'] = gate
    try:
        warning = copydesk.notify(base, conf, job, record_id, gate)
    except ValueError as exc:
        warning = str(exc)
    st['review_gate'] = gate
    return warning


def process(arc, job, base=None, *, jy=None, transport=None, measure_fn=None, make=None, cfg=None,
            api_key=None):
    cfg = cfg or arc.cfg
    statepath = job / '状态.json'
    st = read(statepath, {})
    conf = cfg.get('copy_review')
    review = bool(conf)
    if review and not base:
        return '看板待连接', '无法实时确认文案审核，已暂停制作。'
    rid = None
    row = {}
    cloud_error = ''

    def finish(status, problem='', **extra):
        st['status'] = status
        st['error'] = problem
        st.update(extra)
        put(statepath, st)
        if rid:
            changes = {'进度': status, '问题': problem}
            for key in ('草稿位置', '输出文案', '核查提示', '快照记录', '母版编号', '写作轮次', '问题诊断'):
                if key in extra and isinstance(extra[key], (str, int)):
                    changes[key] = extra[key]
            if any(col(row, k) != v for k, v in changes.items()):
                try:
                    base.patch(rid, changes)
                    row.update({'fields': {**row.get('fields', {}), **changes}})
                except Exception:
                    raise
        return status, problem or cloud_error

    # Registered but unnotified: resume only the message task, never rebuild.
    if st.get('delivery_key') and base and conf and conf.get('recipient'):
        import jianying_verify as _jv
        jy_resume = _jv.check(job)
        if jy_resume['status'] == _jv.INCOMPATIBLE:
            return finish('剪映不兼容', 'JIANYING_INCOMPATIBLE: ' + jy_resume.get('reason', ''),
                          **{k: st[k] for k in ('草稿位置', '输出文案', '核查提示', '快照记录', '母版编号', '写作轮次') if k in st})
        try:
            sent = delivery.send_pending_notifications(arc, base, conf)
        except Exception as exc:
            return finish('通知待重试', '通知发送失败: ' + str(exc)[:140])
        out = state.outbox_row(arc.db, st['delivery_key'])
        if out and out.get('message_id'):
            return finish('已完成', out.get('payload', {}).get('diagnostic', ''),
                          **{k: st[k] for k in ('草稿位置', '输出文案', '核查提示', '快照记录', '母版编号', '写作轮次') if k in st})
        return finish('通知待重试', '通知尚未确认，仅补发消息，不重新建稿。',
                      **{k: st[k] for k in ('草稿位置', '输出文案', '核查提示', '快照记录', '母版编号', '写作轮次') if k in st})

    # Locate archived folder from database.
    dbrow = arc.db.execute('SELECT rel FROM assets WHERE id=?', (job.name,)).fetchone()
    if not dbrow:
        return finish('原片缺失', '素材库中找不到任务对应的归档记录')
    folder = arc.root / dbrow[0]
    meta = read(folder / 'record.json', {})
    video = folder / meta.get('video', '原片.mp4')
    input_path = job / '输入.json'
    fields = read(input_path, {})

    # 1) Source intake (package / scene / configured vendor).
    try:
        source_info = provider.ensure_original(arc, job.name, video, cfg=cfg, jy=jy, transport=transport)
        import jianying_verify
        jy_check = jianying_verify.check(job)
        put(job / '转换状态.json', dict(
            status='INCOMPATIBLE' if jy_check['status'] == jianying_verify.INCOMPATIBLE else 'READY',
            code=('JIANYING_INCOMPATIBLE' if jy_check['status'] == jianying_verify.INCOMPATIBLE
                  else 'SOURCE_VERIFIED'),
            at=time.time(),
            provider=source_info.get('provider'), verification=source_info.get('verification'),
            source_id=source_info.get('source_id'), rev=source_info.get('rev'),
            jianying_verification=jy_check,
            message='已完成结构、素材与文字层校验；剪映实机打开验证状态 '
                    + jy_check['status'] + '。'))
        if jy_check['status'] == jianying_verify.INCOMPATIBLE:
            return finish('剪映不兼容',
                          'JIANYING_INCOMPATIBLE: ' + jy_check.get('reason', '目标剪映不兼容，已停止生成与交付'),
                          剪映验证='JY_INCOMPATIBLE', 草稿位置='')
    except provider.ProviderPending as exc:
        diag = dict(status='PENDING', code=exc.code, message=exc.message, detail=exc.detail,
                    at=time.time(), source_kept=str(video), resume_hint='保留原片；接入配置或工程包后重试。')
        put(job / '转换状态.json', diag)
        if fields:
            fields['问题诊断'] = exc.code + ': ' + exc.message
            put(input_path, fields)
        return finish('待转换', exc.code + ': ' + exc.message,
                      问题诊断=exc.code + ': ' + exc.message, 草稿位置='')
    except Exception as exc:
        logging.exception('%s 原稿接入异常', job.name)
        diag = dict(status='PENDING', code='SOURCE_INTAKE_ERROR', message=str(exc)[:240], at=time.time())
        put(job / '转换状态.json', diag)
        return finish('待转换', 'SOURCE_INTAKE_ERROR: ' + str(exc)[:180],
                      问题诊断='SOURCE_INTAKE_ERROR', 草稿位置='')
    source_scene = scene_mod.validate_scene(read(source_info['scene_path']))
    source_bindings = read(source_info['bindings_path'])
    ref_text = '\n'.join(s['source_text'] for s in source_scene['slots'])
    changed_input = False
    if fields.get('参考原文') != ref_text:
        fields['参考原文'] = ref_text
        changed_input = True
    if not fields.get('改稿要求'):
        fields['改稿要求'] = copydesk.brief() if review else editor.writing_brief(
            fields.get('来源', ''), ref_text, fields.get('事实依据', ''))
        changed_input = True
    fields['任务编号'] = job.name
    if changed_input:
        put(input_path, fields)

    # 2) Feishu task row connection.
    if base:
        try:
            rid = connect(base, job, fields, arc)
            row = base.get(rid)
            if col(row, '任务编号') != job.name:
                raise ValueError('飞书任务编号不匹配')
            put(job / '看板缓存.json', row)
        except Exception as exc:
            cloud_error = '看板连接异常 ' + str(exc)[:160]
            rid = None
            row = read(job / '看板缓存.json', row)
            if review or cfg.get('provider') == '飞书字段':
                return finish('看板待连接', cloud_error)
    else:
        rid = None
    if base and not conf:
        return finish('待配置审核', '已连接飞书但尚未配置文字位审核快照绑定（copy-review.json）；'
                                  '未确认审批前不生成换字副本。', 草稿位置='')

    # 3) Master decision (verified source only; explicit reuse only).
    master_info = None
    try:
        saved = read(job / '母版记录.json', {})
        if saved and saved.get('saved') is False:
            master_info = None
        elif isinstance(saved, dict) and saved.get('number'):
            master_info = masters.available(arc, saved)
        else:
            local_sel = masters.choice(job)
            board_sel = masters.command(row) if base else {}
            selector = (board_sel.get('指定母版') or '').strip()
            if selector:
                master_info = masters.available(arc, selector)
                if not masters.same_structure(source_info['root_path'], master_info['root_path']):
                    raise masters.MasterError('指定母版的文字位结构与当前原稿不一致，禁止按名称或相似度套用')
            elif local_sel.get('selector'):
                master_info = masters.available(arc, local_sel)
                if not masters.same_structure(source_info['root_path'], master_info['root_path']):
                    raise masters.MasterError('指定母版的文字位结构与当前原稿不一致')
            else:
                action = (board_sel.get('母版处理') or '').strip() if base else ''
                if cfg.get('auto_save_master') or action == '保存为母版':
                    info = masters.freeze_master(arc, source_info)
                    put(job / '母版记录.json', info)
                    master_info = info
                elif action == '不保存':
                    put(job / '母版记录.json', dict(saved=False, source_id=source_info['source_id']))
                    master_info = None
                elif base and review:
                    return finish('待决定母版', '原稿工程已通过结构与文字层验证。请在飞书选择“保存为母版”或“不保存”。',
                                  母版编号='', 草稿位置='')
                else:
                    master_info = None
    except (masters.MasterError, ValueError) as exc:
        return finish('母版待处理', str(exc)[:220], 母版编号='')

    active_scene = source_scene
    active_bindings = source_bindings
    if master_info:
        active_scene = scene_mod.validate_scene(read(master_info['scene_path']))
        active_bindings = read(master_info['bindings_path'])
        if not masters.same_structure(source_info['root_path'], master_info['root_path']):
            return finish('母版待处理', '所选母版文字位结构与当前原稿不一致', 母版编号=master_info['display'])
    revision_tag = (f"M{int(master_info['number']):03d}:rev{int(master_info['rev'])}"
                    if master_info else f"source:{source_info['source_id']}:rev{source_info['rev']}")
    master_field = master_info['display'] if master_info else ''

    # Turn and rewrite / rejection handling.
    if col(row, '进度') == '待重写':
        turn_n = int(str(st.get('turn') or '1').rstrip('r') if str(st.get('turn') or '1').isdigit()
                     else 1) + 1
        turn = str(turn_n)
        st.update(turn=turn, waiting=time.time(), prior_ai=ai_copy(row), snapshot_id=None,
                  snapshot_digest=None, review_gate={}, force_new_snapshot=True)
        st.pop('output', None)
        put(statepath, st)
        if base and rid:
            try:
                base.patch(rid, {'进度': '待改稿', '写作轮次': turn, '问题': '',
                                 '人工稿': '', '草稿位置': ''})
                row = base.get(rid)
            except Exception as exc:
                cloud_error = str(exc)[:160]
        fields['写作轮次'] = turn
        put(input_path, fields)
    turn = str(st.get('turn') or (col(row, '写作轮次') if base else '') or '1')
    if st.get('turn') != turn:
        st['turn'] = turn

    # 4) Obtain slot copy (Feishu DS / direct DeepSeek / local slot JSON).
    brief = fields.get('改稿要求') or (copydesk.brief() if review else '')
    model_request = editor.slot_request(active_scene, job.name, turn, brief=brief)
    model_request_id = model_request['request_id']
    model_base_rev = active_scene['base_rev']
    answer = ''
    mode = cfg.get('provider', '本地文案')
    copy_obj = None
    copy_notes = ''
    if base and rid:
        # Keep task request fields in sync for the Feishu AI field formula.
        slot_values = {
            '任务编号': job.name, '写作轮次': turn,
            '来源': fields.get('来源', ''), '参考原文': fields.get('参考原文', ''),
            '事实依据': fields.get('事实依据', ''), '改稿要求': brief,
            '请求编号': model_request_id,
            '文字位清单': json.dumps(model_request, ensure_ascii=False),
            '母版编号': master_field,
        }
        changes = {k: v for k, v in slot_values.items() if col(row, k) != str(v)}
        if changes:
            try:
                base.patch(rid, changes)
                row = base.get(rid)
            except Exception as exc:
                cloud_error = '看板更新异常 ' + str(exc)[:160]
    if mode == '飞书字段' and not base:
        return finish('看板待连接', '飞书字段模式需要连接飞书看板')
    local_copy_file = job / '文案.json'
    if mode == '飞书字段' and base and rid:
        answer = ai_copy(row)
        if not answer or answer in ('|',) or answer == st.get('prior_ai'):
            req_key = sig([model_request_id, slot_values.get('文字位清单')])
            if st.get('request') != req_key:
                st.update(prior_ai=ai_copy(row), request=req_key, waiting=time.time())
                put(statepath, st)
            status, note = _wait_for_ai(base, rid, job, row, st, req_key, slot_values)
            if status == '重读最新版本':
                return status, note
            return finish(status, note, 母版编号=master_field, 草稿位置='')
        try:
            copy_obj, copy_notes = copydesk.split_result(answer, active_scene,
                                                         request_id=model_request_id, base_rev=model_base_rev)
        except ValueError as exc:
            return finish('待补文案', '飞书 DS文案 结构校验失败: ' + str(exc)[:180],
                          母版编号=master_field, 草稿位置='')
    elif mode == '直连DeepSeek' and not local_copy_file.is_file():
        cache = job / ('生成_' + sig([model_request_id, brief, active_scene['base_rev']]) + '.json')
        try:
            copy_obj = editor.generate(model_request, cache, scene=active_scene,
                                       request_id=model_request_id, base_rev=model_base_rev,
                                       transport=transport, api_key=api_key)
            copy_notes = copy_obj.get('notes', '') or '未提供核实说明，请核对正文及来源。'
        except Exception as exc:
            return finish('待补文案', str(exc)[:200], 母版编号=master_field, 草稿位置='')
    if copy_obj is None:
        if local_copy_file.is_file():
            try:
                copy_obj, copy_notes = copydesk.split_result(local_copy_file.read_text(encoding='utf-8-sig'),
                                                             active_scene, request_id=model_request_id,
                                                             base_rev=model_base_rev)
            except ValueError as exc:
                return finish('待补文案', '本机 文案.json 结构校验失败: ' + str(exc)[:180],
                              母版编号=master_field, 草稿位置='')
        else:
            return finish('待补文案', '请在本机任务目录提供文字位 文案.json、配置直连 DeepSeek 或在飞书 DS文案 返回。',
                          母版编号=master_field, 草稿位置='')

    # 5) Sync editable slot rows / read complete editable set / create snapshot.
    if base and rid:
        try:
            copydesk.sync_slot_rows(base, job.name, turn, active_scene, copy_obj, history_dir=job)
            editable = copydesk.read_editable_state(base, job.name, turn, active_scene)
        except ValueError as exc:
            return finish('待补文案', str(exc)[:200], 母版编号=master_field, 草稿位置='')
        effective_copy = editable['copy']
    else:
        effective_copy = copy_obj

    digest = copydesk.snapshot_digest(job.name, turn, revision_tag, active_scene, effective_copy)
    snapshot_row = None
    if st.get('snapshot_id') and st.get('snapshot_digest') == digest:
        try:
            existing = state.snapshot_row(arc.db, st['snapshot_id'])
            if existing.get('digest') == digest and existing.get('job_id') == job.name:
                snapshot_row = existing
        except ValueError:
            snapshot_row = None
    if snapshot_row is None:
        snap_request_id = f'{job.name}-{turn}-{digest[:10]}'
        if st.get('force_new_snapshot'):
            snap_request_id += '-' + uuid.uuid4().hex[:6]
            st['force_new_snapshot'] = False
        if base and rid:
            try:
                snapshot_row = copydesk.create_snapshot(
                    arc, base, job.name, turn, active_scene, effective_copy, source_info,
                    master_info=master_info, request_id=snap_request_id, notes=copy_notes)
            except Exception as exc:
                return finish('待审核', '创建审核快照失败: ' + str(exc)[:180], 母版编号=master_field, 草稿位置='')
        else:
            # Local explicit snapshot; approval still required via 审批决定.json.
            snapshot_id = 'S' + uuid.uuid4().hex[:20]
            snapshot_obj = dict(request_id=snap_request_id, base_rev=active_scene['base_rev'],
                                turn=turn, copy=effective_copy, revision_tag=revision_tag,
                                full_text=copydesk.compose_full_text(active_scene, effective_copy),
                                title=copydesk._title_of(active_scene, effective_copy),
                                notes=copy_notes or '',
                                source_id=source_info['source_id'], source_root=source_info['root_path'],
                                source_manifest_sha256=source_info['manifest_sha256'],
                                master_no=master_info['number'] if master_info else None,
                                master_rev=master_info['rev'] if master_info else None,
                                master_root=master_info['root_path'] if master_info else None,
                                master_manifest_sha256=master_info['manifest_sha256'] if master_info else None)
            try:
                snapshot_row = state.create_snapshot(
                    arc.db, snapshot_id, job.name, snap_request_id, source_info['source_id'],
                    snapshot_obj, digest, 'local-' + snapshot_id,
                    snapshot_obj['master_no'], snapshot_obj['master_rev'], state='PENDING')
            except Exception as exc:
                return finish('待审核', '创建本地审核快照失败: ' + str(exc)[:180])
        st.update(snapshot_id=snapshot_row['snapshot_id'], snapshot_digest=digest, review_gate={})
        put(statepath, st)
        put(job / '待审核快照.json', dict(
            snapshot_id=snapshot_row['snapshot_id'], digest=digest, request_id=snap_request_id,
            revision_tag=revision_tag, full_text=copydesk.compose_full_text(active_scene, effective_copy),
            copy=effective_copy, approval_hint='本地模式请写 审批决定.json：{snapshot_id,digest,status:"通过",reviewer}'))
        snapshot_row = state.snapshot_row(arc.db, snapshot_row['snapshot_id'])
    snapshot_id = snapshot_row['snapshot_id']
    full_text = snapshot_row['snapshot'].get('full_text', '')
    title = snapshot_row['snapshot'].get('title', '')
    out_common = dict(母版编号=master_field, 输出文案=full_text, 快照记录=snapshot_row.get('record_id', ''),
                      核查提示='\n'.join('🟡 ' + n for n in editor.risks(effective_copy, fields.get('事实依据', ''))) or '规则未发现疑点，仍需人工终审')

    # 6) Review decision / snapshot notification.
    problem = ''
    if base and rid:
        warning = _notify_pending(base, conf, job, snapshot_row['record_id'], st, snapshot_row, title)
        if warning:
            problem = warning
        put(statepath, st)
        result = copydesk.confirm_approval(arc, base, conf, snapshot_row, scene=active_scene,
                                           source_info=source_info, master_info=master_info,
                                           measure_fn=measure_fn)
        status = result['status']
        if status == 'PENDING':
            return finish('待审核', problem, **out_common, 草稿位置='')
        if status == 'REJECTED':
            turn_n = int(turn) + 1 if turn.isdigit() else 1
            new_turn = str(turn_n)
            st.update(turn=new_turn, waiting=time.time(), prior_ai=ai_copy(row),
                      snapshot_id=None, snapshot_digest=None, review_gate={}, force_new_snapshot=True)
            st.pop('output', None)
            put(statepath, st)
            try:
                base.patch(rid, {'进度': '待改稿', '写作轮次': new_turn, '问题': '审核退回，请重写',
                                 '草稿位置': ''})
            except Exception as exc:
                cloud_error = str(exc)[:160]
            return finish('待改稿', '审核退回重写' if not problem else problem)
        if status in ('INVALIDATED', 'CHANGED', 'REVISION_CHANGED', 'STALE_SNAPSHOT', 'DENIED', 'INVALID',
                      'NOT_APPROVED', 'REVISION_UNKNOWN'):
            if status in ('CHANGED', 'INVALIDATED'):
                st['force_new_snapshot'] = True
                st['snapshot_id'] = None
                st['snapshot_digest'] = None
                st['review_gate'] = {}
            put(statepath, st)
            if status in ('CHANGED',):
                return '重读最新版本', result.get('problem', '')
            return finish('待审核', result.get('problem', '审批无效'), **out_common, 草稿位置='')
        if status == 'FIT_OVERFLOW':
            return finish('排版待调整', result.get('problem', '')[:500], **out_common, 草稿位置='')
        if status == 'FIT_UNAVAILABLE':
            return finish('待排版测量', result.get('problem', '')[:240], **out_common, 草稿位置='')
        if status != 'APPROVED_OK':
            return finish('待审核', result.get('problem', status), **out_common, 草稿位置='')
        approved = result['approved']
    else:
        decision = _local_decision(job, snapshot_row, digest)
        if decision is None:
            return finish('待审核', '已生成本地待审核快照，请填写 审批决定.json 后再生成换字副本。',
                          **out_common, 草稿位置='')
        if decision['status'] == 'REJECTED':
            turn_n = int(turn) + 1 if turn.isdigit() else 1
            new_turn = str(turn_n)
            st.update(turn=new_turn, waiting=time.time(), snapshot_id=None, snapshot_digest=None,
                      review_gate={}, force_new_snapshot=True)
            st.pop('output', None)
            put(statepath, st)
            return finish('待改稿', '审核退回重写', 母版编号=master_field, 草稿位置='')
        if decision['status'] != 'APPROVED':
            return finish('待审核', decision.get('problem', '等待审核'), **out_common, 草稿位置='')
        if not state.run_row(arc.db, job.name) or state.run_row(arc.db, job.name).get('active_snapshot') != snapshot_id:
            return finish('待审核', '快照不是当前任务有效版本')
        state.set_decision(arc.db, snapshot_id, 'APPROVED', decision['reviewer'], state.now_us())
        try:
            issues = fit_mod.check_fit(active_scene, effective_copy, measure_fn=measure_fn)
        except fit_mod.FitEngineUnavailable as exc:
            return finish('待排版测量', str(exc)[:240], **out_common, 草稿位置='')
        if issues:
            return finish('排版待调整', fit_mod.format_issues(issues)[:500], **out_common, 草稿位置='')
        approved = {e['id']: {r['id']: r['text'] for r in e['runs']}
                    for e in effective_copy['slots']}

    # 7) Copy-only delivery in Jianying drafts root.
    import jianying_verify
    jy_final = jianying_verify.check(job)
    if jy_final['status'] == jianying_verify.INCOMPATIBLE:
        return finish('剪映不兼容', 'JIANYING_INCOMPATIBLE: ' + jy_final.get('reason', ''),
                      **out_common, 草稿位置='')
    drafts_root = cfg.get('drafts')
    if not drafts_root:
        return finish('待配置草稿目录', '未配置剪映草稿根目录，无法生成换字副本；已保留已批准快照。',
                      **out_common, 草稿位置='')
    if not Path(drafts_root).is_dir():
        return finish('待配置草稿目录', '剪映草稿根目录不存在: ' + str(drafts_root),
                      **out_common, 草稿位置='')
    task_url = _task_url(conf, rid) if base else ''
    try:
        dlv, outbox = delivery.deliver_copy(
            arc, job.name, snapshot_id, drafts_root=drafts_root, bindings=active_bindings,
            approved=approved, source_info=source_info, master_info=master_info, cfg=cfg,
            board=base, conf=conf, task_url=task_url)
    except delivery.DeliveryBlocked as exc:
        code = exc.code
        status_map = {
            'NOT_APPROVED': '待审核', 'NO_ACTIVE_SNAPSHOT': '待审核',
            'MASTER_DISABLED': '母版待处理', 'QUARANTINED': '交付已隔离',
            'DRAFTS_ROOT_MISSING': '待配置草稿目录', 'PROJECT_NAME_INVALID': '交付失败',
            'SOURCE_CHANGED': '原稿待核对', 'MASTER_CHANGED': '母版待核对',
            'DELIVERY_MISSING': '交付待恢复', 'DELIVERY_FAILED': '交付待重试',
            'NOTIFY_BINDING': '通知绑定待确认',
            'JIANYING_INCOMPATIBLE': '剪映不兼容',
        }
        return finish(status_map.get(code, '交付待重试'), f'{code}: {exc.message}'[:300],
                      **out_common, 草稿位置='')
    except Exception as exc:
        logging.exception('%s 交付异常', job.name)
        return finish('交付待重试', '交付异常: ' + str(exc)[:220], **out_common, 草稿位置='')
    draft_loc = str(dlv['target_path'])
    out = dict(out_common, 草稿位置=draft_loc, 版本号=dlv['version_no'],
               工程名=Path(draft_loc).name, 交付键=dlv['delivery_key'])
    st.update(output=out, delivery_key=dlv['delivery_key'], version=dlv['version_no'])
    if base and conf and conf.get('recipient'):
        try:
            sent = delivery.send_pending_notifications(arc, base, conf)
        except Exception as exc:
            finish('通知待重试', '通知发送失败: ' + str(exc)[:160], **out, 问题诊断='NOTIFY_PENDING')
            return '通知待重试', '通知发送失败，仅补发消息，不重新建稿。'
        outbox = state.outbox_row(arc.db, dlv['delivery_key'])
        if outbox and outbox.get('message_id'):
            return finish('已完成', problem, **out)
        return finish('通知待重试', '草稿已登记，飞书通知尚未确认；稍后只补发消息。',
                      **out, 问题诊断='NOTIFY_PENDING')
    if not base:
        # Local mode has no bound bot; outbox remains for a later bound send.
        return finish('已完成', (problem + ' ' if problem else '') + '本地模式未连接飞书，换字草稿已登记但未发送通知。', **out)
    return finish('已完成', problem, **out)


def produce(c, stop):
    arc = Archive(c)
    base = None
    while not stop.is_set():
        for uid, rel, old, previous in arc.rows():
            if stop.is_set():
                return
            try:
                job = prepare(arc, uid, rel)
                if c.get('cloud') and base is None:
                    base = Base(c)
                st, msg = process(arc, job, base)
                delay = {'已完成': 3600, '待人工审查': 90, '待补文案': 45, '待改稿': 45,
                         '看板待连接': 90, '待转换': 90, '待决定母版': 30, '待审核': 15,
                         '排版待调整': 60, '待排版测量': 90, '通知待重试': 45,
                         '待配置草稿目录': 120, '母版待处理': 60, '重读最新版本': 1,
                         '交付待重试': 60, '交付已隔离': 300,
                         '剪映不兼容': 300}.get(st, 18)
            except Exception as e:
                st = '异常待重试'
                msg = str(e)[:350]
                if previous != msg:
                    logging.exception('%s 执行失败', uid)
                delay = 120
            if st != old or previous != msg:
                logging.info('%s %s %s', uid, st, msg)
            arc.set(uid, st, msg, delay)
            stop.wait(.22)
        stop.wait(2)


def main():
    c = settings()
    root = Path(c['root'])
    root.mkdir(parents=True, exist_ok=True)
    with lock(root):
        handlers = [RotatingFileHandler(root / '运行日志.log', maxBytes=1500000, backupCount=2, encoding='utf-8')]
        if sys.stderr is not None:
            handlers.append(logging.StreamHandler())
        logging.basicConfig(format='%(asctime)s %(message)s', level=logging.INFO, handlers=handlers)
        stop = threading.Event()
        arc = Archive(c)
        session = uuid.uuid4().hex

        def heartbeat(running):
            put(root / '监听状态.json', dict(pid=os.getpid(), session=session, at=time.time(), running=running))
        with arc.db:
            arc.db.execute("update assets set retry=0 where state not in ('历史素材','已完成')")
        logging.info('监听 %s | %s', arc.inbox, '已启用飞书' if c.get('cloud') else '本地模式（不上传）')
        if arc.downloads:
            logging.info('同时监听 %s | %s', arc.downloads,
                         '招聘相关视频' if c['watch_downloads']['scope'] == 'jobs' else '全部新视频')
        t = threading.Thread(target=produce, args=(c, stop), daemon=True)
        t.start()
        try:
            while True:
                if not t.is_alive():
                    raise RuntimeError('处理线程退出，检查设置和日志')
                if read(root / '停止监听.json', {}).get('session') == session:
                    break
                heartbeat(True)
                try:
                    arc.scan()
                except OSError:
                    logging.exception('下载文件夹不可用')
                time.sleep(3)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            t.join()
            arc.db.close()
            heartbeat(False)


if __name__ == '__main__':
    main()
