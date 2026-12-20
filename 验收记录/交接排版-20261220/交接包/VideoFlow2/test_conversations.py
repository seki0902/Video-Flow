import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import conversations as history
import review,review_share

class History(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(history,'ROOT',self.root))

    def test_escapes_and_preserves_repeated_turns(self):
        for i in range(2):
            history.remember('DeepSeek','Harness','deepseek-flash','<script>run()</script>','答复'+str(i))
        page=history.refresh().read_text(encoding='utf8')
        self.assertNotIn('<script>',page)
        self.assertLess(page.index('答复1'),page.index('答复0'))
        self.assertEqual(len(list((self.root/history.FOLDER).glob('*.json'))),2)

    def test_desktop_only_after_import(self):
        p=self.root/'source.txt'
        p.write_text('虚构审查材料',encoding='utf8')
        folder=review.standalone(p,output=self.root,light=False)
        prompt,_,_=review_share.export(folder,'gemini')
        self.assertFalse((self.root/history.FOLDER).exists())
        data={'id':review_share.load(folder)['id'],'provider':'gemini','findings':[]}
        with self.assertRaises(ValueError):
            review_share.merge(folder,dict(data,id='invalid'),manual=True)
        self.assertFalse((self.root/history.FOLDER).exists())
        review_share.merge(folder,json.dumps(data),manual=True)
        file=next((self.root/history.FOLDER).glob('*.json'))
        item=json.loads(file.read_text(encoding='utf8'))
        self.assertEqual(item['channel'],'手动导入')
        self.assertEqual(item['prompt'],prompt)
        self.assertEqual(item['reply'],json.dumps(data))
        self.assertIn('以桌面版为准',item['source'])
