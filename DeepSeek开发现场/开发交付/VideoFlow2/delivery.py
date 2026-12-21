"""Approved copy delivery, idempotent registration and draft notifications."""
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from core import read, put, digest
import draft
import jianying_verify
import scene as scene_mod
import state


class DeliveryBlocked(RuntimeError):
    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def delivery_key_for(job_id, snapshot_id):
    import hashlib
    return hashlib.sha256((str(job_id) + '\x00' + str(snapshot_id)).encode('utf-8')).hexdigest()


def project_name(job_id, version_no, master_no=None):
    safe = re.sub(r'[^A-Za-z0-9_\-]+', '_', str(job_id))[:60]
    part = f'M{int(master_no):03d}_' if master_no else ''
    return f'VF_{safe}_{part}v{int(version_no):02d}'


def _check_snapshot_approval(arc, snapshot_id, job_id):
    snap = state.snapshot_row(arc.db, snapshot_id)
    if snap['job_id'] != job_id:
        raise DeliveryBlocked('SNAPSHOT_JOB_MISMATCH', '快照不属于当前任务')
    run = state.run_row(arc.db, job_id)
    if not run or run.get('active_snapshot') != snapshot_id:
        raise DeliveryBlocked('NO_ACTIVE_SNAPSHOT', '审批快照不是当前任务的有效版本')
    decision = state.decision_row(arc.db, snapshot_id)
    if decision['status'] != 'APPROVED' or not decision.get('reviewer_id'):
        raise DeliveryBlocked('NOT_APPROVED', '快照未获当前批准，不生成换字副本')
    if snap['master_no'] is not None:
        rev = state.master_revision(arc.db, snap['master_no'], snap['master_rev'])
        if not rev.get('enabled'):
            raise DeliveryBlocked('MASTER_DISABLED', '所选母版已停用，阻止新写入')
    return snap, decision


def _approved_from_snapshot(snap):
    copy_obj = snap['snapshot'].get('copy', snap['snapshot'])
    slots = copy_obj.get('slots')
    if not isinstance(slots, list):
        raise DeliveryBlocked('SNAPSHOT_INVALID', '快照缺少文字位文案')
    return {e['id']: {r['id']: r['text'] for r in e['runs']} for e in slots}


def _frozen_project(snap, source_info=None, master_info=None):
    """Return (root, manifest_sha256) for the frozen source/master of a snapshot."""
    obj = snap['snapshot']
    if master_info:
        return Path(master_info['root_path']), master_info.get('manifest_sha256')
    if snap.get('master_no') is not None and obj.get('master_root'):
        return Path(obj['master_root']), obj.get('master_manifest_sha256')
    if source_info:
        return Path(source_info['root_path']), source_info.get('manifest_sha256')
    return Path(obj['source_root']), obj.get('source_manifest_sha256')


def verify_delivery(arc, delivery_key, *, snapshot_id=None, bindings=None, approved=None,
                    source_info=None, master_info=None):
    """Check target draft structurally, bindings, assets and source/master digest."""
    row = state.delivery_row(arc.db, delivery_key)
    snap = state.snapshot_row(arc.db, row['snapshot_id'])
    target = Path(row['target_path'])
    if not target.is_dir():
        raise DeliveryBlocked('DELIVERY_MISSING', '交付目录缺失')
    frozen_root, frozen_manifest = _frozen_project(snap, source_info, master_info)
    if bindings is None:
        bindings = read(frozen_root / draft.BINDINGS)
    if approved is None:
        approved = _approved_from_snapshot(snap)
    if source_info:
        src_root = Path(source_info['root_path'])
        if draft.project_manifest(src_root)['sha256'] != source_info['manifest_sha256']:
            raise DeliveryBlocked('SOURCE_CHANGED', '原稿摘要已变化，拒绝登记交付')
    if master_info:
        m_root = Path(master_info['root_path'])
        if draft.project_manifest(m_root)['sha256'] != master_info['manifest_sha256']:
            raise DeliveryBlocked('MASTER_CHANGED', '母版摘要已变化，拒绝登记交付')
    elif (snap.get('master_no') is not None and snap['snapshot'].get('master_root')
          and not master_info):
        if not frozen_manifest or draft.project_manifest(frozen_root)['sha256'] != frozen_manifest:
            raise DeliveryBlocked('MASTER_CHANGED', '快照母版摘要与冻结版本不一致')
    base_root = frozen_root
    original = read(base_root / draft.DRAFT)
    written = read(target / draft.DRAFT)
    try:
        draft.patch_copy_document(original, bindings, approved)
        draft.verify_patched(original, written, bindings, approved)
        if draft.missing_assets(written, target):
            raise ValueError('副本素材引用缺失')
        sidecar = read(target / draft.SIDECAR)
        manifest = draft.project_manifest(target)
        if not sidecar or sidecar.get('manifest_sha256') != manifest['sha256']:
            raise ValueError('副本清单与侧车摘要不一致')
    except (ValueError, OSError) as exc:
        quarantine = target.parent / (target.name + '.quarantine-' + uuid.uuid4().hex[:8])
        try:
            if target.exists():
                os.replace(target, quarantine)
        finally:
            state.update_delivery(arc.db, delivery_key, 'QUARANTINED')
        raise DeliveryBlocked('QUARANTINED', '副本验证失败，已隔离: ' + str(exc),
                              dict(quarantine=str(quarantine))) from None
    state.update_delivery(arc.db, delivery_key, 'VERIFIED')
    return state.delivery_row(arc.db, delivery_key)


def deliver_copy(arc, job_id, snapshot_id, *, drafts_root, project_name_override=None,
                 bindings=None, approved=None, source_info=None, master_info=None,
                 cfg=None, board=None, conf=None, task_url='', now_us=None):
    """Create the approved copy on the same disk, register idempotently and enqueue notice.

    Repeated calls for the same snapshot return the existing delivery without
    rebuilding.  Notification failure never triggers a rebuild.
    """
    job_id = str(job_id)
    snap, decision = _check_snapshot_approval(arc, snapshot_id, job_id)
    jyres = jianying_verify.check(arc.jobs / job_id)
    if jyres['status'] == jianying_verify.INCOMPATIBLE:
        raise DeliveryBlocked('JIANYING_INCOMPATIBLE',
                              '目标剪映被标记为不兼容，已停止生成/交付: ' + jyres.get('reason', ''))
    key = delivery_key_for(job_id, snapshot_id)
    # Idempotent path: existing delivery row for this snapshot.
    existing = arc.db.execute('SELECT delivery_key FROM vf_delivery WHERE snapshot_id=?',
                              (snapshot_id,)).fetchone()
    stage_row = None
    if existing:
        row = state.delivery_row(arc.db, existing[0])
        if row['status'] == 'QUARANTINED':
            raise DeliveryBlocked('QUARANTINED', '该快照交付已隔离，需人工检查')
        if row['status'] in ('REGISTERED', 'VERIFIED'):
            target = Path(row['target_path'])
            if not target.is_dir():
                raise DeliveryBlocked('DELIVERY_MISSING', '已登记交付目录缺失')
            if row['status'] == 'REGISTERED':
                row = verify_delivery(arc, key, bindings=bindings, approved=approved,
                                      source_info=source_info, master_info=master_info)
            return row, _ensure_outbox(arc, row, snap, job_id, task_url, cfg)
        stage_row = row
    drafts_root = Path(drafts_root)
    if not drafts_root.is_dir():
        raise DeliveryBlocked('DRAFTS_ROOT_MISSING', '剪映草稿根目录不存在')
    if stage_row:
        version_no = stage_row['version_no']
        name = Path(stage_row['target_path']).name
        target = Path(stage_row['target_path']).resolve()
    else:
        version_no = state.next_version(arc.db, job_id)
        name = project_name_override or project_name(job_id, version_no, snap['master_no'])
        target = (drafts_root / name).resolve()
    if target.parent != drafts_root.resolve():
        raise DeliveryBlocked('PROJECT_NAME_INVALID', '工程名不能包含路径')
    copy_obj = snap['snapshot'].get('copy', snap['snapshot'])
    base_root, expected_manifest = _frozen_project(snap, source_info, master_info)
    if bindings is None:
        bindings = read(base_root / draft.BINDINGS)
    if approved is None:
        approved = _approved_from_snapshot(snap)
    if source_info:
        if draft.project_manifest(Path(source_info['root_path']))['sha256'] != source_info['manifest_sha256']:
            raise DeliveryBlocked('SOURCE_CHANGED', '原稿摘要与冻结版本不一致')
    if master_info:
        if draft.project_manifest(Path(master_info['root_path']))['sha256'] != master_info['manifest_sha256']:
            raise DeliveryBlocked('MASTER_CHANGED', '母版摘要与冻结版本不一致')
    elif (snap.get('master_no') is not None and snap['snapshot'].get('master_root')
          and not master_info):
        if not expected_manifest or draft.project_manifest(base_root)['sha256'] != expected_manifest:
            raise DeliveryBlocked('MASTER_CHANGED', '快照母版摘要与冻结版本不一致')
    expected_manifest = expected_manifest or draft.project_manifest(base_root)['sha256']

    # Register STAGING before touching files, but never hold a transaction during file IO.
    row = stage_row or state.create_delivery(arc.db, key, snapshot_id, str(target), version_no, job_id, 'STAGING')
    delivery_meta = dict(delivery_key=key, snapshot_id=snapshot_id, job_id=job_id,
                         version_no=version_no, project_name=name,
                         master_no=snap['master_no'], master_rev=snap['master_rev'])
    try:
        if target.exists():
            # Crash recovery: an existing directory must match this delivery's frozen sidecar.
            try:
                sidecar = draft.reconcile_target(target, expected_meta=delivery_meta)
            except draft.QuarantineError as exc:
                state.update_delivery(arc.db, key, 'QUARANTINED')
                raise DeliveryBlocked('QUARANTINED', str(exc),
                                      dict(quarantine=str(exc.quarantined_path))) from None
            if sidecar.get('delivery_key') != key or sidecar.get('snapshot_id') != snapshot_id:
                state.update_delivery(arc.db, key, 'QUARANTINED')
                raise DeliveryBlocked('QUARANTINED', '已有目录属于其他交付，已隔离')
        else:
            draft.stage_copy(base_root, target, bindings, approved,
                             expected_source_manifest=expected_manifest,
                             delivery_meta=delivery_meta)
        state.update_delivery(arc.db, key, 'REGISTERED')
        row = verify_delivery(arc, key, bindings=bindings, approved=approved,
                              source_info=source_info, master_info=master_info)
        return row, _ensure_outbox(arc, row, snap, job_id, task_url, cfg)
    except DeliveryBlocked:
        raise
    except Exception as exc:
        # Leave STAGING row for retry; any staging folder is cleaned by stage_copy finally.
        raise DeliveryBlocked('DELIVERY_FAILED', '生成副本失败: ' + str(exc)[:200]) from exc


def _ensure_outbox(arc, delivery_row, snap, job_id, task_url, cfg):
    project_name = Path(delivery_row['target_path']).name
    jyres = jianying_verify.check(
        arc.jobs / str(job_id),
        expected=dict(project_name=project_name))
    if jyres['status'] == jianying_verify.INCOMPATIBLE:
        raise DeliveryBlocked('JIANYING_INCOMPATIBLE',
                              '目标剪映被标记为不兼容，未发布完成通知: ' + jyres.get('reason', ''))
    payload = dict(
        job_id=job_id, version_no=delivery_row['version_no'],
        project_name=project_name,
        target_path=str(delivery_row['target_path']),
        title=snap['snapshot'].get('title') or '',
        task_url=task_url or '', snapshot_id=snap['snapshot_id'],
        master_no=snap['master_no'], master_rev=snap['master_rev'],
        jianying_state=jyres['status'])
    msg_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, 'videoflow:draft:' + delivery_row['delivery_key']))
    state.enqueue_outbox(arc.db, delivery_row['delivery_key'], msg_uuid, payload)
    return state.outbox_row(arc.db, delivery_row['delivery_key'])


def notification_text(payload):
    lines = ['新剪映草稿已生成',
             '片名：' + (payload.get('title') or '（未命名）'),
             '任务号：' + str(payload.get('job_id', '')),
             '版本：v' + str(payload.get('version_no', '')),
             '工程名：' + str(payload.get('project_name', '')),
             '位置：' + str(payload.get('target_path', ''))]
    if payload.get('master_no'):
        lines.append('母版：M' + str(payload['master_no']).zfill(3) + ' rev ' + str(payload.get('master_rev')))
    if payload.get('task_url'):
        lines.append('飞书任务：' + str(payload['task_url']))
    if payload.get('jianying_state') == 'JY_VERIFY_PENDING':
        lines.append('剪映实机验证：JY_VERIFY_PENDING（需在目标剪映打开/改字/保存重开确认）')
    return '\n'.join(lines)


def _validate_notify_binding(board, conf):
    from feishu import TASK
    url = urlsplit(conf.get('url', ''))
    if (board.b != conf.get('base') or board.ids.get(TASK) != (conf.get('task_table') or conf.get('table'))
            or board.c.get('app') != conf.get('app')
            or not re.fullmatch(r'ou_[a-zA-Z0-9]+', str(conf.get('recipient', '')))
            or url.scheme != 'https' or not re.fullmatch(r'[\w-]+\.feishu\.cn', url.netloc)
            or url.path != '/base/' + str(conf.get('base'))):
        raise DeliveryBlocked('NOTIFY_BINDING', '通知绑定与本地账号不匹配，未发送')


def send_pending_notifications(arc, board, conf, *, now_us=None, retry_seconds=45):
    """Send queued draft notifications using a persistent stable uuid.

    Failure only schedules retry; it never rebuilds a draft.
    """
    now_us = state.now_us() if now_us is None else int(now_us)
    _validate_notify_binding(board, conf)
    sent, failed = [], []
    for row in state.pending_outbox(arc.db, now_us):
        payload = row['payload']
        if row.get('message_id'):
            continue
        try:
            result = board.call('/im/v1/messages?receive_id_type=open_id', 'POST',
                                dict(receive_id=conf['recipient'], msg_type='text',
                                     content=json.dumps(dict(text=notification_text(payload)),
                                                        ensure_ascii=False),
                                     uuid=row['msg_uuid']))
            if not result.get('message_id'):
                raise RuntimeError('飞书未确认 message_id')
            state.mark_outbox_sent(arc.db, row['delivery_key'], result['message_id'])
            sent.append((row['delivery_key'], result['message_id']))
        except Exception as exc:
            last = arc.db.execute('SELECT attempts FROM vf_outbox WHERE delivery_key=?',
                                  (row['delivery_key'],)).fetchone()
            attempts = (last[0] if last else 0) + 1
            delay = min(3600, retry_seconds * (2 ** min(attempts - 1, 5))) * 1000000
            state.mark_outbox_failed(arc.db, row['delivery_key'], now_us + delay)
            failed.append((row['delivery_key'], str(exc)[:120]))
    return dict(sent=sent, failed=failed)


def recover_delivery_target(arc, delivery_key, *, source_info=None, master_info=None,
                            bindings=None, approved=None):
    """Recover after a crash between atomic rename and registration.

    Existing target with matching frozen manifest is registered (not rebuilt).
    Inconsistent target is quarantined.
    """
    row = state.delivery_row(arc.db, delivery_key)
    target = Path(row['target_path'])
    snap = state.snapshot_row(arc.db, row['snapshot_id'])
    meta = dict(delivery_key=delivery_key, snapshot_id=row['snapshot_id'])
    if not target.exists():
        if row['status'] == 'STAGING':
            return dict(status='MISSING_STAGING', retry=True)
        state.update_delivery(arc.db, delivery_key, 'QUARANTINED')
        raise DeliveryBlocked('DELIVERY_MISSING', '已登记交付目录缺失，已标记隔离')
    try:
        sidecar = draft.reconcile_target(target, expected_meta=meta)
    except draft.QuarantineError as exc:
        state.update_delivery(arc.db, delivery_key, 'QUARANTINED')
        raise DeliveryBlocked('QUARANTINED', str(exc),
                              dict(quarantine=str(exc.quarantined_path))) from None
    if row['status'] in ('STAGING', 'REGISTERED'):
        state.update_delivery(arc.db, delivery_key, 'REGISTERED')
        row = verify_delivery(arc, delivery_key, bindings=bindings, approved=approved,
                              source_info=source_info, master_info=master_info)
    return dict(status=row['status'], recovered=True, target=str(target), sidecar=sidecar)
