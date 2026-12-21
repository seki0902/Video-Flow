"""Isolated regression tests for the independent acceptance P0/P1 issues:
cross-video reuse, vendor credential/origin boundaries, Jianying incompatible
gating and evidence version binding.  No network/real app/real video is used.
"""
import io
import json
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from core import Archive, put, read, statkey
import delivery
import draft
import jianying_verify as jv
import provider
import scene as scene_mod
import state
import worker
from _test_support import temp_root, sample_scene, sample_copy, fake_jy, fake_measure


def make_archive(root, conv=None, provider_mode='本地文案'):
    cfg = dict(root=str(root / 'lib'), inbox=str(root / 'inbox'), drafts=str(root / 'jy'),
               settle=0, provider=provider_mode, auto_save_master=True,
               conversion=conv or dict(mode='自动'))
    for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
        Path(d).mkdir(parents=True, exist_ok=True)
    arc = Archive(cfg)
    return arc, cfg


def ingest(arc, name='job.mp4', payload=b'synthetic-source-bytes'):
    p = arc.inbox / name
    p.write_bytes(payload)
    uid = arc.archive(p, statkey(p))
    rel = arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()[0]
    job = arc.jobs / uid
    job.mkdir(parents=True, exist_ok=True)
    src = arc.root / rel / read(arc.root / rel / 'record.json')['video']
    return uid, job, src


def build_package(root, name='pkg', manifest=None, source_scene=None):
    built = draft.build_original(
        scene_mod.validate_scene(source_scene or sample_scene()),
        root / ('build_' + name), jy=fake_jy())
    package = root / name
    package.mkdir()
    for fn in ('draft_content.json', 'draft_meta_info.json'):
        (package / fn).write_bytes((Path(built['root']) / fn).read_bytes())
    put(package / 'scene.json', source_scene or sample_scene())
    put(package / 'bindings.json', built['bindings'])
    if manifest is not None:
        put(package / 'result_manifest.json', manifest)
    return package, built


def zip_package(package):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        for p in package.rglob('*'):
            if p.is_file():
                zf.write(p, arcname=p.relative_to(package).as_posix())
    return buf.getvalue()


class CrossVideoIsolation(unittest.TestCase):
    def test_global_scene_file_or_shared_dir_not_used(self):
        with temp_root() as root:
            arc, cfg = make_archive(root, conv=dict(mode='scene', scene_path=str(root / 'global')))
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            (root / 'global').mkdir()
            put(root / 'global' / 'scene.json', sample_scene())
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_SCENE_MISSING')
            # task-scoped subdirectory is accepted
            (root / 'global' / uid).mkdir()
            put(root / 'global' / uid / 'scene.json', sample_scene())
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(info['provider']['mode'], 'scene')

    def test_global_package_dir_root_not_used_directly(self):
        with temp_root() as root:
            arc, cfg = make_archive(root, conv=dict(mode='package', package_dir=str(root / 'packages')))
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            package, _ = build_package(root / 'shared', 'package')
            target = root / 'packages'
            target.mkdir()
            for p in package.iterdir():
                (target / p.name).write_bytes(p.read_bytes())
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_PACKAGE_MISSING')
            # only <package_dir>/<job_id> is eligible
            (target / uid).mkdir()
            for p in package.iterdir():
                (target / uid / p.name).write_bytes(p.read_bytes())
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(info['provider']['mode'], 'package')

    def test_same_package_cannot_be_registered_for_second_job(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid1, job1, src1 = ingest(arc, 'a.mp4', b'\x00\x00\x00\x18ftypmp42' + b'a' * 100)
            uid2, job2, src2 = ingest(arc, 'b.mp4', b'\x00\x00\x00\x18ftypmp42' + b'b' * 100)
            package, _ = build_package(root)
            info = provider.import_package(arc, uid1, package, source_video=src1)
            self.assertEqual(info['provider']['mode'], 'package')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.import_package(arc, uid2, package, source_video=src2)
            self.assertEqual(ctx.exception.code, 'CONVERSION_SOURCE_BELONGS_TO_OTHER_JOB')
            self.assertFalse((job2 / '原稿.json').exists())

    def test_scene_meta_binding_and_source_hash_mismatch_rejected(self):
        with temp_root() as root:
            arc, cfg = make_archive(root, conv=dict(mode='scene'))
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            sc = sample_scene()
            sc['meta'] = {'job_id': 'other-job'}
            put(job / 'scene.json', sc)
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_SOURCE_MISMATCH')
            put(job / 'scene.json', sample_scene())
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy())
            self.assertEqual(info['source_hash'], __import__('core').digest(src))
            other = root / 'other.mp4'
            other.write_bytes(b'other source bytes')
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, other, cfg=cfg, jy=fake_jy())
            self.assertEqual(ctx.exception.code, 'CONVERSION_SOURCE_MISMATCH')


class VendorSecurity(unittest.TestCase):
    def _cfg(self, **extra):
        conv = dict(mode='vendor', submit_url='https://api.example.invalid/submit',
                    status_url='https://api.example.invalid/status?task={task_id}',
                    api_key='SECRET_TOKEN', timeout_seconds=5, poll_seconds=0)
        conv.update(extra)
        return conv

    def test_package_download_has_no_submit_credentials_and_trusted_cdn(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            package, _ = build_package(root)
            blob = zip_package(package)
            source_hash = __import__('core').digest(src)
            calls = []

            def transport(url, method='GET', headers=None, data=None, timeout=30):
                calls.append((url, method, dict(headers or {})))
                if url == 'https://api.example.invalid/submit':
                    return 200, json.dumps({'task_id': 't1', 'job_id': uid}).encode()
                if url == 'https://api.example.invalid/status?task=t1':
                    return 200, json.dumps({'status': 'done', 'task_id': 't1', 'job_id': uid,
                                            'source_hash': source_hash,
                                            'package_url': 'https://cdn.example.invalid/pkg.zip'}).encode()
                if url == 'https://cdn.example.invalid/pkg.zip':
                    return 200, blob
                raise AssertionError('unexpected ' + url)

            cfg['conversion'] = self._cfg(allowed_package_origins='https://cdn.example.invalid')
            info = provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy(), transport=transport)
            self.assertEqual(info['provider']['mode'], 'vendor')
            self.assertEqual(len(calls), 3)
            self.assertIn('Authorization', calls[0][2])
            self.assertIn('Authorization', calls[1][2])
            dl_headers = {k.lower(): v for k, v in calls[2][2].items()}
            self.assertNotIn('authorization', dl_headers)

    def test_untrusted_package_origin_rejected_before_download(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            calls = []

            def transport(url, method='GET', headers=None, data=None, timeout=30):
                calls.append(url)
                if url.endswith('/submit'):
                    return 200, json.dumps({'task_id': 't1'}).encode()
                if 'status' in url:
                    return 200, json.dumps({'status': 'done', 'task_id': 't1',
                                            'package_url': 'https://evil.invalid/pkg.zip'}).encode()
                raise AssertionError('download must not be called: ' + url)

            cfg['conversion'] = self._cfg()
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy(), transport=transport)
            self.assertEqual(ctx.exception.code, 'CONVERSION_VENDOR_UNTRUSTED_ORIGIN')
            self.assertEqual(len(calls), 2)

    def test_redirect_handler_refuses_untrusted_and_strips_auth(self):
        import urllib.request
        h = provider._SafeRedirectHandler(['https://api.example.invalid'])
        req = urllib.request.Request('https://api.example.invalid/submit', method='POST',
                                     headers={'Authorization': 'Bearer X'},
                                     data=b'{}')
        with self.assertRaises(Exception):
            h.redirect_request(req, None, 302, 'Found', {}, 'https://evil.invalid/pkg.zip')
        new = h.redirect_request(req, None, 302, 'Found', {},
                                 'https://api.example.invalid/pkg.zip')
        self.assertIn('Authorization', dict(new.header_items()))
        h2 = provider._SafeRedirectHandler(['https://api.example.invalid', 'https://cdn.example.invalid'])
        req2 = urllib.request.Request('https://api.example.invalid/x', method='GET',
                                      headers={'Authorization': 'Bearer X'})
        new2 = h2.redirect_request(req2, None, 302, 'Found', {}, 'https://cdn.example.invalid/pkg')
        self.assertNotIn('Authorization', dict(new2.header_items()))

    def test_task_id_mismatch_and_package_result_manifest_mismatch(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            source_hash = __import__('core').digest(src)

            def bad_status(url, method='GET', headers=None, data=None, timeout=30):
                if url.endswith('/submit'):
                    return 200, json.dumps({'task_id': 't1'}).encode()
                return 200, json.dumps({'status': 'done', 'task_id': 'OTHER',
                                        'package_url': 'https://api.example.invalid/pkg.zip'}).encode()

            cfg['conversion'] = self._cfg()
            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy(), transport=bad_status)
            self.assertEqual(ctx.exception.code, 'CONVERSION_VENDOR_TASK_MISMATCH')

            package, _ = build_package(root, 'bad_manifest',
                                       manifest={'job_id': 'another-job',
                                                 'source_hash': source_hash,
                                                 'task_id': 't1'})
            blob = zip_package(package)

            def manifest_transport(url, method='GET', headers=None, data=None, timeout=30):
                if url.endswith('/submit'):
                    return 200, json.dumps({'task_id': 't1', 'job_id': uid}).encode()
                if 'status' in url:
                    return 200, json.dumps({'status': 'done', 'task_id': 't1', 'job_id': uid,
                                            'source_hash': source_hash,
                                            'package_url': 'https://api.example.invalid/pkg.zip'}).encode()
                return 200, blob

            with self.assertRaises(provider.ProviderPending) as ctx:
                provider.ensure_original(arc, uid, src, cfg=cfg, jy=fake_jy(),
                                         transport=manifest_transport)
            self.assertEqual(ctx.exception.code, 'CONVERSION_RESULT_MISMATCH')


class JianyingGate(unittest.TestCase):
    def test_worker_stops_immediately_when_incompatible(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(request_id=f'{uid}-1'))
            put(job / '剪映验证.json', dict(status=jv.INCOMPATIBLE, reason='字体无法加载'))
            status, msg = worker.process(arc, job, None, jy=fake_jy(), measure_fn=fake_measure)
            self.assertEqual(status, '剪映不兼容', msg)
            self.assertIn('JIANYING_INCOMPATIBLE', msg)
            self.assertFalse((job / '待审核快照.json').exists())
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])
            self.assertEqual(arc.db.execute('select count(*) from vf_snapshot').fetchone()[0], 0)
            conv = read(job / '转换状态.json')
            self.assertEqual(conv['code'], 'JIANYING_INCOMPATIBLE')
            self.assertEqual(conv['status'], 'INCOMPATIBLE')

    def test_verification_evidence_must_match_current_project_version(self):
        with temp_root() as root:
            job = root / 'job'
            job.mkdir()
            (job / '验证截图.txt').write_text('synthetic evidence', encoding='utf-8')
            put(job / '剪映验证.json', dict(
                project_name='VF_old', jianying_version='11.8.0.14742', opened=True,
                edited_title=True, edited_body=True, hidden_text_clean=True, reopened=True,
                media_ok=True, evidence_path='验证截图.txt',
                manifest_sha256='abc123'))
            self.assertEqual(jv.check(job)['status'], jv.VERIFIED)
            self.assertEqual(jv.check(job, expected=dict(project_name='VF_new'))['status'], jv.PENDING)
            self.assertEqual(jv.check(job, expected=dict(manifest_sha256='different'))['status'], jv.PENDING)
            self.assertEqual(jv.check(job, expected=dict(project_name='VF_old',
                                                         manifest_sha256='abc123'))['status'], jv.VERIFIED)

    def test_pending_verification_still_allows_original_for_review(self):
        with temp_root() as root:
            arc, cfg = make_archive(root)
            self.addCleanup(arc.db.close)
            uid, job, src = ingest(arc)
            put(job / 'scene.json', sample_scene())
            put(job / '文案.json', sample_copy(request_id=f'{uid}-1'))
            status, msg = worker.process(arc, job, None, jy=fake_jy(), measure_fn=fake_measure)
            self.assertEqual(status, '待审核', msg)
            self.assertEqual(read(job / '转换状态.json')['jianying_verification']['status'],
                             jv.PENDING)
            self.assertEqual(list(Path(cfg['drafts']).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
