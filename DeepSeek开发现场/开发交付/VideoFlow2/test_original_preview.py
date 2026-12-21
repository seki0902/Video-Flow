"""Regression tests for editable original preview before master/approval and
for local intake surviving a Feishu network outage.  Fully offline/fake jy."""
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Archive, put, read, statkey
import draft
import worker
from _test_support import (temp_root, sample_scene, sample_copy, fake_jy,
                           fake_measure, FakeBoard)


def make_job(root, *, preview=True, auto_save_master=False, review=False):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, provider='本地文案', auto_save_master=auto_save_master,
               conversion=dict(mode='自动'))
    if preview:
        cfg['original_preview'] = True
    board = None
    if review:
        board = FakeBoard()
        conf = dict(base=board.b, app='appTEST', task_table=board.ids[FakeBoard.TASK],
                    edit_table=board.ids[FakeBoard.EDIT],
                    snapshot_table=board.ids[FakeBoard.SNAPSHOT],
                    table=board.ids[FakeBoard.TASK], view='vewTask',
                    edit_view='vewEdit', snapshot_view='vewSnap', recipient='ou_TEST',
                    url='https://test.feishu.cn/base/baseTEST')
        cfg.update(cloud=True, provider='飞书字段', copy_review=conf)
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    p = arc.inbox / 'demo.mp4'
    p.write_bytes(b'synthetic-source-bytes')
    uid = arc.archive(p, statkey(p))
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    job = worker.prepare(arc, uid, rel)
    put(job / 'scene.json', sample_scene())
    put(job / '文案.json', sample_copy(text_title='新标题', request_id=f'{uid}-1'))
    return arc, cfg, uid, job, board


def texts_of(folder):
    doc = read(Path(folder) / 'draft_content.json')
    return [json.loads(m['content'])['text'] for m in doc['materials']['texts']]


class OriginalPreview(unittest.TestCase):
    def test_preview_before_master_decision_idempotent_and_in_feishu(self):
        with temp_root() as root:
            arc, cfg, uid, job, board = make_job(root, preview=True, review=True)
            self.addCleanup(arc.db.close)
            jy = fake_jy()
            status, msg = worker.process(arc, job, board, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待决定母版', msg)
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)
            preview = drafts[0]
            self.assertIn('原稿', preview.name)
            row = next(iter(board.tables['tblTask'].values()))['fields']
            self.assertEqual(row.get('原稿位置'), str(preview))
            self.assertEqual(read(job / '状态.json')['原稿位置'], str(preview))
            texts = texts_of(preview)
            self.assertIn('原标题', texts)
            self.assertIn('原始正文', texts)
            self.assertNotIn('新标题', texts)
            src_info = read(job / '原稿.json')
            src = Path(src_info['root_path'])
            self.assertEqual(draft.project_manifest(src)['sha256'],
                             src_info['manifest_sha256'])
            src_meta = read(src / 'draft_meta_info.json')
            prev_meta = read(preview / 'draft_meta_info.json')
            self.assertNotEqual(prev_meta['draft_id'], src_meta['draft_id'])
            self.assertEqual(prev_meta['draft_name'], preview.name)
            self.assertEqual(prev_meta['draft_fold_path'], str(preview))
            before = draft.project_manifest(preview)['sha256']
            status2, msg2 = worker.process(arc, job, board, jy=jy,
                                           measure_fn=fake_measure)
            self.assertEqual(status2, '待决定母版', msg2)
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [preview])
            self.assertEqual(draft.project_manifest(preview)['sha256'], before)

    def test_feishu_offline_still_generates_local_preview(self):
        with temp_root() as root:
            arc, cfg, uid, job, board = make_job(root, preview=True, review=True)
            self.addCleanup(arc.db.close)

            def offline(_self, *args, **kwargs):
                raise RuntimeError('network down')

            board.ids = {}
            board.init = offline.__get__(board)
            status, msg = worker.process(arc, job, board, jy=fake_jy(),
                                         measure_fn=fake_measure)
            self.assertEqual(status, '看板待连接', msg)
            self.assertIn('原稿预览已保存', msg)
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)
            texts = texts_of(drafts[0])
            self.assertIn('原标题', texts)
            self.assertNotIn('新标题', texts)
            self.assertEqual(read(job / '状态.json')['原稿位置'], str(drafts[0]))
            src_info = read(job / '原稿.json')
            self.assertEqual(draft.project_manifest(Path(src_info['root_path']))['sha256'],
                             src_info['manifest_sha256'])

    def test_no_copy_before_approval_and_preview_stays_original(self):
        with temp_root() as root:
            arc, cfg, uid, job, board = make_job(root, preview=True,
                                                 auto_save_master=True, review=False)
            self.addCleanup(arc.db.close)
            jy = fake_jy()
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)
            preview = drafts[0]
            self.assertIn('原标题', texts_of(preview))
            self.assertNotIn('新标题', texts_of(preview))
            snap = read(job / '待审核快照.json')
            put(job / '审批决定.json', dict(snapshot_id=snap['snapshot_id'],
                                            digest=snap['digest'], status='通过',
                                            reviewer='local'))
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            drafts2 = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts2), 2)
            final = [d for d in drafts2 if d.name != preview.name]
            self.assertEqual(len(final), 1)
            self.assertIn('新标题', texts_of(final[0]))
            self.assertNotIn('新标题', texts_of(preview))
            self.assertIn('原标题', texts_of(preview))
            src_info = read(job / '原稿.json')
            self.assertEqual(draft.project_manifest(Path(src_info['root_path']))['sha256'],
                             src_info['manifest_sha256'])
            preview_digest = draft.project_manifest(preview)['sha256']
            status3, msg3 = worker.process(arc, job, None, jy=jy,
                                           measure_fn=fake_measure)
            self.assertEqual(status3, '已完成', msg3)
            self.assertEqual(len(list(Path(cfg['drafts']).iterdir())), 2)
            self.assertEqual(draft.project_manifest(preview)['sha256'], preview_digest)

    def test_produce_still_runs_local_preview_when_base_init_offline(self):
        with temp_root() as root:
            arc, cfg, uid, job, board = make_job(root, preview=True, review=True)
            self.addCleanup(arc.db.close)
            stop = threading.Event()
            calls = []
            real_process = worker.process

            def wrapped(arc_, job_, base=None, **kwargs):
                calls.append(base)
                result = real_process(arc_, job_, base, jy=fake_jy(),
                                      measure_fn=fake_measure)
                stop.set()
                return result

            with patch.object(worker, 'Archive', return_value=arc), \
                    patch.object(worker, 'Base', side_effect=RuntimeError('network down')), \
                    patch.object(worker, 'process', side_effect=wrapped):
                worker.produce(cfg, stop)
            self.assertEqual(calls, [None])
            self.assertEqual(read(job / '状态.json')['status'], '看板待连接')
            self.assertEqual(len(list(Path(cfg['drafts']).iterdir())), 1)

    def test_preview_rejects_bad_drafts_path_without_touching_source(self):
        with temp_root() as root:
            arc, cfg, uid, job, board = make_job(root, preview=True, review=False)
            self.addCleanup(arc.db.close)
            cfg['drafts'] = str(root / 'missing-jy')
            status, msg = worker.process(arc, job, None, jy=fake_jy(),
                                         measure_fn=fake_measure)
            self.assertEqual(status, '待配置草稿目录', msg)
            self.assertIn('PREVIEW_DRAFTS_MISSING', msg)
            self.assertFalse(Path(cfg['drafts']).exists())
            src_info = read(job / '原稿.json')
            self.assertEqual(draft.project_manifest(Path(src_info['root_path']))['sha256'],
                             src_info['manifest_sha256'])


if __name__ == '__main__':
    unittest.main()
