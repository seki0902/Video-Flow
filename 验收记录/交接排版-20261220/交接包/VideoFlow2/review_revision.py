"""Independently review a newly exported video and compare recorded findings."""

import json
from pathlib import Path
import re

import review
from review_text import norm


_COVERAGE = {
    'DECODE': ('视频解码与黑帧',), 'EMPTY': ('视频解码与黑帧',),
    'BLACK': ('视频解码与黑帧',), 'TRANSIENT': ('短促画面变化',),
    'FLASH': ('短促画面变化',), 'AUDIO': ('音频电平',),
    'BLANK': ('清晰度与留白',), 'BLUR': ('清晰度与留白',),
    'LOW_CONTRAST': ('文字可读性', 'OCR 与残留文字'),
    'SMALL_TEXT': ('文字可读性', 'OCR 与残留文字'),
    'EDGE': ('OCR 与残留文字',), 'WATERMARK': ('OCR 与残留文字',),
    'FAST': ('OCR 与残留文字',), 'OCR_DIFF': ('成片与文案',),
    'COUNT': ('结构与条目',), 'HIGHLIGHT': ('结构与条目',),
    'BOUNDS': ('版面坐标',), 'OVERLAP_BOX': ('版面坐标',),
    'LAYOUT': ('版面坐标',), 'FORMAT': ('结构与条目',),
    'CLAIM': ('文字与推广风险',), 'CONTACT': ('文字与推广风险',),
    'TONE': ('文字与推广风险',), 'TYPO': ('文字与推广风险',),
    'ENTITY': ('文字与推广风险', '提供的事实依据'),
    'FACT': ('提供的事实依据',), 'CONFLICT': ('提供的事实依据',),
    'SPELL': ('MacBERT 中文校对',), 'NLI': ('MiniLM 语义复核',),
    'OVERLAP': ('原文相似度',),
    'VOICE_CLAIM': ('普通话口播',), 'VOICE_CONFLICT': ('普通话口播',),
    'VOICE_TIMING': ('普通话口播', '口播与画面文字'),
}
_SCRIPT_ONLY = {'COUNT', 'HIGHLIGHT', 'BOUNDS', 'OVERLAP_BOX', 'LAYOUT', 'FORMAT',
                'AUTHOR', 'SELF', 'OCR_DIFF', 'PACE'}
_FACT = {'FACT', 'CONFLICT', 'ENTITY', 'NLI', 'VOICE_CONFLICT'}
_TEXT = {'CLAIM', 'CONTACT', 'TONE', 'TYPO', 'ENTITY', 'FACT', 'CONFLICT', 'SPELL',
         'NLI', 'COUNT', 'HIGHLIGHT', 'OCR_DIFF'}
_VISUAL = {'BLANK', 'BLUR', 'LOW_CONTRAST', 'SMALL_TEXT', 'EDGE', 'WATERMARK',
           'FAST', 'OCR_DIFF', 'VOICE_TIMING'}
_TIMED = {'BLACK', 'TRANSIENT', 'BLANK', 'BLUR', 'LOW_CONTRAST', 'SMALL_TEXT', 'EDGE',
          'WATERMARK', 'VOICE_CLAIM', 'VOICE_CONFLICT', 'VOICE_TIMING'}


def _load_previous(previous):
    path = Path(previous)
    if path.is_dir():
        path = path / review.DATA
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if (not isinstance(data, dict) or not isinstance(data.get('findings'), list)
            or not isinstance(data.get('checks'), list) or not data.get('id')
            or not data.get('sha256')):
        raise ValueError('请选择包含报告编号和文件校验值的审查结果。')
    if any(not isinstance(f, dict) for f in data['findings']):
        raise ValueError('上次报告的问题列表格式无效。')
    return data


def _checks(report, name):
    return [c for c in report.get('checks', [])
            if isinstance(c, dict) and c.get('name') == name]


def _checked(report, name):
    rows = _checks(report, name)
    return bool(rows) and all(c.get('status') == '已检查' for c in rows)


def _has_script(report):
    if 'script_supplied' in report:
        return bool(report['script_supplied'])
    return (Path(str(report.get('filename', ''))).suffix.lower() in {'.txt', '.json'}
            or bool(_checks(report, '成片与文案')))


def _copy_text(report):
    return tuple(norm(row[1]) for row in report.get('copy', [])
                 if isinstance(row, (list, tuple)) and len(row) >= 2 and isinstance(row[1], str))


def _time(location):
    match = re.match(r'\s*(\d+(?:\.\d+)?)\s*(?:[–—-]|秒)', str(location or ''))
    return float(match[1]) if match else None


def _match(old, new):
    """Match the same recorded cue, allowing time labels to shift slightly."""
    if old.get('code') != new.get('code') or old.get('category') != new.get('category'):
        return False
    code = old.get('code', '')
    if str(code).startswith('EXT_'):
        return False
    if (norm(str(old.get('message', ''))) != norm(str(new.get('message', '')))
            or norm(str(old.get('suggestion', ''))) != norm(str(new.get('suggestion', '')))):
        return False
    if code in _TIMED:
        a, b = _time(old.get('location')), _time(new.get('location'))
        if a is not None and b is not None:
            return abs(a - b) <= 1.0
    # For generic text cues, a location alone cannot identify the affected text.
    if code in {'CONTACT', 'TONE'}:
        old_copy, new_copy = old.get('_text'), new.get('_text')
        return bool(old_copy and new_copy and old_copy == new_copy)
    return True


def _with_text(finding, report):
    enriched = dict(finding)
    for row in report.get('copy', []):
        if (isinstance(row, (list, tuple)) and len(row) >= 2
                and row[0] == finding.get('location') and isinstance(row[1], str)):
            enriched['_text'] = norm(row[1])
            break
    return enriched


def _reason(finding, current, *, evidence_changed, reference_changed, old_script, new_script,
            copy_changed, coverage=True):
    code = str(finding.get('code', ''))
    if code.startswith('EXT_'):
        return '外部模型建议需要人工核实，无法自动判定处理结果。'
    if code in _FACT and evidence_changed:
        return '事实依据或来源已变化，无法直接比较。'
    if code == 'OVERLAP' and reference_changed:
        return '参考原文已变化，无法直接比较。'
    if code in _SCRIPT_ONLY and (not old_script or not new_script or copy_changed):
        return '原稿对照未进行或对照文案已变化。'
    if code in _TEXT and old_script != new_script:
        return '上次和本次使用的文字来源不同。'
    if code == 'VOICE_CONFLICT' and (old_script != new_script or (new_script and copy_changed)):
        return '口播对照文案已变化，无法直接比较。'
    if code in {'MISSING_AUDIO', 'DURATION', 'CHANGED'}:
        return '制作时间轴或原版本检查条件未在本次复审中提供。'
    if not coverage:
        return ''
    if code in _VISUAL:
        if _checks(current, '媒体检测') or _checks(current, '画面抽样'):
            return '本次媒体分析或画面抽样未完成。'
        if any(isinstance(c, dict) and c.get('status') == '未核验' and
               (c.get('name') == '文字识别' or str(c.get('name', '')).startswith('抽帧 '))
               for c in current.get('checks', [])):
            return '本次抽帧或文字识别存在未核验部分。'
    names = _COVERAGE.get(code)
    if not names:
        return '本次没有对应的可比检查。'
    if not all(_checked(current, name) for name in names):
        return '本次对应检查未完成或不适用。'
    if code in _TEXT and not new_script and not _checked(current, 'OCR 与残留文字'):
        return '本次未取得可核对的成片文字。'
    if code == 'FACT':
        claim = re.search(r'原句“([^”]+)”', str(finding.get('message', '')))
        if not claim or not any(
            isinstance(c, dict) and str(c.get('name', '')).startswith('事实 · ')
            and c.get('status') == '已检查' and
            ('原句“' + claim[1] + '”') in str(c.get('detail', ''))
            for c in current.get('checks', [])
        ):
            return '本次没有完成该条陈述的对齐核对。'
    if code == 'VOICE_CONFLICT':
        message = str(finding.get('message', ''))
        source_check = '口播与画面文字' if '画面写的是' in message else '口播与文字依据'
        if not _checked(current, source_check):
            return '本次没有完成该口播的对应来源检查。'
    return ''


def compare(previous, current, *, new_script):
    """Compare report findings without treating absence as proof of correction."""
    old_script = _has_script(previous)
    evidence_changed = (previous.get('evidence', '') != current.get('evidence', '') or
                        previous.get('source_url', '') != current.get('source_url', ''))
    reference_changed = previous.get('reference', '') != current.get('reference', '')
    copy_changed = _copy_text(previous) != _copy_text(current)
    result = dict(previous_id=previous.get('id', ''), previous_filename=previous.get('filename', ''),
                  previous_sha256=previous.get('sha256', ''), current_sha256=current.get('sha256', ''),
                  script_mode='最新文案' if new_script else '仅审查新片',
                  evidence_changed=evidence_changed, reference_changed=reference_changed,
                  source_url=current.get('source_url', ''), new=[], repeated=[], not_detected=[],
                  incomparable=[], note='未再检出仅表示本次对应检查没有再次提示，仍需人工确认。外部建议和旧版终审结论不会自动继承。')
    old = previous.get('findings', [])
    new = current.get('findings', [])
    used = set()
    for finding in old:
        options = dict(evidence_changed=evidence_changed, reference_changed=reference_changed,
                       old_script=old_script, new_script=new_script, copy_changed=copy_changed)
        reason = _reason(finding, current, **options, coverage=False)
        if reason:
            result['incomparable'].append(dict(previous=finding, reason=reason))
            continue
        match = next((i for i, candidate in enumerate(new) if i not in used and
                      _match(_with_text(finding, previous), _with_text(candidate, current))), None)
        if match is None:
            reason = _reason(finding, current, **options)
            if reason:
                result['incomparable'].append(dict(previous=finding, reason=reason))
            else:
                result['not_detected'].append(finding)
        else:
            used.add(match)
            result['repeated'].append(dict(previous=finding, current=new[match]))
    result['new'] = [f for i, f in enumerate(new) if i not in used]
    return result


def recheck(path, previous, *, script=None, proof='', reference='', url='', output=None,
            light=True, ocr=True) -> Path:
    """Review a video in a new directory. An explicitly supplied URL is fetched once."""
    source = Path(path).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in review.VIDEO:
        raise ValueError('请选择剪映导出的成片视频。')
    old = _load_previous(previous)
    # A new URL replaces the historical source. Stored evidence is reused only
    # when the caller has not provided a replacement. No historical URL is fetched.
    inherited_url = ''
    if not proof and not url:
        proof = old.get('evidence', '')
        inherited_url = old.get('source_url', '')
    if not reference:
        reference = old.get('reference', '')
    folder = Path(review.standalone(source, script=script, proof=proof, reference=reference,
                                    url=url, output=output, light=light, ocr=ocr))
    report = json.loads((folder / review.DATA).read_text(encoding='utf-8-sig'))
    if inherited_url:
        report['source_url'] = inherited_url
    report['revision'] = compare(old, report, new_script=bool(script))
    if inherited_url:
        report['revision']['note'] += ' 历史来源网址已保留，本次未重新访问。'
    review.finish(report, folder)
    return folder
