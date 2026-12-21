import json
import unittest
from pathlib import Path
from unittest.mock import patch

import check_feishu_ai as ai


class TestBoard:
    def __init__(self, generate=True):
        self.fields = {ai.TASK: {'DS文案'}}
        self.ids = {ai.TASK: 'tblTask', ai.EDIT: 'tblEdit', ai.SNAPSHOT: 'tblSnap'}
        self.responses = []
        self.writes = []
        self.row = None
        self.generate = generate
        self.foreign = False

    def path(self, table):
        return '/records/' + table

    def call(self, path, method, data=None):
        self.writes.append(method)
        if method == 'POST' and path.startswith('/records/') and 'client_token=' in path:
            self.row = dict(data['fields'])
            return {'record': {'record_id': 'rec-test'}}
        if method == 'DELETE' and path == '/records/' + ai.TASK + '/rec-test':
            self.row = None
            return {}
        raise AssertionError('Unexpected write')

    def get(self, rid):
        if self.responses:
            value = self.responses.pop(0)
            if value != 'old':
                self.row['DS文案'] = value
        if self.row is not None and self.generate and self.row.get('写作轮次') != 'old':
            request = json.loads(self.row['文字位清单'])
            turn = self.row['写作轮次']
            answer = dict(request_id=request['request_id'], base_rev=request['base_rev'],
                          slots=[dict(id='T01', runs=[dict(id='r1', text='复盘笔记' + turn)])],
                          notes='虚构说明')
            self.row['DS文案'] = json.dumps(answer, ensure_ascii=False)
            if self.foreign:
                self.row['任务编号'] = 'other'
                self.foreign = False
        return dict(record_id=rid, fields=self.row.copy())

    def patch(self, rid, changes):
        self.writes.append('PUT')
        self.row.update(changes)

    def pages(self, *a, **kw):
        return [{'fields': {'任务编号': 'unrelated'}}]


class FeishuProbeTests(unittest.TestCase):
    def test_safe_default(self):
        board = TestBoard()
        with self.assertRaises(PermissionError):
            ai.probe(board)
        board.fields[ai.TASK].clear()
        with self.assertRaises(ValueError):
            ai.probe(board, confirmed=True)
        self.assertEqual(board.writes, [])

    def test_production_blocked(self):
        test = dict(name=ai.LABEL, base_token='daily', url='https://example.feishu.cn/base/daily')
        with patch.object(ai, 'read', return_value=test), patch.object(ai, 'settings', return_value={'base': 'daily'}), \
                patch.object(ai, 'Base') as base:
            with self.assertRaises(ValueError):
                ai.connect()
            base.assert_not_called()

    def test_two_round_probe_uses_slot_schema_and_cleans_up(self):
        board = TestBoard(generate=True)
        with patch('builtins.print'):
            ai.probe(board, confirmed=True)
        self.assertEqual(board.writes, ['POST', 'PUT', 'DELETE'])
        # The row was patched with a new turn/request and eventually deleted.
        self.assertIsNone(board.row)

    def test_timeout_cleanup_without_resubmit(self):
        board = TestBoard(generate=False)
        with patch('builtins.print'), patch.object(ai.time, 'monotonic', side_effect=[0, 123]), \
                patch.object(ai.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                ai.probe(board, confirmed=True)
        self.assertEqual(board.writes, ['POST', 'DELETE'])

    def test_foreign_row_not_deleted(self):
        board = TestBoard(generate=True)
        board.foreign = True
        with patch('builtins.print'), self.assertRaises(RuntimeError):
            ai.probe(board, confirmed=True)
        self.assertEqual(board.writes, ['POST'])

    def test_wait_copy_rejects_legacy_template_answer(self):
        board = TestBoard(generate=False)
        identity = {'任务编号': 'VF-CHECK', '来源': 'x'}
        board.row = dict(identity, 写作轮次='A123', 请求编号='VF-CHECK-A123',
                         文字位清单=json.dumps(dict(request_id='VF-CHECK-A123', base_rev='test-v1')),
                         DS文案=json.dumps({'template_id': 'list', 'title': 'A123', 'pages': []}))
        request = dict(request_id='VF-CHECK-A123', base_rev='test-v1')
        with patch.object(ai.time, 'monotonic', side_effect=[0, 123]):
            with self.assertRaises(TimeoutError) as ctx:
                ai.wait_copy(board, 'rec-test', identity, 'A123', request, timeout=10)
        self.assertIn('文字位 JSON', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
