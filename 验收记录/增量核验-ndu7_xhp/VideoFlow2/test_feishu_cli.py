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
        schema=[dict(field_name='DS文案',field_id='fldDS'),
                dict(field_name='DS文案.输出结果',field_id='fldResult',is_extend=True),
                dict(field_name='改稿结果',property=dict(formula_expression='$field[fldResult]'))]
        with patch('feishu.read',return_value=binding),patch.object(base,'pages',return_value=schema):
            self.assertEqual(base.trigger_field(),'fldDS')
            schema[1]['field_id']='fldOther'
            with self.assertRaises(ValueError):base.trigger_field()
            binding['base_token']='Other'
            self.assertIsNone(base.trigger_field())

    def test_error_redaction(self):
        self.run_cli.side_effect = [self.result(self.who), self.result(
            {'error': {'code': 99991672, 'message': 'private detail'}}, 3)]
        with self.assertRaisesRegex(RuntimeError, '99991672') as err:
            Base(self.cfg).init()
        self.assertNotIn('private detail', str(err.exception))
