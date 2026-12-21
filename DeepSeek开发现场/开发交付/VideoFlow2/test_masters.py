import threading
import unittest
from pathlib import Path

from core import Archive, put, read
import draft
import masters as m
import provider
import scene as scene_mod
import state
from _test_support import temp_root, sample_scene, fake_jy


def make_archive(root):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, provider='本地文案', conversion=dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    return Archive(cfg), cfg


def make_source(arc, job_id, base_rev='source-v1', name='a.mp4'):
    p = arc.inbox / name
    p.write_bytes(('bytes-' + job_id).encode())
    uid = arc.archive(p, __import__('core').statkey(p))
    job = arc.jobs / job_id
    job.mkdir(parents=True, exist_ok=True)
    put(job / 'scene.json', sample_scene(base_rev))
    return provider.ensure_original(arc, job_id, p, cfg=arc.cfg, jy=fake_jy())


class MasterCatalog(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_root()
        self.root = self._tmp.__enter__()
        self.addCleanup(self._tmp.__exit__, None, None, None)
        self.arc, self.cfg = make_archive(self.root)
        self.addCleanup(self.arc.db.close)
        self.src1 = make_source(self.arc, 'job1', 'source-v1', 'one.mp4')
        self.src2 = make_source(self.arc, 'job2', 'source-v2', 'two.mp4')

    def test_freeze_numbering_repeat_and_revision(self):
        info = m.freeze_master(self.arc, self.src1)
        self.assertEqual((info['number'], info['rev'], info['display']), (1, 1, '001'))
        self.assertTrue(Path(info['root_path']).is_dir())
        self.assertTrue((Path(info['root_path']) / 'bindings.json').is_file())
        again = m.freeze_master(self.arc, self.src1)
        self.assertEqual((again['number'], again['rev']), (1, 1))
        self.assertTrue(again.get('reused') or again['root_path'] == info['root_path'])
        second = m.freeze_master(self.arc, self.src2)
        self.assertEqual((second['number'], second['display']), (2, '002'))
        # Update existing master -> new revision; old revision stays intact.
        new_rev = m.freeze_master(self.arc, dict(self.src2, source_id=self.src1['source_id'] + '-x')
                                  if False else self._new_source_rev_for_job1(), master_no=1, expected_rev=1)
        self.assertEqual((new_rev['number'], new_rev['rev']), (1, 2))
        old = state.master_revision(self.arc.db, 1, 1)
        self.assertEqual(old['rev'], 1)
        self.assertEqual(state.master_revision(self.arc.db, 1)['rev'], 2)
        with self.assertRaises(m.MasterError):
            m.freeze_master(self.arc, self._new_source_rev_for_job1(), master_no=1, expected_rev=1)

    def _new_source_rev_for_job1(self):
        # New job/revision manifest to update master 001.
        job = self.arc.jobs / 'job1-update'
        job.mkdir(parents=True, exist_ok=True)
        put(job / 'scene.json', sample_scene('source-v1b'))
        src = self.arc.inbox / 'one-b.mp4'
        src.write_bytes(b'bytes-updated')
        return provider.ensure_original(self.arc, 'job1-update', src, cfg=self.cfg, jy=fake_jy())

    def test_unverified_and_disabled_and_conflict(self):
        with self.assertRaises(m.MasterError):
            m.freeze_master(self.arc, dict(self.src1, verification={}))
        info = m.freeze_master(self.arc, self.src1)
        m.disable(self.arc, 1)
        with self.assertRaises(m.MasterError):
            m.available(self.arc, 'M001')
        with self.assertRaises(m.MasterError):
            m.freeze_master(self.arc, self._new_source_rev_for_job1(), master_no=1)
        m.enable(self.arc, 1)
        self.assertEqual(state.master_revision(self.arc.db, 1)['rev'], 1)
        # explicit selectors
        self.assertEqual(m.parse_selector('M001'), 1)
        self.assertEqual(m.parse_selector('001'), 1)
        with self.assertRaises(m.MasterError):
            m.parse_selector('similar')

    def test_explicit_assign_and_structure_check(self):
        info = m.freeze_master(self.arc, self.src1)
        job = self.arc.jobs / 'job2'
        sel = m.assign_master(self.arc, job, 'M001')
        self.assertEqual(sel['selector'], 'M001')
        self.assertEqual(sel['rev'], 1)
        self.assertTrue(m.same_structure(self.src1['root_path'], info['root_path']))
        other = sample_scene()
        other['slots'][0]['source_text'] = '不同结构'
        other['slots'][0]['runs'][0]['range'] = [0, 4]
        j3 = self.arc.jobs / 'job3'
        j3.mkdir(parents=True, exist_ok=True)
        put(j3 / 'scene.json', other)
        p = self.arc.inbox / 'three.mp4'
        p.write_bytes(b'bytes-three')
        src3 = provider.ensure_original(self.arc, 'job3', p, cfg=self.cfg, jy=fake_jy())
        self.assertFalse(m.same_structure(src3['root_path'], info['root_path']))

    def test_legacy_template_selection_removed(self):
        for name in ('kind_of', 'proposal', 'apply'):
            self.assertFalse(hasattr(m, name), name)
        self.assertFalse(hasattr(m, 'TYPES'))

    def test_sqlite_transaction_unique_numbers_concurrent(self):
        db = self.root / 'concurrent.sqlite3'
        put(self.root / 's1', {})
        conn = state.connect(db)
        state.register_source(conn, 'c1', 'j1', 1, 'sha1', str(self.root / 's1'))
        state.register_source(conn, 'c2', 'j2', 1, 'sha2', str(self.root / 's2'))
        conn.close()
        barrier = threading.Barrier(2)
        results = {}
        errors = []

        def work(source_id, key):
            c = state.connect(db)
            try:
                barrier.wait()
                results[key] = state.save_master(c, source_id)
            except Exception as exc:
                errors.append(exc)
            finally:
                c.close()
        threads = [threading.Thread(target=work, args=('c1', 'a')),
                   threading.Thread(target=work, args=('c2', 'b'))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertFalse(errors)
        numbers = {results['a']['number'], results['b']['number']}
        self.assertEqual(len(numbers), 2)
        self.assertEqual(sorted(numbers), [1, 2])


if __name__ == '__main__':
    unittest.main()
