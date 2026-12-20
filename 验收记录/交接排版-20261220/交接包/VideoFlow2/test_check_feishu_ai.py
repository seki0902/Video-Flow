import json
import unittest
from unittest.mock import patch
from pathlib import Path
import check_feishu_ai as ai

class TestBoard:
    def __init__(self):
        self.fields={ai.TASK:{ai.FIELD}}
        self.responses=[]
        self.writes=[]
        self.row=None
    def path(self,table):
        return '/records'
    def call(self,path,method,data=None):
        self.writes.append(method)
        if method=='POST' and path.startswith('/records?client_token='):
            self.row=dict(data['fields'])
            return {'record':{'record_id':'rec-test'}}
        if method=='DELETE' and path=='/records/rec-test':
            self.row=None
            return {}
        raise AssertionError('Unexpected write')
    def get(self,rid):
        if self.responses:
            value=self.responses.pop(0)
            if value=='new':
                script=json.loads(Path('samples/list.json').read_text('utf8'))
                script['title']='复盘笔记'+self.row['写作轮次']
                self.row[ai.FIELD]=json.dumps(script)
            elif value=='changed':
                self.row['任务编号']='other'
            elif value!='old':
                self.row[ai.FIELD]=value
        return dict(record_id=rid,fields=self.row.copy())
    def patch(self,rid,changes):
        assert set(changes)=={'写作轮次'}
        self.writes.append('PUT')
        self.row.update(changes)
    def pages(self,*a,**kw):
        return [{'fields':{'任务编号':'unrelated'}}]

class FeishuProbeTests(unittest.TestCase):
    def test_safe_default(self):
        board=TestBoard()
        with self.assertRaises(PermissionError):ai.probe(board)
        board.fields[ai.TASK].clear()
        with self.assertRaises(ValueError):ai.probe(board,confirmed=True)
        self.assertEqual(board.writes,[])
    def test_production_blocked(self):
        test=dict(name=ai.LABEL,base_token='daily',url='https://example.feishu.cn/base/daily')
        with patch.object(ai,'read',return_value=test), patch.object(ai,'settings',return_value={'base':'daily'}),patch.object(ai,'Base') as base:
            with self.assertRaises(ValueError):ai.connect()
            base.assert_not_called()
    def test_new_turn_required(self):
        board=TestBoard()
        board.responses=['new','old','new']
        with patch('builtins.print'),patch.object(ai.time,'sleep') as pause:
            ai.probe(board,confirmed=True)
        pause.assert_called_once()
        self.assertEqual(board.writes,['POST','PUT','DELETE'])
    def test_timeout_cleanup_without_resubmit(self):
        for sequence in (['new','old'],['not json']):
            board=TestBoard()
            board.responses=list(sequence)
            with patch('builtins.print'),patch.object(ai.time,'monotonic',side_effect=[0,0,123] if len(sequence)>1 else [0,123]):
                with self.assertRaises(TimeoutError):ai.probe(board,confirmed=True)
            self.assertEqual(board.writes,['POST','PUT','DELETE'] if len(sequence)>1 else ['POST','DELETE'])
    def test_foreign_row_not_deleted(self):
        board=TestBoard()
        board.responses=['changed']
        with patch('builtins.print'),self.assertRaises(RuntimeError):ai.probe(board,confirmed=True)
        self.assertEqual(board.writes,['POST'])
