import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from feishu import Base, TASK


class BoundBot(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(lark_cli=str(Path('lark-cli.exe').resolve()),
                        app='cli_test', base='TestBase', preview=False)
        self.who = dict(brand='feishu', profile='cli_test', appId='cli_test',
                        identity='bot', available=True)
        self.mock = patch('feishu_cli.subprocess.run')
        self.run_cli = self.mock.start()
        self.addCleanup(self.mock.stop)

    @staticmethod
    def result(obj, code=0):
        return subprocess.CompletedProcess([], code, json.dumps(obj).encode(), b'')

    def test_pinned_bot_and_unicode(self):
        self.run_cli.side_effect = [
            self.result(self.who),
            self.result(dict(identity='bot', data={'items': [], 'has_more': False})),
            self.result(dict(identity='bot', data={'record': {'record_id': 'r'}}))]
        base = Base(self.cfg)
        base.ids[TASK] = 't'
        fields = {'任务编号': 'Vtest', '参考原文': '测试文案' * 4000}
        self.assertEqual(base.ensure(TASK, fields, None), 'r')
        for call in self.run_cli.call_args_list:
            cmd = call.args[0]
            self.assertEqual(cmd[1:3], ['--profile', 'cli_test'])
            self.assertEqual(cmd[cmd.index('--as') + 1], 'bot')
        self.assertEqual(json.loads(self.run_cli.call_args.kwargs['input'])['fields'], fields)
        self.assertNotIn('测试文案', str(cmd))
        self.assertIn('client_token', cmd[cmd.index('--params') + 1])

    def test_wrong_app_rejected_before_call(self):
        self.run_cli.return_value = self.result(dict(self.who, appId='cli_other'))
        with self.assertRaisesRegex(RuntimeError, '不匹配'):
            Base(self.cfg)
        self.assertEqual(self.run_cli.call_count, 1)

    def test_row_target(self):
        self.run_cli.side_effect=[self.result(self.who),self.result(dict(identity='bot',data={'task_id':'job'}))]
        base=Base(self.cfg)
        base.cli.trigger_row('TestBase','tblTask','fldDS','recDemo')
        cmd=self.run_cli.call_args.args[0]
        self.assertEqual(cmd[cmd.index('--type')+1],'row')
        self.assertEqual(cmd[cmd.index('--record-id')+1],'recDemo')
        self.assertNotIn('column',cmd)
        with self.assertRaises(ValueError):base.cli.trigger_row('TestBase','tblTask','fldDS','')
        self.assertEqual(self.run_cli.call_count,2)

    def test_production_binding(self):
        self.run_cli.return_value=self.result(self.who)
        base=Base(dict(self.cfg,cloud=True,provider='飞书字段'))
        base.ids[TASK]='tblTask'
        binding=dict(base_token='TestBase',task_table='tblTask',row_trigger_app='cli_test',
                     ds_id='fldDS',ds_child_id='fldResult')
        # Live schema reported the bound DS文案 field as type 25 first, then 1 (Text).
        schema=[dict(field_name='DS文案',field_id='fldDS',type=25),
                dict(field_name='DS文案.输出结果',field_id='fldResult',type=25,is_extend=True),
                dict(field_name='改稿结果',type=1,is_extend=True,property=dict(formula_expression='$field[fldResult]'))]
        ds=schema[0]
        with patch('feishu.read',return_value=binding),patch.object(base,'pages',return_value=schema):
            self.assertEqual(base.trigger_field(),'fldDS')
            ds['type']=1
            self.assertEqual(base.trigger_field(),'fldDS')
            for other in (2,20,26,101,'1',None):
                ds['type']=other
                with self.assertRaises(ValueError):base.trigger_field()
            ds['type']=25;ds['is_extend']=True
            with self.assertRaises(ValueError):base.trigger_field()
            ds['type']=1
            with self.assertRaises(ValueError):base.trigger_field()
            ds.pop('is_extend')
            self.assertEqual(base.trigger_field(),'fldDS')
            ds['field_id']='fldOther'
            with self.assertRaises(ValueError):base.trigger_field()
            schema[1]['field_id']='fldOther2'
            with self.assertRaises(ValueError):base.trigger_field()
            ds['field_id']='fldDS'
            self.assertEqual(base.trigger_field(),'fldDS')
            binding['base_token']='Other'
            self.assertIsNone(base.trigger_field())

    def test_only_ds_copy_is_used(self):
        from feishu import ai_copy
        answer=json.dumps({'slots':[{'id':'T01','runs':[{'id':'r1','text':'DS标题'}]}]},ensure_ascii=False)
        legacy={'改稿结果':'改稿结果列里的旧文案','人工文案':'人工文案列里的旧文案',
                '输出文案':'输出文案列里的旧文案','改稿输入':'改稿输入列里的旧文案'}
        self.assertEqual(ai_copy(dict(fields=dict(legacy,DS文案=answer))),answer)
        # Legacy columns keep their values but the DS文案 column is the only source.
        self.assertEqual(ai_copy(dict(fields=dict(legacy,DS文案=''))),'')
        self.assertEqual(ai_copy(dict(fields=dict(legacy,DS文案=[dict(type='text',text='  ')]))),'')
        self.assertEqual(ai_copy(dict(fields=dict(legacy))),'')

    def test_error_redaction(self):
        self.run_cli.side_effect = [self.result(self.who), self.result(
            {'error': {'code': 99991672, 'message': 'private detail'}}, 3)]
        with self.assertRaisesRegex(RuntimeError, '99991672') as err:
            Base(self.cfg).init()
        self.assertNotIn('private detail', str(err.exception))
