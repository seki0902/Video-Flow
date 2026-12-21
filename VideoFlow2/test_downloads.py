import shutil
import tempfile
import unittest
from pathlib import Path

from core import Archive, read, statkey


class DownloadWatch(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        folder = Path(td.name)
        self.downloads = folder/'Downloads'
        self.downloads.mkdir()
        self.cfg = dict(root=str(folder/'library'), inbox=str(folder/'inbox'), settle=0,
                        watch_downloads={'path':str(self.downloads), 'scope':'jobs'})
        self.arc = Archive(self.cfg)
        self.addCleanup(self.arc.db.close)

    def scan(self):
        self.arc.scan()
        self.arc.scan()

    def test_auto_import(self):
        p = self.downloads/'宁波招聘会 #留学生.MP4'
        shutil.copyfile('试跑视频.mp4', p)
        p.with_suffix('.txt').write_text('不随下载导入',encoding='utf8')
        p.with_suffix('.文案.json').write_text('{}')
        lock = Path(str(p)+'.part')
        lock.touch()
        self.scan()
        self.assertEqual(len(self.arc.rows()),0)
        lock.unlink()
        self.arc.scan()
        self.assertEqual(len(self.arc.rows()),0)
        self.arc.scan()
        self.assertTrue(p.exists())
        record = self.arc.root/self.arc.rows()[0][1]
        self.assertEqual(read(record/'record.json').get('evidence',''),'')
        self.assertFalse((record/'输入.文案.json').exists())
        shutil.copyfile(p,self.arc.inbox/'copy.mp4')
        shutil.copyfile(p,self.downloads/'求职.mov')
        self.scan()
        self.assertEqual(len(self.arc.rows()),1)

    def test_baseline_filtered_and_unrelated(self):
        old = self.downloads/'历史春招.mp4'
        old.write_bytes(b'old')
        with self.arc.db:
            self.arc.db.execute('insert into seen values(?,?)',(str(old),statkey(old)))
        (self.downloads/'家庭视频.mp4').write_bytes(b'private')
        (self.downloads/'~校招.mp4').write_bytes(b'partial')
        (self.downloads/'海外招聘.mp4.crdownload').write_bytes(b'partial')
        (self.arc.inbox/'手动投片.mp4').write_bytes(b'manual')
        self.scan()
        self.assertEqual(len(self.arc.rows()),1)
        self.cfg['watch_downloads']['scope']='all'
        self.scan()
        self.assertEqual(len(self.arc.rows()),2)
        old.write_bytes(b'changed')
        self.scan()
        self.assertEqual(len(self.arc.rows()),3)

    def test_restart_and_missing_folder(self):
        self.downloads.rmdir()
        (self.arc.inbox/'投片.mp4').write_bytes(b'1')
        with self.assertLogs(level='ERROR'):
            self.scan()
        self.downloads.mkdir()
        (self.downloads/'留学求职.webm').write_bytes(b'2')
        other=Archive(self.cfg)
        self.addCleanup(other.db.close)
        other.scan()
        other.scan()
        self.assertEqual(len(other.rows()),2)
        self.scan()
        self.assertEqual(len(self.arc.rows()),2)
