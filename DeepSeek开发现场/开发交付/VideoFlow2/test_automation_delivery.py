"""Isolated end-to-end Feishu review automation test.

One downloaded task walks through: download watch -> original preview -> master
decision -> existing Feishu DS slot copy -> Feishu hand edit -> snapshot
approval -> copy-only draft -> failed notification -> idempotent retry.
No real video, Jianying, Feishu or network is used.
"""
import json
import unittest
from pathlib import Path

from core import Archive, put, read
import draft
import state
import worker
from _test_support import (temp_root, sample_scene, sample_copy, fake_jy,
                           fake_measure, FakeBoard)


class StrictBoard(FakeBoard):
    """In-memory board that rejects fields not present in the table schema."""

    def __init__(self):
        super().__init__()
        self.fields[self.TASK].add('DS文案')

    def _check(self, table, values):
        allowed = self.fields.get(table)
        if allowed:
            unknown = set(values) - allowed
            if unknown:
                raise AssertionError('unknown fields for %s: %s'
                                     % (table, sorted(unknown)))

    def create_row(self, table, values):
        self._check(table, values)
        return super().create_row(table, values)

    def patch_row(self, table, rid, values):
        self._check(table, values)
        return super().patch_row(table, rid, values)

    def patch(self, rid, values):
        self._check(self.TASK, values)
        return super().patch(rid, values)


def texts_of(folder):
    doc = read(Path(folder) / 'draft_content.json')
    return [json.loads(m['content'])['text'] for m in doc['materials']['texts']]


def setup_chain(root):
    board = StrictBoard()
    conf = dict(base=board.b, app='appTEST', task_table=board.ids[FakeBoard.TASK],
                edit_table=board.ids[FakeBoard.EDIT],
                snapshot_table=board.ids[FakeBoard.SNAPSHOT],
                table=board.ids[FakeBoard.TASK], view='vewTask',
                edit_view='vewEdit', snapshot_view='vewSnap',
                recipient='ou_TEST', url='https://test.feishu.cn/base/baseTEST')
    downloads = root / 'Downloads'
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'),
               drafts=str(root / 'jy'), settle=0, cloud=True,
               provider='飞书字段', copy_review=conf, auto_save_master=False,
               original_preview=True, conversion=dict(mode='自动'),
               watch_downloads={'path': str(downloads), 'scope': 'jobs'})
    for d in (cfg['root'], cfg['inbox'], cfg['drafts'], downloads):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    video = downloads / '留学招聘新片.mp4'
    video.write_bytes(b'synthetic-download-bytes')
    arc.scan()
    arc.scan()
    rows = arc.rows()
    uid, rel = rows[0][0], rows[0][1]
    record = arc.root / rel / 'record.json'
    meta = read(record)
    meta.update(source='下载来源示例', shareText='120 转发', commentText='8 评论')
    put(record, meta)
    job = worker.prepare(arc, uid, rel)
    put(job / 'scene.json', sample_scene())
    return board, conf, cfg, arc, uid, job, downloads


class FeishuReviewAutomation(unittest.TestCase):
    def test_download_preview_master_feishu_edit_approval_and_notify_retry(self):
        with temp_root() as root:
            board, conf, cfg, arc, uid, job, downloads = setup_chain(root)
            self.addCleanup(arc.db.close)
            jy = fake_jy()
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待决定母版', msg)
            previews = [p for p in Path(cfg['drafts']).iterdir() if '原稿' in p.name]
            self.assertEqual(len(previews), 1)
            preview = previews[0]
            preview_digest = draft.project_manifest(preview)['sha256']
            self.assertIn('原标题', texts_of(preview))
            self.assertNotIn('飞书新标题', texts_of(preview))
            rid = next(iter(board.tables['tblTask']))
            row = board.tables['tblTask'][rid]['fields']
            self.assertEqual(row['任务编号'], uid)
            self.assertEqual(row['原稿位置'], str(preview))
            self.assertNotIn('转发', row)
            self.assertNotIn('评论', row)

            board.tables['tblTask'][rid]['fields']['母版处理'] = '保存为母版'
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待改稿', msg)
            master = read(job / '母版记录.json')
            self.assertEqual(master['display'], '001')
            self.assertEqual(board.tables['tblTask'][rid]['fields']['母版编号'], '001')

            answer = sample_copy(text_title='飞书新标题', request_id=f'{uid}-1')
            board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
                answer, ensure_ascii=False)
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            snaps = board.snapshot_rows(uid)
            self.assertEqual(len(snaps), 1)
            old_rid, old_snap = snaps[0]
            self.assertEqual(old_snap['状态'], '待审核')
            self.assertEqual(old_snap['合成稿'], '飞书新标题\n原始正文')
            self.assertEqual(len(board.find_rows(FakeBoard.EDIT, '任务编号', uid)), 2)
            self.assertEqual([p.name for p in Path(cfg['drafts']).iterdir()],
                             [preview.name])

            board.set_human(uid, '1', 'T01', 'r1', text='飞书手改标题')
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            self.assertEqual(len(board.find_rows(FakeBoard.EDIT, '任务编号', uid)), 2)
            snaps = board.snapshot_rows(uid)
            self.assertEqual(len(snaps), 2)
            new_rid, new_snap = [s for s in snaps
                                 if s[1]['快照键'] != old_snap['快照键']][0]
            self.assertEqual(new_snap['合成稿'], '飞书手改标题\n原始正文')
            old_local = state.snapshot_row(arc.db, old_snap['快照键'])
            self.assertEqual(
                state.decision_row(arc.db, old_local['snapshot_id'])['status'],
                'SUPERSEDED')

            board.tables['tblSnap'][old_rid]['fields'].update(
                {'状态': '通过', '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:00:00'})
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            self.assertEqual([p.name for p in Path(cfg['drafts']).iterdir()],
                             [preview.name])

            board.tables['tblSnap'][new_rid]['fields'].update(
                {'状态': '通过', '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:01:00'})
            board.fail_messages = 1
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '通知待重试', msg)
            drafts = [p for p in Path(cfg['drafts']).iterdir() if p != preview]
            self.assertEqual(len(drafts), 1)
            delivery_dir = drafts[0]
            self.assertIn('M001', delivery_dir.name)
            self.assertIn('飞书手改标题', texts_of(delivery_dir))
            self.assertNotIn('飞书新标题', texts_of(delivery_dir))
            self.assertIn('原始正文', texts_of(delivery_dir))
            self.assertEqual(draft.project_manifest(preview)['sha256'], preview_digest)
            src_info = read(job / '原稿.json')
            self.assertEqual(
                draft.project_manifest(Path(src_info['root_path']))['sha256'],
                src_info['manifest_sha256'])
            delivered_digest = draft.project_manifest(delivery_dir)['sha256']
            delivery_path = board.tables['tblTask'][rid]['fields']['草稿位置']
            self.assertEqual(Path(delivery_path), delivery_dir.resolve())
            key = arc.db.execute('select delivery_key from vf_delivery where job_id=?',
                                 (uid,)).fetchone()[0]
            outbox = state.outbox_row(arc.db, key)
            uuid1 = outbox['msg_uuid']
            self.assertIsNone(outbox['message_id'])
            self.assertEqual(outbox['attempts'], 1)

            def notified():
                out = []
                for m in board.messages:
                    text = json.loads(m['data']['content'])['text']
                    if '新剪映草稿已生成' in text:
                        out.append(m)
                return out
            self.assertEqual(notified(), [])

            arc.db.execute('update vf_outbox set retry_after_us=0')
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            self.assertEqual(len(list(Path(cfg['drafts']).iterdir())), 2)
            self.assertEqual(draft.project_manifest(delivery_dir)['sha256'],
                             delivered_digest)
            outbox2 = state.outbox_row(arc.db, key)
            self.assertEqual(outbox2['msg_uuid'], uuid1)
            self.assertEqual(outbox2['attempts'], 2)
            self.assertTrue(outbox2['message_id'])
            msgs = notified()
            self.assertEqual(len(msgs), 1)
            text = json.loads(msgs[0]['data']['content'])['text']
            for needle in ('飞书手改标题', uid, 'v1', delivery_dir.name,
                           delivery_path, 'record=' + rid):
                self.assertIn(needle, text)
            self.assertEqual(msgs[0]['data']['uuid'], uuid1)

            total = len(board.messages)
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            self.assertEqual(len(list(Path(cfg['drafts']).iterdir())), 2)
            self.assertEqual(len(board.messages), total)
            self.assertEqual(len(notified()), 1)
            row = board.tables['tblTask'][rid]['fields']
            self.assertEqual(row['进度'], '已完成')
            self.assertEqual(row['草稿位置'], delivery_path)
            self.assertEqual(row['母版编号'], '001')
            self.assertEqual(draft.project_manifest(preview)['sha256'], preview_digest)

    def test_master_not_saved_still_edits_and_delivers_without_master(self):
        with temp_root() as root:
            board, conf, cfg, arc, uid, job, downloads = setup_chain(root)
            self.addCleanup(arc.db.close)
            jy = fake_jy()
            self.assertEqual(worker.process(arc, job, board, jy=jy,
                                            measure_fn=fake_measure)[0], '待决定母版')
            rid = next(iter(board.tables['tblTask']))
            board.tables['tblTask'][rid]['fields']['母版处理'] = '不保存'
            self.assertEqual(worker.process(arc, job, board, jy=jy,
                                            measure_fn=fake_measure)[0], '待改稿')
            self.assertIs(read(job / '母版记录.json')['saved'], False)
            self.assertEqual(arc.db.execute('select count(*) from vf_master').fetchone()[0], 0)
            answer = sample_copy(text_title='不存母版标题', request_id=f'{uid}-1')
            board.tables['tblTask'][rid]['fields']['DS文案'] = json.dumps(
                answer, ensure_ascii=False)
            self.assertEqual(worker.process(arc, job, board, jy=jy,
                                            measure_fn=fake_measure)[0], '待审核')
            snap_rid, snap = board.snapshot_rows(uid)[0]
            self.assertEqual(snap['母版编号'], '')
            local = state.snapshot_row(arc.db, snap['快照键'])
            self.assertIsNone(local['master_no'])
            board.set_human(uid, '1', 'B01', 'r1', text='手改正文字位')
            self.assertEqual(worker.process(arc, job, board, jy=jy,
                                            measure_fn=fake_measure)[0], '待审核')
            snaps = board.snapshot_rows(uid)
            self.assertEqual(len(snaps), 2)
            new_rid, new_snap = [s for s in snaps
                                 if s[1]['快照键'] != snap['快照键']][0]
            board.tables['tblSnap'][new_rid]['fields'].update(
                {'状态': '通过', '审核人': 'ou_TEST', '决定时间': '2026-12-21 10:02:00'})
            status, msg = worker.process(arc, job, board, jy=jy,
                                         measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            drafts = [p for p in Path(cfg['drafts']).iterdir() if '原稿' not in p.name]
            self.assertEqual(len(drafts), 1)
            self.assertNotIn('M001', drafts[0].name)
            self.assertIn('不存母版标题', texts_of(drafts[0]))
            self.assertIn('手改正文字位', texts_of(drafts[0]))


if __name__ == '__main__':
    unittest.main()
