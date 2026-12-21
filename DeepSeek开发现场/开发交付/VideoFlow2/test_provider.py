import io
import json
import types
import unittest
import zipfile
from pathlib import Path

from core import Archive, put, read
import draft
import provider
import scene as scene_mod
from _test_support import temp_root, sample_scene, fake_jy


def make_archive(root):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'),
               drafts=str(root / 'jy'), settle=0, provider='本地文案',
               conversion=dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    return arc, cfg


def ingest(arc, name='job.mp4'):
    p = arc.inbox / name
    p.write_bytes(b'synthetic-bytes-not-video')
    uid = arc.archive(p, __import__('core').statkey(p))
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    job = arc.jobs / uid
    job.mkdir(parents=True, exist_ok=True)
    return uid, job


def archived_video(arc, uid):
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    record = read(arc.root / rel / 'record.json')
    return arc.root / rel / record['video']


class ProviderIntake(unittest.TestCase):
    def test_no_source_is_diagnosable_pending(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            src = archived_video(arc, uid)
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_NOT_CONFIGURED')
            self.assertTrue(src.is_file())
            self.assertFalse(list((Path(cfg['drafts'])).iterdir()))

    def test_vendor_requires_configured_endpoints(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            src = archived_video(arc, uid)
            cfg['conversion'] = dict(mode='vendor')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_VENDOR_NOT_CONFIGURED')

    def test_scene_build_and_idempotent(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            src = archived_video(arc, uid)
            put(job / 'scene.json', sample_scene())
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(info['provider']['mode'], 'scene')
            self.assertTrue(info['verification']['structural'])
            self.assertEqual(info['verification']['jianying_open'], 'UNVERIFIED')
            self.assertTrue((Path(info['root_path']) / 'scene.json').is_file())
            self.assertTrue((Path(info['root_path']) / 'bindings.json').is_file())
            again = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(again['source_id'], info['source_id'])
            rows = arc.db.execute('select count(*) from vf_source where job_id=?', (uid,)).fetchone()[0]
            self.assertEqual(rows, 1)

    def test_scene_invalid_and_draft_library_missing(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            src = archived_video(arc, uid)
            put(job / 'scene.json', {'version': 1})
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_SCENE_INVALID')
            put(job / 'scene.json', sample_scene())
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg,
                                         jy=types.SimpleNamespace())
            self.assertEqual(ctx.exception.code, 'DRAFT_LIBRARY_UNAVAILABLE')

    def test_package_import_valid_and_rejections(self):
        with temp_root() as root:
            jy = fake_jy()
            built = draft.build_original(scene_mod.validate_scene(sample_scene()),
                                         root / 'pkg_build', jy=jy)
            package = root / 'package'
            package.mkdir()
            for name in ('draft_content.json', 'draft_meta_info.json'):
                (package / name).write_bytes((Path(built['root']) / name).read_bytes())
            put(package / 'scene.json', sample_scene())
            put(package / 'bindings.json', built['bindings'])
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            info = provider.import_package(arc, uid, package,
                                           provider_info=dict(mode='package', interface_verified=False))
            self.assertEqual(info['provider']['mode'], 'package')
            self.assertTrue(info['verification']['geometry'])
            self.assertTrue((Path(info['root_path']) / 'draft_content.json').is_file())
            # Shared material rejection
            doc = read(package / 'draft_content.json')
            tracks = doc['tracks']
            tracks[1]['segments'][0]['material_id'] = tracks[0]['segments'][0]['material_id']
            put(package / 'draft_content.json', doc)
            uid2, job2 = ingest(arc, 'job2.mp4')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.import_package(arc, uid2, package)
            self.assertEqual(ctx.exception.code, 'CONVERSION_INVALID_PACKAGE')
            # Missing draft_content
            empty = root / 'empty'
            empty.mkdir()
            (empty / 'video.mp4').write_bytes(b'only mp4')
            uid3, job3 = ingest(arc, 'job3.mp4')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.import_package(arc, uid3, empty)
            self.assertEqual(ctx.exception.code, 'CONVERSION_INVALID_PACKAGE')

    def test_vendor_transport_without_network(self):
        with temp_root() as root:
            jy = fake_jy()
            built = draft.build_original(scene_mod.validate_scene(sample_scene()),
                                         root / 'vendor_build', jy=jy)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as zf:
                for name in ('draft_content.json', 'draft_meta_info.json'):
                    zf.write(Path(built['root']) / name, arcname=name)
                zf.writestr('scene.json', json.dumps(sample_scene(), ensure_ascii=False))
                zf.writestr('bindings.json', json.dumps(built['bindings'], ensure_ascii=False))
            blob = buf.getvalue()
            calls = []

            def transport(url, method='GET', headers=None, data=None, timeout=30):
                calls.append((url, method))
                if url == 'https://example.invalid/submit':
                    return 200, json.dumps({'task_id': 't1'}).encode()
                if url == 'https://example.invalid/status?task=t1':
                    return 200, json.dumps({'status': 'done',
                                            'package_url': 'https://example.invalid/pkg.zip'}).encode()
                if url == 'https://example.invalid/pkg.zip':
                    return 200, blob
                raise AssertionError(url)

            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job = ingest(arc)
            src = archived_video(arc, uid)
            cfg['conversion'] = dict(mode='vendor', submit_url='https://example.invalid/submit',
                                     status_url='https://example.invalid/status?task={task_id}',
                                     package_url='', timeout_seconds=5, poll_seconds=0)
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=jy,
                                            transport=transport)
            self.assertEqual(info['provider']['mode'], 'vendor')
            self.assertFalse(info['provider']['interface_verified'])
            self.assertEqual(len(calls), 3)


if __name__ == '__main__':
    unittest.main()
