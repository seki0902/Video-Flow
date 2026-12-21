import json
import unittest
from pathlib import Path
from unittest.mock import patch

import editor
import scene as scene_mod
from _test_support import temp_root, sample_scene, sample_copy


class DeepSeekSlotClient(unittest.TestCase):
    def test_generate_valid_slot_json_and_cache(self):
        with temp_root() as root:
            sc = scene_mod.validate_scene(sample_scene())
            req = editor.slot_request(sc, 'job01', 'r1', brief='只写虚构内容')
            self.assertEqual(req['request_id'], 'job01-r1')
            self.assertEqual(req['base_rev'], 'source-v1')
            self.assertEqual([s['id'] for s in req['slots']], ['T01', 'B01'])
            self.assertIn('char_hint', req['slots'][0])
            self.assertIn('max_lines', req['slots'][0])
            calls = []

            def transport(url, headers, body, timeout):
                calls.append((url, headers, json.loads(body.decode('utf-8'))))
                answer = sample_copy(text_title='模型标题', request_id='job01-r1')
                content = json.dumps(answer, ensure_ascii=False)
                return 200, json.dumps({'choices': [{'message': {'content': content}}]}).encode()

            cache = root / 'gen.json'
            with patch('conversations.ROOT', root):
                out = editor.generate(req, cache, scene=sc, request_id='job01-r1',
                                      base_rev='source-v1', transport=transport, api_key='TEST_KEY')
            self.assertEqual(out['slots'][0]['runs'][0]['text'], '模型标题')
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0][0].startswith('https://api.deepseek.com/'))
            self.assertEqual(calls[0][1]['Authorization'], 'Bearer TEST_KEY')
            user_payload = json.loads(calls[0][2]['messages'][1]['content'].split('\n')[0])
            self.assertEqual(user_payload['slots'][0]['id'], 'T01')
            # Cache prevents a second network call.
            with patch('conversations.ROOT', root):
                out2 = editor.generate(req, cache, scene=sc, request_id='job01-r1',
                                       base_rev='source-v1', transport=transport, api_key='TEST_KEY')
            self.assertEqual(out2['slots'][1]['runs'][0]['text'], '原始正文')
            self.assertEqual(len(calls), 1)

    def test_generate_rejects_missing_slot_and_stops_after_attempt(self):
        with temp_root() as root:
            sc = scene_mod.validate_scene(sample_scene())
            req = editor.slot_request(sc, 'job01', 'r1')
            bad = sample_copy(request_id='job01-r1')
            bad['slots'].pop()  # missing slot
            calls = []

            def transport(url, headers, body, timeout):
                calls.append(1)
                return 200, json.dumps({'choices': [{'message': {'content': json.dumps(bad, ensure_ascii=False)}}]}).encode()

            cache = root / 'bad.json'
            with patch('conversations.ROOT', root):
                with self.assertRaises(ValueError):
                    editor.generate(req, cache, scene=sc, request_id='job01-r1',
                                    base_rev='source-v1', transport=transport, api_key='TEST_KEY')
                self.assertEqual(len(calls), 2)  # one retry on invalid structure
                with self.assertRaises(ValueError):
                    editor.generate(req, cache, scene=sc, request_id='job01-r1',
                                    base_rev='source-v1', transport=transport, api_key='TEST_KEY')
            self.assertEqual(len(calls), 2)  # attempt marker prevents extra spend

    def test_generate_extra_style_or_template_rejected(self):
        with temp_root() as root:
            sc = scene_mod.validate_scene(sample_scene())
            req = editor.slot_request(sc, 'job01', 'r1')
            bad = sample_copy(request_id='job01-r1')
            bad['template_id'] = 'list'
            calls = []

            def transport(url, headers, body, timeout):
                calls.append(1)
                return 200, json.dumps({'choices': [{'message': {'content': json.dumps(bad, ensure_ascii=False)}}]}).encode()

            with patch('conversations.ROOT', root):
                with self.assertRaises(ValueError) as ctx:
                    editor.generate(req, root / 'bad2.json', scene=sc, request_id='job01-r1',
                                    base_rev='source-v1', transport=transport, api_key='TEST_KEY')
                self.assertIn('template_id', str(ctx.exception))
                self.assertEqual(len(calls), 2)  # structure error retried once, then stop
                with self.assertRaises(ValueError):
                    editor.generate(req, root / 'bad2.json', scene=sc, request_id='job01-r1',
                                    base_rev='source-v1', transport=transport, api_key='TEST_KEY')
            self.assertEqual(len(calls), 2)


class CopySchemaAndRisks(unittest.TestCase):
    def test_legacy_template_ids_raise_clearly(self):
        for value in ('story', 'list', 'table', 'quote', 'steps'):
            with self.assertRaises(ValueError) as ctx:
                editor.parse(json.dumps({'template_id': value, 'title': 't', 'pages': []}))
            self.assertIn('template_id', str(ctx.exception))
            self.assertIn('旧版固定版式已移除', str(ctx.exception))
        with self.assertRaises(ValueError):
            editor.parse(json.dumps({'title': 't', 'pages': [{'lines': ['a']}],
                                     'fact_check_passed': True, 'risk_notes': []}))

    def test_risks_reads_slot_text(self):
        copy_obj = sample_copy(text_title='2027届3个岗位', text_body='某某大学招聘')
        copy_obj['notes'] = '核实说明'
        notes = ' '.join(editor.risks(copy_obj, '2027届有3个岗位，某某大学发布。'))
        self.assertNotIn('2027届', notes)
        self.assertNotIn('某某大学', notes)
        notes2 = ' '.join(editor.risks(copy_obj, ''))
        self.assertIn('2027届', notes2)
        self.assertIn('未提供独立事实材料', notes2)
        self.assertNotIn('核实说明', notes2)

    def test_schema_and_prompts_have_no_fixed_templates(self):
        home = Path(__file__).resolve().parent
        schema = json.loads((home / '文案.schema.json').read_text(encoding='utf-8'))
        self.assertNotIn('template_id', json.dumps(schema, ensure_ascii=False))
        prompt = (home / '文案提示词.txt').read_text(encoding='utf-8')
        for bad in ('template_id', 'story', 'list', 'table', 'quote', 'steps', '固定模板'):
            self.assertNotIn(bad, prompt)
        ai = (home / 'AI字段.txt').read_text(encoding='utf-8')
        for bad in ('template_id', 'story', 'list', 'table', 'quote', 'steps', '固定模板'):
            self.assertNotIn(bad, ai)


if __name__ == '__main__':
    unittest.main()
