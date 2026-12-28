import json
import time
import unittest
from copy import deepcopy
from pathlib import Path

from core import Archive, put, read, statkey
import copydesk as desk
import delivery
import editor
import fit as fit_mod
import scene as scene_mod
import state
import worker
from _test_support import (temp_root, sample_scene, sample_copy, fake_jy,
                           fake_measure, FakeBoard)


def setup_env(root):
    board = FakeBoard()
    conf = dict(base=board.b, app='appTEST', task_table=board.ids[FakeBoard.TASK],
                edit_table=board.ids[FakeBoard.EDIT], snapshot_table=board.ids[FakeBoard.SNAPSHOT],
                table=board.ids[FakeBoard.TASK], view='vewTask', edit_view='vewEdit',
                snapshot_view='vewSnap', recipient='ou_TEST',
                url='https://test.feishu.cn/base/baseTEST')
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, cloud=True, provider='飞书字段', copy_review=conf,
               auto_save_master=True, conversion=dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    p = arc.inbox / 'demo.mp4'
    p.write_bytes(b'synthetic-source-bytes')
    uid = arc.archive(p, statkey(p))
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    job = worker.prepare(arc, uid, rel)
    put(job / 'scene.json', sample_scene())
    return board, conf, cfg, arc, uid, job


class SlotCopyAndRows(unittest.TestCase):
    def test_parse_rejects_legacy_template_and_extra_fields(self):
        sc = scene_mod.validate_scene(sample_scene())
        for legacy in ('story', 'list', 'table', 'quote', 'steps'):
            with self.assertRaises(ValueError) as ctx:
                editor.parse(json.dumps(dict(template_id=legacy, title='x', pages=[])))
            self.assertIn('template_id', str(ctx.exception))
        for bad in ('{"request_id":"a","base_rev":"b","slots":[{"id":"T01","runs":[]}]}',
                    '{"request_id":"a","base_rev":"b","slots":[{"id":"T01","runs":[{"id":"r1","text":""}]}]}'):
            with self.assertRaises(ValueError):
                editor.parse(bad, sc)
        # Notes are not part of on-screen slot texts.
        copy_obj, notes = desk.split_result(json.dumps(sample_copy(text_title='新标题')),
                                           sc, request_id='job01-r1', base_rev='source-v1')
        self.assertNotIn('核实', json.dumps(copy_obj['slots'], ensure_ascii=False))
        self.assertIn('核实说明', notes)

    def test_sync_rows_preserves_human_and_late_suggestion_history(self):
        with temp_root() as root:
            board = FakeBoard()
            sc = scene_mod.validate_scene(sample_scene())
            with temp_root() as hroot:
                first = desk.sync_slot_rows(board, 'job1', '1', sc, sample_copy(), history_dir=hroot)
                self.assertEqual(first['created'], 2)
                rid = board.set_human('job1', '1', 'T01', 'r1', text='手改标题')
                # Late model result must not overwrite human field.
                late = sample_copy(text_title='迟到的模型标题')
                desk.sync_slot_rows(board, 'job1', '1', sc, late, history_dir=hroot)
                row = next(iter(board.find_rows(FakeBoard.EDIT, '记录键', 'job1|1|T01|r1')), None)
                self.assertEqual(row['fields']['人工稿'], '手改标题')
                self.assertEqual(row['fields']['建议稿'], '新标题')
                histories = list(hroot.glob('历史建议_*.json'))
                self.assertEqual(len(histories), 1)
                self.assertEqual(read(histories[0])['suggestion'], '迟到的模型标题')
                editable = desk.read_editable_state(board, 'job1', '1', sc)
                self.assertEqual(editable['copy']['slots'][0]['runs'][0]['text'], '手改标题')

    def test_digest_preserves_whitespace_and_notes_out_of_digest(self):
        sc = scene_mod.validate_scene(sample_scene())
        a = sample_copy(text_title=' 标题\n第二行 ')
        b = sample_copy(text_title=' 标题\n第二行 ')
        b['notes'] = '另一个说明'
        da = desk.snapshot_digest('j', '1', 'source:r1', sc, sc_mod_validate(sc, a))
        db = desk.snapshot_digest('j', '1', 'source:r1', sc, sc_mod_validate(sc, b))
        self.assertEqual(da, db)
        c = sample_copy(text_title='标题\n第二行')
        dc = desk.snapshot_digest('j', '1', 'source:r1', sc, sc_mod_validate(sc, c))
        self.assertNotEqual(da, dc)
        dd = desk.snapshot_digest('j', '1', 'source:r2', sc, sc_mod_validate(sc, a))
        self.assertNotEqual(da, dd)


def sc_mod_validate(sc, obj):
    return scene_mod.validate_copy(sc, obj)


class ApprovalWorkflow(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_root()
        self.root = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        self.board, self.conf, self.cfg, self.arc, self.uid, self.job = setup_env(self.root)
        self.addCleanup(self.arc.db.close)
        self.jy = fake_jy()

    def fields(self, row):
        rec = self.job / '输入.json'
        return self.board.tables['tblTask'][row]['fields']

    def test_decision_master_question_then_pending_snapshot_and_approval(self):
        self.cfg['auto_save_master'] = False
        status, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                   measure_fn=fake_measure)
        self.assertEqual(status, '待决定母版')
        rid = next(iter(self.board.tables['tblTask']))
        self.board.tables['tblTask'][rid]['fields']['母版处理'] = '不保存'
        status, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                   measure_fn=fake_measure)
        self.assertEqual(status, '待改稿')
        # DS field answer arrives for turn 1.
        answer = sample_copy(text_title='飞书新标题', request_id=f'{self.uid}-1')
        self.board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(answer, ensure_ascii=False)
        status, msg = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                     measure_fn=fake_measure)
        self.assertEqual(status, '待审核')
        snaps = self.board.snapshot_rows(self.uid)
        self.assertEqual(len(snaps), 1)
        snap_rid, snap = snaps[0]
        self.assertEqual(snap['任务编号'], self.uid)
        self.assertEqual(snap['状态'], desk.PENDING)
        self.assertEqual(snap['合成稿'], '飞书新标题\n原始正文')
        self.assertEqual(len(self.board.find_rows(FakeBoard.EDIT, '任务编号', self.uid)), 2)
        self.assertGreaterEqual(len(self.board.messages), 1)
        # Not approved yet: no draft copy.
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])
        # Human edits one slot -> new snapshot and old approval invalidated.
        self.board.set_human(self.uid, '1', 'T01', 'r1', text='飞书手改标题')
        status, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                   measure_fn=fake_measure)
        self.assertEqual(status, '待审核')
        snaps = self.board.snapshot_rows(self.uid)
        self.assertEqual(len(snaps), 2)
        new_rid, new_snap = [s for s in snaps if s[1]['快照键'] != snap['快照键']][0]
        self.assertEqual(new_snap['合成稿'], '飞书手改标题\n原始正文')
        old_local = state.snapshot_row(self.arc.db, snap['快照键'])
        self.assertEqual(state.decision_row(self.arc.db, old_local['snapshot_id'])['status'], 'SUPERSEDED')
        # Approve old snapshot only -> must not write copy because active snapshot changed.
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00'})
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])
        # Approve current snapshot -> copy-only draft and notification.
        self.board.tables['tblSnap'][new_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:01:00'})
        status, msg = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                     measure_fn=fake_measure)
        self.assertEqual(status, '已完成', msg)
        drafts = list(Path(self.cfg['drafts']).iterdir())
        self.assertEqual(len(drafts), 1)
        doc = read(drafts[0] / 'draft_content.json')
        texts = [json.loads(m['content'])['text'] for m in doc['materials']['texts']]
        self.assertIn('飞书手改标题', texts)
        self.assertIn('原始正文', texts)
        self.assertTrue(any('工程名' in m['data']['content'] and '任务号' in m['data']['content']
                            for m in self.board.messages))
        # Idempotent repeat: no second draft, no rebuild.
        status2, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                    measure_fn=fake_measure)
        self.assertEqual(status2, '已完成')
        self.assertEqual(len(list(Path(self.cfg['drafts']).iterdir())), 1)

    def test_wrong_reviewer_tampered_snapshot_changed_rows_and_revision(self):
        # Reach pending snapshot.
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        rid = next(iter(self.board.tables['tblTask']))
        self.board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
            sample_copy(request_id=f'{self.uid}-1'), ensure_ascii=False)
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        snap_rid, snap = self.board.snapshot_rows(self.uid)[0]
        # Wrong reviewer -> denied, no copy.
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_OTHER', '决定时间': '2026-12-21 10:00:00'})
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])
        # Tampered frozen snapshot field -> invalidated.
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00',
             '合成稿': '被篡改的合成稿'})
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])
        # New valid snapshot after tamper gets created on the next loop; reject it.
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        snaps = self.board.snapshot_rows(self.uid)
        self.assertEqual(len(snaps), 2)
        latest_rid, latest = snaps[-1]
        self.board.tables['tblSnap'][latest_rid]['fields'].update(
            {'状态': desk.REJECTED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:02:00'})
        status, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                   measure_fn=fake_measure)
        self.assertEqual(status, '待改稿')
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])

    def test_fit_overflow_reports_slot_without_writing(self):
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        rid = next(iter(self.board.tables['tblTask']))
        self.board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
            sample_copy(request_id=f'{self.uid}-1'), ensure_ascii=False)
        self.assertEqual(worker.process(self.arc, self.job, self.board, jy=self.jy,
                                        measure_fn=fake_measure)[0], '待审核')
        snap_rid, snap = self.board.snapshot_rows(self.uid)[0]
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00'})

        def huge(slot, text, style):
            return dict(width_px=900, height_px=20, lines=1)
        status, msg = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                     measure_fn=huge)
        self.assertEqual(status, '排版待调整')
        self.assertIn('T01', msg)
        self.assertIn('900.0/720.0', msg)
        self.assertEqual(list(Path(self.cfg['drafts']).iterdir()), [])

    def test_notification_failure_only_retries_message(self):
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        rid = next(iter(self.board.tables['tblTask']))
        self.board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
            sample_copy(request_id=f'{self.uid}-1'), ensure_ascii=False)
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        snap_rid, snap = self.board.snapshot_rows(self.uid)[0]
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00'})
        self.board.fail_messages = 1
        status, msg = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                     measure_fn=fake_measure)
        self.assertEqual(status, '通知待重试')
        drafts = list(Path(self.cfg['drafts']).iterdir())
        self.assertEqual(len(drafts), 1)
        delivery_key = self.arc.db.execute(
            'select delivery_key from vf_delivery where job_id=?', (self.uid,)).fetchone()[0]
        outbox = state.outbox_row(self.arc.db, delivery_key)
        uuid1 = outbox['msg_uuid']
        # Expire retry and call again -> only resend same uuid, no new draft.
        self.arc.db.execute('update vf_outbox set retry_after_us=0')
        status2, _ = worker.process(self.arc, self.job, self.board, jy=self.jy,
                                    measure_fn=fake_measure)
        self.assertEqual(status2, '已完成')
        self.assertEqual(len(list(Path(self.cfg['drafts']).iterdir())), 1)
        outbox2 = state.outbox_row(self.arc.db, outbox['delivery_key'])
        self.assertEqual(outbox2['msg_uuid'], uuid1)
        self.assertEqual(outbox2['attempts'], 2)
        self.assertTrue(outbox2['message_id'])

    def test_confirm_approval_invalidated_after_edit(self):
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        rid = next(iter(self.board.tables['tblTask']))
        self.board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
            sample_copy(request_id=f'{self.uid}-1'), ensure_ascii=False)
        worker.process(self.arc, self.job, self.board, jy=self.jy, measure_fn=fake_measure)
        snap_rid, snap = self.board.snapshot_rows(self.uid)[0]
        self.board.tables['tblSnap'][snap_rid]['fields'].update(
            {'状态': desk.APPROVED, '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00'})
        local_snap = state.snapshot_row(self.arc.db, snap['快照键'])
        # Edit row after approval but before confirm -> invalidated, no delivery.
        self.board.set_human(self.uid, '1', 'B01', 'r1', text='审批后改动')
        result = desk.confirm_approval(self.arc, self.board, self.conf, local_snap,
                                       scene=scene_mod.validate_scene(sample_scene()),
                                       source_info=read(self.job / '原稿.json'),
                                       master_info=read(self.job / '母版记录.json'),
                                       measure_fn=fake_measure)
        self.assertEqual(result['status'], 'CHANGED')
        self.assertEqual(state.decision_row(self.arc.db, snap['快照键'])['status'], 'SUPERSEDED')

    def test_pending_notify_retry_same_uuid(self):
        board = FakeBoard()
        job = type('J', (), {'name': 'job1'})()
        gate = dict(notice='notice-uuid-1', headline='标题')
        board.fail_messages = 1
        warning = desk.notify(board, self.conf, job, 'rec1', gate)
        self.assertIn('未确认', warning)
        gate['retry'] = 0
        self.assertEqual(desk.notify(board, self.conf, job, 'rec1', gate), '')
        self.assertEqual(len(board.messages), 1)
        self.assertEqual(board.messages[0]['data']['uuid'], 'notice-uuid-1')
        link = json.loads(board.messages[0]['data']['content'])['text']
        self.assertIn('table=tblSnap', link)
        self.assertIn('view=vewSnap', link)


if __name__ == '__main__':
    unittest.main()
