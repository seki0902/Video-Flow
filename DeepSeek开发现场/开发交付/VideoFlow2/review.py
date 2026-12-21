"""Offline audit for a draft text, an image or an exported video. Never edit inputs."""
import argparse, json, os, sys, re, uuid
from datetime import datetime
from pathlib import Path
from core import HOME, digest, put, read, short
import editor, review_report
from review_text import find, check, parts, audit_text

VIDEO={'.mp4','.mov','.m4v','.webm','.mkv'}
PICTURE={'.jpg','.png','.jpeg','.webp','.bmp'}
SUPPORTED=VIDEO|PICTURE|{'.json','.txt'}
REPORT='审查报告.html'
DATA='审查结果.json'
def finish(report,folder):
    findings=report['findings']
    findings.sort(key=lambda f:f['severity']!='必须修改')
    report['status']=('必须修改' if any(f['severity']=='必须修改' for f in findings) else
                      '建议复核' if findings or any(x['status']=='建议复核' for x in report['checks']) else
                      '未核验' if any(x['status']=='未核验' for x in report['checks']) else '检查通过')
    html=review_report.render(report)
    put(folder/DATA,report)
    tmp=folder/('.report-'+uuid.uuid4().hex)
    tmp.write_text(html,encoding='utf8')
    os.replace(tmp,folder/REPORT)
    return report

def summary(r):
    local=[x for x in r['findings'] if not x['code'].startswith('EXT_')]
    external=len(r['findings'])-len(local)
    nums=[sum(x['severity']==v for x in local) for v in ('必须修改','建议复核')]
    missing=[x['name'] for x in r['checks'] if x['status']=='未核验']
    if any(c['status']=='已导入' for c in r['checks']):
        lines=[f"{r['status']} · 本地必改 {nums[0]}，本地建议 {nums[1]}，外部建议 {external}"]
    else:
        lines=[f"本地审查 · {r['status']}（必须修改 {nums[0]}，建议复核 {nums[1]}）"]
    lines.extend(f"{x['severity']} · {x['location']}  {x['message']}" for x in r['findings'][:8])
    if missing:lines.append('未核验 · '+'、'.join(missing))
    return '\n'.join(lines)[:1600]

def input_text(source):
    if source.stat().st_size>1000000:raise ValueError('输入文字文件超过 1 MB。')
    return source.read_text(encoding='utf-8-sig').strip()

def review(source,folder,*,script=None,proof='',reference='',timing=None,assets=None,
           light=True,ocr=True,link='',source_error='',source_checks=None):
    source=Path(source).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in SUPPORTED:
        raise ValueError('请选择文案、图片或导出的成片。')
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=False)
    start_stat=source.stat()
    fingerprint=digest(source)
    media=source.suffix.lower() in VIDEO|PICTURE
    r=dict(title=source.stem,filename=source.name,created=datetime.now().astimezone().isoformat(timespec='seconds'),
           findings=[],checks=[],metrics={},frames=[],sha256=fingerprint)
    doc=None
    items=[]
    if not media:script=source
    r['script_supplied']=bool(script)
    if script:
        script=Path(script)
        text=input_text(script)
        if script.suffix.lower()=='.json':
            try:
                doc=editor.parse(text)
                items=list(parts(doc))
                if doc.get('slots'):
                    first=doc['slots'][0]
                    r['title']=next((run.get('text','') for run in first.get('runs',[]) if run.get('text')),'')[:65]
                else:
                    if not str(doc.get('title','')).strip():raise ValueError('标题为空。')
                    r['title']=doc['title']
            except ValueError as e:
                doc=None
                find(r,'文案格式','FORMAT','全文',str(e)[:260],'核对 JSON、标题、正文和表格结构。',True)
        elif script.suffix.lower()=='.txt':
            lines=[s.strip() for s in text.splitlines() if s.strip()]
            if not lines:find(r,'文案格式','EMPTY','全文','没有文字。','请补入文案。',True)
            else:
                r['title']=lines[0][:65]
                items=[('标题' if i==0 else f'第{i+1}行',x) for i,x in enumerate(lines)]
        else:raise ValueError('对照文案仅支持 TXT 或 JSON。')
    visual=[]
    if media:
        try:
            from review_media import inspect
            visual=inspect(r,source,folder,doc,timing,assets,ocr)
            if not doc and items and visual:
                from review_text import norm
                samples=[norm(s) for _,s in visual]
                misses=[(pos,s) for pos,s in items if not any(norm(s) in hay for hay in samples)]
                for pos,s in misses[:8]:
                    find(r,'成片文字','OCR_DIFF',pos,f'未在抽样帧中完整匹配“{s[:60]}”。','确认是否有意改动、识别误差或遗漏。')
                check(r,'成片与文案',f'按行核对，匹配 {len(items)-len(misses)} / {len(items)} 行。')
        except Exception as e:
            check(r,'媒体检测','无法完成本次媒体分析，已保留其余结果。'+type(e).__name__,'未核验')
        if light and source.suffix.lower() in VIDEO:
            from review_speech import inspect as inspect_speech
            inspect_speech(r,source,'\n'.join(s for _,s in items),proof)
        check(r,'视觉复审','人物、品牌和动效需人工回看原片。DeepSeek 仅复核文字。','未核验')
    if link:
        check(r,'公开来源',link+'  '+(source_error or '已提取网页可见文字，需确认发布日期、来源身份及适用范围。'),'未核验' if source_error else '已检查')
    if source_checks:r['checks'].extend(source_checks)
    if len(proof)>50000:
        check(r,'依据长度','逐条数字和日期只对照前 50000 字，后续内容请分批核对。','未核验')
    from_ocr=not items and bool(visual)
    if from_ocr:
        seen=set()
        for where,s in visual:
            for line in s.splitlines():
                if line and line not in seen:
                    seen.add(line);items.append((where,line))
        # Without a confirmed script, OCR is advisory.
    audit_text(r,items,proof,reference,doc,light,ocr=from_ocr)
    if script and not doc and items and len(items)>1:
        from review_text import COUNT,chinese_num
        m=COUNT.search(items[0][1])
        if m and chinese_num(m[1]) and chinese_num(m[1])!=len(items)-1:
            find(r,'数量一致性','COUNT','标题',f'标题写“{m[0]}”，其后有 {len(items)-1} 行。','按首行标题、其余每行一条估算，请检查分组。')
    if not media and doc:
        try:
            from review_media import measure_layout
            measure_layout(r,doc,folder)
        except ValueError as exc:
            find(r,'排版','LAYOUT','程序排版',str(exc)[:140],'按段拆分后重试。',True)
        except Exception as e:check(r,'版面坐标',type(e).__name__,'未核验')
    if (start_stat.st_size,start_stat.st_mtime_ns)!=(source.stat().st_size,source.stat().st_mtime_ns):
        check(r,'版本一致性','文件在审查期间发生变化，请重新检查。','未核验')
        find(r,'版本','CHANGED','整片','审查时源文件发生变化。','等导出结束后重试。')
    # Bind an optional second opinion to the exact media, text and facts.
    r['id']=short(json.dumps([fingerprint,items,proof,reference,link,uuid.uuid4().hex],ensure_ascii=False),18)
    r['copy']=[list(x) for x in items]
    r['evidence']=proof[:50000]
    r['source_url']=link
    r['reference']=reference[:6000]
    return finish(r,folder)

def standalone(path,*,script=None,proof='',reference='',url='',output=None,light=True,ocr=True):
    path=Path(path)
    output=Path(output or HOME.parent/'审查结果')
    folder=output/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
    error='';checks=[]
    if url:
        from review_sources import retrieve_many
        page,checks=retrieve_many(url)
        proof=(proof+'\n'+page).strip()
        if not page or any(c['status']=='未核验' for c in checks):
            error='部分或全部网页未能读取，只采用已取得的正文。'
    review(path,folder,script=script,proof=proof,reference=reference,light=light,ocr=ocr,
           link=url,source_error=error,source_checks=checks)
    return folder

def main():
    p=argparse.ArgumentParser(description='本地文案、图片与视频审查')
    p.add_argument('source',type=Path)
    p.add_argument('--script',type=Path,help='对照 JSON 或 TXT')
    p.add_argument('--evidence',type=Path,help='事实原文 TXT')
    p.add_argument('--reference',type=Path,help='参考文案 TXT')
    p.add_argument('--url',default='',help='主动联网读取此公开 HTTPS 网页')
    p.add_argument('--output',type=Path)
    p.add_argument('--no-ocr',action='store_true')
    p.add_argument('--no-model',action='store_true')
    a=p.parse_args()
    out=standalone(a.source,script=a.script,proof=input_text(a.evidence) if a.evidence else '',
                   reference=input_text(a.reference) if a.reference else '',url=a.url,
                   light=not a.no_model,ocr=not a.no_ocr,output=a.output)
    print(summary(read(out/DATA)))
    print(out/REPORT)
if __name__=='__main__':main()
