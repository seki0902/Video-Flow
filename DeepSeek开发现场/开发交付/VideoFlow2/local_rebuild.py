"""Command line: rebuild an editable original Jianying draft from one video.

Example:
  python local_rebuild.py "D:\\授权素材\\原片.mp4" --out "D:\\草稿输出"

The video is analysed by the pinned rea-video package, text is tracked, a
clean plate + original audio are produced (VSR first when configured, otherwise
local OpenCV inpaint), and a Windows Jianying draft with independent editable
text tracks is written with pyJianYingDraft 0.3.1.  Gaps and limits are written
to `<project>/复刻报告.json`; no 1:1 claim is made.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path

import local_pipeline


def _name_for(video, explicit=None):
    if explicit:
        return explicit
    h = hashlib.sha256()
    with Path(video).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    stem = ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in Path(video).stem)[:32] or 'video'
    return f'VF_local_{stem}_{h.hexdigest()[:8]}'


def main(argv=None):
    ap = argparse.ArgumentParser(description='从单条原片重建可编辑剪映原文工程（本地路径）')
    ap.add_argument('video', help='原片视频路径（仅读取该文件）')
    ap.add_argument('-o', '--out', required=True, help='输出根目录（草稿文件夹创建在其中）')
    ap.add_argument('--name', default='', help='输出工程名（默认 VF_local_<文件名>_<摘要>）')
    ap.add_argument('--inpaint', choices=['auto', 'vsr', 'local'], default='auto',
                    help='去字修复：auto=优先 VSR 否则本地 OpenCV；vsr=强制 VSR；local=本地 OpenCV')
    ap.add_argument('--vsr-root', default='', help='VSR 源码根目录（含 backend/main.py）')
    ap.add_argument('--vsr-python', default='', help='运行 VSR 的 Python 可执行文件')
    ap.add_argument('--vsr-mode', default='opencv', help='VSR --inpaint-mode（opencv/sttn-auto/sttn-det/lama/propainter）')
    ap.add_argument('--rea-timeout', type=float, default=3600)
    ap.add_argument('--track-fps', type=float, default=10.0)
    args = ap.parse_args(argv)
    video = Path(args.video).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    if not video.is_file():
        print(json.dumps(dict(ok=False, code='LOCAL_SOURCE_MISSING', message='原视频不存在: ' + str(video)),
                         ensure_ascii=False))
        return 2
    out.mkdir(parents=True, exist_ok=True)
    explicit = args.name.strip() or None
    if explicit and (Path(explicit).name != explicit or explicit in ('.', '..') or '/' in explicit or '\\' in explicit):
        print(json.dumps(dict(ok=False, code='LOCAL_NAME_INVALID', message='工程名不能包含路径分隔符'),
                         ensure_ascii=False))
        return 2
    name = _name_for(video, explicit)
    project_dir = out / name
    assets_dir = out / (name + '_素材')
    analysis_dir = out / (name + '_分析')
    if project_dir.exists():
        print(json.dumps(dict(ok=False, code='LOCAL_PROJECT_EXISTS',
                              message='输出工程目录已存在，禁止覆盖: ' + str(project_dir)), ensure_ascii=False))
        return 2
    conv = dict(mode='local', inpaint_engine=args.inpaint,
                vsr_root=args.vsr_root or None, vsr_python=args.vsr_python or None,
                vsr_mode=args.vsr_mode, rea_timeout=args.rea_timeout, track_fps=args.track_fps)
    if not conv['vsr_root']:
        conv.pop('vsr_root')
    if not conv['vsr_python']:
        conv.pop('vsr_python')
    try:
        built = local_pipeline.build_local_original(
            video, project_dir, assets_dir, job_id=name,
            cfg={'conversion': conv}, analysis_dir=analysis_dir,
            rea_timeout=args.rea_timeout, track_fps=args.track_fps)
    except local_pipeline.LocalRebuildError as exc:
        print(json.dumps(dict(ok=False, code=exc.code, message=exc.message, detail=exc.detail),
                         ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:
        print(json.dumps(dict(ok=False, code='LOCAL_REBUILD_FAILED',
                              message=type(exc).__name__ + ': ' + str(exc)[:300]),
                         ensure_ascii=False, indent=2))
        return 2
    report = built.get('report') or {}
    summary = dict(
        ok=True, project=str(built['root']), assets_dir=str(assets_dir),
        analysis_dir=str(analysis_dir), report=str(Path(built['root']) / '复刻报告.json'),
        slots=len(built['scene']['slots']),
        texts=[dict(slot_id=s['slot_id'], role=s['role'], text=s['source_text'],
                    span_us=s['span_us'], keys=len(s.get('keys') or []))
               for s in built['scene']['slots']],
        gaps=len(built.get('gaps') or []),
        inpaint=report.get('inpaint'),
        replication=report.get('replication'),
        warning='这是基于真实分析的尽力重建，不是经剪映实机验收的 1:1 复刻；缺口见复刻报告.json')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
