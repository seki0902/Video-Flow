import json
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Archive, put, read, statkey
import draft
import scene as scene_mod
import state
import worker
from _test_support import temp_root, sample_scene, sample_copy, fake_jy, fake_measure


def make_archive(root, provider_mode='本地文案'):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, provider=provider_mode, auto_save_master=True,
               conversion=dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    p = arc.inbox / 'demo.mp4'
    p.write_bytes(b'synthetic-source-bytes')
    uid = arc.archive(p, statkey(p))
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    job = worker.prepare(arc, uid, rel)
    return arc, cfg, uid, job


def local_approve(job):
    snap = read(job / '待审核快照.json')
    put(job / '审批决定.json', dict(snapshot_id=snap['snapshot_id'], digest=snap['digest'],
                                    status='通过', reviewer='local'))
    return snap


class LocalPipeline(unittest.TestCase):
    def test_scene_snapshot_approval_and_copy_only_delivery(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(text_title='新标题', request_id=f'{uid}-1'))
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            # Before approval there is no draft copy and no template fallback.
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])
            self.assertFalse(any((job / n).exists() for n in ('预览.mp4', '文案.json.state')))
            snap = local_approve(job)
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)
            doc = read(drafts[0] / 'draft_content.json')
            texts = [json.loads(m['content'])['text'] for m in doc['materials']['texts']]
            self.assertIn('新标题', texts)
            self.assertIn('原始正文', texts)
            # Source project is unchanged (still original text).
            source = read(Path(read(job / '原稿.json')['root_path']) / 'draft_content.json')
            source_texts = [json.loads(m['content'])['text'] for m in source['materials']['texts']]
            self.assertIn('原标题', source_texts)
            # Idempotent repeat: no new version/dir.
            status2, _ = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status2, '已完成')
            self.assertEqual(len(list(Path(cfg['drafts']).iterdir())), 1)
            self.assertEqual(arc.db.execute('select count(*) from vf_delivery').fetchone()[0], 1)

    def test_unavailable_source_pending_diagnostic_no_placeholder(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待转换')
            self.assertIn('CONVERSION_NOT_CONFIGURED', msg)
            diag = read(job / '转换状态.json')
            self.assertEqual(diag['code'], 'CONVERSION_NOT_CONFIGURED')
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])
            self.assertTrue((arc.root / arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]).is_dir())
            state_row = read(job / '状态.json')
            self.assertEqual(state_row['status'], '待转换')

    def test_invalid_scene_pending_no_template_fallback(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', {'version': 1, 'slots': []})
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待转换')
            self.assertIn('CONVERSION_SCENE_INVALID', msg)
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])

    def test_package_intake_flow_from_task_folder(self):
        jy = fake_jy()
        with temp_root() as root:
            built = draft.build_original(scene_mod.validate_scene(sample_scene()),
                                         root / 'build', jy=jy)
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            package = job / '工程包'
            package.mkdir()
            for name in ('draft_content.json', 'draft_meta_info.json'):
                (package / name).write_bytes((Path(built['root']) / name).read_bytes())
            put(package / 'scene.json', sample_scene())
            put(package / 'bindings.json', built['bindings'])
            put(job / '文案.json', sample_copy(text_title='包导入标题', request_id=f'{uid}-1'))
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            local_approve(job)
            status, msg = worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '已完成', msg)
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)
            texts = [json.loads(m['content'])['text']
                     for m in read(drafts[0] / 'draft_content.json')['materials']['texts']]
            self.assertIn('包导入标题', texts)

    def test_direct_deepseek_slot_generation_in_worker(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root, provider_mode='直连DeepSeek')
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', sample_scene())
            calls = []

            def transport(url, headers, body, timeout):
                calls.append(json.loads(body.decode('utf-8')))
                answer = sample_copy(text_title='直连标题', request_id=f'{uid}-1')
                return 200, json.dumps({'choices': [{'message': {'content': json.dumps(answer, ensure_ascii=False)}}]}).encode()

            with patch('conversations.ROOT', job):
                status, msg = worker.process(arc, job, None, jy=jy, transport=transport,
                                             measure_fn=fake_measure, api_key='TEST_KEY')
            self.assertEqual(status, '待审核', msg)
            self.assertEqual(len(calls), 1)
            user_payload = json.loads(calls[0]['messages'][1]['content'].split('\n')[0])
            self.assertEqual(user_payload['request_id'], f'{uid}-1')
            self.assertEqual([s['id'] for s in user_payload['slots']], ['T01', 'B01'])
            self.assertIn('直连标题', read(job / '待审核快照.json')['full_text'])
            local_approve(job)
            with patch('conversations.ROOT', job):
                status, msg = worker.process(arc, job, None, jy=jy, transport=transport,
                                             measure_fn=fake_measure, api_key='TEST_KEY')
            self.assertEqual(status, '已完成', msg)
            self.assertEqual(len(calls), 1)  # cache prevents second API call
            drafts = list(Path(cfg['drafts']).iterdir())
            self.assertEqual(len(drafts), 1)

    def test_cloud_without_review_binding_is_diagnosable(self):
        from _test_support import FakeBoard
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(request_id=f'{uid}-1'))
            status, msg = worker.process(arc, job, FakeBoard(), jy=jy, measure_fn=fake_measure)
            self.assertEqual(status, '待配置审核')
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])

    def test_rejection_creates_new_turn_and_requires_new_approval(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(request_id=f'{uid}-1'))
            self.assertEqual(worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)[0], '待审核')
            snap = read(job / '待审核快照.json')
            put(job / '审批决定.json', dict(snapshot_id=snap['snapshot_id'], digest=snap['digest'],
                                            status='退回', reviewer='local'))
            self.assertEqual(worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)[0], '待改稿')
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])
            # Copy file has request_id job-1; after turn increments to 2 it must be updated/new.
            put(job / '文案.json', sample_copy(request_id=f'{uid}-2', text_title='第二稿'))
            self.assertEqual(worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)[0], '待审核')
            new_snap = read(job / '待审核快照.json')
            self.assertNotEqual(new_snap['snapshot_id'], snap['snapshot_id'])
            self.assertIn('第二稿', new_snap['full_text'])


class JianyingVerificationContract(unittest.TestCase):
    def test_pending_until_real_evidence_recorded(self):
        import jianying_verify as jv
        with temp_root() as root:
            job = root / 'job'
            job.mkdir()
            self.assertEqual(jv.check(job)['status'], jv.PENDING)
            with self.assertRaises(RuntimeError):
                jv.require_verified(job)
            (job / '验证截图.txt').write_text('synthetic evidence', encoding='utf-8')
            put(job / '剪映验证.json', dict(
                project_name='VF_test', jianying_version='11.8.0.14742', opened=True,
                edited_title=True, edited_body=True, hidden_text_clean=True, reopened=True,
                media_ok=True, evidence_path='验证截图.txt'))
            res = jv.check(job)
            self.assertEqual(res['status'], jv.VERIFIED)
            self.assertTrue(res['verified'])
            put(job / '剪映验证.json', dict(status=jv.INCOMPATIBLE, reason='字体替换'))
            self.assertEqual(jv.check(job)['status'], jv.INCOMPATIBLE)

    def test_worker_records_pending_jianying_state(self):
        jy = fake_jy()
        with temp_root() as root:
            arc, cfg, uid, job = make_archive(root)
            self.addCleanup(arc.db.close)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(request_id=f'{uid}-1'))
            worker.process(arc, job, None, jy=jy, measure_fn=fake_measure)
            conv = read(job / '转换状态.json')
            self.assertEqual(conv['jianying_verification']['status'], 'JY_VERIFY_PENDING')
            self.assertEqual(read(job / '原稿.json')['verification']['jianying_state'],
                             'JY_VERIFY_PENDING')


if __name__ == '__main__':
    unittest.main()
