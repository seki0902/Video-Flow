"""All tests are offline. Never run a real inference in tests."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import review
import review_dsh as ds
import review_share as share

def fixture(*events,code=0):
    raw=b'\n'.join(json.dumps(e,ensure_ascii=False).encode() for e in events)
    return subprocess.CompletedProcess([],code,raw,b'sensitive internal detail')

def completed():
    return dict(type='final',text='收到',reason=dict(kind='completed'))

class Harness(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.enterContext(patch.object(ds,'WORKSPACE',self.root/'VideoFlow'))
        self.enterContext(patch.object(ds.conversations,'ROOT',self.root))

    def test_confirm_before_reading_settings(self):
        with patch.object(ds,'executable') as path:
            for flag in [False,None,1,'yes']:
                with self.assertRaises(PermissionError):ds.call('sample',confirmed=flag)
            with self.assertRaises(ValueError):ds.call('啊'*30000,confirmed=True)
            path.assert_not_called()

    def test_config_fails_closed(self):
        ds.validate_profile(ds.overlay())
        for wrong in [ds.overlay().replace('maxRetries: 0','maxRetries: 2'),
                      ds.overlay().replace('disabled: true','disabled: false',1),
                      ds.overlay()+'\n- id: tool-unexpected\n',
                      ds.overlay().replace('provider: deepseek-account','provider: deepseek-official')]:
            with self.assertRaises(RuntimeError):ds.validate_profile(wrong)

    def test_only_stdin_and_final(self):
        preflight=subprocess.CompletedProcess([],0,ds.overlay().encode(),b'')
        sid='session-00000000-0000-4000-a000-000000000000'
        model=fixture(dict(type='session',sessionId=sid),dict(type='thinking',text='unused'),dict(type='text',text='unused'),completed())
        prompt='虚构任务 & echo %TEMP% \n /help'
        with patch.object(ds,'executable',return_value='mock.cmd'),patch.object(ds.subprocess,'run',side_effect=[preflight,model]) as invoke:
            self.assertEqual(ds.call(prompt,confirmed=True),'收到')
            self.assertEqual(invoke.call_count,2)
            args=invoke.call_args
            self.assertNotIn('虚构任务',str(args.args))
            self.assertIn('read-only',args.args[0])
            self.assertEqual(args.kwargs['input'],prompt.encode())
            self.assertEqual(Path(args.kwargs['cwd']),self.root/'VideoFlow')
            self.assertFalse(any((self.root/'VideoFlow').rglob('policy.yml')))
            page=(self.root/ds.conversations.PAGE).read_text(encoding='utf8')
            self.assertIn(sid,page)
            self.assertIn('收到',page)
            self.assertNotIn('unused',page)
            self.assertNotIn('sensitive internal detail',page)
            self.assertIn("dshHomePath('sessions')",ds.overlay())

    def test_no_retry(self):
        preflight=subprocess.CompletedProcess([],0,ds.overlay().encode(),b'')
        with patch.object(ds,'executable',return_value='mock.cmd'),patch.object(ds.subprocess,'run',side_effect=[preflight,subprocess.TimeoutExpired('dsh',120)]) as invoke:
            with self.assertRaisesRegex(RuntimeError,'超时'):ds.call('检查',confirmed=True)
            self.assertEqual(invoke.call_count,2)

    def test_untrusted_events_and_errors(self):
        for result in [fixture(),fixture(completed(),code=1),fixture(completed(),completed()),
                       fixture(dict(type='tool_call'),completed()),fixture(dict(type='error',message='sensitive'),completed()),
                       fixture(dict(type='final',reason={'kind':'aborted'},text='bad'))]:
            with self.assertRaises(RuntimeError) as err:ds.answer(result)
            self.assertNotIn('sensitive',str(err.exception))
        with self.assertRaisesRegex(RuntimeError,'账号额度不足'):
            ds.answer(fixture(dict(type='final',reason=dict(kind='error',code='ACCOUNT_QUOTA')),code=1))

    def test_saved_reply_and_report(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(ds,'call') as call:
            p=Path(tmp)/'例子.txt'
            p.write_text('本周开放报名',encoding='utf8')
            folder=review.standalone(p,proof='本周暂停报名',output=tmp,light=False)
            prompt,_,target=share.export(folder,'deepseek')
            old=share.load(folder)
            with self.assertRaises(PermissionError):share.harness(folder,prompt)
            with self.assertRaises(ValueError):share.harness(folder,prompt+'多出文字',confirmed=True)
            call.assert_not_called()
            call.return_value=json.dumps(dict(provider='deepseek',id='wrong',findings=[]))
            with self.assertRaisesRegex(ValueError,'原回答已保存'):share.harness(folder,prompt,confirmed=True)
            self.assertEqual(old,share.load(folder))
            msg=dict(location='标题',message='有疑点',suggestion='请复核')
            call.return_value=json.dumps(dict(provider='deepseek',id=old['id'],findings=[msg]))
            self.assertEqual(share.harness(folder,prompt,confirmed=True),folder)
            self.assertEqual(len(list(target.glob('回答-*.txt'))),2)
            r=share.load(folder)
            self.assertEqual(r['status'],'必须修改')
            self.assertIn('外部建议 1',review.summary(r))
            self.assertIn('外部复核 · 1 条建议',(folder/review.REPORT).read_text(encoding='utf8'))
            self.assertIn('deepseek-flash',r['checks'][-1]['detail'])
