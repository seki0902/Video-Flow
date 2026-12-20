import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import review
import review_share
import review_speech
import review_text

class Speech(unittest.TestCase):
    def setUp(self):
        self.report=dict(checks=[],findings=[],metrics={'音频峰值':'-9.0 dBFS'},frames=[])
        self.sentence=dict(start=1.0,end=3.2,text='本周暂停报名。')

    def test_time_aware_claim(self):
        review_speech.compare(self.report,[self.sentence],'下周开放报名。','本周开放报名。')
        self.assertEqual([e['code'] for e in self.report['findings']],['VOICE_CONFLICT'])
        self.assertEqual(self.report['findings'][0]['severity'],'建议复核')
        self.assertIn('1.00–3.20',self.report['findings'][0]['location'])

    def test_timing(self):
        self.report['frames']=[dict(time=9.0,start=7.0,end=10.0,ocr='本周暂停报名。')]
        review_speech.compare(self.report,[self.sentence],'','')
        self.assertEqual([f['code'] for f in self.report['findings']],['VOICE_TIMING'])

    def test_aligned(self):
        self.report['frames']=[dict(time=2.,start=0.,end=4.,ocr='本周暂停报名。')]
        review_speech.compare(self.report,[self.sentence],'','')
        self.assertEqual(self.report['findings'],[])
        self.assertEqual(self.report['checks'][-1]['status'],'已检查')

    def test_no_model_and_silence(self):
        with patch.object(review_speech,'transcribe',side_effect=FileNotFoundError) as run:
            review_speech.inspect(self.report,'fake','','')
            self.assertEqual(self.report['checks'][-1]['status'],'未核验')
            self.report['metrics']['音频峰值']='-82.0 dBFS'
            review_speech.inspect(self.report,'fake','','')
            run.assert_called_once()

    def test_pagination_only(self):
        review_text.audit_text(self.report,[('第一页','Uoffer 01/01'),('正文','Uoffer 今年录用 25 人')],light=False,ocr=True)
        self.assertTrue(self.report['findings'])
        self.assertTrue(all(f['location']=='正文' for f in self.report['findings']))

class VisualReview(unittest.TestCase):
    def test_gemini_manual_confirm(self):
        with tempfile.TemporaryDirectory() as tmp,patch('review_cloud.urllib.request.build_opener') as build:
            self.enterContext(patch('conversations.ROOT',Path(tmp)))
            image=Path(tmp)/'test.png'
            Image.new('RGB',(140,220),'navy').save(image)
            folder=review.standalone(image,output=tmp,light=False,ocr=False)
            prompt,p,_=review_share.export(folder,'gemini')
            snap=p.read_bytes()
            args=dict(key='not-a-real-key',model='gemini-test')
            with self.assertRaises(PermissionError):review_share.gemini_api(folder,prompt,snap,**args)
            with self.assertRaises(ValueError):review_share.gemini_api(folder,prompt,b'wrong',confirmed=True,**args)
            build.assert_not_called()
            resp=dict(id=review_share.load(folder)['id'],provider='gemini',findings=[dict(
                location='图1',message='模拟建议',suggestion='模拟复核')])
            message={'candidates':[{'content':{'parts':[{'text':json.dumps(resp)}]}}]}
            op=build.return_value.open
            op.return_value=io.BytesIO(json.dumps(message).encode())
            review_share.gemini_api(folder,prompt,snap,confirmed=True,**args)
            op.assert_called_once()
            req=op.call_args.args[0]
            self.assertEqual(len(json.loads(req.data)['contents'][0]['parts']),2)
            self.assertNotIn(args['key'].encode(),req.data)
            for path in folder.rglob('*'):
                if path.is_file():self.assertNotIn(args['key'].encode(),path.read_bytes())
            report=review_share.load(folder)
            self.assertTrue(any(f['code']=='EXT_gemini' for f in report['findings']))
            self.assertTrue(any(c['name']=='视觉复审' and c['status']=='未核验' for c in report['checks']))
