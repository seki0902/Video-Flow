import json
import sqlite3
import unittest
from pathlib import Path

from core import Archive, read, put, digest
import delivery
import draft
import provider
import scene as scene_mod
import state
from _test_support import temp_root, sample_scene, sample_copy, fake_jy, FakeBoard


def setup(root):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, provider='本地文案', conversion=dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    src = provider.build_from_scene(arc, 'job1', sample_scene(), jy=fake_jy())
    sc = scene_mod.validate_scene(sample_scene())
    copy_obj = scene_mod.validate_copy(sc, sample_copy(text_title='新标题', text_body='原始正文'))
    approved = {e['id']: {r['id']: r['text'] for r in e['runs']} for e in copy_obj['slots']}
    snap_obj = dict(request_id='job1-1-x', base_rev='source-v1', turn='1', copy=copy_obj,
                    full_text='新标题\n原始正文', title='新标题',
                    source_id=src['source_id'], source_root=src['root_path'],
                    source_manifest_sha256=src['manifest_sha256'],
                    master_no=None, master_rev=None, master_root=None,
                    master_manifest_sha256=None)
    state.create_snapshot(arc.db, 'S1', 'job1', 'job1-1-x', src['source_id'],
                          snap_obj, 'digest-1', 'rec1')
    return arc, cfg, src, sc, copy_obj, approved, snap_obj


class StateAndDelivery(unittest.TestCase):
    def test_state_triggers_snapshot_frozen_approval_and_outbox(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            # Snapshot rows are frozen.
            with self.assertRaises(sqlite3.IntegrityError):
                arc.db.execute("update vf_snapshot set digest='x' where snapshot_id='S1'")
            # Pending approval cannot register a delivery.
            with self.assertRaises(sqlite3.IntegrityError):
                state.create_delivery(arc.db, 'dk1', 'S1', str(root / 'target'), 1, 'job1')
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            state.create_delivery(arc.db, 'dk1', 'S1', str(root / 'target'), 1, 'job1')
            # Outbox requires VERIFIED delivery.
            with self.assertRaises(sqlite3.IntegrityError):
                state.enqueue_outbox(arc.db, 'dk1', 'uuid-1', {'title': 'x'})
            state.update_delivery(arc.db, 'dk1', 'VERIFIED')
            state.enqueue_outbox(arc.db, 'dk1', 'uuid-1', {'title': 'x'})
            self.assertEqual(state.outbox_row(arc.db, 'dk1')['msg_uuid'], 'uuid-1')

    def test_deliver_copy_idempotent_and_only_text_changes(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            row, outbox = delivery.deliver_copy(
                arc, 'job1', 'S1', drafts_root=cfg['drafts'], bindings=read(src['bindings_path']),
                approved=approved, source_info=src)
            self.assertEqual(row['status'], 'VERIFIED')
            target = Path(row['target_path'])
            self.assertTrue((target / 'draft_content.json').is_file())
            first_digest = draft.project_manifest(target)['sha256']
            self.assertEqual(draft.project_manifest(Path(src['root_path']))['sha256'],
                             src['manifest_sha256'])
            # Repeat returns same delivery/version and does not rebuild.
            row2, outbox2 = delivery.deliver_copy(
                arc, 'job1', 'S1', drafts_root=cfg['drafts'], bindings=read(src['bindings_path']),
                approved=approved, source_info=src)
            self.assertEqual(row2['target_path'], row['target_path'])
            self.assertEqual(row2['version_no'], 1)
            self.assertEqual(draft.project_manifest(target)['sha256'], first_digest)
            self.assertEqual(outbox2['msg_uuid'], outbox['msg_uuid'])
            # Original source project text remains original.
            src_doc = read(Path(src['root_path']) / 'draft_content.json')
            texts = [json.loads(m['content'])['text'] for m in src_doc['materials']['texts']]
            self.assertIn('原标题', texts)
            dst_doc = read(target / 'draft_content.json')
            dst_texts = [json.loads(m['content'])['text'] for m in dst_doc['materials']['texts']]
            self.assertIn('新标题', dst_texts)

    def test_crash_recovery_after_rename_before_register(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            key = delivery.delivery_key_for('job1', 'S1')
            name = delivery.project_name('job1', 1)
            target = Path(cfg['drafts']) / name
            state.create_delivery(arc.db, key, 'S1', str(target), 1, 'job1', 'STAGING')
            # Simulate crash right after atomic rename: target exists with sidecar, DB still STAGING.
            draft.stage_copy(src['root_path'], target, read(src['bindings_path']), approved,
                             expected_source_manifest=src['manifest_sha256'],
                             delivery_meta=dict(delivery_key=key, snapshot_id='S1',
                                                job_id='job1', version_no=1, project_name=name))
            before = draft.project_manifest(target)['sha256']
            row, outbox = delivery.deliver_copy(
                arc, 'job1', 'S1', drafts_root=cfg['drafts'], bindings=read(src['bindings_path']),
                approved=approved, source_info=src)
            self.assertEqual(row['status'], 'VERIFIED')
            self.assertEqual(row['version_no'], 1)
            self.assertEqual(draft.project_manifest(target)['sha256'], before)
            # Only one registered version exists.
            self.assertEqual(arc.db.execute('select count(*) from vf_delivery').fetchone()[0], 1)

    def test_inconsistent_target_quarantined(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            key = delivery.delivery_key_for('job1', 'S1')
            name = delivery.project_name('job1', 1)
            target = Path(cfg['drafts']) / name
            state.create_delivery(arc.db, key, 'S1', str(target), 1, 'job1', 'STAGING')
            target.mkdir()
            (target / 'draft_content.json').write_text('{"tracks":[]}', encoding='utf-8')
            with self.assertRaises(delivery.DeliveryBlocked) as ctx:
                delivery.deliver_copy(arc, 'job1', 'S1', drafts_root=cfg['drafts'],
                                      bindings=read(src['bindings_path']), approved=approved,
                                      source_info=src)
            self.assertEqual(ctx.exception.code, 'QUARANTINED')
            self.assertFalse(target.exists())
            row = state.delivery_row(arc.db, key)
            self.assertEqual(row['status'], 'QUARANTINED')
            self.assertEqual(len(list(Path(cfg['drafts']).glob(name + '.quarantine-*'))), 1)

    def test_notification_retry_same_uuid_no_rebuild(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            board = FakeBoard()
            conf = dict(base=board.b, app='appTEST', task_table=board.ids[FakeBoard.TASK],
                        snapshot_table=board.ids[FakeBoard.SNAPSHOT], view='vew', recipient='ou_TEST',
                        url='https://test.feishu.cn/base/baseTEST')
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            row, outbox = delivery.deliver_copy(
                arc, 'job1', 'S1', drafts_root=cfg['drafts'], bindings=read(src['bindings_path']),
                approved=approved, source_info=src, board=board, conf=conf,
                task_url='https://test.feishu.cn/base/baseTEST?table=tblTask&record=recTask')
            target = Path(row['target_path'])
            before = draft.project_manifest(target)['sha256']
            board.fail_messages = 1
            result = delivery.send_pending_notifications(arc, board, conf, now_us=state.now_us())
            self.assertEqual(len(result['failed']), 1)
            row_after = state.outbox_row(arc.db, row['delivery_key'])
            self.assertIsNone(row_after['message_id'])
            self.assertEqual(row_after['attempts'], 1)
            # Retry later: same uuid, success recorded, draft unchanged.
            result2 = delivery.send_pending_notifications(
                arc, board, conf, now_us=row_after['retry_after_us'] + 1)
            self.assertEqual(len(result2['sent']), 1)
            row_sent = state.outbox_row(arc.db, row['delivery_key'])
            self.assertEqual(row_sent['msg_uuid'], row_after['msg_uuid'])
            self.assertTrue(row_sent['message_id'])
            self.assertEqual(len(board.messages), 1)
            self.assertEqual(board.messages[0]['data']['uuid'], row_after['msg_uuid'])
            text = json.loads(board.messages[0]['data']['content'])['text']
            for needle in ('新标题', 'job1', 'v1', Path(row['target_path']).name,
                           row['target_path'], 'record=recTask'):
                self.assertIn(needle, text)
            self.assertEqual(draft.project_manifest(target)['sha256'], before)

    def test_quarantined_after_verification_failure(self):
        with temp_root() as root:
            arc, cfg, src, sc, copy_obj, approved, snap_obj = setup(root)
            self.addCleanup(arc.db.close)
            state.set_decision(arc.db, 'S1', 'APPROVED', 'ou_TEST', state.now_us())
            row, _ = delivery.deliver_copy(
                arc, 'job1', 'S1', drafts_root=cfg['drafts'], bindings=read(src['bindings_path']),
                approved=approved, source_info=src)
            target = Path(row['target_path'])
            # Tamper target after delivery then re-verify via a new delivery attempt? mark REGISTERED.
            state.update_delivery(arc.db, row['delivery_key'], 'REGISTERED')
            (target / 'extra.txt').write_text('x', encoding='utf-8')
            with self.assertRaises(delivery.DeliveryBlocked) as ctx:
                delivery.verify_delivery(arc, row['delivery_key'], bindings=read(src['bindings_path']),
                                         approved=approved, source_info=src)
            self.assertEqual(ctx.exception.code, 'QUARANTINED')


if __name__ == '__main__':
    unittest.main()
