import json
import re
import unittest
from pathlib import Path

import dense_reader
import editor
from _test_support import temp_root


class DenseTextSlots(unittest.TestCase):
    def test_assemble_produces_independent_slots_no_template_id(self):
        data = {'items': [dict(key=[0, 'heading', 0], text='线索表')]}
        rows = [['甲', '乙', '丙', '丁'], ['公司', '错读', 'https://example.test/broken', '地区']]
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                data['items'].append(dict(key=[0, 'cell', i, j, i == 1 and j == 1], text=cell))
        plan = dict(pages=[dict(mode='sheet', count=1, xs=list(range(5)))], caption_count=0)
        doc = dense_reader.assemble(plan, data)
        self.assertNotIn('template_id', doc)
        self.assertNotIn('pages', doc)
        parsed = editor.parse(json.dumps(doc, ensure_ascii=False))
        self.assertEqual(len(parsed['slots']), 1 + 8)
        texts = [s['runs'][0]['text'] for s in parsed['slots']]
        self.assertIn('原片遮挡', texts)
        self.assertFalse(any('example.test' in t for t in texts))
        # Every textual cell keeps its own slot_id.
        self.assertEqual(len({s['id'] for s in parsed['slots']}), len(parsed['slots']))

    def test_card_parts_are_separate_slots(self):
        data = {'items': [
            dict(key=[0, 'heading', 0], text='标题'),
            dict(key=[0, 'card', 0, 0, 'title'], text='卡片标题'),
            dict(key=[0, 'card', 0, 0, 'meta'], text='提示'),
            dict(key=[0, 'card', 0, 0, 'body'], text='正文内容'),
        ]}
        plan = dict(pages=[dict(mode='cards')], caption_count=0)
        doc = dense_reader.assemble(plan, data)
        parsed = editor.parse(json.dumps(doc, ensure_ascii=False))
        self.assertEqual([s['id'] for s in parsed['slots']],
                         ['P1_HEADING_0', 'P1_CARD_0_0_title', 'P1_CARD_0_0_meta', 'P1_CARD_0_0_body'])

    def test_dense_layout_does_not_bake_sheet_cells(self):
        src = Path(__file__).resolve().parent.joinpath('dense_layout.py').read_text(encoding='utf-8')
        method = src.split('def draft_plate', 1)[1].split('def compose', 1)[0]
        self.assertNotIn('sheet_cell', method)
        self.assertNotIn('d.text', method)
        self.assertNotIn("template_id='list'", src)
        self.assertNotIn("kind='list'", src)


if __name__ == '__main__':
    unittest.main()
