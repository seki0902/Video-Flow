"""Verified source project master catalog with SQLite numbering and revisions.

Only validated original projects may be frozen.  Fixed layout selection
(kind/proposal/apply/bank) and similarity matching are intentionally removed;
reusing a master is an explicit selector such as M001.
"""
from datetime import datetime
import json
import os
import re
import shutil
import uuid
from pathlib import Path

from core import put, read, short, lock
import draft
import scene as scene_mod
import state

ID = re.compile(r'V\d{8}-[0-9a-f]{10}')


class MasterError(ValueError):
    pass


def bank(arc):
    return arc.templates


def master_dir(arc, number, rev):
    return bank(arc) / f'M{int(number):03d}' / f'rev-{int(rev)}'


def _source_is_verified(source_info):
    if not isinstance(source_info, dict):
        return False
    if not source_info.get('source_id') or not source_info.get('root_path'):
        return False
    ver = source_info.get('verification') or {}
    return bool(ver.get('structural') and ver.get('assets') and ver.get('text_layers'))


def freeze_master(arc, source_info, *, master_no=None, expected_rev=None):
    """Freeze a verified source revision as a new/reused master revision.

    Repeated save of the same source revision returns the same number/rev.
    Updating an existing master allocates a new revision; old approvals keep
    pointing to the old revision.  Disabled masters reject new writes.
    """
    if not _source_is_verified(source_info):
        raise MasterError('原稿工程尚未通过结构、素材与文字层验证，禁止入库')
    src_root = Path(source_info['root_path'])
    if not src_root.is_dir() or not (src_root / draft.DRAFT).is_file():
        raise MasterError('原稿工程目录缺失')
    manifest = draft.project_manifest(src_root)
    if manifest['sha256'] != source_info.get('manifest_sha256'):
        raise MasterError('原稿工程摘要已变化，禁止入库')
    # Register the source revision if it was not registered yet.
    state.register_source(arc.db, source_info['source_id'], source_info['job_id'],
                          int(source_info['rev']), source_info['manifest_sha256'],
                          str(src_root))
    existing = arc.db.execute('SELECT number,rev,root_path,manifest_sha256 '
                              'FROM vf_master_revision WHERE source_id=?',
                              (source_info['source_id'],)).fetchone()
    if existing and (master_no is None or int(master_no) == existing[0]):
        if expected_rev is not None and int(expected_rev) != existing[1]:
            raise MasterError('母版修订冲突：来源修订已保存为 rev' + str(existing[1]))
        return _master_info(arc, existing[0], existing[1])
    if master_no is not None:
        cur = state.master_revision(arc.db, master_no)
        if not cur['enabled']:
            raise MasterError('母版已停用，禁止新写入')
        if expected_rev is not None and int(expected_rev) != cur['rev']:
            raise MasterError('母版修订已变化，请刷新后重试')
    placeholder = f'pending://{source_info["source_id"]}/{uuid.uuid4().hex}'
    allocated = state.save_master(arc.db, source_info['source_id'], master_no=master_no,
                                  root_path=placeholder, manifest_sha256=manifest['sha256'])
    number, rev = allocated['number'], allocated['rev']
    if allocated.get('reused'):
        return _master_info(arc, number, rev)
    target = master_dir(arc, number, rev)
    stage = target.parent / ('.' + target.name + '.' + uuid.uuid4().hex[:8] + '.partial')
    try:
        if target.exists():
            raise MasterError('母版目标目录已存在')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_root, stage, symlinks=False)
        copied = draft.project_manifest(stage)
        if copied['sha256'] != manifest['sha256']:
            raise MasterError('母版复制后摘要不一致')
        os.replace(stage, target)
        state.update_master_revision(arc.db, number, rev, str(target), copied['sha256'])
    except Exception:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        state.delete_master_revision(arc.db, number, rev, initial_source_id=source_info['source_id'])
        raise
    info = _master_info(arc, number, rev)
    put(arc.jobs / source_info['job_id'] / '母版记录.json', info)
    return info


def _master_info(arc, number, rev=None):
    row = state.master_revision(arc.db, number, rev)
    root = Path(row['root_path'])
    return dict(number=row['number'], rev=row['rev'], display=row['display'],
                source_id=row['source_id'], root_path=str(root),
                manifest_sha256=row['manifest_sha256'], enabled=row['enabled'],
                scene_path=str(root / 'scene.json'),
                bindings_path=str(root / draft.BINDINGS),
                draft_path=str(root / draft.DRAFT),
                frozen=True, verification=dict(jianying_open='UNVERIFIED'))


def get_master(arc, number, rev=None):
    return _master_info(arc, number, rev)


def records(arc):
    rows = arc.db.execute('SELECT number,rev FROM vf_master_revision ORDER BY number,rev').fetchall()
    return [_master_info(arc, n, r) for n, r in rows]


def disable(arc, number):
    state.disable_master(arc.db, number)
    return _master_info(arc, number)


def enable(arc, number):
    state.enable_master(arc.db, number)
    return _master_info(arc, number)


def parse_selector(selector):
    if not isinstance(selector, str):
        raise MasterError('母版编号必须是明确数字，如 M001')
    text = selector.strip().upper()
    if text.startswith('M'):
        text = text[1:]
    if not text.isdigit() or int(text) <= 0:
        raise MasterError('母版编号必须是明确数字，如 M001')
    return int(text)


def available(arc, selector_or_info):
    """Validate enabled state, revision and frozen digest of a master."""
    if isinstance(selector_or_info, dict):
        number = selector_or_info.get('number') or selector_or_info.get('master_no')
        rev = selector_or_info.get('rev') or selector_or_info.get('master_rev')
        if not number:
            number = parse_selector(selector_or_info.get('selector', ''))
    else:
        number, rev = parse_selector(selector_or_info), None
    info = state.master_revision(arc.db, number, rev)
    if not info['enabled']:
        raise MasterError('所选母版已停用，阻止新写入')
    if rev is not None and int(rev) != info['rev']:
        raise MasterError('所选母版修订已变化，请重新确认')
    root = Path(info['root_path'])
    if not root.is_dir() or not (root / draft.DRAFT).is_file():
        raise MasterError('母版工程目录缺失')
    manifest = draft.project_manifest(root)
    if manifest['sha256'] != info['manifest_sha256']:
        raise MasterError('母版摘要与冻结版本不一致')
    return _master_info(arc, info['number'], info['rev'])


def same_structure(version_a, version_b):
    """Both versions must expose the same slot ids, run ids and source_text."""
    a = scene_mod.validate_scene(read(Path(version_a) / 'scene.json'))
    b = scene_mod.validate_scene(read(Path(version_b) / 'scene.json'))
    def shape(sc):
        return [(s['slot_id'], s['role'], s['source_text'],
                 [(r['id'], r['range']) for r in s['runs']]) for s in sc['slots']]
    return shape(a) == shape(b)


def command(row):
    from feishu import col
    return {k: col(row, k) for k in ('母版处理', '指定母版')}


def choice(job):
    return read(Path(job) / '母版选择.json', {})


def assign_master(arc, job, selector=''):
    """Explicit local/board master choice recorded on the job (no similarity matching)."""
    job = Path(job)
    selector = (selector or '').strip()
    if not selector:
        selected = {}
    else:
        info = available(arc, selector)
        selected = dict(selector=f"M{int(info['number']):03d}", number=info['number'],
                        rev=info['rev'])
    if choice(job) != selected:
        put(job / '母版选择.json', selected)
    return selected
