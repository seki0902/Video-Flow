import json
import unittest
from pathlib import Path
from unittest.mock import patch

import core
from core import Archive, read
from _test_support import temp_root


class DownloadWatch(unittest.TestCase):
    def _env(self, root, cloud=False):
        downloads = root / 'Downloads'
        downloads.mkdir(parents=True)
        cfg = dict(root=str(root / 'library'), inbox=str(root / 'inbox'), settle=0,
                   drafts=str(root / 'jy'), cloud=cloud, provider='本地文案',
                   conversion=dict(mode='自动'),
                   watch_downloads={'path': str(downloads), 'scope': 'jobs'})
        for d in (cfg['root'], cfg['inbox'], cfg['drafts']):
            Path(d).mkdir(parents=True, exist_ok=True)
        return cfg, downloads

    def test_settings_decoupled_from_feishu(self):
        with temp_root() as root:
            downloads = root / 'Downloads'
            downloads.mkdir()
            config = dict(root=str(root / 'lib'), inbox=str(root / 'drop'), drafts='', cloud=False)
            put = lambda p, o: (Path(p).parent.mkdir(parents=True, exist_ok=True),
                                Path(p).write_text(json.dumps(o, ensure_ascii=False), encoding='utf-8'))
            put(root / 'config.json', config)
            put(root / 'downloads.json', dict(path=str(downloads), scope='all',
                                              app='old-app', base='old-base'))
            with patch.object(core, 'PROFILE', root), patch.object(core, 'CONFIG', root / 'config.json'), \
                    patch.object(core, 'DOWNLOADS', root / 'downloads.json'):
                cfg = core.settings()
            self.assertIn('watch_downloads', cfg)
            self.assertEqual(cfg['watch_downloads']['path'], str(downloads))
            self.assertFalse(cfg['cloud'])
            # Invalid relative path is not trusted by settings or Archive.
            put(root / 'downloads.json', dict(path='relative', scope='all'))
            with patch.object(core, 'PROFILE', root), patch.object(core, 'CONFIG', root / 'config.json'), \
                    patch.object(core, 'DOWNLOADS', root / 'downloads.json'):
                self.assertNotIn('watch_downloads', core.settings())

    def test_auto_import_partial_suffix_and_sidecars(self):
        with temp_root() as root:
            cfg, downloads = self._env(root)
            arc = Archive(cfg)
            self.addCleanup(arc.db.close)
            p = downloads / '宁波招聘会 #留学生.MP4'
            p.write_bytes(b'fake-video-bytes')
            p.with_suffix('.txt').write_text('不随下载导入', encoding='utf-8')
            p.with_suffix('.文案.json').write_text('{}', encoding='utf-8')
            lock = Path(str(p) + '.partial')
            lock.touch()
            arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 0)
            lock.unlink()
            arc.scan()
            self.assertEqual(len(arc.rows()), 0)  # first stable check establishes pending
            arc.scan()
            rows = arc.rows()
            self.assertEqual(len(rows), 1)
            self.assertTrue(p.exists())
            record = arc.root / rows[0][1]
            meta = read(record / 'record.json')
            self.assertEqual(meta.get('evidence', ''), '')
            self.assertFalse((record / '输入.文案.json').exists())
            # Same content from inbox is deduplicated.
            (arc.inbox / 'copy.mp4').write_bytes(p.read_bytes())
            (downloads / '另一份招聘会.mp4').write_bytes(p.read_bytes())
            arc.scan(); arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 1)

    def test_scope_filter_and_all_temp_suffixes(self):
        with temp_root() as root:
            cfg, downloads = self._env(root)
            arc = Archive(cfg)
            self.addCleanup(arc.db.close)
            (downloads / '家庭视频.mp4').write_bytes(b'private')
            (downloads / '~校招.mp4').write_bytes(b'partial-hidden')
            for suffix in ('.partial', '.part', '.tmp', '.crdownload', '.downloading'):
                (downloads / ('海外招聘.mp4' + suffix)).write_bytes(b'partial')
            arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 0)
            (downloads / '留学求职.webm').write_bytes(b'2')
            arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 1)
            cfg['watch_downloads']['scope'] = 'all'
            arc2 = Archive(cfg)
            self.addCleanup(arc2.db.close)
            (downloads / '家庭视频.mp4').write_bytes(b'private2')
            arc2.scan(); arc2.scan()
            names = [arc2.db.execute('select id from assets').fetchone()]
            self.assertEqual(len(arc2.rows()), 2)

    def test_directory_boundaries(self):
        with temp_root() as root:
            cfg, downloads = self._env(root)
            # Inbox containing library is rejected.
            cfg['inbox'] = str(root)
            with self.assertRaises(ValueError):
                Archive(cfg)
            # Downloads folder inside library is ignored (not scanned untrusted).
            cfg2, d2 = self._env(root / 'second')
            cfg2['watch_downloads']['path'] = cfg2['root']
            arc = Archive(cfg2)
            self.addCleanup(arc.db.close)
            self.assertIsNone(arc.downloads)

    def test_first_watch_skips_history_and_picks_only_new_download(self):
        with temp_root() as root:
            cfg, downloads = self._env(root)
            (downloads / '历史招聘视频.mp4').write_bytes(b'old-history')
            arc = Archive(cfg)
            self.addCleanup(arc.db.close)
            arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 0)
            (downloads / '新下载留学招聘.mp4').write_bytes(b'new-download')
            arc.scan(); arc.scan()
            rows = arc.rows()
            self.assertEqual(len(rows), 1)
            meta = read(arc.root / rows[0][1] / 'record.json')
            self.assertEqual(meta['filename'], '新下载留学招聘.mp4')
            # A restart still ignores the historical file and keeps the new one.
            other = Archive(cfg)
            self.addCleanup(other.db.close)
            other.scan(); other.scan(); other.scan()
            self.assertEqual(len(other.rows()), 1)

    def test_restart_and_missing_folder(self):
        with temp_root() as root:
            cfg, downloads = self._env(root)
            downloads.rmdir()
            arc = Archive(cfg)
            self.addCleanup(arc.db.close)
            (arc.inbox / '投片.mp4').write_bytes(b'1')
            with self.assertLogs(level='ERROR'):
                arc.scan(); arc.scan()
            self.assertEqual(len(arc.rows()), 1)
            downloads.mkdir()
            (downloads / '留学求职.webm').write_bytes(b'2')
            other = Archive(cfg)
            self.addCleanup(other.db.close)
            other.scan(); other.scan()
            self.assertEqual(len(other.rows()), 2)


if __name__ == '__main__':
    unittest.main()
