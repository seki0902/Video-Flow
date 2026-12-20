import unittest
from unittest.mock import patch

import review_facts
import review_sources
from review_text import audit_text


class FactTests(unittest.TestCase):
    def test_aligned_values(self):
        claims = [('行1', '甲公司2026年招聘人数为120人。')]
        evidence = '甲公司2026年招聘人数为100人。'
        result = list(review_facts.compare(claims, evidence))
        self.assertEqual(result[0][3], '冲突')
        self.assertIn('120人', result[0][1])
        self.assertIn('100人', result[0][2])
        for proof in ['乙公司2026年招聘人数为100人。', '甲公司2025年招聘人数为100人。',
                      '甲公司2026年招聘人数为100名。', '']:
            self.assertEqual(list(review_facts.compare(claims, proof))[0][3], '未核验')

    def test_deadline_and_ambiguity(self):
        claims = [('行1', '甲校报名截止日期为2026年5月20日。')]
        self.assertEqual(list(review_facts.compare(claims, '甲校报名截止日期为2026年5月21日。'))[0][3], '冲突')
        self.assertEqual(list(review_facts.compare(claims, '甲校报名截止日期为2026年5月20日。'))[0][3], '已检查')
        self.assertEqual(list(review_facts.compare(claims, '甲校报名截止日期预计为2026年5月21日。'))[0][3], '未核验')
        proof = '甲校报名截止日期为2026年5月21日。甲校报名截止日期为2026年5月22日。'
        self.assertEqual(list(review_facts.compare(claims, proof))[0][3], '建议复核')

    def test_ocr_never_hard(self):
        report = {'metrics': {}, 'findings': [], 'checks': []}
        audit_text(report, [('行1', '甲公司2026年招聘人数为120人。')],
                   '甲公司2026年招聘人数为100人。', light=False, ocr=True)
        facts = [f for f in report['findings'] if f['code'] == 'FACT']
        self.assertTrue(facts)
        self.assertTrue(all(f['severity'] != '必须修改' for f in facts))

    def test_many(self):
        with patch.object(review_sources, 'retrieve', side_effect=['正文内容', ValueError('private')]) as fetch:
            proof, checks = review_sources.retrieve_many('https://a.example\nhttps://b.example\nhttps://a.example')
        self.assertEqual(fetch.call_count, 2)
        self.assertIn('正文内容', proof)
        self.assertEqual([c['status'] for c in checks], ['已检查', '未核验'])
        self.assertNotIn('private', str(checks))
        with patch.object(review_sources, 'retrieve') as fetch:
            _, checks = review_sources.retrieve_many('\n'.join(str(i) for i in range(7)))
            fetch.assert_not_called()
            self.assertEqual(checks[0]['status'], '未核验')

    def test_search_only_explicit_keywords(self):
        from urllib.parse import parse_qs, urlsplit
        sites=['https://x.gov.cn.evil.invalid/', 'https://x.gov.cn/notice',
               'https://x.edu.cn/report.pdf', 'https://b.edu.cn/page']
        xml='<rss><channel>'+''.join(f'<item><title>公开招生计划</title><link>{s}</link></item>'
                                    for s in sites)+'</channel></rss>'
        with patch('urllib.request.build_opener') as opener, patch.object(review_sources,'retrieve',return_value='依据') as fetch:
            search=opener.return_value.open
            search.return_value.__enter__.return_value.read.return_value=xml.encode()
            review_sources.retrieve_many('https://a.example/abc')
            review_sources.retrieve_many('查：13800138000')
            search.assert_not_called()
            review_sources.retrieve_many('查：公开招生计划\n查：第二条关键词')
            search.assert_called_once()
            req=urlsplit(search.call_args.args[0].full_url)
            self.assertEqual((req.scheme,req.hostname),('https','cn.bing.com'))
            self.assertEqual(parse_qs(req.query),dict(format=['rss'],q=['公开招生计划']))
            self.assertEqual([c.args[0] for c in fetch.call_args_list],['https://a.example/abc',sites[1],sites[3]])

    def test_check_status(self):
        import tempfile,review
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, patch('review_report.render',return_value='ok'):
            report=dict(findings=[],checks=[dict(status='建议复核')])
            review.finish(report,Path(tmp))
            self.assertEqual(report['status'],'建议复核')


if __name__ == '__main__':
    unittest.main()
