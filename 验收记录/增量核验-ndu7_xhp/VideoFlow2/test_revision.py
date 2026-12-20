"""Offline regression tests for exported-video rechecks."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import review
import review_revision as revision


def finding(code, message='提示', location='整片', suggestion='人工复核'):
    return dict(code=code, category='检查', message=message, location=location,
                suggestion=suggestion, severity='建议复核')


def check(name, status='已检查'):
    return dict(name=name, status=status, detail='测试')


def report(findings=(), checks=(), **extra):
    base = dict(id='old', filename='原片.mp4', sha256='old-hash', findings=list(findings),
                checks=list(checks), metrics={}, frames=[], copy=[], evidence='旧依据',
                reference='参考原文', source_url='https://example.org/source')
    base.update(extra)
    return base


class RevisionTests(unittest.TestCase):
    def test_comparison_categories_and_no_approval_inheritance(self):
        old = report([finding('BLACK', location='2.00–3.00 秒'), finding('AUDIO'),
                      finding('BLUR', location='5.00 秒'), finding('EXT_gemini')],
                     manual_approval='通过')
        new = report([finding('BLACK', location='2.40–3.40 秒'), finding('FLASH')],
                     [check('视频解码与黑帧'), check('音频电平'),
                      check('清晰度与留白'), check('短促画面变化')],
                     id='new', sha256='new-hash')
        result = revision.compare(old, new, new_script=False)
        self.assertEqual([x['code'] for x in result['new']], ['FLASH'])
        self.assertEqual(result['repeated'][0]['previous']['code'], 'BLACK')
        self.assertEqual([x['code'] for x in result['not_detected']], ['AUDIO', 'BLUR'])
        self.assertEqual(result['incomparable'][0]['previous']['code'], 'EXT_gemini')
        self.assertNotIn('manual_approval', result)

    def test_changed_basis_and_missing_checks(self):
        old = report([finding('CONFLICT'), finding('OVERLAP'), finding('OCR_DIFF'),
                      finding('SPELL'), finding('BLUR'), finding('VOICE_TIMING')],
                     script_supplied=True, copy=[['标题', '旧文案']])
        new = report([], [check('提供的事实依据'), check('原文相似度'),
                          check('成片与文案'), check('MacBERT 中文校对', '未核验'),
                          check('清晰度与留白'), check('普通话口播', '未核验')],
                     evidence='新依据', reference='新原文', script_supplied=True,
                     copy=[['标题', '新文案']])
        result = revision.compare(old, new, new_script=True)
        self.assertTrue(result['evidence_changed'])
        self.assertTrue(result['reference_changed'])
        self.assertEqual({x['previous']['code'] for x in result['incomparable']},
                         {'CONFLICT', 'OVERLAP', 'OCR_DIFF', 'SPELL', 'VOICE_TIMING'})
        self.assertEqual([x['code'] for x in result['not_detected']], ['BLUR'])

    def test_no_script_does_not_compare_old_script(self):
        old = report([finding('OCR_DIFF'), finding('CLAIM'), finding('BLUR')],
                     script_supplied=True)
        new = report([], [check('成片与文案'), check('文字与推广风险'),
                          check('OCR 与残留文字'), check('清晰度与留白')])
        result = revision.compare(old, new, new_script=False)
        self.assertEqual({x['previous']['code'] for x in result['incomparable']},
                         {'OCR_DIFF', 'CLAIM'})
        self.assertEqual(result['not_detected'][0]['code'], 'BLUR')

    def test_fact_requires_the_same_checked_claim(self):
        old = report([finding('FACT', '原句“甲校岗位10个”，依据“甲校岗位20个”')])
        new = report([], [check('提供的事实依据'), check('OCR 与残留文字'),
                          dict(name='事实 · 样帧', status='已检查', detail='原句“乙校岗位10个”')])
        result = revision.compare(old, new, new_script=False)
        self.assertEqual(len(result['incomparable']), 1)
        new['checks'][-1]['detail'] = '原句“甲校岗位10个”，依据“甲校岗位10个”'
        result = revision.compare(old, new, new_script=False)
        self.assertEqual(len(result['not_detected']), 1)

    def test_recheck_inherits_without_fetching_or_overwriting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_dir = root / 'old'
            old_dir.mkdir()
            old = report([finding('BLUR')], [check('清晰度与留白')], manual_approval='通过')
            previous = old_dir / review.DATA
            previous.write_text(json.dumps(old, ensure_ascii=False), encoding='utf8')
            (old_dir / review.REPORT).write_text('旧报告', encoding='utf8')
            video = root / '剪映导出.mp4'
            video.write_bytes(b'new video')
            original = previous.read_bytes()

            def inspect(r, src, folder, doc, timing, assets, ocr):
                r['checks'].append(check('清晰度与留白'))
                r['checks'].append(check('OCR 与残留文字'))
                return [('样帧 1 秒', '本周暂停报名')]

            with patch('review_media.inspect', side_effect=inspect), \
                    patch('review_sources.retrieve', side_effect=AssertionError('unexpected network')) as fetch:
                out = revision.recheck(video, old_dir, output=root / 'results', light=False)
            fetch.assert_not_called()
            result = json.loads((out / review.DATA).read_text(encoding='utf8'))
            self.assertEqual(result['evidence'], old['evidence'])
            self.assertEqual(result['reference'], old['reference'])
            self.assertEqual(result['source_url'], old['source_url'])
            self.assertNotEqual(result['id'], old['id'])
            self.assertNotEqual(result['sha256'], old['sha256'])
            self.assertNotIn('manual_approval', result)
            self.assertEqual(result['revision']['previous_id'], old['id'])
            self.assertEqual(previous.read_bytes(), original)
            self.assertEqual(video.read_bytes(), b'new video')
            self.assertEqual((old_dir / review.REPORT).read_text(encoding='utf8'), '旧报告')
            self.assertTrue((out / review.REPORT).is_file())

    def test_invalid_previous_or_non_video_rejected_before_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / 'a.mp4'
            video.write_bytes(b'x')
            invalid = root / 'bad.json'
            invalid.write_text('{}', encoding='utf8')
            with patch('review.standalone') as run:
                with self.assertRaises(ValueError):
                    revision.recheck(video, invalid)
                with self.assertRaises(ValueError):
                    revision.recheck(invalid, invalid)
                run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
