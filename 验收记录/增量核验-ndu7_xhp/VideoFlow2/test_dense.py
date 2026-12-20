import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
import numpy as np

import dense_layout as dl
import dense_vision as dv
import editor,layout,replica,review_text
from core import read

def cards():
    return dict(mode='cards',rows=3,cols=2,
        rects=[[x,y,x+324,y+215] for y in (186,426,666) for x in (24,370)],
        paper='#f9fedb',body='#151801',heading='#074491',red='#d32120',orange='#cc7020',
        title=[(42,86),(103,145)],footer=940,wave=True,source=[720,960],seconds=2.,
        offsets=[],gap=0.,start=0.,still=.8,cues=[dict(index=0,at=0,until=60)],
        caption_y=.68,caption_size=.033)

def sheet():
    return dict(mode='sheet',source=[720,960],xs=[16,108,183,293,383,450,512,646,704],
        bars=[35,58],pitch=15.5,count=58,title_bg='#fee49a',header_bg='#fef1ce',side='#000000',
        start=2.,still=3.,seconds=3.,offsets=[.7,.3,.1],gap=.10,cues=[],caption_y=0,caption_size=0)

class DenseVideo(unittest.TestCase):
    def test_identify_card_geometry(self):
        s=cards();im=dl.plate(s,(720,960));d=ImageDraw.Draw(im)
        for a,b in s['title']:d.rectangle((171,a,549,b),fill='#063681')
        for x,y,r,b in s['rects']:
            d.rectangle((x+13,y+22,r-30,y+39),fill='#cb2613')
            for v in range(y+54,b-10,28):d.rectangle((x+12,v,r-16,v+6),fill='#0a1224')
        kind=dv.identify(np.array(im))
        self.assertEqual((kind['mode'],kind['rows'],kind['cols']),('cards',3,2))
        self.assertIsNone(dv.identify(np.full((960,720,3),255,np.uint8)))
    def test_sheet_measurement(self):
        s=sheet();im=dl.plate(s,(720,960));d=ImageDraw.Draw(im)
        for j in range(58):
            for x in s['xs'][:-1]:
                y=round(62+15.5*j)
                d.rectangle((x+5,y,x+22,y+7),fill='black')
        got=dv.sheet(np.array(im))
        self.assertEqual(len(got['xs']),9)
        self.assertAlmostEqual(got['pitch'],15.5,delta=.12)
        self.assertEqual(got['count'],58)
    def test_variable_data(self):
        doc=dl.example(dict(pages=[cards(),sheet()],caption_count=1))
        parse=lambda d:editor.parse(json.dumps(d))
        parse(doc)
        doc['pages'][1]['lines'][40]='少|列'
        with self.assertRaises(ValueError):parse(doc)
        with self.assertRaises(ValueError):parse(dict(doc,pages=[dict(lines=['过多']*7)]))
    def test_wrap(self):
        body='面试前准备好自己的材料，演练常见场景。'
        lines=dl.card_wrap(body,layout.font(25),132)
        self.assertEqual(''.join(lines),body)
        self.assertTrue(all(x[0] not in '，。' for x in lines))
        self.assertTrue(all(layout.font(25).getlength(x)<=132 for x in lines))
    def test_rebuild_and_draft_plate(self):
        doc=dl.example(dict(pages=[cards(),sheet()],caption_count=1))
        for spec,entry,role,count in zip([cards(),sheet()],doc['pages'],['card_title','sheet_cell'],[6,464]):
            p=dl.DensePage(dl.plate(spec,(1080,1440)),spec,entry,entry.get('heading') or doc['title'],doc['captions'])
            self.assertEqual(sum(s['role']==role for s in p.layers),count)
            self.assertEqual(p.draft_plate().size,(1080,1440))
            if role=='sheet_cell':
                entry['lines']+=entry['lines'][:1]
                with self.assertRaises(ValueError):dl.sheet(p,entry,spec,entry['heading'],1.5)
    def test_timing(self):
        from io import BytesIO
        page=object.__new__(dl.DensePage)
        layout.Page.__init__(page,'dense',Image.new('RGB',(100,40),'blue'))
        page.captions=[];page.duration=5/30
        page.spec={'offsets':[.8,.5,.25],'gap':.10}
        buf=BytesIO()
        _,n,_=dl.write_video(buf,page,Image.new('RGB',page.base.size,'red'))
        frames=np.frombuffer(buf.getvalue(),np.uint8).reshape(n,40,100,3)
        self.assertTrue((frames[0,10,40]==[255,0,0]).all())
        self.assertTrue((frames[0,10,72]==0).all())
        self.assertTrue((frames[-1,10,40]==[0,0,255]).all())
    def test_independent_swipe_band(self):
        from io import BytesIO
        offsets=[.8,.7,.6,.5,.4,.3]
        frames=[]
        for dx in offsets:
            img=np.full((80,100),255,np.uint8)
            x=round(dx*110)
            img[:,x-10:x]=0
            frames.append(img)
        self.assertEqual(dv.swipe_mask(frames,0,offsets),.1)
        self.assertEqual(dv.swipe_mask([np.zeros_like(f) for f in frames],0,offsets),0.)
        page=object.__new__(dl.DensePage)
        layout.Page.__init__(page,'dense',Image.new('RGB',(100,80),'blue'))
        page.captions=[];page.duration=7/30
        page.spec=dict(offsets=offsets,gap=.1,swipe_mask=True)
        stream=BytesIO()
        dl.write_video(stream,page,Image.new('RGB',page.base.size,'red'))
        pixels=np.frombuffer(stream.getvalue(),np.uint8).reshape(7,80,100,3)
        for i,expected in enumerate(frames):
            self.assertTrue(np.array_equal(pixels[i].max(axis=2),expected))

    def test_worksheet_blocked_cells_and_links(self):
        import dense_reader
        data={'items':[dict(key=[0,'heading',0],text='线索表')]}
        for i,row in enumerate([['甲','乙','丙','丁'],['公司','错读','https://example.test/broken','地区']]):
            for j,cell in enumerate(row):
                data['items'].append(dict(key=[0,'cell',i,j,i==1 and j==1],text=cell))
        plan=dict(pages=[dict(mode='sheet',count=1,xs=list(range(5)))],caption_count=0)
        doc=dense_reader.assemble(plan,data)
        editor.parse(json.dumps(doc))
        self.assertIn('原片遮挡',doc['pages'][0]['lines'][0])
        self.assertNotIn('example.test',doc['pages'][0]['lines'][0])

    def test_ordinal_numbers_keep_claims(self):
        doc=dict(title='记录',template_id='list',pages=[dict(panel='sheet',columns=['编号','计划日','截止日','金额'],
                 lines=['记录 03|第12天|2027年|900元'])],fact_check_passed=True,risk_notes=[])
        r=dict(checks=[],metrics={},findings=[])
        review_text.audit_text(r,list(review_text.parts(doc)),doc=doc,light=False)
        msgs=[x['message'] for x in r['findings'] if x['code']=='ENTITY']
        self.assertIn('数字待核对 900元',msgs)
        self.assertIn('数字待核对 2027年',msgs)
        self.assertNotIn('数字待核对 12',msgs)
        self.assertNotIn('数字待核对 03',msgs)
