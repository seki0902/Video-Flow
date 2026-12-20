import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image,ImageDraw
import replica
import replica_vision as vision
import layout,masters
from core import Archive,statkey,put,read,digest
from editor import parse

def slot(x,y,text):
    return dict(rect=[x,y,x+112,y+34],text=text,n=34,font='msyh.ttc',ink='#212733',at=.4,
                paper='#fafafa',highlight=None)

class Replicas(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.blank=Image.new('RGB',(720,1280),'#fafafa')
    def test_nonstandard_grid(self):
        slots=[slot(60,100,'标题')]+[slot(x,y,'内容') for y in (350,500,650) for x in (80,288,530)]
        self.assertEqual(replica.classify(slots,self.blank.size),'table')
        spec=dict(slots=slots)
        doc=dict(title='校对',pages=[dict(headers=['甲','乙','丙'],lines=['新|词|稿','行|为|列'])])
        values=replica.values_for(spec,doc,0)
        self.assertEqual(values,['校对','甲','乙','丙','新','词','稿','行','为','列'])
        doc['pages'][0]['lines'].append('太|多|行')
        with self.assertRaises(ValueError):replica.values_for(spec,doc,0)
    def test_cut_and_reveal(self):
        frames=np.zeros((50,288,216),np.uint8)
        frames[5:,30:65]=180
        frames[24:]=88
        self.assertIn(24,[a for a,_ in vision.windows(frames)])
        self.assertEqual(vision.appearance(frames,0,18,(0,30,180,65),(216,288)),.625)
        self.assertTrue(vision.continued([(0,'主题')],[(0,'主题'),(1,'新行')]))
        self.assertFalse(vision.continued([(0,'第一页')],[(0,'第二页')]))
    def test_overflow_and_blank(self):
        a=slot(300,500,'原字');replica.classify([a],self.blank.size)
        spec={'slots':[a]}
        with self.assertRaises(ValueError):
            replica.draw_page(spec,self.blank,['太长'*130],3)
        with self.assertRaises(ValueError):replica.draw_page(spec,self.blank,[''],3)
    def test_geometry_changed_copy(self):
        cards=[slot(140,206,'标题'),slot(165,525,'第一行'),slot(165,735,'第二行')]
        kind=replica.classify(cards,self.blank.size)
        plan=dict(slots=cards,seconds=3,accent=None,bg='plate.png')
        put(self.base/'复刻.json',dict(pages=[plan]))
        self.blank.save(self.base/'plate.png')
        doc=dict(template_id=kind,title='新标题',pages=[dict(lines=['改成这些','话语']),dict(heading='第2页',lines=['再次替换'])])
        p,q=list(layout.compose(doc,self.base))
        self.assertEqual(p.base.size,self.blank.size)
        self.assertEqual([v['text'] for v in p.layers],['新标题','改成这些','话语'])
        self.assertEqual([v['text'] for v in q.layers],['第2页','再次替换'])
        self.assertEqual(p.duration,3)
    def test_opt_in_integrity_and_race(self):
        arc=Archive(dict(root=str(self.base/'lib'),inbox=str(self.base/'in'),drafts='',settle=0))
        self.addCleanup(arc.db.close)
        p=arc.inbox/'test.mp4';p.write_bytes(b'synthetic')
        arc.archive(p,statkey(p))
        uid=arc.db.execute('select id from assets').fetchone()[0]
        bank=masters.directory(arc,uid)
        self.assertFalse(bank.exists())
        cards=[slot(120,186,'标题'),slot(165,525,'原文')]
        kind=replica.classify(cards,self.blank.size)
        file=self.base/'底图-01.png'
        self.blank.save(file)
        page=dict(bg=file.name,sha256=digest(file),slots=cards,start=0,still=1,seconds=3)
        plan=dict(version=replica.VERSION,kind=kind,pages=[page])
        key=replica.key_for(plan)
        root=bank/'复刻'/key
        put(root/replica.MANIFEST,plan)
        (root/file.name).write_bytes(file.read_bytes())
        masters.save(arc,uid,'候选',kind,replica_key=key,expected_rev=0)
        with self.assertRaises(ValueError):masters.assign(arc,uid,'M'+uid)
        masters.save(arc,uid,'可复用')
        choice=masters.assign(arc,uid,'M'+uid)
        self.assertEqual(choice['recipe']['replica'],key)
        with self.assertRaises(ValueError):masters.save(arc,uid,'候选',kind,replica_key=key,expected_rev=1)
        replica.install(bank,key,self.base)
        (root/file.name).write_bytes(b'changed')
        with self.assertRaises(ValueError):replica.install(bank,key,self.base)
        masters.save(arc,uid,'返工中',note='调整标题')
        with self.assertRaises(ValueError):masters.available(arc,choice)
    def test_empty_input_rejected(self):
        empty=np.zeros((64,64,3),np.uint8)
        with self.assertRaises(ValueError):vision.extract(empty,[],None,0,0)
    def test_rebuild_custom_source_without_old_copy(self):
        font=vision.face('msyhbd.ttc',40)
        im=Image.new('RGB',(720,1280),(247,244,238))
        draw=ImageDraw.Draw(im)
        draw.rectangle((0,0,720,340),fill='#204652')
        boxes=[]
        for y,text,ink in [(144,'原来的主题','white'),(496,'参考第一行','#243556'),(811,'参考第二行','#243556')]:
            draw.text((115,y),text,font=font,fill=ink,anchor='lt')
            l,t,r,b=draw.textbbox((115,y),text,font=font,anchor='lt')
            boxes.append((l-3,t-3,r-l+6,b-t+6,text))
        page=dict(frame=np.asarray(im),boxes=boxes,start=0,still=5,end=3.)
        preview=np.zeros((12,288,216),np.uint8)
        bank=self.base/'templates'
        with patch.object(vision,'analyse',return_value=(preview,[page])),patch.object(vision.split,'detect',return_value=[]):
            key,plan=replica.extract(Path('dummy.mp4'),bank)
        folder,_=replica.package(bank,key)
        self.assertTrue((folder/'核对.html').exists())
        doc=parse((folder/'填稿样例.json').read_text(encoding='utf8'))
        self.assertNotIn('原来的主题',json.dumps(plan,ensure_ascii=False))
        dest=self.base/'assets'
        dest.mkdir()
        replica.install(bank,key,dest)
        result=next(layout.compose(doc,dest))
        self.assertTrue(all('参考' not in layer['text'] for layer in result.layers))
        self.assertEqual(len(result.layers),3)
        self.assertEqual(len(result.base.crop((110,138,329,200)).getcolors()),1)
        self.assertTrue(replica.preview(doc,folder,self.base/'preview').is_file())
