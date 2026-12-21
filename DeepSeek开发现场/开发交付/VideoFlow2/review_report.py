"""Render a self-contained, offline review report. No file or network access."""

from html import escape
import math
import re


def _text(value, default=""):
    if value is None:
        return default
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    return default


def _h(value, default=""):
    return escape(_text(value, default), quote=True)


def _rows(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _image(value):
    # Restrict to a single raster filename under frames. Exclude URL escapes,
    # separators, query strings and fragments.
    if isinstance(value, str) and re.fullmatch(
        r"frames/[A-Za-z0-9_-]+\.(?:jpe?g|png|webp)", value, re.IGNORECASE | re.ASCII
    ):
        return value
    return ""


def _time(value):
    try:
        seconds = float(value)
        if not math.isfinite(seconds) or seconds < 0:
            return ""
        whole = int(seconds)
        return f"{whole // 60:02d}:{whole % 60:02d}"
    except (TypeError, ValueError, OverflowError):
        return ""


def render(report: dict) -> str:
    """Return a complete HTML document suitable for opening locally."""
    r = report if isinstance(report, dict) else {}
    status = _text(r.get("status"), "未核验")
    tone = {"必须修改": "danger", "建议复核": "warn", "检查通过": "good"}.get(status, "neutral")
    if status not in ("必须修改", "建议复核", "检查通过", "未核验"):
        status = "未核验"
    title = _h(r.get("title"), "未命名文案")
    findings = _rows(r.get("findings"))
    local = [f for f in findings if not _text(f.get("code")).startswith("EXT_")]
    external = [f for f in findings if _text(f.get("code")).startswith("EXT_")]
    checks = _rows(r.get("checks"))
    frames = _rows(r.get("frames"))
    parts = []
    add = parts.append
    add("""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>VideoFlow · 内容审查</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#243247;font:15px/1.6 system-ui,-apple-system,"Microsoft YaHei",sans-serif}
main{max-width:1000px;margin:auto;padding:24px 18px 36px}header,section{background:white;border:1px solid #dce2ea;border-radius:12px;padding:20px;margin-bottom:14px}
header{border-top:4px solid #365c87}.eyebrow,.muted,footer{color:#58677b;font-size:13px}.eyebrow{font-weight:650;letter-spacing:.08em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(23px,4vw,34px);line-height:1.3;overflow-wrap:anywhere;margin:5px 0 10px}h2{font-size:19px;margin-bottom:12px}h3{font-size:16px}
.badge{display:inline-block;border-radius:20px;padding:3px 11px;font-size:14px;font-weight:650;background:#e8edf3;color:#394b61}
.danger{background:#fce5e5;color:#922d2d}.warn{background:#fff0d2;color:#78500c}.good{background:#dff3e8;color:#195c3b}
.meta{display:flex;flex-wrap:wrap;gap:4px 18px;margin-top:10px;overflow-wrap:anywhere}.item{border-top:1px solid #e2e7ee;padding:12px 0;overflow-wrap:anywhere}.item:first-of-type{border-top:0}
.item p{margin-top:4px}.line{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}.suggest{background:#f3f6fa;border-radius:7px;padding:8px 10px}
.frames{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(210px,100%),1fr));gap:10px}
figure{margin:0;border:1px solid #dce2ea;border-radius:8px;overflow:hidden}figure img{display:block;width:100%;height:155px;object-fit:contain;background:#eef1f5}
figcaption{padding:8px;overflow-wrap:anywhere}details{padding:6px 9px}summary{cursor:pointer;color:#365c87}details img{height:auto;max-height:75vh;object-fit:contain}
dl{display:grid;grid-template-columns:minmax(70px,auto) 1fr;gap:4px 14px;margin:0}dt{color:#58677b}dd{margin:0;overflow-wrap:anywhere}
footer{padding:0 4px;overflow-wrap:anywhere}p,span,dd,dt{overflow-wrap:anywhere}
@media(max-width:550px){main{padding:10px 8px}header,section{padding:13px;border-radius:8px}}
@media print{body{background:white;color:black}main{max-width:none;padding:0}header,section,figure,.item{break-inside:avoid;border-color:#aaa}header,section{padding:10px;margin-bottom:8px}.badge{border:1px solid #888}details{display:none}}
</style></head><body><main>""")
    add(f'<header><div class="eyebrow">VideoFlow · 内容审查</div><h1>{title}</h1><span class="badge {tone}">{_h(status)}</span>')
    add('<div class="meta muted">')
    if r.get("filename"):
        add(f'<span>原文件 {_h(r.get("filename"))}</span>')
    if r.get("created"):
        add(f'<span>生成时间 {_h(r.get("created"))}</span>')
    add('</div><p class="muted">结果仅供人工终审，请结合原文和视频确认。</p></header>')
    rev=r.get('revision')
    if isinstance(rev,dict):
        add('<section><h2>精修复审</h2>')
        add(f'<p class="muted">上版 {_h(rev.get("previous_filename"))} · {_h(rev.get("previous_id"))} · {_h(rev.get("script_mode"))}</p>')
        if rev.get('previous_sha256')==r.get('sha256'):add('<p>两次文件内容相同，请确认是否选中了最新导出。</p>')
        for key,name in [('new','本次新增'),('repeated','再次检出'),('not_detected','上次提示，本次未再检出'),('incomparable','本次无法对照')]:
            group=_rows(rev.get(key))
            add(f'<details{" open" if group else ""}><summary>{name} · {len(group)}</summary>')
            for f in group:
                x=f.get('current') or f.get('previous') or f
                if isinstance(x,dict):
                    add(f'<p>{_h(x.get("location"))}　{_h(x.get("message"))}</p>')
                if f.get('reason'):add(f'<p class="muted">{_h(f["reason"])}</p>')
            add('</details>')
        add('<p class="muted">'+_h(rev.get('note'))+'</p></section>')
    add(f'<section><h2>本地检查 · {len(local)} 项提示</h2>')
    if not local:
        add('<p class="muted">本地检查未记录具体问题，请结合下方检查覆盖情况判断。</p>')
    for index, f in enumerate(local+external):
        if index == len(local):
            add(f'</section><section><h2>外部复核 · {len(external)} 条建议</h2>')
            add('<p class="muted">不同检查可能指向同一个问题。外部建议仅供参考，不会自动改稿或通过终审。</p>')
        sev = _text(f.get("severity"), "建议复核")
        cls = "danger" if sev == "必须修改" else "warn"
        add(f'<article class="item"><div class="line"><span class="badge {cls}">{_h(sev)}</span><h3>{_h(f.get("category"), "未分类")}</h3></div>')
        loc = _h(f.get("location"))
        code = _h(f.get("code"))
        if loc or code:
            add(f'<p class="muted">{("位置 " + loc) if loc else ""} {("编号 " + code) if code else ""}</p>')
        add(f'<p>{_h(f.get("message"), "未提供问题说明")}</p>')
        if f.get("suggestion"):
            add(f'<p class="suggest">修改建议 {_h(f.get("suggestion"))}</p>')
        add('</article>')
    add('</section>')
    speech=_rows(r.get('speech'))
    if speech:
        add('<section><h2>口播转写</h2><p class="muted">以下为本地识别的普通话片段。请按时间回听原片，核对同音词和数字。</p><dl>')
        for s in speech:
            add(f'<dt>{_h(s.get("start"))}–{_h(s.get("end"))} 秒</dt><dd>{_h(s.get("text"))}</dd>')
        add('</dl></section>')
    add('<section><h2>检查覆盖与未完成项</h2>')
    if not checks:
        add('<p class="muted">未提供检查记录。</p>')
    for c in checks:
        state = _text(c.get("status"), "未核验")
        cls = {"已检查": "good", "未核验": "warn"}.get(state, "neutral")
        add(f'<div class="item"><div class="line"><h3>{_h(c.get("name"), "未命名检查")}</h3><span class="badge {cls}">{_h(state)}</span></div>')
        if c.get("detail"):
            add(f'<p class="muted">{_h(c.get("detail"))}</p>')
        add('</div>')
    add('</section>')
    valid_frames = [(f, _image(f.get("image"))) for f in frames]
    valid_frames = [(f, path) for f, path in valid_frames if path]
    if valid_frames:
        add('<section><h2>样帧预览</h2><div class="frames">')
        for f, path in valid_frames:
            label = _h(f.get("label"), "样帧")
            time = _time(f.get("time"))
            add(f'<figure><img src="{_h(path)}" alt="{label}" loading="lazy"><figcaption>{label} {time}</figcaption><details><summary>放大查看</summary><img src="{_h(path)}" alt="{label}"></details></figure>')
        add('</div></section>')
    metrics = r.get("metrics")
    if isinstance(metrics, dict) and metrics:
        add('<section><h2>检查数据</h2><dl>')
        for key, value in metrics.items():
            add(f'<dt>{_h(key)}</dt><dd>{_h(value)}</dd>')
        add('</dl></section>')
    add('<footer>本地报告')
    if r.get("id"):
        add(f' · 报告编号 {_h(r.get("id"))}')
    add('</footer></main></body></html>')
    return "".join(parts)
