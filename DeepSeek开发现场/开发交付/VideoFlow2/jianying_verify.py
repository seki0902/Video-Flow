"""Jianying target-version verification contract.

Opening/editing/saving the real Windows Jianying app is not attempted here.
Until authorized real-app evidence is recorded in the task's
`剪映验证.json`, the status stays `JY_VERIFY_PENDING`; absence of evidence is
never reported as a pass.
"""
import json
from pathlib import Path
from core import read

PENDING = 'JY_VERIFY_PENDING'
VERIFIED = 'JY_VERIFY_VERIFIED'
INCOMPATIBLE = 'JY_INCOMPATIBLE'

REQUIRED = ('project_name', 'jianying_version', 'opened', 'edited_title',
            'edited_body', 'hidden_text_clean', 'reopened', 'media_ok', 'evidence_path')


def check(job, expected=None):
    """Read recorded real-app verification evidence for a task/delivery.

    ``expected`` optionally binds the evidence to the current project version
    (project_name / manifest_sha256 / source_id / base_rev).  Evidence for a
    different version is never treated as verified.
    """
    job = Path(job)
    path = job / '剪映验证.json'
    if not path.is_file():
        return dict(status=PENDING, reason='尚未记录目标剪映实机打开/改字/保存重开证据')
    try:
        data = read(path, {})
    except (ValueError, OSError):
        return dict(status=INCOMPATIBLE, reason='剪映验证记录无法解析')
    if not isinstance(data, dict):
        return dict(status=INCOMPATIBLE, reason='剪映验证记录格式无效')
    if data.get('status') == INCOMPATIBLE:
        return dict(status=INCOMPATIBLE, reason=str(data.get('reason', '目标剪映不兼容')))
    if isinstance(expected, dict):
        keys = [k for k in ('project_name', 'manifest_sha256', 'source_id', 'base_rev')
                if expected.get(k) not in (None, '')]
        if keys:
            present = [k for k in keys if data.get(k) not in (None, '')]
            if not present:
                return dict(status=PENDING,
                            reason='剪映验证记录未关联当前工程版本（缺少 project_name/manifest_sha256）')
            for k in present:
                if str(data.get(k)) != str(expected.get(k)):
                    return dict(status=PENDING,
                                reason='剪映验证记录属于其他工程版本（' + k + ' 不一致）')
    missing = [k for k in REQUIRED if not data.get(k)]
    if missing:
        return dict(status=PENDING, reason='剪映验证记录缺少 ' + ','.join(missing))
    evidence = Path(str(data['evidence_path']))
    if not evidence.is_absolute():
        evidence = job / evidence
    if not evidence.is_file():
        return dict(status=PENDING, reason='剪映验证证据文件不存在')
    return dict(status=VERIFIED, project_name=data['project_name'],
                jianying_version=str(data['jianying_version']),
                evidence_path=str(evidence), verified=True,
                manifest_sha256=data.get('manifest_sha256', ''),
                source_id=data.get('source_id', ''),
                base_rev=data.get('base_rev', ''))


def require_verified(job, expected=None):
    result = check(job, expected=expected)
    if result['status'] != VERIFIED:
        raise RuntimeError(result['status'] + ': ' + result.get('reason', ''))
    return result
