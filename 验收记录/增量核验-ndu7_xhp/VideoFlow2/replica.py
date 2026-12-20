"""Reusable page geometry, text fitting, local comparisons and verified template storage."""
import copy, json, re, shutil, tempfile, os
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps
import numpy as np
from core import digest, read, put, short
import replica_vision as vision
from layout import Page

MANIFEST='复刻.json'
VERSION=3
def center(slot):
    x,y,r,b=slot['rect']
    return (x+r)/2,(y+b)/2

def classify(slots,size):
    """Identify roles from row/column geometry, never from a fixed theme's coordinates."""
    w,h=size
    rows=[]
    for s in sorted(slots,key=lambda a:center(a)[1]):
        if not rows or abs(center(s)[1]-center(rows[-1][0])[1])>.49*max(s['n'],rows[-1][0]['n']):
            rows.append([])
        rows[-1].append(s)
    for row in rows:row.sort(key=lambda s:s['rect'][0])
    slots[:]=[s for row in rows for s in row]
    first=rows[0]
    if len(rows)>2 and center(first[0])[1]<.115*h and (
            max(s['n'] for s in first)<.8*max(s['n'] for s in slots) or len(first)>1):
        rows.pop(0)
        for s in first:
            s['role']='page' if re.fullmatch(r'\d+\s*[/／]\s*\d+',s['text']) else 'brand'
    if len(rows)>2 and len(rows[-1])==1 and center(rows[-1][0])[1]>.885*h:
        rows.pop()[0]['role']='footer'
    grid=[r for r in rows if len(r)==3]
    is_table=len(grid)>=2 and all(max(r[j]['rect'][0] for r in grid)-min(r[j]['rect'][0] for r in grid)<w*.095
                                    for j in range(3))
    if is_table:
        for i,row in enumerate(grid):
            for j,s in enumerate(row):
                s.update(role='header' if i==0 else 'cell',row=i-1,col=j)
        other=[s for row in rows if row not in grid for s in row]
        for s in other:
            s['role']='title' if center(s)[1]<center(grid[0][0])[1] else 'footer'
    else:
        if len(rows)>1:
            header=rows.pop(0)
            while len(rows)>1 and len(rows[0])==1 and abs(rows[0][0]['n']/header[0]['n']-1)<.19 and (
                    center(rows[0][0])[1]-center(header[-1])[1]<1.85*header[0]['n']
                    and center(rows[0][0])[1]<h*.4):
                header.extend(rows.pop(0))
            for s in header:s['role']='title'
        for i,row in enumerate(rows):
            if len(row)>1 and re.fullmatch(r'[0-9一二三四五六七八九十]+[.、]?',row[0]['text']) and center(row[0])[0]<w*.28:
                row[0].update(role='number',row=i)
            for s in row:
                if 'role' not in s:s.update(role='body',row=i)
    for s in slots:
        cx,cy=center(s)
        l,t,r,b=s['rect']
        align='left'
        if abs(cx-w/2)<w*.042 or s['role']=='number':align='center'
        if s['role']=='page':align='right'
        same=[a for a in slots if a is not s and abs(center(a)[1]-cy)<max(a['n'],s['n'])*.48]
        after=[a['rect'][0] for a in same if center(a)[0]>cx]
        before=[a['rect'][2] for a in same if center(a)[0]<cx]
        left=max(before,default=0)+w*.023
        right=min(after,default=w)-w*.035
        if align=='center':
            span=2*min(cx-left,right-cx)
            if s['role']=='number':span=min(span,s['n']*1.8)
        elif align=='right':span=r-left
        else:span=right-l
        if s['role'] in ('header','cell'):
            # Respect the next column even when the neighbour's text is short.
            span=right-l-w*.02
            align='left'
        up=[a['rect'][3] for a in slots if a['rect'][3]<=t and a['rect'][2]>l and a['rect'][0]<r]
        down=[a['rect'][1] for a in slots if a['rect'][1]>=b and a['rect'][2]>l and a['rect'][0]<r]
        height=b-t+min(t-max(up,default=0),min(down,default=h)-b,2.75*s['n'])
        s.update(align=align,span=int(max(r-l+2,span)),limit=int(max(b-t,height-3)))
    if is_table:return 'table'
    if any(s['role']=='number' for s in slots):return 'steps'
    return 'list' if sum(s['role']=='body' for s in slots)>2 else 'quote'

def wrap(text,font,width):
    result=[]
    for line in text.splitlines():
        acc=''
        for ch in line:
            if acc and font.getlength(acc+ch)>width:
                result.append(acc);acc=''
            acc+=ch
        if acc.strip():result.append(acc)
    return result

def put_text(page,s,text,hot='',accent=None):
    if not text.strip():return
    w,h=page.base.size
    l,t,r,b=s['rect']
    cx,cy=center(s)
    key=s['font']
    if key.startswith(('arial','segoe')) and not text.isascii():
        key='msyhbd.ttc' if key in vision.BOLD else 'msyh.ttc'
    size=s['n']
    for n in range(size,max(10,round(size*.6))-1,-1):
        f=vision.face(key,n)
        lines=wrap(text,f,s['span'])
        sizes=[f.getbbox(v,anchor='lt') for v in lines]
        heights=[q[3]-q[1] for q in sizes]
        gap=round(n*.20)
        total=sum(heights)+gap*(len(lines)-1)
        if lines and total<=s['limit']+3 and max(e-a for a,_,e,_ in sizes)<=s['span']+2:break
    else:raise ValueError(f'原片位置放不下“{text[:20]}”，请缩短这一行或拆页。没有截断。')
    y=round(cy-total/2)
    for line,box,ht in zip(lines,sizes,heights):
        a,_,e,_=box
        bounds=f.getmask(line,mode='L').getbbox() or (0,0,e-a,ht)
        x=round({'center':cx-(bounds[0]+bounds[2])/2,'left':l-bounds[0],'right':r-bounds[2]}[s['align']])-a
        if x+a<0 or y<0 or x+e>w or y+ht>h:raise ValueError('文字超出原画幅，请缩短文案。')
        for prev in page.layers:
            left,top,right,bot=prev['rect']
            if min(x+e,right)-max(x+a,left)>2 and min(y+ht,bot)-max(y,top)>2:
                raise ValueError('换字后文字会重叠，请缩短“'+text[:18]+'”。')
        page.label(x,y,line,n,s['ink'],key,s['at'],hot,accent)
        page.layers.append(dict(text=line,rect=[x+a,y,x+e,y+ht],font=key,n=n,ink=s['ink'],at=s['at'],role=s['role']))
        y+=ht+gap

def spread(values,slots):
    """More source lines than slots are fitted as explicit line breaks, never discarded."""
    if not slots:
        if any(values):raise ValueError('原版没有对应文字位置，请检查文案结构。')
        return []
    if len(values)<=len(slots):return values+['']*(len(slots)-len(values))
    return ['\n'.join(values[i*len(values)//len(slots):(i+1)*len(values)//len(slots)]) for i in range(len(slots))]

def values_for(spec,doc,i):
    slots=spec['slots']
    d=doc['pages'][i]
    ids=lambda role:[k for k,s in enumerate(slots) if s['role']==role]
    values=['']*len(slots)
    def assign(role,values_in):
        keys=ids(role)
        for k,val in zip(keys,spread(values_in,keys)):values[k]=val
    title=d.get('heading') or doc['title']
    if ids('title'):
        titles=title.splitlines()
        if len(titles)==1 and len(ids('title'))>1:
            s=slots[ids('title')[0]]
            titles=wrap(title,vision.face(s['font'],s['n']),s['span'])
        assign('title',titles)
    if ids('brand'):assign('brand',[doc.get('brand','')])
    if ids('page'):assign('page',[f"{i+1:02d}   /   {len(doc['pages']):02d}"])
    foot=d.get('footer') or doc.get('footer','')
    if ids('footer'):assign('footer',[foot])
    if ids('cell'):
        if not ids('title'):raise ValueError('参考表格没有可用的标题位置。')
        if foot and not ids('footer'):raise ValueError('原表格没有页脚位置，请移除页脚或改用其他版式。')
        assign('header',d.get('headers',['主题','怎么做','关注点']))
        rows=[s.split('|') for s in d['lines']]
        if any(len(r)!=3 or not all(v.strip() for v in r) for r in rows):raise ValueError('复刻表格每行须用 | 分为三列。')
        for col in range(3):
            keys=[k for k in ids('cell') if slots[k]['col']==col]
            if len(rows)>len(keys):raise ValueError('正文行数超过原表格，请拆为多页。')
            for k,row in zip(keys,rows):values[k]=row[col].strip()
    else:
        lines=d['lines'].copy()
        if not ids('title'):lines.insert(0,title)
        if foot and not ids('footer'):lines.append(foot)
        if ids('number') and len(lines)!=len(ids('body')):
            raise ValueError(f"编号版式有 {len(ids('body'))} 个位置，请按相同行数填入或拆页。")
        assign('body',lines)
        for k in ids('number'):
            s=slots[k]
            values[k]=str(s['row']+1).zfill(s['digits'])
    return values

def draw_page(spec,bg,values,duration,hot='',accent=None):
    p=Page('replica',bg)
    p.layers=[]
    p.duration=duration
    for s,text in zip(spec['slots'],values):
        if text:
            put_text(p,s,text,hot,accent)
    if not p.layers:raise ValueError('这一页没有可以显示的文案。')
    return p

def compose(doc,assets):
    plan=read(assets/MANIFEST)
    if plan.get('dense'):
        import dense_layout
        yield from dense_layout.compose(doc,assets,plan)
        return
    if doc.get('captions') or any('panel' in entry for entry in doc['pages']):
        raise ValueError('这份文案需要对应的密集图文母版。')
    for i,d in enumerate(doc['pages']):
        spec=plan['pages'][i%len(plan['pages'])]
        with Image.open(assets/spec['bg']) as f:bg=f.convert('RGB')
        values=values_for(spec,doc,i)
        duration=max(spec['seconds'],d.get('seconds',0))
        hot=d.get('highlight') or doc.get('focus','')
        yield draw_page(spec,bg,values,duration,hot,spec['accent'])

def key_for(plan):
    return short(json.dumps(plan,ensure_ascii=False,sort_keys=True),20)

def package(bank,key):
    if not re.fullmatch('[0-9a-f]{20}',key):raise ValueError('复刻快照编号无效。')
    folder=bank/'复刻'/key
    plan=read(folder/MANIFEST,{})
    if key_for(plan)!=key or plan.get('version')!=VERSION:raise ValueError('复刻数据已变化或缺失，请重新提取。')
    return folder,plan

def install(bank,key,assets):
    folder,plan=package(bank,key)
    for i,p in enumerate(plan['pages']):
        name=f'底图-{i+1:02d}.png'
        if p['bg']!=name or digest(folder/name)!=p['sha256']:
            raise ValueError('复刻底图与批准版本不一致，请重新提取。')
        shutil.copyfile(folder/name,assets/name)
    put(assets/MANIFEST,plan)


def comparison(stage,i,original,bg,replaced,changed=False):
    # Score only the OCR rectangles. Plain background must not inflate the figure.
    a=np.asarray(original,dtype=np.int16)
    b=np.asarray(replaced,dtype=np.int16)
    thumb=Image.new('RGB',(3*360+48,710),'#edf1f3')
    draw=ImageDraw.Draw(thumb)
    labels=('原片','空白重绘底图','换稿试排') if changed else ('原片','去字底图','文字重绘')
    for k,(label,image) in enumerate(zip(labels,(original,bg,replaced))):
        left=12+372*k
        draw.text((left,16),label,font=vision.face('msyhbd.ttc',20),fill='#17474e',anchor='lt')
        thumb.paste(ImageOps.pad(image,(360,640),color='#edf1f3'),(left,54))
    thumb.save(stage/f'对照-{i+1:02d}.jpg',quality=92)
    return np.abs(a-b).mean(axis=2)

def build(video,stage,notify):
    import dense_vision,dense_layout
    if video.is_file():
        dense=dense_vision.scan(video,notify)
        if dense:return dense_layout.build(dense,stage,notify)
    small,groups=vision.analyse(video,notify)
    plans=[]; diagnostics=[]; kinds=[]; warnings=[]
    for i,g in enumerate(groups):
        notify(f'匹配字体、分离底图 {i+1} / {len(groups)}')
        start,still=g['start'],g['still']
        rgb=g.pop('frame')
        clean,slots,flags=vision.extract(rgb,g['boxes'],small,start,still)
        bg=Image.fromarray(clean)
        if i and size!=bg.size:raise ValueError('参考片中途改变画幅。')
        size=bg.size
        kind=classify(slots,size);kinds.append(kind)
        name=f'底图-{i+1:02d}.png'
        bg.save(stage/name)
        source=[s.pop('text') for s in slots]
        for s,text in zip(slots,source):
            if s['role']=='number':s['digits']=len(text.rstrip('.、'))
        accent=next((s['highlight'] for s in slots if s['highlight']),None)
        spec=dict(bg=name,sha256=digest(stage/name),start=start/vision.RATE,still=still/vision.RATE,
                  seconds=round(g['end']-start/vision.RATE,4),slots=slots,accent=accent)
        rebuilt=Page('replica',bg)
        rebuilt.layers=[]
        for s,text in zip(slots,source):
            try:put_text(rebuilt,s,text,text if s['highlight'] else '',accent)
            except ValueError as e:raise ValueError(f'第 {i+1} 页识别结果需检查。{e}') from None
        after=rebuilt.draw(999)
        delta=comparison(stage,i,Image.fromarray(rgb),bg,after)
        errors=[]
        for s in slots:
            l,t,r,b=s['rect']
            errors.append(float(delta[t:b,l:r].mean()))
        # Re-run OCR on the cleaned plate. Do not approve residual text automatically.
        residue=[box[-1] for box in vision.split.detect(bg) if len(vision.normal(box[-1]))>=2]
        if residue:flags.append('底图仍检测到文字，请检查是否为标志或漏识别内容。')
        if max(errors)>70:flags.append('部分文字外观差异较大，请检查字号、字形和分行。')
        warnings.extend(f'第 {i+1} 页 · {w}' for w in flags)
        diagnostics.append(dict(原文字段=source,底图残字=residue,文字区域平均色差=round(float(np.mean(errors)),2),
                                逐框色差=[round(e,1) for e in errors]))
        plans.append(spec)
    if 'table' in kinds and len(set(kinds))>1:raise ValueError('同片混有表格和普通页，请分段提取。')
    if not all(any(s['role'] in ('body','cell') for s in page['slots']) for page in plans):
        raise ValueError('未识别到可替换的正文区域。')
    plan=dict(version=VERSION,size=list(size),pages=plans,kind=kinds[0],warnings=warnings)
    put(stage/MANIFEST,plan)
    put(stage/'识别核对.json',diagnostics)
    put(stage/'填稿样例.json',example(plan))
    make_report(stage,plan,diagnostics)
    return plan

def make_report(stage,plan,diagnostics):
    from html import escape
    labels=dict(title='标题',brand='署名',page='页码',header='表头',cell='表格',body='正文',number='序号',footer='页脚')
    blocks=[]
    for i,(spec,diag) in enumerate(zip(plan['pages'],diagnostics)):
        lines=[]
        for s,text in zip(spec['slots'],diag['原文字段']):
            lines.append(f'<tr><td>{labels[s["role"]]}</td><td>{escape(text)}</td><td>{s["n"]} px</td>'
                         f'<td><i style="background:{s["ink"]}"></i>{s["ink"]}</td><td>{s["at"]:.2f} 秒</td></tr>')
        blocks.append(f'<section><h2>第 {i+1} 页　{spec["seconds"]:g} 秒　{len(lines)} 个文字区域</h2>'
                      f'<img src="对照-{i+1:02d}.jpg" alt="原片、底图和重绘对照"><details><summary>查看识别文字和出现时间</summary>'
                      '<table><tr><th>作用</th><th>识别原文</th><th>字号</th><th>颜色</th><th>页内出现</th></tr>'+
                      ''.join(lines)+'</table></details></section>')
    html="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>原片复刻核对</title><style>body{margin:auto;padding:4vw;max-width:1128px;background:#f6f8fa;color:#173640;font:16px/1.6 "Microsoft YaHei",sans-serif}
    h2{font-size:18px}section{padding:1rem;background:white;margin:1.4rem 0;border:1px solid #dde5e7;border-radius:14px}img,table{width:100%}
    details{overflow:auto}summary{cursor:pointer;color:#007564;padding:10px}td,th{padding:6px;text-align:left;border-bottom:1px solid #ddd}i{display:inline-block;width:1em;height:1em;margin-right:6px;border:1px solid #888}aside{color:#994508}</style>
    <h1>原片复刻核对</h1><p>左边是参考画面，中间是实际复用的底图，右边是用识别文字重新排版的结果。请确认底图无残字、未授权照片或标识，核对标题、表格和文字位置后再批准。</p>"""
    html+='<aside>'+'<br>'.join(escape(t) for t in plan['warnings'])+'</aside>'+''.join(blocks)
    (stage/'核对.html').write_text(html,encoding='utf8')

def extract(video,bank,notify=lambda _:None):
    root=bank/'复刻'
    root.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=root,prefix='处理中-') as tmp:
        stage=Path(tmp)/'结果'
        stage.mkdir()
        plan=build(video,stage,notify)
        key=key_for(plan)
        target=root/key
        if not target.exists():stage.rename(target)
        else:
            package(bank,key)
            for row in plan['pages']:
                if digest(target/row['bg'])!=row['sha256']:raise ValueError('已存在的同版底图损坏，请保留原件并检查文件。')
    return key,plan

def example(plan):
    """Use fresh text rather than copying OCR content into a new production job."""
    doc=dict(template_id=plan['kind'],title='准备一场分享',pages=[],fact_check_passed=False,risk_notes=['试排示例，发布前请换稿。'])
    for i,p in enumerate(plan['pages']):
        roles=[s['role'] for s in p['slots']]
        entry={}
        if i:entry['heading']=f'分享准备 · 第 {i+1} 页'
        if 'brand' in roles:doc['brand']='笔记'
        if 'footer' in roles:entry['footer']='分享前自查'
        if 'cell' in roles:
            entry['headers']=['环节','先准备','再检查']
            lines=['选题|明确听众|写出关键问题','内容|挑选案例|删去重复信息','试讲|记录时长|回听录音']
            entry['lines']=[lines[j%3] for j in range(min(6,roles.count('cell')//3))]
            entry['highlight']='写出关键问题'
        else:
            lines=['先确定分享主题','列出听众的问题','用一个例子说明','安排交流时间','完整试讲一次','记录改进点']
            entry['lines']=lines[:max(1,roles.count('body'))]
        doc['pages'].append(entry)
    return doc

def preview(doc,folder,out):
    from uuid import uuid4
    dest=out/uuid4().hex[:12]
    dest.mkdir(parents=True)
    html=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
          '<title>换稿试排</title><style>body{background:#f1f5f5;color:#17454a;font:16px/1.7 "Microsoft YaHei",sans-serif;text-align:center}img{max-height:80vh;max-width:94%;box-shadow:0 5px 24px #1232}</style><h2>换稿试排</h2>']
    for i,p in enumerate(compose(doc,folder),1):
        p.draw(999).save(dest/f'{i}.png')
        html.append(f'<p>第 {i} 页　{p.duration:g} 秒　{len(p.layers)} 行文字</p><img src="{i}.png" alt="第 {i} 页试排"><hr>')
    path=dest/'试排.html'
    path.write_text(''.join(html),encoding='utf8')
    return path
