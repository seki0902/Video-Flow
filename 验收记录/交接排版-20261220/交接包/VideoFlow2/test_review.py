import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import review,review_media,review_sources,review_share,review_text,worker
from core import put,read,Archive
from test_flow import MockBase
from feishu import TASK

class Checks(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)

    def text(self,s='3条申请建议\n本周开放报名\n准备材料',proof='本周暂停报名。',**kw):
        f=self.root/'投递.txt'
        f.write_text(s,encoding='utf8')
        out=review.standalone(f,proof=proof,light=False,output=self.root,**kw)
        return out,review_share.load(out)

    def test_conflict(self):
        _,r=self.text()
        self.assertEqual(r['status'],'必须修改')
        self.assertTrue({'COUNT','CONFLICT'}<={x['code'] for x in r['findings']})
        for claim in ('下周开放报名','本周是否开放报名？','本周暂停报名','今天不保证录用'):
            _,r=self.text(claim)
            self.assertFalse(any(f['code'] in ('CONFLICT','CLAIM') for f in r['findings']))
        _,r=self.text('甲公司本周开放报名','乙公司本周暂停报名。')
        self.assertFalse(any(f['code']=='CONFLICT' for f in r['findings']))
        self.assertNotEqual(review_text.norm('3.5%'),review_text.norm('35%'))
        self.assertEqual(review_text.chinese_num('十十一'),0)

    def test_job_index_does_not_inflate_count(self):
        f=self.root/'招聘.json'
        cards=dict(panel='cards',lines=['甲|北京|人事','乙|杭州|运营','丙|深圳|广告'])
        sheet=dict(panel='sheet',heading='岗位速查',columns=['公司','地点','岗位','编号'],
                   lines=['甲|北京|人事|01','乙|杭州|运营|02','丙|深圳|广告|03'])
        for count,mismatch in [(3,False),(2,True),(6,True)]:
            put(f,dict(title=f'{count}个实习岗位',template_id='list',pages=[cards,sheet],
                       fact_check_passed=False,risk_notes=[]))
            r=review_share.load(review.standalone(f,light=False,output=self.root))
            self.assertEqual(any(x['code']=='COUNT' for x in r['findings']),mismatch)

    def test_missing_and_invalid(self):
        _,r=self.text('我需要需要先检查简厉',proof='')
        self.assertTrue(any(f['code']=='TYPO' for f in r['findings']))
        self.assertTrue(any(c['name']=='提供的事实依据' and c['status']=='未核验' for c in r['checks']))
        p=self.root/'bad.json'
        p.write_text('{"title":1}',encoding='utf8')
        self.assertEqual(review.review(p,self.root/'bad')['status'],'必须修改')
        (self.root/'投递.txt').write_text('需要更多信息',encoding='utf8')
        with patch('review_models.spell',side_effect=OSError):
            r=review.review(self.root/'投递.txt',self.root/'other')
        self.assertTrue(any(c['name']=='MacBERT 中文校对' and c['status']=='未核验' for c in r['checks']))

    def test_export_merge(self):
        out,r=self.text()
        prompt,path,target=review_share.export(out,'deepseek')
        self.assertIsNone(path)
        self.assertNotIn(str(self.root),prompt)
        self.assertIn(r['id'],prompt)
        msg=dict(location='标题',message='<script>bad()</script>',suggestion='人工复核',severity='必须修改')
        reply=dict(id=r['id'],provider='deepseek',findings=[msg])
        for invalid in [dict(reply,id='wrong'),dict(reply,findings=[{}]),dict(reply,provider='other')]:
            with self.assertRaises(ValueError):review_share.merge(out,invalid)
        self.assertEqual(r,review_share.load(out))
        for _ in range(2):
            fence=chr(96)*3
            merged=review_share.merge(out,fence+'json\n'+json.dumps(reply)+'\n'+fence)
        self.assertEqual(merged['status'],'必须修改')
        self.assertEqual([x['severity'] for x in merged['findings'] if x['code']=='EXT_deepseek'],['建议复核'])
        self.assertNotIn('<script>',(out/review.REPORT).read_text(encoding='utf8'))
        review_share.merge(out,dict(reply,findings=[]))
        self.assertEqual(review_share.load(out)['findings'],r['findings'])

    def test_manual_image(self):
        src=self.root/'人工调整.png'
        Image.new('RGB',(512,360),'navy').save(src)
        old=src.read_bytes()
        out=self.root/'报告'
        r=review.review(src,out,ocr=False)
        self.assertFalse(any(x['category']=='排版' for x in r['findings']))
        _,p,_=review_share.export(out,'gemini')
        with Image.open(p) as im:self.assertEqual(im.format,'JPEG')
        self.assertEqual(src.read_bytes(),old)
        self.assertTrue(any(c['name']=='视觉复审' and c['status']=='未核验' for c in r['checks']))

    def test_unavailable_source(self):
        for url in ('file:///etc/hosts','https://127.0.0.1/','https://a:b@example.org/'):
            with self.assertRaises(ValueError):review_sources.retrieve(url)
        with patch('review_sources.retrieve',side_effect=OSError):
            _,r=self.text(proof='',url='https://example.org/')
        self.assertTrue(any(c['name']=='公开来源' and c['status']=='未核验' for c in r['checks']))
        self.assertEqual(r['evidence'],'')

    def test_video(self):
        src=self.root/'black.mp4'
        proc=review_media.run(['-v','error','-f','lavfi','-i','color=c=black:s=192x256:d=1:r=25',
                        '-f','lavfi','-i','anullsrc=cl=mono:r=16000','-t','1','-c:v','libx264','-c:a','aac',str(src)])
        self.assertEqual(proc.returncode,0,proc.stderr)
        r=review.review(src,self.root/'black',ocr=False,light=False)
        self.assertTrue({'BLACK','AUDIO'}<={x['code'] for x in r['findings']},r)
        self.assertEqual(r['status'],'必须修改')

    def test_version_and_manual_approval(self):
        c=dict(root=str(self.root/'library'),inbox=str(self.root/'inbox'),provider='本地文案',drafts='')
        arc=Archive(c)
        self.addCleanup(arc.db.close)
        base=MockBase()
        job=arc.jobs/'test'
        put(job/'输入.json',{'任务编号':'test','事实依据':'本周暂停报名'})
        doc=read(Path('samples/list.json'))
        doc['title']='本周开放报名'
        put(job/'文案.json',doc)
        def preview(doc,dest,assets):
            p=dest/'预览.mp4'
            p.write_bytes(b'test')
            return p
        with patch('worker.layout.render',side_effect=preview) as make,patch('review_media.inspect',return_value=[]):
            run=lambda:worker.process(arc,job,base)[0]
            self.assertEqual(run(),'需修改')
            fields=base.data[TASK]['test']['fields']
            fields['人工审查']='通过'
            self.assertEqual(run(),'需修改')
            self.assertEqual(make.call_count,1)
            doc['title']='本周暂停报名'
            put(job/'文案.json',doc)
            self.assertEqual(run(),'待人工审查')
            fields['人工审查']='通过'
            self.assertEqual(run(),'已完成')
            doc['title']='今天准备材料'
            put(job/'文案.json',doc)
            with patch.object(base,'patch',side_effect=OSError):
                with self.assertRaises(OSError):run()
            self.assertEqual(run(),'待人工审查')
            self.assertEqual(fields['人工审查'],'')
            self.assertFalse(list(arc.templates.iterdir()))
