import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import Archive, HOME, read, put
import editor, recruitment as jobs, recruitment_probe as probe, replica, worker, voiceover
from recruitment_run import SAMPLES, LocalBoard
from test_check_feishu_ai import TestBoard


def sample(lines, title='孩子想找实习吗？'):
    return dict(template_id='list',title=title,pages=[dict(lines=lines)],
                fact_check_passed=False,risk_notes=['开放情况待核实'])


class Recruiting(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rows = read(SAMPLES/'岗位.json')
        self.bank = SAMPLES/'试排版式'
        self.key = '75ae4876582bd2c8b04d'
        self.plan = replica.package(self.bank,self.key)[1]

    def test_consistent_data(self):
        doc = jobs.compose(self.rows,self.plan)
        editor.parse(json.dumps(doc))
        self.assertEqual([len(p['lines']) for p in doc['pages']],[6,6,6,58])
        self.assertEqual(len(doc['captions']),6)
        for n,row in enumerate(self.rows,1):
            matches = [line for line in doc['pages'][-1]['lines'] if line.endswith(f'|{n:02}')]
            self.assertEqual(len(matches),3)
            self.assertTrue(all(line.startswith(row[0]+'|'+row[1]+'|'+row[3]+'|') for line in matches))
            self.assertIn('|'.join(row[12:15]),matches[-1])
        replica.install(self.bank,self.key,self.root)
        intervals = list(voiceover.schedule(doc,self.root,self.plan))
        self.assertEqual([n for n,_ in intervals],[59,55,77,47,25,79])

    def test_fail_closed(self):
        for bad in ([], self.rows[:-1], [self.rows[0]]*18, [['a']*17], [['a']*16]):
            with self.assertRaises(ValueError):
                jobs.compose(bad,self.plan)
        self.rows[0][6]='测试'*200
        with self.assertRaises(ValueError):
            editor.parse(json.dumps(jobs.compose(self.rows,self.plan)))

    def test_escape_table(self):
        self.rows[0][0]='<script>bad()</script>'
        jobs.export(jobs.validate(self.rows),self.root)
        html = (self.root/'岗位表.html').read_text(encoding='utf8')
        self.assertNotIn('<script>bad()',html)
        self.assertEqual(html.count('职位来源 ↗'),18)

    def test_ai_cards(self):
        script=sample(['孩子想找实习吗','北京元气森林','国际HRBP','可在海外远程实习','再看条件','请到官网核实'])
        doc=jobs.with_narration(self.rows,self.plan,script)
        self.assertEqual(doc['captions'],script['pages'][0]['lines'])
        self.assertEqual(doc['pages'],jobs.compose(self.rows,self.plan)['pages'])
        script['pages'][0]['lines'][1]='上海'
        with self.assertRaises(ValueError):
            jobs.with_narration(self.rows,self.plan,script)

    def test_recruiting_gates(self):
        for text in ['保证录用','作品集教程','正在招人','留学生专属','截止12月31日']:
            with self.assertRaises(ValueError):
                jobs.check_copy(sample([text,'官网检索，开放状态待核实']),{'事实依据':''})
        jobs.check_copy(sample(['搜索官网','开放状态待核实']),{'事实依据':''})

    def test_probe_safety(self):
        board=TestBoard()
        with self.assertRaises(PermissionError):
            probe.run(board,self.root)
        self.assertFalse(board.writes)
        with self.assertRaises(ValueError):
            probe.verify(sample(['云帆社北京内容运营每周4天，海外经历优先','上海星湾社市场实习生英语']), '改稿')

    def test_three_answers(self):
        class Board(TestBoard):
            def patch(self,rid,changes):
                self.row.update(changes)
            def get(self,rid):
                stage = self.row['改稿要求']
                lines = ['云帆社北京内容运营每周4天，海外经历优先']
                if '两家企业' in stage:lines.append('上海星湾社市场实习生英语读写')
                if not self.row['事实依据']:lines=['官网检索内容运营，开放情况待核实']
                self.row[probe.FIELD]=json.dumps(sample(lines,'孩子想实习？'+self.row['写作轮次']))
                return super().get(rid)
        board=Board()
        probe.run(board,self.root,confirmed=True,render=False)
        self.assertEqual(board.writes,['POST','DELETE','POST','DELETE'])
        self.assertEqual(len(list(self.root.glob('*/返回.json'))),3)

    def test_rewrite_history_and_approval(self):
        arc=Archive(dict(root=self.root/'library',inbox=self.root/'inbox',provider='飞书字段'))
        self.addCleanup(arc.db.close)
        job=arc.jobs/'recruit'
        put(job/'输入.json',dict(任务编号=job.name,参考原文='招聘岗位',改稿要求=editor.RECRUITMENT_BRIEF))
        board=LocalBoard(job/'模拟.json')
        def make(a,j,d,v,n):
            movie=j/(v+'.mp4')
            movie.touch()
            return {'预览位置':str(movie),'问题':''}
        def status():
            return worker.process(arc,job,board,make)[0]
        def change(**changes):
            board.patch(job.name,changes)
        self.assertEqual(status(),'待改稿')
        change(DS文案=json.dumps(sample(['保证录用'])))
        self.assertEqual(status(),'待补文案')
        change(DS文案=json.dumps(sample(['官网搜索，开放情况待核实'])))
        self.assertEqual(status(),'待人工审查')
        change(人工审查='通过')
        self.assertEqual(status(),'已完成')
        change(进度='待重写')
        self.assertEqual(status(),'待改稿')
        self.assertEqual(status(),'待改稿')
        self.assertEqual(read(board.path)['人工审查'],'')
        change(DS文案=json.dumps(sample(['官网搜索内容运营，开放情况待核实'])))
        self.assertEqual(status(),'待人工审查')
        self.assertEqual(len(list(job.glob('*.mp4'))),2)
        self.assertEqual(len(list((job/'写稿记录').glob('*交付.json'))),2)
        self.assertEqual(len(list((job/'写稿记录').glob('*.error.json'))),1)

    def test_feishu_to_card_worker(self):
        arc=Archive(dict(root=self.root/'library',inbox=self.root/'inbox',provider='飞书字段'))
        self.addCleanup(arc.db.close)
        job=arc.jobs/'recruit'
        put(job/'输入.json',dict(任务编号=job.name,参考原文='实习岗位汇总',
                              事实依据=jobs.evidence(self.rows[:1]),改稿要求=editor.RECRUITMENT_BRIEF))
        put(job/'岗位.json',self.rows)
        board=LocalBoard(job/'模拟.json')
        built=[]
        def fake(a,j,d,v,n):
            built.append(d)
            movie=j/(v+'.mp4')
            movie.touch()
            return {'预览位置':str(movie),'问题':''}
        self.assertEqual(worker.process(arc,job,board,fake)[0],'待改稿')
        script=sample(['孩子想找实习吗','北京元气森林','国际HRBP','可在海外远程实习','再看条件','请到官网核实'])
        board.patch(job.name,{'DS文案':json.dumps(script)})
        self.assertEqual(worker.process(arc,job,board,fake)[0],'待补文案')
        self.assertFalse(built)
        selection=dict(pick='MV20261220-1234567890',rev=1,recipe=dict(replica=self.key,kind='list'))
        put(job/'套用.json',selection)
        with patch('masters.get',return_value=dict(status='可复用',rev=1,recipe=selection['recipe'])), \
             patch('masters.directory',return_value=self.bank),patch('voiceover.signature',return_value='test'):
            self.assertEqual(worker.process(arc,job,board,fake)[0],'待人工审查')
        self.assertEqual(len(built[0]['pages'][-1]['lines']),58)
        self.assertEqual(built[0]['captions'],script['pages'][0]['lines'])

    def test_no_template_or_data_mutation(self):
        with self.assertRaises(ValueError):
            jobs.compose(self.rows)
        self.assertEqual(jobs.compose(self.rows[:1])['pages'][0]['heading'],'元气森林 · 北京\n国际HRBP')
        self.assertEqual(read(SAMPLES/'岗位.json'),self.rows)
        self.assertEqual(replica.key_for(self.plan),self.key)
