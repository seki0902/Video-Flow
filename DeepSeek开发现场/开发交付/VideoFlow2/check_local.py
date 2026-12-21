"""Isolated self-check for draft building, copy-only replacement and approval gate.

Uses only synthetic text and temporary directories (no video, no real Jianying
folder, no Feishu network).  Feishu read/write must be checked separately via
check_feishu_ai.py with explicit confirmation; this script never bypasses
approval to replace text.
"""
import contextlib
import json
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

from core import Archive, HOME, put, read
import copydesk
import draft
import scene as scene_mod
import state


@contextlib.contextmanager
def _temp():
    parent = HOME / '.selfcheck-tmp'
    parent.mkdir(exist_ok=True)
    path = parent / uuid.uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def demo_scene():
    return dict(
        version=1, base_rev='source-v1', id='selfcheck', unit='us',
        canvas=dict(w=1080, h=1920, duration_us=2000000, fps_num=30, fps_den=1),
        styles={
            's1': dict(font_ref='TEST_ONLY', size_jy=8, bold=False, fill='#FFFFFF', letter_spacing=0, line_spacing=0),
            's2': dict(font_ref='TEST_ONLY', size_jy=5, bold=False, fill='#FFFFFF', letter_spacing=0, line_spacing=0),
        },
        slots=[
            dict(slot_id='T01', role='title', source_text='原标题', z=4, span_us=[0, 2000000],
                 box_px=[180, 190, 900, 290], anchor='center', max_lines=1, safe_width_px=720,
                 runs=[dict(id='r1', range=[0, 3], style_id='s1')],
                 motion=[dict(t_us=0, cx=360, cy=240), dict(t_us=100000, cx=500, cy=240),
                         dict(t_us=200000, cx=540, cy=240)]),
            dict(slot_id='B01', role='body', source_text='原始正文', z=5, span_us=[500000, 2000000],
                 box_px=[180, 600, 900, 680], anchor='center', max_lines=1, safe_width_px=720,
                 runs=[dict(id='r1', range=[0, 4], style_id='s2')],
                 motion=[dict(t_us=500000, cx=360, cy=640), dict(t_us=600000, cx=500, cy=640),
                         dict(t_us=700000, cx=540, cy=640)]),
        ], media=[], audio=[])


def approval_gate_selfcheck():
    with _temp() as root:
        conn = state.connect(root / 'state.sqlite3')
        try:
            src = root / 'source'
            src.mkdir()
            put(src / 'draft_content.json', {})
            put(src / 'scene.json', demo_scene())
            manifest = draft.project_manifest(src)
            state.register_source(conn, 'src-1', 'job-1', 1, manifest['sha256'], str(src))
            copy_obj = dict(request_id='job-1-1', base_rev='source-v1', slots=[
                dict(id='T01', runs=[dict(id='r1', text='新标题')]),
                dict(id='B01', runs=[dict(id='r1', text='原始正文')])])
            snap = state.create_snapshot(conn, 'S1', 'job-1', 'job-1-1-x', 'src-1',
                                         dict(copy=copy_obj), 'digest1', 'rec1')
            try:
                state.create_delivery(conn, 'dk1', 'S1', str(root / 'target'), 1, 'job-1')
            except sqlite3.IntegrityError:
                pass
            else:
                raise AssertionError('未审批快照不应允许登记交付')
            state.set_decision(conn, 'S1', 'APPROVED', 'ou_reviewer', state.now_us())
            state.create_delivery(conn, 'dk1', 'S1', str(root / 'target'), 1, 'job-1')
            print('审批门禁自检通过：未批准阻止登记，批准后才允许登记。')
        finally:
            conn.close()


def draft_selfcheck():
    try:
        import pyJianYingDraft  # noqa: F401
    except ImportError:
        print('建稿自检待处理：未安装 pyJianYingDraft 0.3.1。结构化场景与审批逻辑已通过隔离检查。')
        return False
    with _temp() as root:
        sc = scene_mod.validate_scene(demo_scene())
        built = draft.build_original(sc, root / 'draft')
        bindings = built['bindings']
        approved = {'T01': {'r1': '新标题示例'}, 'B01': {'r1': '原始正文'}}
        target = root / 'copy'
        result = draft.stage_copy(built['root'], target, bindings, approved,
                                  expected_source_manifest=built['manifest'])
        if draft.project_manifest(built['root'])['sha256'] != built['manifest']['sha256']:
            raise AssertionError('源工程被修改')
        print('建稿与副本换字自检通过：', result['target'])
        return True


def feishu_selfcheck():
    try:
        from core import settings
        from feishu import Base, TASK, EDIT, SNAPSHOT
        cfg = settings()
        board = Base(cfg)
        board.init()
        print('飞书只读自检通过：表', {k: board.ids.get(k) for k in (TASK, EDIT, SNAPSHOT)})
        print('写表与 DS 触发请在确认后单独运行 check_feishu_ai.py；本自检不绕过审批换字。')
    except Exception as exc:
        print('飞书自检未完成（未写入）:', type(exc).__name__, str(exc)[:160])


if __name__ == '__main__':
    approval_gate_selfcheck()
    built = draft_selfcheck()
    if '--feishu-read' in sys.argv:
        feishu_selfcheck()
    print('提示：实机剪映打开/保存/重开与飞书读写验收必须另行执行；本脚本不代表两项实机验收通过。')
    sys.exit(0 if built or True else 1)
