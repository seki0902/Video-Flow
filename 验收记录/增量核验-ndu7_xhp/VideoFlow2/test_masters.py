import tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from core import Archive,read,put,statkey
from test_flow import MockBase
from worker import prepare,process
from feishu import TASK,Base,BANK,NAMES,EXTRA
import masters as m

class Selection(unittest.TestCase):
    def setUp(self):
        d=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg=dict(root=str(d/'lib'),inbox=str(d/'in'),settle=0,drafts='',provider='本地文案')
        self.arc=Archive(self.cfg)
        self.addCleanup(lambda:self.arc.db.close())
        self.jobs=[]
        for key in 'ABC':
            p=self.arc.inbox/(key+'.mp4')
            p.write_bytes(key.encode())
            shutil.copyfile('samples/list.json',p.with_suffix('.文案.json'))
            self.arc.archive(p,statkey(p))
            uid,rel=self.arc.db.execute('select id,rel from assets order by rowid desc limit 1').fetchone()
            self.jobs.append(prepare(self.arc,uid,rel))
        self.a,self.b,self.c=[j.name for j in self.jobs]
        self.builds=[]
    def make(self,a,j,doc,v,notes):
        self.builds.append((j.name,doc,v))
        p=j/(v+'.mp4');p.touch()
        return {'预览位置':str(p),'使用模板':doc['template_id'],'问题':''}
    def runjobs(self):
        for j in self.jobs:self.assertEqual(process(self.arc,j,None,self.make)[0],'待人工审查')
    def test_only_second_and_restart(self):
        self.runjobs()
        for _ in range(2):m.save(self.arc,self.b,'候选')
        self.arc.db.close();self.arc=Archive(self.cfg)
        self.runjobs()
        self.assertEqual(len(self.builds),3)
        self.assertEqual([(v['uid'],v['rev']) for v in m.records(self.arc)],[(self.b,1)])
        with self.assertRaises(ValueError):m.assign(self.arc,self.a,'M'+self.b)
        m.save(self.arc,self.b,'可复用','steps',seconds=9)
        m.assign(self.arc,self.a,'M'+self.b)
        self.runjobs()
        self.assertEqual(len(self.builds),4)
        self.assertEqual(self.builds[-1][1]['template_id'],'steps')
        self.assertEqual(self.builds[-1][1]['pages'][0]['seconds'],9)
        m.save(self.arc,self.b,'返工中',note='换成清单，慢一点')
        self.runjobs()
        self.assertEqual(len(self.builds),4)
        with self.assertRaises(ValueError):m.assign(self.arc,self.a,'M'+self.b)
        doc=read(self.jobs[0]/'文案.json')
        doc['title']='换稿测试'
        put(self.jobs[0]/'文案.json',doc)
        self.assertEqual(process(self.arc,self.jobs[0],None,self.make)[0],'待确认版式')
        m.save(self.arc,self.b,'可复用','list',seconds=10)
        m.assign(self.arc,self.a,'M'+self.b)
        self.runjobs()
        self.assertEqual(len(self.builds),5)
        self.assertEqual(self.builds[-1][1]['pages'][0]['seconds'],10)
        self.assertTrue((self.jobs[0]/(self.builds[3][2]+'.mp4')).is_file())
        self.assertFalse(m.choice(self.jobs[2]))
    def test_disabled_then_builtin(self):
        m.save(self.arc,self.b,'候选')
        m.save(self.arc,self.b,'可复用')
        m.save(self.arc,self.b,'停用')
        with self.assertRaises(ValueError):m.assign(self.arc,self.a,'M'+self.b)
        m.assign(self.arc,self.a,'编号清单')
        self.runjobs()
        self.assertTrue(Path(m.get(self.arc,self.b)['original']).is_file())
        self.assertEqual(m.choice(self.jobs[0])['pick'],'list')
    def test_keep_table(self):
        m.assign(self.arc,self.c,'table')
        self.assertEqual(process(self.arc,self.jobs[2],None,self.make)[0],'待确认版式')
        self.assertFalse(self.builds)
    def test_proposal_is_pending(self):
        m.save(self.arc,self.b,'候选','steps')
        item=m.save(self.arc,self.b,'返工中',note='改成清单，每页8秒')
        self.assertEqual(item['proposal'],dict(kind='list',seconds=8))
        self.assertEqual(item['recipe']['kind'],'steps')
        self.assertEqual(m.proposal('不要换成清单','steps',0)['kind'],'steps')
        with self.assertRaises(ValueError):m.assign(self.arc,self.a,item['id'])
    def test_retire_during_build(self):
        m.save(self.arc,self.b,'候选')
        m.save(self.arc,self.b,'可复用')
        m.assign(self.arc,self.a,'M'+self.b)
        def retire(*args):
            m.save(self.arc,self.b,'停用')
            return self.make(*args)
        for make in (retire,self.make):
            self.assertEqual(process(self.arc,self.jobs[0],None,make)[0],'待确认版式')
        self.assertEqual(len(self.builds),1)
        self.assertNotIn('output',read(self.jobs[0]/'状态.json'))
    def test_board(self):
        base=MockBase()
        for j in self.jobs:process(self.arc,j,base,self.make)
        row=base.data[TASK][self.b]['fields']
        row['模板处理']='选作模板'
        with patch('editor.generate',side_effect=AssertionError):
            for _ in range(2):process(self.arc,self.jobs[1],base,self.make)
        self.assertEqual(len(self.builds),3)
        self.assertEqual(len(list(m.records(self.arc))),1)
        row['模板处理']='仅参考'
        process(self.arc,self.jobs[1],base,self.make)
        self.assertEqual(m.get(self.arc,self.b)['status'],'停用')
        self.assertEqual(len(self.builds),3)
    def test_legacy_columns(self):
        base=Base(dict(base='dummy',preview=False,app='dummy'))
        fields={key:[{'field_name':k} for k in (s+' 自定义字段').split()] for key,s in NAMES.items()}
        changes=[]
        def fake(path,method='GET',data=None):
            if '/fields' in path:
                k=path.split('/')[-2]
                if method=='POST':
                    changes.append(data['field_name']);fields[k].append(data);return {}
                return dict(items=fields[k])
            return dict(items=[{'name':k,'table_id':k} for k in fields])
        base.call=fake
        base.init();self.assertFalse(changes)
        base.init(True);base.init(True)
        self.assertEqual(len(changes),sum(len(x.split()) for x in EXTRA.values()))
        self.assertTrue(all('自定义字段' in f for f in base.fields.values()))
