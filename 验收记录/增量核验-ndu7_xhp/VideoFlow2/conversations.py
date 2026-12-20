"""Local transcript of user-facing messages only, independent of provider clients."""
from datetime import datetime
from html import escape
from pathlib import Path
import json, logging, os, re, uuid
from core import HOME,put,read

ROOT=HOME.parent
FOLDER='模型对话'
PAGE='对话记录.html'

def remember(provider,channel,model,prompt,reply,*,session='',pictures=(),timestamp=None,source=''):
    # An archive error must never cause a second model request or discard the reply.
    try:
        now=timestamp or datetime.now().astimezone()
        ident=now.strftime('%Y%m%d-%H%M%S-%f-')+uuid.uuid4().hex[:8]
        folder=ROOT/FOLDER
        folder.mkdir(exist_ok=True)
        if folder.resolve().parent!=ROOT.resolve():raise ValueError('对话目录异常')
        names=[]
        for i,picture in enumerate(pictures):
            name=f'{ident}-{i}.jpg'
            with (folder/name).open('xb') as f:f.write(picture)
            names.append(name)
        match=re.search(r'"id"\s*:\s*"([0-9a-f]{18})"',prompt)
        report=match[1] if match else ''
        item=dict(time=now.isoformat(timespec='seconds'),provider=provider,channel=channel,model=model,
                  report=report,session=session,prompt=prompt,reply=reply,images=names,source=source)
        put(folder/(ident+'.json'),item)
        return refresh()
    except Exception as exc:
        logging.warning('本地对话存档未完成 %s',type(exc).__name__)
        return None

def imported(folder,provider,reply,report_id):
    # Use the exact handoff we saved before the user switched to the desktop app.
    dest=Path(folder)/(provider+'桌面复核')
    prompt=dest/'提示词.txt'
    if not prompt.is_file() or prompt.is_symlink() or dest.resolve().parent!=Path(folder).resolve():
        return
    text=prompt.read_text(encoding='utf-8')
    if report_id not in text:return
    image=dest/'Gemini-审查图.jpg'
    pictures=[image.read_bytes()] if provider=='Gemini' and image.is_file() and not image.is_symlink() and '附图编号与秒数' in text else []
    remember(provider,'手动导入','',text,reply,pictures=pictures,source='记录的是准备好的材料和粘贴的回答，实际发送内容以桌面版为准。')

HEAD="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>VideoFlow · 对话记录</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#172d36;background:#f3f6f6;font:15px/1.7 system-ui,"Microsoft YaHei",sans-serif}
main{width:min(920px,100%);margin:auto;padding:26px 18px}h1{margin:2px 0 5px;font-size:28px}
header{margin:0 0 24px}b{color:#066858}.meta,small{color:#516777;font-size:13px;overflow-wrap:anywhere}
details{background:#fff;border:1px solid #dbe5e5;border-radius:15px;margin-bottom:16px}
summary{cursor:pointer;padding:16px 20px;overflow-wrap:anywhere}summary:hover{color:#007562}
.thread{border-top:1px solid #e5ebec;padding:18px 20px}
.bubble{background:#ecf1fb;border-radius:15px 15px 2px 15px;margin:12px 0 18px 9%;padding:14px 18px;overflow-wrap:anywhere}
.reply{margin:12px 9% 0 0;background:#eef7f3;border-radius:15px 15px 15px 2px}
.reply p{margin:9px 0}article+article{border-top:1px solid #d1e5df;padding-top:10px;margin-top:10px}
.raw{white-space:pre-wrap;font:inherit;overflow-wrap:anywhere;margin:6px 0 0}
img{max-width:100%;max-height:360px;display:block;margin-top:14px}
.bubble details{margin:12px 0 0;background:transparent;border:none} .bubble summary{padding:0;color:#416858}
@media(max-width:560px){main{padding:14px 8px}.thread,summary{padding:11px}.bubble{padding:11px;margin:12px 0}}
</style><main><header><b>VideoFlow</b><h1>对话记录</h1>
<div class="meta">仅保存在这台电脑。点击展开，可按 Ctrl + F 搜索报告编号或会话 ID。</div></header>"""

def h(value):return escape(str(value),quote=True)

def turn(item,expanded):
    name=h(item['provider'])
    info=h(' · '.join(x for x in (item['channel'],item.get('model'),item.get('report')) if x))
    lines=['<details'+(' open' if expanded else '')+'><summary><b>'+name+'</b>　'+info+
           '<br><small>'+h(item['time'].replace('T',' '))+'</small></summary><div class="thread">']
    for extra in [item.get('source'),('Harness 会话 ID　'+item['session']) if item.get('session') else '']:
        if extra:lines.append('<div class="meta">'+h(extra)+'</div>')
    lines.append('<div class="bubble"><b>提交的任务</b><div class="raw">'+h(item['prompt'])+'</div>')
    for filename in item.get('images',[]):
        if re.fullmatch(r'[0-9a-f-]+\.jpg',filename):
            lines.append(f'<a href="{FOLDER}/{filename}"><img loading="lazy" alt="查看审查图" src="{FOLDER}/{filename}"></a>')
    lines.append('</div><div class="bubble reply"><b>'+name+' 的回答</b>')
    reply=item['reply']
    try:parsed=json.loads(reply)
    except (ValueError,RecursionError):parsed=None
    rows=parsed.get('findings') if isinstance(parsed,dict) else None
    if isinstance(rows,list) and all(isinstance(row,dict) for row in rows):
        if not rows:lines.append('<p>本次回答没有列出问题。</p>')
        for row in rows:
            lines.append('<article><strong>'+h(row.get('location',''))+'</strong><p>'+h(row.get('message',''))+'</p><p>'+h(row.get('suggestion',''))+'</p></article>')
        lines.append('<details><summary>查看原始回答</summary><div class="raw">'+h(reply)+'</div></details>')
    else:lines.append('<div class="raw">'+h(reply)+'</div>')
    return ''.join(lines)+'</div></div></details>'

def refresh():
    output=ROOT/PAGE
    entries=[]
    for file in sorted((ROOT/FOLDER).glob('*.json'),reverse=True):
        if file.is_symlink() or not re.fullmatch(r'[0-9a-f-]+\.json',file.name):continue
        try:entries.append(turn(read(file),not entries))
        except (ValueError,KeyError,OSError,TypeError,AttributeError):continue
    html=HEAD+(''.join(entries) or '<p>还没有对话。收到模型回答或导入桌面回答后会显示在这里。</p>')+'</main></html>'
    tmp=output.with_name('.'+uuid.uuid4().hex)
    tmp.write_text(html,encoding='utf-8')
    os.replace(tmp,output)
    return output
