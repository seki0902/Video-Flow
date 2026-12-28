"""Feishu slot review snapshots, approval verification and pending notice.

Editable slot rows are separate from immutable approval snapshots.  Every
human edit creates a new snapshot; an old approval can never be applied to a
newer draft.  Digest serialization is deterministic UTF-8 and preserves
spaces/newlines exactly (no `.strip()` on approved text).
"""
import json
import re
import time
import uuid
from urllib.parse import urlencode, urlsplit

from core import HOME, put, short
import editor
import fit as fit_mod
import scene as scene_mod
import state
from feishu import TASK, EDIT, SNAPSHOT, col, col_raw, ai_copy

PENDING = '待审核'
APPROVED = '通过'
REJECTED = '退回'
SUPERSEDED = '作废'
STATE_STATUS = {
    '待审核': 'PENDING', '通过': 'APPROVED', '已通过': 'APPROVED',
    '人工审核通过': 'APPROVED', '退回': 'REJECTED', '退回重写': 'REJECTED',
    '作废': 'SUPERSEDED', '已作废': 'SUPERSEDED',
}


def brief():
    return (HOME / '文案提示词.txt').read_text(encoding='utf-8-sig').strip()


def formula(table, fields, previous):
    def ref(name):
        return 'bitable::$table[' + table + '].$field[' + fields[name]['field_id'] + ']'
    turn = ref('写作轮次')
    parts = [ref('改稿要求'), '"【请求编号】"', ref('请求编号'),
             '"【文字位清单】"', ref('文字位清单'),
             '"【参考原文】"', ref('参考原文'),
             '"【事实依据，可空】"', ref('事实依据'),
             '"只输出 request_id/base_rev/slots/notes 的 JSON；只能改写已有文字位，禁止返回版式、模板、样式、颜色、坐标、时间或动画参数。以下轮次不上屏。"', turn]
    return ('IF(OR(' + turn + '="",' + turn + '="导入原稿"),' + previous + ','
            + '&CHAR(10)&'.join(parts) + ')')


def split_result(answer, scene=None, *, request_id=None, base_rev=None):
    """Validate model JSON; keep notes out of the on-screen copy."""
    copy_obj = editor.parse(answer, scene=scene, request_id=request_id, base_rev=base_rev)
    notes = copy_obj.get('notes', '')
    if not isinstance(notes, str) or not notes.strip():
        notes = '未提供核实说明，请核对正文及来源。'
    return copy_obj, notes


def _find_rows(board, table, field, value):
    if hasattr(board, 'find_rows'):
        return board.find_rows(table, field, value)
    key = col
    return [r for r in board.pages(board.path(table)) if key(r, field) == str(value).strip()
            or col_raw(r, field) == value]


def _create_row(board, table, values):
    if hasattr(board, 'create_row'):
        return board.create_row(table, values)
    path = board.path(table) + '?client_token=' + str(uuid.uuid4())
    return board.call(path, 'POST', {'fields': values})['record']['record_id']


def _patch_row(board, table, rid, values):
    if hasattr(board, 'patch_row'):
        return board.patch_row(table, rid, values)
    return board.call(board.path(table) + '/' + rid, 'PUT', {'fields': values})


def _get_row(board, table, rid):
    if hasattr(board, 'get_row'):
        return board.get_row(table, rid)
    return board.call(board.path(table) + '/' + rid)['record']


def row_key(job_id, turn, slot_id, run_id):
    return f'{job_id}|{turn}|{slot_id}|{run_id}'


def slot_rows(scene, copy_obj, job_id, turn):
    """Editable row values per slot/style run; source and suggestion are readonly."""
    by_slot = {e['id']: {r['id']: r['text'] for r in e['runs']} for e in copy_obj['slots']}
    rows = []
    for slot in scene['slots']:
        sid = slot['slot_id']
        for run in slot['runs']:
            rid = run['id']
            a, b = run['range']
            old_text = slot['source_text'][a:b]
            new_text = by_slot[sid][rid]
            rows.append(dict(
                key=row_key(job_id, turn, sid, rid),
                slot_id=sid, run_id=rid,
                values={
                    '记录键': row_key(job_id, turn, sid, rid),
                    '任务编号': job_id, '轮次': turn,
                    'slot_id': sid, 'run_id': rid,
                    '用途': slot['role'], '原文': old_text, '建议稿': new_text,
                    '人工稿': '', '更新序号': '1',
                    '字数建议': str(len(slot['source_text'])),
                    '换行约束': f"最多 {slot['max_lines']} 行；安全宽度 {slot['safe_width_px']} px；保留显式换行",
                }))
    return rows


def sync_slot_rows(board, job_id, turn, scene, copy_obj, *, history_dir=None):
    """Create/update editable rows.  Late suggestions never overwrite human edits."""
    rows = slot_rows(scene, copy_obj, job_id, turn)
    created = updated = 0
    for item in rows:
        values = item['values']
        matches = _find_rows(board, EDIT, '记录键', item['key'])
        if len(matches) > 1:
            raise ValueError('飞书文字位记录重复: ' + item['key'])
        if not matches:
            _create_row(board, EDIT, values)
            created += 1
            continue
        row = matches[0]
        if col_raw(row, '原文') != values['原文']:
            raise ValueError('飞书原文与冻结文字位不一致，停止覆盖: ' + item['key'])
        human = col_raw(row, '人工稿')
        suggestion = col_raw(row, '建议稿')
        patch = {}
        if suggestion != values['建议稿']:
            if not human:
                patch['建议稿'] = values['建议稿']
            elif history_dir is not None:
                put(history_dir / ('历史建议_' + short(item['key'] + values['建议稿'], 14) + '.json'),
                    dict(key=item['key'], turn=turn, suggestion=values['建议稿'],
                         kept_human=human, at=time.time()))
        for k in ('用途', '字数建议', '换行约束'):
            if col_raw(row, k) != values[k]:
                patch[k] = values[k]
        if patch:
            _patch_row(board, EDIT, row['record_id'], patch)
            updated += 1
    return dict(created=created, updated=updated, total=len(rows))


def fetch_edit_rows(board, job_id, turn):
    out = []
    for row in board.pages(board.path(EDIT)):
        if col_raw(row, '任务编号') == str(job_id) and col_raw(row, '轮次') == str(turn):
            out.append(row)
    return out


def read_editable_state(board, job_id, turn, scene):
    """Read complete slot row set, validate against scene and build exact copy."""
    rows = fetch_edit_rows(board, job_id, turn)
    by_key = {}
    for row in rows:
        key = col_raw(row, '记录键')
        if key in by_key:
            raise ValueError('飞书文字位记录重复: ' + key)
        by_key[key] = row
    slots_out = []
    for slot in scene['slots']:
        sid = slot['slot_id']
        runs_out = []
        for run in slot['runs']:
            rid = run['id']
            key = row_key(job_id, turn, sid, rid)
            if key not in by_key:
                raise ValueError('飞书文字位记录缺失: ' + key)
            row = by_key[key]
            a, b = run['range']
            expected_old = slot['source_text'][a:b]
            if col_raw(row, '原文') != expected_old:
                raise ValueError('飞书原文与冻结文字位不一致: ' + key)
            human = col_raw(row, '人工稿')
            suggestion = col_raw(row, '建议稿')
            effective = human if human != '' else suggestion
            if not isinstance(effective, str) or not effective.strip():
                raise ValueError('文字位为空，请填写人工稿或建议稿: ' + key)
            runs_out.append(dict(id=rid, text=effective))
        slots_out.append(dict(id=sid, runs=runs_out))
    raw = dict(request_id=f'{job_id}-{turn}', base_rev=scene['base_rev'], slots=slots_out)
    validated = scene_mod.validate_copy(scene, raw)
    return dict(copy=validated, rows={col_raw(r, '记录键'): r for r in rows},
                row_ids={col_raw(r, '记录键'): r['record_id'] for r in rows})


def snapshot_digest(job_id, turn, revision_tag, scene, copy_obj):
    texts = [(sid, rid, text) for sid, rid, _style, text in scene_mod.copy_texts(scene, copy_obj)]
    return scene_mod.canonical_digest(job_id, turn, revision_tag, texts)


def compose_full_text(scene, copy_obj):
    return scene_mod.compose_review_text(scene, copy_obj)


def _title_of(scene, copy_obj):
    joined = scene_mod.slot_joined_text(copy_obj)
    for slot in scene['slots']:
        if slot['role'] == 'title':
            return joined[slot['slot_id']]
    return joined[scene['slots'][0]['slot_id']]


def create_snapshot(arc, board, job_id, turn, scene, copy_obj, source_info,
                    master_info=None, *, request_id=None, revision_tag=None, notes=''):
    """Freeze a numbered snapshot row locally and in Feishu (idempotent on digest)."""
    request_id = request_id or copy_obj.get('request_id') or f'{job_id}-{turn}'
    if master_info:
        revision_tag = revision_tag or f"M{int(master_info['number']):03d}:rev{int(master_info['rev'])}"
    else:
        revision_tag = revision_tag or f"source:{source_info['source_id']}:rev{source_info['rev']}"
    digest = snapshot_digest(job_id, turn, revision_tag, scene, copy_obj)
    existing = arc.db.execute('SELECT snapshot_id FROM vf_snapshot WHERE job_id=? AND request_id=? AND digest=?',
                              (job_id, request_id, digest)).fetchone()
    if existing:
        return state.snapshot_row(arc.db, existing[0])
    full_text = compose_full_text(scene, copy_obj)
    title = _title_of(scene, copy_obj)
    snapshot_id = 'S' + uuid.uuid4().hex[:20]
    master_no = master_info['number'] if master_info else None
    master_rev = master_info['rev'] if master_info else None
    snapshot_obj = dict(
        request_id=request_id, base_rev=scene['base_rev'], turn=turn, copy=copy_obj,
        revision_tag=revision_tag, full_text=full_text, title=title, notes=notes or '',
        source_id=source_info['source_id'], source_root=source_info['root_path'],
        source_manifest_sha256=source_info['manifest_sha256'],
        master_no=master_no, master_rev=master_rev,
        master_root=master_info['root_path'] if master_info else None,
        master_manifest_sha256=master_info['manifest_sha256'] if master_info else None)
    remote_values = {
        '快照键': snapshot_id, '任务编号': job_id, '轮次': str(turn),
        '快照摘要': digest, '合成稿': full_text,
        '母版编号': f'{int(master_no):03d}' if master_no else '',
        '状态': PENDING, '审核人': '', '决定时间': '', '问题': '',
    }
    record_id = _create_row(board, SNAPSHOT, remote_values)
    row = state.create_snapshot(arc.db, snapshot_id, job_id, request_id, source_info['source_id'],
                                snapshot_obj, digest, record_id, master_no, master_rev,
                                state='PENDING')
    return row


def verify_remote_snapshot(board, snap):
    remote = _get_row(board, SNAPSHOT, snap['record_id'])
    if remote.get('record_id') != snap['record_id']:
        return False, '快照记录 ID 不一致', remote
    obj = snap['snapshot']
    checks = [
        ('快照键', col_raw(remote, '快照键'), snap['snapshot_id']),
        ('任务编号', col_raw(remote, '任务编号'), snap['job_id']),
        ('轮次', col_raw(remote, '轮次'), str(obj['turn'])),
        ('快照摘要', col_raw(remote, '快照摘要'), snap['digest']),
        ('合成稿', col_raw(remote, '合成稿'), obj['full_text']),
        ('母版编号', col_raw(remote, '母版编号'),
         f"{int(obj['master_no']):03d}" if obj.get('master_no') else ''),
    ]
    for name, got, want in checks:
        if got != want:
            return False, '飞书快照字段与本地冻结值不一致: ' + name, remote
    return True, '', remote


def sync_remote_decision(arc, board, conf, snap):
    """Read approval row, compare frozen fields and sync local decision."""
    ok, reason, remote = verify_remote_snapshot(board, snap)
    if not ok:
        local = state.decision_row(arc.db, snap['snapshot_id'])
        if local['status'] in ('PENDING', 'APPROVED'):
            state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
        return dict(status='INVALIDATED', problem=reason, remote=remote)
    label = col(remote, '状态')
    status = STATE_STATUS.get(label)
    if not status:
        return dict(status='INVALID', problem='未知审核状态: ' + label, remote=remote)
    reviewer = col_raw(remote, '审核人')
    decided = col(remote, '决定时间')
    if status == 'APPROVED':
        if reviewer != str(conf.get('recipient', '')):
            return dict(status='DENIED', problem='审核人不是绑定的审核账号，未生效', remote=remote)
        if not decided:
            return dict(status='DENIED', problem='缺少审批时间，未生效', remote=remote)
        local = state.decision_row(arc.db, snap['snapshot_id'])
        if local['status'] != 'APPROVED' or local['reviewer_id'] != reviewer:
            state.set_decision(arc.db, snap['snapshot_id'], 'APPROVED', reviewer, state.now_us())
    elif status == 'REJECTED':
        state.set_decision(arc.db, snap['snapshot_id'], 'REJECTED', reviewer or None, state.now_us())
    elif status == 'PENDING':
        local = state.decision_row(arc.db, snap['snapshot_id'])
        if local['status'] != 'PENDING':
            state.set_decision(arc.db, snap['snapshot_id'], 'PENDING')
    else:
        state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
    return dict(status=status, reviewer=reviewer, remote=remote, problem='')


def confirm_approval(arc, board, conf, snap, *, scene, source_info, master_info=None,
                     measure_fn=None):
    """Re-read remote snapshot, editable rows, project digest and fit before write.

    Returns status APPROVED_OK only when every check passes.  Any change or
    rejection invalidates the old approval; no replacement copy is generated.
    """
    synced = sync_remote_decision(arc, board, conf, snap)
    if synced['status'] != 'APPROVED':
        return dict(status=synced['status'], problem=synced.get('problem', '未获批准'))
    ok, reason, remote = verify_remote_snapshot(board, snap)
    if not ok:
        state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
        return dict(status='INVALIDATED', problem=reason)
    run = state.run_row(arc.db, snap['job_id'])
    if not run or run.get('active_snapshot') != snap['snapshot_id']:
        return dict(status='STALE_SNAPSHOT', problem='快照不是当前任务的有效版本')
    local = state.decision_row(arc.db, snap['snapshot_id'])
    if local['status'] != 'APPROVED' or local['reviewer_id'] != str(conf.get('recipient', '')):
        return dict(status='NOT_APPROVED', problem='本地审批状态无效')
    obj = snap['snapshot']
    # Editable rows must still equal frozen snapshot copy exactly.
    try:
        current = read_editable_state(board, snap['job_id'], obj['turn'], scene)
    except ValueError as exc:
        state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
        return dict(status='CHANGED', problem=str(exc))
    if current['copy']['slots'] != obj['copy']['slots']:
        state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
        return dict(status='CHANGED', problem='可编辑文案与快照不一致，旧批准作废')
    # Project/source revision digest must remain frozen.
    import draft
    if master_info:
        root = obj.get('master_root')
        want = obj.get('master_manifest_sha256')
    else:
        root = obj.get('source_root')
        want = obj.get('source_manifest_sha256')
    if not root or not want or not __import__('pathlib').Path(root).is_dir():
        return dict(status='REVISION_UNKNOWN', problem='缺少冻结工程摘要信息')
    try:
        now_digest = draft.project_manifest(root)['sha256']
    except ValueError as exc:
        return dict(status='REVISION_CHANGED', problem=str(exc))
    if now_digest != want:
        state.set_decision(arc.db, snap['snapshot_id'], 'SUPERSEDED')
        return dict(status='REVISION_CHANGED', problem='冻结原稿或母版摘要已变化，旧批准作废')
    try:
        issues = fit_mod.check_fit(scene, obj['copy'], measure_fn=measure_fn)
    except fit_mod.FitEngineUnavailable as exc:
        return dict(status='FIT_UNAVAILABLE', problem=str(exc))
    if issues:
        return dict(status='FIT_OVERFLOW', problem=fit_mod.format_issues(issues), issues=issues)
    approved = {e['id']: {r['id']: r['text'] for r in e['runs']} for e in obj['copy']['slots']}
    return dict(status='APPROVED_OK', copy=obj['copy'], approved=approved,
                digest=snap['digest'], reviewer=local['reviewer_id'])


def notify(board, conf, job, rid, gate):
    """Pending-review reminder; separate from the delivered-draft notification."""
    if gate.get('sent') or time.time() < gate.get('retry', 0):
        return gate.get('warning', '')
    url = urlsplit(conf.get('url', ''))
    table = conf.get('snapshot_table') or conf.get('table')
    if (board.b != conf.get('base') or board.ids[TASK] != (conf.get('task_table') or conf.get('table'))
            or (conf.get('snapshot_table') and board.ids[SNAPSHOT] != conf['snapshot_table'])
            or board.c.get('app') != conf.get('app')
            or not re.fullmatch(r'ou_[a-zA-Z0-9]+', str(conf.get('recipient', '')))
            or url.scheme != 'https' or not re.fullmatch(r'[\w-]+\.feishu\.cn', url.netloc)
            or url.path != '/base/' + str(conf.get('base'))):
        raise ValueError('审核提醒绑定不匹配，未发送。')
    link = url._replace(query=urlencode(dict(table=table,
                                               view=conf.get('snapshot_view') or conf.get('view', ''),
                                               record=rid)),
                        fragment='').geturl()
    headline = str(gate.get('headline', '')).splitlines()
    message = ('有一篇文案等你审核\n' + (headline[0][:45] + '\n' if headline else '')
               + job.name + '\n请在审核快照表查看完整合成稿和编号快照，确认后把「状态」改为「通过」才会生成换字副本；退回或改动后需重新确认。\n' + link)
    try:
        result = board.call('/im/v1/messages?receive_id_type=open_id', 'POST',
                            dict(receive_id=conf['recipient'], msg_type='text',
                                 content=json.dumps(dict(text=message), ensure_ascii=False),
                                 uuid=gate['notice']))
        if not result.get('message_id'):
            raise RuntimeError('飞书未确认')
    except Exception as e:
        gate['attempts'] = gate.get('attempts', 0) + 1
        gate['retry'] = time.time() + (45 if gate['attempts'] < 3 else 10 ** 10)
        gate['warning'] = '文案快照已保存，飞书私信提醒未确认。' + str(e)[:80]
        return gate['warning']
    gate['sent'] = result['message_id']
    gate.pop('warning', None)
    return ''
