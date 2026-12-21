import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import Mock, patch

from core import Archive, put, read
import copydesk as desk
from feishu import TASK
from test_flow import MockBase
import screen_layout
import worker

ANSWER = '【上屏文案】\n给留学生的新机会\n岗位在这里\n敲【岗位】\n【核实说明】\n不放进视频的说明'
STYLE = dict(background='#152847', ink='#FFFFFF', accent='#FFCF37', pop='#FA7371',
             roles=['title','line','keyword'], ends=[3])


class Approval(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        self.base = b = MockBase()
        b.c = dict(app='app')
        b.call = Mock(return_value=dict(message_id='ok'))
        cfg = dict(base=b.b, app='app', table=b.ids[TASK], recipient='ou_TEST',
                   view='vewTest', url='https://test.feishu.cn/base/abc')
        self.arc = Archive(dict(root=str(root/'library'), inbox=str(root/'inbox'),
                      drafts='', provider='飞书字段', copy_review=cfg))
        self.addCleanup(self.arc.db.close)
        self.job = self.arc.jobs/'V20261221-0123456789'
        put(self.job/'输入.json', {'任务编号':self.job.name,'改稿要求':desk.brief(),'参考原文':'海归招聘会'})
        self.make = Mock(side_effect=self.build)
        self.request_plan = screen_layout.request_plan
        model = patch('screen_layout.request_plan',return_value=STYLE)
        self.gpt = model.start()
        self.addCleanup(model.stop)
        self.assertEqual(self.runjob(),'待改稿')
        self.row = b.data[TASK][self.job.name]['fields']
        self.assertEqual(self.row['写作轮次'],'审1')
        self.row['DS文案'] = ANSWER

    def build(self,arc,job,doc,key,notes):
        f = job/(key+'.mp4')
        f.touch()
        return {'预览位置':str(f),'输出文案':'JSON不得覆盖正文','问题':''}

    def runjob(self):
        return worker.process(self.arc,self.job,self.base,self.make)[0]

    def test_wait_for_edits_and_approve_once(self):
        self.row[desk.STATUS] = desk.APPROVED
        self.row['人工审查'] = '通过'
        self.assertEqual(self.runjob(), desk.WAIT)
        self.assertEqual(self.row[desk.STATUS],desk.PENDING)
        self.assertEqual(self.row[desk.NOTES],'不放进视频的说明')
        self.row[desk.TEXT] = '新的标题\n我的手改内容\n敲【简章】'
        self.assertEqual(self.runjob(),desk.WAIT)
        self.make.assert_not_called()
        self.gpt.assert_not_called()
        self.base.call.assert_called_once()
        self.assertEqual(self.base.call.call_args.args[2]['receive_id'],'ou_TEST')
        self.assertIn('record=',self.base.call.call_args.args[2]['content'])
        self.row[desk.STATUS] = desk.APPROVED
        self.assertEqual(self.runjob(),'待人工审查')
        self.assertEqual(self.runjob(),'待人工审查')
        self.make.assert_called_once()
        self.gpt.assert_called_once()
        doc = self.make.call_args.args[2]
        self.assertEqual(doc['title'],'新的标题')
        self.assertNotIn('核实',json.dumps(doc,ensure_ascii=False))
        self.assertEqual(doc['pages'][0]['lines'],['我的手改内容','敲【简章】'])
        self.assertIn('新的标题',self.row[desk.TEXT])
        self.row['人工审查']='通过'
        self.assertEqual(self.runjob(),'已完成')
        self.row[desk.TEXT] += '新'
        self.assertEqual(self.runjob(),desk.WAIT)
        self.assertEqual(self.row[desk.STATUS],desk.PENDING)
        self.assertEqual(self.row['预览位置'],'')
        self.make.assert_called_once()
        self.row[desk.STATUS]=desk.APPROVED
        self.assertEqual(self.runjob(),'待人工审查')
        self.assertEqual(self.make.call_count,2)
        self.gpt.assert_called_once()

    def test_late_answer_and_rewrite(self):
        self.runjob()
        self.row[desk.TEXT]='手动标题\n已改'
        self.row[desk.STATUS]=desk.APPROVED
        self.row['DS文案'] += '迟到的说明'
        self.assertEqual(self.runjob(),desk.WAIT)
        self.assertEqual(self.row[desk.TEXT],'手动标题\n已改')
        self.assertIn('手改稿',self.row[desk.NOTES])
        self.row[desk.STATUS]=desk.REWRITE
        self.assertEqual(self.runjob(),'待改稿')
        self.assertEqual(self.runjob(),'待改稿')
        self.assertFalse(self.row[desk.TEXT])
        self.row['DS文案']=ANSWER.replace('新机会','新通知')
        self.assertEqual(self.runjob(),desk.WAIT)
        self.assertIn('新通知', self.row[desk.TEXT])
        self.make.assert_not_called()

    def test_no_approval_offline(self):
        self.runjob()
        (self.job/'文案.json').write_text(Path('samples/list.json').read_text(encoding='utf8'),encoding='utf8')
        self.row[desk.STATUS]=desk.APPROVED
        with patch.object(self.base,'get',side_effect=OSError):
            self.assertEqual(self.runjob(),'看板待连接')
        self.assertEqual(worker.process(self.arc,self.job,None,self.make)[0],'看板待连接')
        self.make.assert_not_called()

    def test_markdown_headers_stay_off_screen(self):
        for raw in ('### 上屏文案\n\n标题\n正文\n\n---\n\n### 核实说明\n\n**说明**',
                    '**一、上屏文案**\n标题\n正文\n\n**二、核实说明**\n说明',
                    '【上屏文案】标题\n正文\n【核实说明】说明'):
            self.assertEqual(desk.split_result(raw),('标题\n正文','说明'))

    def test_template_and_approval_withdrawn(self):
        self.runjob()
        self.row[desk.STATUS]=desk.APPROVED
        put(self.job/'套用.json',dict(pick='list',recipe=dict(kind='list')))
        self.assertEqual(self.runjob(),'待人工审查')
        self.gpt.assert_not_called()
        self.row[desk.STATUS]=desk.PENDING
        self.assertEqual(self.runjob(),desk.WAIT)

    def test_during_layout(self):
        self.runjob()
        self.row[desk.STATUS]=desk.APPROVED
        def late(*args):
            self.row[desk.TEXT] += '改'
            return STYLE
        self.gpt.side_effect=late
        self.assertEqual(self.runjob(),'重读最新版本')
        self.make.assert_not_called()
        self.assertEqual(self.runjob(),desk.WAIT)

    def test_notification_retry(self):
        self.base.call.side_effect=[RuntimeError('断线'),dict(message_id='done')]
        self.assertEqual(self.runjob(),desk.WAIT)
        self.assertIn('未确认',self.row['问题'])
        self.assertEqual(self.runjob(),desk.WAIT)
        with patch('copydesk.time.time',return_value=9999999999):
            self.runjob()
        self.assertEqual(len({a.args[2]['uuid'] for a in self.base.call.call_args_list}),1)
        self.assertEqual(self.base.call.call_count,2)
        self.make.assert_not_called()

    def test_untrusted_model_cannot_add_text(self):
        with self.assertRaises(ValueError):
            screen_layout.prepare_design(dict(STYLE,text='新增文字'),['甲','乙','丙'],{})
        with self.assertRaises(ValueError):
            screen_layout.prepare_design(dict(STYLE,ends=[2]),['甲','乙','丙'],{})

    def test_failed_gpt_not_repeated(self):
        request_plan = self.request_plan
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'codex'
            f.touch()
            # Exercise the worker's no-retry marker without using a live account.
            with patch('screen_layout.shutil.which',return_value=str(f)), patch('screen_layout.subprocess.run',return_value=Mock(returncode=1)) as runner:
                for _ in range(2):
                    with self.assertRaises(ValueError):
                        request_plan(self.job,['第一行','第二行'],{},'新原片')
                runner.assert_called_once()
