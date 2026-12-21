import json
import unittest
from pathlib import Path

import review
import review_text
from _test_support import temp_root, sample_copy


class ReviewTextTools(unittest.TestCase):
    def text(self, root, s='3条申请建议\n本周开放报名\n准备材料', proof='本周暂停报名。', **kw):
        root.mkdir(parents=True, exist_ok=True)
        f = root / '投递.txt'
        f.write_text(s, encoding='utf8')
        out = review.standalone(f, proof=proof, light=False, output=root, **kw)
        return out, json.loads((out / review.DATA).read_text(encoding='utf8'))

    def test_conflict_and_count(self):
        with temp_root() as root:
            _, r = self.text(root)
            self.assertEqual(r['status'], '必须修改')
            codes = {x['code'] for x in r['findings']}
            self.assertIn('COUNT', codes)
            self.assertIn('CONFLICT', codes)
            for claim in ('下周开放报名', '本周是否开放报名？', '本周暂停报名', '今天不保证录用'):
                _, rr = self.text(root / ('c' + str(abs(hash(claim)))), claim)
                self.assertFalse(any(f['code'] in ('CONFLICT', 'CLAIM') for f in rr['findings']))
            self.assertNotEqual(review_text.norm('3.5%'), review_text.norm('35%'))

    def test_missing_and_invalid(self):
        with temp_root() as root:
            _, r = self.text(root, '我需要需要先检查简厉', proof='')
            self.assertTrue(any(f['code'] == 'TYPO' for f in r['findings']))
            self.assertTrue(any(c['name'] == '提供的事实依据' and c['status'] == '未核验' for c in r['checks']))
            p = root / 'bad.json'
            p.write_text('{"title":1}', encoding='utf8')
            self.assertEqual(review.review(p, root / 'bad')['status'], '必须修改')

    def test_slot_copy_json_is_reviewed_by_slot_array(self):
        with temp_root() as root:
            doc = sample_copy(text_title='甲大学2027届3个岗位', text_body='本周暂停报名。')
            doc['slots'][0]['runs'][0]['text'] = '甲大学2027届3个岗位'
            p = root / 'slot.json'
            p.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf8')
            out = review.standalone(p, proof='甲大学2027届3个岗位。', light=False, output=root)
            r = json.loads((out / review.DATA).read_text(encoding='utf8'))
            self.assertTrue(any(c['name'] == '文字位结构' and c['status'] == '已检查' for c in r['checks']))
            self.assertEqual(r['title'], '甲大学2027届3个岗位')
            # Legacy fixed template id is a format finding, not a template fallback.
            old = root / 'old.json'
            old.write_text(json.dumps({'template_id': 'list', 'title': 't', 'pages': []}), encoding='utf8')
            out2 = review.standalone(old, output=root, light=False)
            r2 = json.loads((out2 / review.DATA).read_text(encoding='utf8'))
            self.assertTrue(any(f['code'] == 'FORMAT' and f['severity'] == '必须修改' for f in r2['findings']))

    def test_page_count_no_template_id_rule(self):
        cards = dict(panel='cards', lines=['甲|北京|人事', '乙|杭州|运营', '丙|深圳|广告'])
        sheet = dict(panel='sheet', heading='岗位速查', columns=['公司', '地点', '岗位', '编号'],
                     lines=['甲|北京|人事|01', '乙|杭州|运营|02', '丙|深圳|广告|03'])
        for count, mismatch in [(3, False), (2, True)]:
            r = dict(checks=[], findings=[], metrics={}, copy=[], evidence='', reference='')
            doc = dict(title=f'{count}个实习岗位', pages=[cards, sheet],
                       fact_check_passed=False, risk_notes=[])
            review_text.audit_text(r, list(review_text.parts(doc)), doc=doc, light=False)
            self.assertEqual(any(x['code'] == 'COUNT' for x in r['findings']), mismatch)


if __name__ == '__main__':
    unittest.main()
