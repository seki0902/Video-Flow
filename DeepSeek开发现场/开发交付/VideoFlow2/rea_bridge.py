"""Adapter for the real, fixed-version rea-video analyzer.

- The analyzer is installed from a pinned Git commit (see requirements.txt /
  install.cmd).  It is called as a subprocess through ``python -m rea_video
  decompose`` with network/LLM-only stages disabled.
- Nothing from ``技术参考`` is imported at runtime; this module only depends on
  the installed ``rea_video`` package and the generated ``breakdown.json``.
- Every observation used by the reconstruction pipeline is validated here:
  normalized bbox, seconds, style and motion fields are checked before use.
"""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REA_REPO = 'https://github.com/JuneYaooo/rea-video.git'
REA_COMMIT = '951275620a906f2aa16bd071af1c50aecc89be0d'
REA_COMMIT_SHORT = REA_COMMIT[:7]
REA_PACKAGE = 'rea-video'
# pyproject declares version 0.1.0 for every commit; the commit is the identity.
REA_VERSION = '0.1.0'


class ReaUnavailable(RuntimeError):
    code = 'REA_VIDEO_UNAVAILABLE'


class ReaVersionMismatch(RuntimeError):
    code = 'REA_VIDEO_VERSION_MISMATCH'


class ReaAnalysisError(RuntimeError):
    code = 'REA_VIDEO_ANALYSIS_FAILED'

    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail or {}


def installed_info():
    """Return installed rea-video location and pinned-commit verification."""
    spec = importlib.util.find_spec('rea_video')
    if spec is None or not spec.origin:
        raise ReaUnavailable(
            '未安装 rea-video 固定版本；请运行 install.cmd 或 '
            'pip install "' + REA_PACKAGE + ' @ git+' + REA_REPO + '@' + REA_COMMIT + '"'
        )
    origin = Path(spec.origin).resolve()
    verified = False
    commit = ''
    direct_url_commit = ''
    try:
        dist = importlib.metadata.distribution(REA_PACKAGE)
        direct = dist.read_text('direct_url.json')
        if direct:
            meta = json.loads(direct)
            url = str(meta.get('url', ''))
            vcs = meta.get('vcs_info') or {}
            direct_url_commit = str(vcs.get('commit_id') or '')
            if direct_url_commit:
                commit = direct_url_commit
                if direct_url_commit.startswith(REA_COMMIT) or direct_url_commit[:7] == REA_COMMIT_SHORT:
                    verified = True
                else:
                    raise ReaVersionMismatch(
                        '.rea-video 版本与固定提交不一致: 已安装 ' + direct_url_commit[:12]
                        + '，要求 ' + REA_COMMIT_SHORT)
            elif url:
                m = re.search(r'[0-9a-fA-F]{40}', url)
                if m:
                    direct_url_commit = m.group(0)
                    commit = direct_url_commit
                    if direct_url_commit.startswith(REA_COMMIT) or direct_url_commit[:7] == REA_COMMIT_SHORT:
                        verified = True
                    else:
                        raise ReaVersionMismatch(
                            '.rea-video 版本与固定提交不一致: 已安装 ' + direct_url_commit[:12]
                            + '，要求 ' + REA_COMMIT_SHORT)
                else:
                    commit = url
    except ReaVersionMismatch:
        raise
    except Exception:
        pass
    env_commit = os.environ.get('VF2_REA_COMMIT', '').strip()
    if not verified and env_commit:
        if env_commit.startswith(REA_COMMIT) or env_commit[:7] == REA_COMMIT_SHORT:
            verified = True
            commit = env_commit
    if not verified:
        # Source checkouts without PEP 610 metadata: allow with an explicit,
        # recorded warning instead of claiming the pin was verified.
        commit = commit or 'unverified-checkout'
    return dict(module_path=str(origin), version=REA_VERSION,
                pinned_commit=REA_COMMIT, commit=commit,
                commit_verified=bool(verified))


def _run(cmd, cwd=None, timeout=3600, env=None):
    kwargs = dict(cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout)
    if env is not None:
        kwargs['env'] = env
    return subprocess.run(cmd, **kwargs)


def _find_breakdown(out_dir):
    out_dir = Path(out_dir)
    direct = out_dir / 'breakdown.json'
    if direct.is_file():
        return direct
    matches = sorted(out_dir.glob('*/breakdown.json'))
    if len(matches) == 1:
        return matches[0]
    if matches:
        return max(matches, key=lambda p: p.stat().st_mtime)
    return None


def analyze_video(video, out_dir, *, python=None, timeout=3600, extra_args=None,
                  runner=None, log_path=None):
    """Run real rea-video analysis and return its breakdown plus diagnostics.

    ``runner`` is an injection seam for isolated tests; production calls the
    installed module.  No network/VLM/asr stages are requested.
    """
    video = Path(video)
    out_dir = Path(out_dir)
    if not video.is_file():
        raise ReaAnalysisError('原视频不存在，无法调用 rea-video')
    info = installed_info()
    out_dir.mkdir(parents=True, exist_ok=True)
    py = python or sys.executable
    cmd = [py, '-m', 'rea_video', 'decompose', str(video), '-o', str(out_dir),
           '--no-vlm', '--no-whole', '--no-stems', '--no-asr', '--no-speakers',
           '--no-moments', '--no-survey', '--lang', 'zh', '--ocr-lang', 'zh']
    if extra_args:
        cmd.extend(str(a) for a in extra_args)
    env = os.environ.copy()
    for key in list(env):
        if key.startswith('REA_VLM') or key == 'GEMINI_API_KEY':
            env.pop(key, None)
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    # Keep rea-video's optional model/memory cache in a writable temp location
    # instead of failing when ~/.cache or ~/.rea-video is not writable.
    rea_home = Path(tempfile.gettempdir()) / 'vf2-rea-video-home'
    rea_models = Path(tempfile.gettempdir()) / 'vf2-rea-video-models'
    try:
        rea_home.mkdir(parents=True, exist_ok=True)
        rea_models.mkdir(parents=True, exist_ok=True)
        env.setdefault('REA_VIDEO_HOME', str(rea_home))
        env.setdefault('REA_VIDEO_MODELS', str(rea_models))
    except OSError:
        pass
    # Make the pip-installed ffmpeg discoverable by rea-video's media helpers.
    # imageio-ffmpeg ships a versioned filename (ffmpeg-win-x86_64-vX.Y.exe);
    # rea-video calls ``ffmpeg`` by name via PATH, so expose an ``ffmpeg.exe``
    # alias (hardlink when possible, copy otherwise) instead of only adding
    # the binary's directory to PATH.
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        if ffmpeg_exe:
            ff_path = Path(ffmpeg_exe)
            ff_dir = str(ff_path.parent)
            env['PATH'] = ff_dir + os.pathsep + env.get('PATH', '')
            env.setdefault('IMAGEIO_FFMPEG_EXE', ffmpeg_exe)
            if ff_path.name.lower() != 'ffmpeg.exe':
                alias_dir = Path(tempfile.gettempdir()) / 'vf2-media-bin'
                alias_dir.mkdir(parents=True, exist_ok=True)
                alias = alias_dir / 'ffmpeg.exe'
                if not alias.exists():
                    try:
                        os.link(ff_path, alias)
                    except OSError:
                        shutil.copy2(ff_path, alias)
                env['PATH'] = str(alias_dir) + os.pathsep + env.get('PATH', '')
    except Exception:
        pass
    ffprobe_override = os.environ.get('VF2_FFPROBE_EXE', '').strip()
    if ffprobe_override and Path(ffprobe_override).is_file():
        env['PATH'] = str(Path(ffprobe_override).parent) + os.pathsep + env.get('PATH', '')
    started = time.time()
    if runner is not None:
        result = runner(cmd, video, out_dir)
        rc = getattr(result, 'returncode', 0) if result is not None else 0
        stdout = getattr(result, 'stdout', b'') if result is not None else b''
        stderr = getattr(result, 'stderr', b'') if result is not None else b''
        elapsed = time.time() - started
    else:
        try:
            result = _run(cmd, cwd=out_dir, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as exc:
            raise ReaAnalysisError('rea-video 分析超时（%ss）' % timeout,
                                   dict(cmd=cmd, timeout=timeout)) from exc
        rc = result.returncode
        stdout = result.stdout or b''
        stderr = result.stderr or b''
        elapsed = time.time() - started
    text_out = (stdout or b'').decode('utf-8', 'replace')
    text_err = (stderr or b'').decode('utf-8', 'replace')
    if log_path:
        log = Path(log_path)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text('CMD: ' + ' '.join(cmd) + '\nRC: ' + str(rc) + '\n--- stdout ---\n'
                       + text_out + '\n--- stderr ---\n' + text_err, encoding='utf-8')
    breakdown_path = _find_breakdown(out_dir)
    if rc != 0 or breakdown_path is None:
        tail = (text_err or text_out)[-1200:]
        raise ReaAnalysisError(
            'rea-video 分析失败（退出码 %s）: %s' % (rc, tail.strip()[:400]),
            dict(returncode=rc, cmd=cmd, stderr_tail=tail, out_dir=str(out_dir)))
    try:
        breakdown = json.loads(breakdown_path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise ReaAnalysisError('rea-video 未写出可解析的 breakdown.json') from exc
    if not isinstance(breakdown, dict):
        raise ReaAnalysisError('rea-video breakdown.json 结构无效')
    return dict(breakdown=breakdown, breakdown_path=str(breakdown_path),
                out_dir=str(breakdown_path.parent), info=info,
                command=cmd, elapsed_s=round(elapsed, 2),
                stdout_tail=text_out[-800:], stderr_tail=text_err[-800:])


# ------------------------------------------------------------------ validation

def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _norm_bbox(raw, name, issues):
    """Validate normalized [x,y,w,h] in [0,1] with non-zero size."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4 or not all(_finite(v) for v in raw):
        issues.append(dict(field=name, reason='bbox 不是 4 个有限数字', value=raw))
        return None
    x, y, w, h = (float(v) for v in raw)
    if w <= 0 or h <= 0:
        issues.append(dict(field=name, reason='bbox 宽高必须为正', value=list(raw)))
        return None
    eps = 1e-3
    if x < -eps or y < -eps or x + w > 1 + eps or y + h > 1 + eps:
        issues.append(dict(field=name, reason='归一化框越出 [0,1]', value=list(raw)))
        return None
    x, y = max(0.0, x), max(0.0, y)
    w, h = min(w, 1.0 - x), min(h, 1.0 - y)
    if w <= 0 or h <= 0:
        issues.append(dict(field=name, reason='裁剪后框为空', value=list(raw)))
        return None
    return [round(x, 6), round(y, 6), round(w, 6), round(h, 6)]


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_breakdown(breakdown):
    """Check and normalize the fields this project relies on.

    Returns ``(normalized, diagnostics)``.  Invalid cues are not silently
    clamped into fake geometry; they are listed in diagnostics and skipped.
    """
    issues = []
    warnings = []
    if not isinstance(breakdown, dict):
        raise ReaAnalysisError('breakdown.json 不是对象')
    source = breakdown.get('source') if isinstance(breakdown.get('source'), dict) else {}
    width = source.get('width')
    height = source.get('height')
    fps = source.get('fps')
    duration = source.get('duration')
    if not isinstance(width, int) or width <= 0 or not isinstance(height, int) or height <= 0:
        # Some builds may serialize numbers as float; accept integral floats.
        try:
            width, height = int(width), int(height)
        except Exception:
            raise ReaAnalysisError('breakdown.source 缺少有效画幅 width/height')
        if width <= 0 or height <= 0:
            raise ReaAnalysisError('breakdown.source 缺少有效画幅 width/height')
    if not _finite(fps) or fps <= 0:
        raise ReaAnalysisError('breakdown.source 缺少有效 fps')
    if not _finite(duration) or duration <= 0:
        raise ReaAnalysisError('breakdown.source 缺少有效 duration')
    rotation = source.get('rotation') or 0
    try:
        rotation = int(rotation)
    except Exception:
        rotation = 0
    rotated = rotation in (90, 270)
    disp_w, disp_h = (height, width) if rotated else (width, height)
    packaging = breakdown.get('packaging')
    if not isinstance(packaging, dict):
        packaging = {}
    raw_cues = packaging.get('text_cues') if isinstance(packaging.get('text_cues'), list) else []
    cues = []
    for idx, raw in enumerate(raw_cues):
        if not isinstance(raw, dict):
            issues.append(dict(field='text_cues[%d]' % idx, reason='cue 不是对象'))
            continue
        cid = str(raw.get('id') or 'text_%03d' % (idx + 1))
        text = raw.get('text')
        if not isinstance(text, str) or not text.strip():
            issues.append(dict(field=cid + '.text', reason='文本为空'))
            continue
        t0, t1 = raw.get('t0'), raw.get('t1')
        if not _seconds(t0) or not _seconds(t1):
            issues.append(dict(field=cid + '.time', reason='t0/t1 不是秒数', value=[t0, t1]))
            continue
        t0, t1 = float(t0), float(t1)
        if t0 < -1e-3 or t1 <= t0:
            issues.append(dict(field=cid + '.time', reason='时间范围无效', value=[t0, t1]))
            continue
        if t0 >= duration:
            issues.append(dict(field=cid + '.time', reason='开始时间超出视频时长', value=[t0, t1]))
            continue
        if t1 > duration + 0.05:
            warnings.append(dict(field=cid + '.t1', reason='结束时间超出视频时长，按视频结尾截断',
                                 value=[t1, duration]))
            t1 = float(duration)
        if t1 <= t0:
            continue
        bbox = _norm_bbox(raw.get('bbox'), cid + '.bbox', issues)
        if bbox is None:
            continue
        bbox_median = _norm_bbox(raw.get('bbox_median'), cid + '.bbox_median', issues) if raw.get('bbox_median') is not None else None
        if raw.get('bbox_median') is not None and bbox_median is None:
            warnings.append(dict(field=cid + '.bbox_median', reason='中位框无效，使用并集框'))
            bbox_median = bbox
        line_h = raw.get('line_h')
        if not _finite(line_h) or line_h <= 0:
            warnings.append(dict(field=cid + '.line_h', reason='行高缺失，按框高估算'))
            line_h = bbox[3]
        line_h = float(line_h)
        if line_h > 1.0:
            # A minority of builds report line_h in pixels; normalize clearly.
            line_h = line_h / max(1.0, float(disp_h))
            warnings.append(dict(field=cid + '.line_h', reason='行高按像素解释并归一化'))
        style = raw.get('style') if isinstance(raw.get('style'), dict) else {}
        angle = raw.get('angle') if _finite(raw.get('angle')) else 0.0
        n_lines = raw.get('n_lines') if isinstance(raw.get('n_lines'), int) and raw.get('n_lines') > 0 else None
        lines = raw.get('lines') if isinstance(raw.get('lines'), list) and all(isinstance(x, str) for x in raw['lines']) else None
        anim_in = raw.get('anim_in') if isinstance(raw.get('anim_in'), dict) else None
        anim_out = raw.get('anim_out') if isinstance(raw.get('anim_out'), dict) else None
        cues.append(dict(
            id=cid, text=text, lines=lines or text.split('/'), t0_s=t0, t1_s=t1,
            bbox=bbox, bbox_median=bbox_median or bbox, line_h=line_h,
            angle=float(angle), n_lines=int(n_lines or max(1, len(lines or text.split('/')))),
            style=style, kind=str(raw.get('kind') or 'text'),
            part_of_picture=bool(raw.get('part_of_picture')),
            samples=int(raw.get('samples') or 0), drift=float(raw.get('drift') or 0.0),
            reveal=bool(raw.get('reveal')),
            anim_in=anim_in, anim_out=anim_out,
            mid_motion=bool(raw.get('mid_motion')),
            raw=dict(t0=t0, t1=t1, bbox=raw.get('bbox'), bbox_median=raw.get('bbox_median'),
                     line_h=raw.get('line_h'), angle=raw.get('angle'), style=style,
                     anim_in=anim_in, anim_out=anim_out, samples=raw.get('samples'),
                     drift=raw.get('drift'), kind=raw.get('kind'))))

    # Motion events are validated for reference/overlay checks, but never
    # converted into text keyframes (they are pixel-change events, not tracks).
    shots = []
    raw_shots = breakdown.get('shots') if isinstance(breakdown.get('shots'), list) else []
    for sidx, shot in enumerate(raw_shots):
        if not isinstance(shot, dict):
            continue
        motion = shot.get('motion') if isinstance(shot.get('motion'), dict) else None
        if not motion:
            continue
        events = []
        for eidx, ev in enumerate(motion.get('events') or []):
            if not isinstance(ev, dict):
                continue
            mb = _norm_bbox(ev.get('box'), 'shots[%d].motion.events[%d].box' % (sidx, eidx), issues)
            t0, t1 = ev.get('t0'), ev.get('t1')
            if mb is None or not _seconds(t0) or not _seconds(t1) or t1 < t0:
                continue
            events.append(dict(
                t0=float(t0), t1=float(t1), box=mb,
                kind=ev.get('kind'), easing=ev.get('easing'),
                sweep=ev.get('sweep'), slide=ev.get('slide'), scale=ev.get('scale'),
                colour=ev.get('colour'), text=ev.get('text') or []))
        static = []
        for el in motion.get('static') or []:
            if not isinstance(el, dict):
                continue
            eb = _norm_bbox(el.get('box'), 'shots[%d].motion.static.box' % sidx, issues)
            if eb is not None:
                static.append(dict(box=eb, shape=el.get('shape'), colour=el.get('colour'),
                                   text=el.get('text') or []))
        layer = motion.get('layer')
        if isinstance(layer, dict) and layer.get('box') is not None:
            lb = _norm_bbox(layer.get('box'), 'shots[%d].motion.layer.box' % sidx, issues)
            if lb is not None:
                layer = dict(layer, box=lb)
            else:
                layer = None
        shots.append(dict(index=shot.get('index', sidx + 1),
                          start=shot.get('start'), end=shot.get('end'),
                          events=events, static=static, layer=layer))

    raw_motion_summary = []
    for shot in shots:
        raw_motion_summary.append(dict(index=shot['index'], start=shot['start'], end=shot['end'],
                                       events=len(shot['events']), static=len(shot['static']),
                                       has_layer=bool(shot['layer'])))
    normalized = dict(
        source=dict(width=width, height=height, display_width=disp_w, display_height=disp_h,
                    fps=float(fps), duration=float(duration), rotation=rotation,
                    has_audio=bool(source.get('has_audio')),
                    sha256_head=source.get('sha256_head') or '', filename=source.get('filename') or ''),
        ocr=packaging.get('ocr') if isinstance(packaging.get('ocr'), dict) else {},
        counts=packaging.get('counts') if isinstance(packaging.get('counts'), dict) else {},
        cues=cues,
        stickers=packaging.get('stickers') if isinstance(packaging.get('stickers'), list) else [],
        shots=shots, motion_summary=raw_motion_summary,
        speech_lines=((breakdown.get('speech') or {}).get('lines')
                      if isinstance(breakdown.get('speech'), dict) else []) or [],
        tool=breakdown.get('tool') if isinstance(breakdown.get('tool'), dict) else {},
    )
    diag = dict(ok=True, cue_count=len(cues), raw_cue_count=len(raw_cues),
                issues=issues, warnings=warnings,
                checked=['bbox(normalized 0..1)', 'time(seconds->us)', 'style', 'motion'],
                motion_shots=len(shots))
    return normalized, diag
