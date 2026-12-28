import unittest,shutil,os,tempfile,copy,time
from pathlib import Path
from core import Archive,read,put
from worker import prepare,process
import editor,layout,split,json
from feishu import Base,TASK,BANK,NAMES
from unittest.mock import patch,Mock
import draft
class MockBase:
    def __init__(self):
        self.ids={TASK:'mock'}; self.b='abc';self.data={BANK:{},TASK:{}}
    def get(self,rid):return copy.deepcopy(self.data[TASK][rid])
    def ensure(self,table,fields,picture):

        k=fields[NAMES[table].split()[0]]
        self.data[table].setdefault(k,{'fields':fields})
        return k
    def patch(self,rid,d):
        self.data[TASK][rid]['fields'].update(d)
class Workflow(unittest.TestCase):
    def setUp(self):
        self.td=tempfile.TemporaryDirectory();root=Path(self.td.name)
        self.c=dict(root=str(root/'library'),inbox=str(root/'inbox'),settle=0,drafts=str(root/'jianying'))
        Path(self.c['drafts']).mkdir()
        self.a=Archive(self.c);self.src=self.a.inbox/'demo.mp4';self.b=MockBase()
    def tearDown(self):
        self.a.db.close();self.td.cleanup()
    def ingest(self):
        shutil.copyfile(Path(__file__).with_name('试跑视频.mp4'),self.src)
        put(self.src.with_suffix('.json'),{'转发':'1.2万','评论':0})
        self.a.scan();self.assertFalse(self.a.rows())
        self.a.scan();self.assertEqual(len(self.a.rows()),1)
        return self.a.rows()[0][:2]
    def test_archive(self):
        self.src.with_suffix('.part').write_bytes(b'test')
        self.a.scan();self.a.scan();self.assertFalse(self.a.rows())
        uid,rel=self.ingest();m=read(self.a.root/rel/'record.json')
        self.assertEqual(m['shares'],12000);self.assertEqual(m['comments'],0)
        self.assertTrue(self.src.exists())
        shutil.copyfile(self.src,self.a.inbox/'copy.mp4')
        self.a.scan();self.a.scan();self.assertEqual(len(self.a.rows()),1)
        other=Archive(self.c);self.assertEqual(len(other.rows()),1);other.db.close()
    def test_recruitment_brief_is_scoped(self):
        for example in ['海归双选会','12月大厂实习机会来了','招聘 岗位：海外运营','暑期实习\n投递入口']:
            self.assertEqual(editor.writing_brief('',example),editor.RECRUITMENT_BRIEF)
        self.assertEqual(editor.writing_brief('片段.mp4','','校招 岗位职责 海外运营'),editor.RECRUITMENT_BRIEF)
        for example in ['投实习的作品集怎么做','实习面试技巧，投递入口在哪','实习生活分享','时间管理方法']:
            self.assertEqual(editor.writing_brief('',example),'')
    def test_recruitment_default_reaches_new_row_only(self):
        uid,rel=self.ingest()
        job=self.a.jobs/uid
        job.mkdir()
        put(job/'分析.json',{'template':'list','pages':[{'text':'大厂实习机会来了！招聘岗位：海外运营'}]})
        with patch('editor.supplemental',return_value=('',[])):
            prepare(self.a,uid,rel)
        self.c.update(provider='飞书字段')
        self.assertEqual(process(self.a,job,self.b)[0],'待改稿')
        row=self.b.data[TASK][uid]['fields']
        self.assertEqual(row['改稿要求'],editor.RECRUITMENT_BRIEF)
        row['改稿要求']='只写广州的招聘'
        prepare(self.a,uid,rel)
        process(self.a,job,self.b)
        self.assertEqual(row['改稿要求'],'只写广州的招聘')
    def test_cloud(self):
        api=Base(dict(base='aaa',app='bbb',preview=False,provider='飞书字段'));tables={};fields={}
        def fake(path,method='GET',data=None,**kwargs):
            if method=='POST' and path==api.tables:
                d=data['table'];tid='tbl'+str(len(tables));tables[d['name']]=tid;fields[tid]=d['fields'];return {'table_id':tid}
            if '/fields?' in path:return {'items':fields[path.split('/')[-2]]}
            if 'records?' in path:
                if method=='POST':return {'record':{'record_id':'rec'}}
                return {'items':[]}
            return {'items':[{'name':n,'table_id':x} for n,x in tables.items()]}
        api.call=fake;api.init(True);self.assertEqual(len(tables),2)
        with self.assertRaises(ValueError):api.init()
        fields[tables[TASK]].extend([{'field_name':'DS文案'},{'field_name':'审查结果'}])
        api.init();self.assertEqual(api.ensure(TASK,{'任务编号':'Vtest'},None),'rec')
    def job(self):
        uid,rel=self.ingest();job=self.a.jobs/uid;job.mkdir()
        put(job/'输入.json',{'任务编号':uid,'参考原文':'文章','推荐结构':'list'})
        self.c.update(provider='飞书字段')
        self.builds=[]
        def make(a,j,d,v,n):
            self.builds.append(v)
            f=j/(v+'.mp4');f.touch()
            return {'使用模板':d['template_id'],'核查提示':'/'.join(n),'预览位置':str(f),'问题':''}
        self.runjob=lambda:process(self.a,job,self.b,make)
        self.assertEqual(self.runjob()[0],'待改稿')
        self.row=self.b.data[TASK][uid]['fields']
        self.row['DS文案']=Path('samples/list.json').read_text(encoding='utf8')
        return job
    def test_rewrite(self):
        j=self.job()
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.a.set(j.name,'待人工审查')
        self.assertIn(j.name,[r[0] for r in self.a.rows()])
        self.row['改稿要求']='保留观点'
        self.assertEqual(self.runjob()[0],'待改稿')
        self.row['DS文案']=self.row['DS文案'].replace('你们','大家')
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.row['进度']='待重写'
        self.assertEqual(self.runjob()[0],'待改稿')
        self.assertEqual(self.runjob()[0],'待改稿')
        self.row['DS文案']=Path('samples/story.json').read_text(encoding='utf8')
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.row['人工审查']='通过'
        self.assertEqual(self.runjob()[0],'已完成')
        self.assertEqual(len(set(self.builds)),3)
    def test_shortcut_result_and_manual_override(self):
        self.job()
        original=self.row.pop('DS文案')
        self.row['改稿结果']=original
        self.row['DS文案.输出结果']=original
        self.assertEqual(self.runjob()[0],'待改稿')
        self.row['DS文案']=[{'type':'text','text':original[:30]},{'type':'text','text':original[30:]}]
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.assertEqual(self.row['使用模板'],'list')
        self.row['改稿要求']='改写一版'
        self.assertEqual(self.runjob()[0],'待改稿')
        story=Path('samples/story.json').read_text(encoding='utf8')
        self.row['DS文案']=story
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.assertEqual(self.row['使用模板'],'story')
        self.row['人工文案']=original
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.assertEqual(self.row['使用模板'],'list')
        self.assertEqual(len(self.builds),3)
    def shortcut_job(self):
        j=self.job()
        self.row['DS文案']=''
        self.row['改稿输入']='测试用的改稿输入'
        self.b.data[TASK][j.name]['record_id']=j.name
        self.b.trigger_field=Mock(return_value='fldDS')
        self.b.cli=Mock()
        return j
    def test_single_record_trigger(self):
        j=self.shortcut_job()
        self.assertEqual(self.runjob()[0],'待改稿')
        self.b.cli.trigger_row.assert_not_called()
        start=time.time()
        with patch('worker.time.time',return_value=start+123):
            self.assertEqual(self.runjob()[0],'待改稿')
            self.assertEqual(self.runjob()[0],'待改稿')
        with patch('worker.time.time',return_value=start+250):
            self.assertEqual(self.runjob()[0],'待补文案')
            self.row['DS文案']=Path('samples/list.json').read_text(encoding='utf8')
            self.assertEqual(self.runjob()[0],'待人工审查')
        self.b.cli.trigger_row.assert_called_once_with(self.b.b,'mock','fldDS',j.name)
        self.assertEqual(len(self.builds),1)
    def test_trigger_uncertain(self):
        j=self.shortcut_job()
        self.b.cli.trigger_row.side_effect=RuntimeError('test')
        with self.assertLogs(level='WARNING'),patch('worker.time.time',return_value=time.time()+150):
            self.assertEqual(self.runjob()[0],'待补文案')
            self.row['进度']='待改稿'
            self.assertEqual(self.runjob()[0],'待补文案')
            next(j.glob('飞书单行_*.json')).write_text('')
            self.assertEqual(self.runjob()[0],'待补文案')
        self.b.cli.trigger_row.assert_called_once()
    def test_trigger_answer_arrived(self):
        self.shortcut_job()
        def late():
            self.row['DS文案']=Path('samples/list.json').read_text(encoding='utf8')
            return 'fldDS'
        self.b.trigger_field.side_effect=late
        with patch('worker.time.time',return_value=time.time()+150):
            self.assertEqual(self.runjob()[0],'重读最新版本')
            self.assertEqual(self.runjob()[0],'待人工审查')
        self.b.cli.trigger_row.assert_not_called()
    def test_timeout(self):
        j=self.job();self.row['DS文案']=''
        with patch('worker.time.time',return_value=time.time()+200):
            self.assertEqual(self.runjob()[0],'待补文案')
        self.row['人工文案']=Path('samples/story.json').read_text(encoding='utf8')
        self.assertEqual(self.runjob()[0],'待人工审查')
    def test_callback(self):
        j=self.job()
        with patch.object(self.b,'patch',side_effect=OSError):
            with self.assertRaises(OSError):self.runjob()
        self.assertTrue(read(j/'状态.json')['output'])
        self.assertEqual(self.runjob()[0],'待人工审查')
        self.assertEqual(len(self.builds),1)
    def test_race(self):
        j=self.job()
        def testmake(a,j,d,v,n):
            self.row['改稿要求']='修改过'
            return {'预览位置':'无'}
        self.assertEqual(process(self.a,j,self.b,testmake)[0],'重读最新版本')
        self.assertNotIn('预览位置',self.row)
    def test_numbers(self):
        d=editor.parse(Path('samples/list.json').read_text(encoding='utf8'))
        d['title']='2026届简历的3个技巧'
        notes=' '.join(editor.risks(d,''))
        self.assertIn('2026届',notes);self.assertNotIn('核对 3',notes)
        self.assertTrue(list(layout.compose(d,Path('samples'))))
        d['title']='CommunicationsAndPublicRelations'
        self.assertTrue(list(layout.compose(d,Path('samples'))))
        self.assertEqual(draft.wrap(d['title'],12,2).replace('\n',''),d['title'])
        for invalid in ('  ','{}','{"title":12}'):
            with self.assertRaises(ValueError):editor.parse(invalid)
    def test_split(self):
        uid,rel=self.ingest()
        j=prepare(self.a,uid,rel);a=read(j/'分析.json')
        self.assertEqual(len(a['pages']),2);self.assertLess(a['ocr_frames'],a['decoded'])
        print('采样数',a['ocr_frames'],'/',a['decoded'])
    def test_title_single_character_wrap(self):
        title='留学生12月大厂实习机会速览'
        page=layout.Page('list',None)
        page.block(title,70,185,938,217,73,'#111111',True,minimum=47)
        self.assertEqual([op[4] for op in page.ops],[title])
        page.ops.clear()
        page.block('标题\n末',70,185,938,217,73,'#111111',True,minimum=47)
        self.assertEqual([(op[4],op[5]) for op in page.ops],[('标题',73),('末',73)])

    def test_layouts(self):
        for k in layout.TYPES:
            obj=editor.parse((Path('samples')/(k+'.json')).read_text(encoding='utf8'))
            p=next(layout.compose(obj,Path('samples')))
            self.assertEqual(p.draw(10).size,(1080,1440))
            for t,typ,x,y,a,b,c,v in p.ops:
                if typ=='t':self.assertLess(x+layout.font(b,v).getlength(a),1080)
if __name__=='__main__':unittest.main()
