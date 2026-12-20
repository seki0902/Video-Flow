"""Reconstruct dense text graphics without retaining a single source pixel in the plate."""
import math
from pathlib import Path
from PIL import Image,ImageDraw
import layout
from core import put,read,digest

def plate(spec,size):
    w,h=size
    scale=w/spec['source'][0]
    page=Image.new('RGB',size,'white')
    d=ImageDraw.Draw(page)
    if spec['mode']=='cards':
        for rect in spec['rects']:
            x,y,r,b=[round(i*scale) for i in rect]
            d.rectangle((x,y,r,b),fill=spec['paper'])
            dash=max(3,w//92)
            for a in range(x,r,2*dash):
                for v in (y,b):d.line((a,v,min(a+dash,r),v),fill='#e6bed8',width=max(1,w//720))
            for a in range(y,b,2*dash):
                for v in (x,r):d.line((v,a,v,min(a+dash,b)),fill='#e6bed8',width=max(1,w//720))
    else:
        xs=[round(x*scale) for x in spec['xs']]
        y,z=[round(v*scale) for v in spec['bars']]
        if xs[0]>0:d.rectangle((0,0,xs[0]-1,h),fill=spec['side'])
        if xs[-1]<w:d.rectangle((xs[-1],0,w,h),fill=spec['side'])
        d.rectangle((xs[0],1,xs[-1]-1,y),fill=spec['title_bg'])
        d.rectangle((xs[0],y,xs[-1]-1,z),fill=spec['header_bg'],outline='#595344')
        for x in xs:
            d.line((x,y,x,z),fill='#6c644c')
            d.line((x,z+1,x,h),fill='#f0f0ee')
        for x in xs[1:]:
            d.polygon([(x-10,z-7),(x-4,z-7),(x-7,z-3)],fill='#7e8980')
        for i in range(1,spec['count']+1):
            v=round(z+spec['pitch']*scale*i)
            d.line((xs[0],v,xs[-1]-1,v),fill='#eeefeb')
    return page

def fitline(text,width,n,bold,minimum):
    for k in range(n,minimum-1,-1):
        if layout.font(k,bold).getlength(text)<=width:return k
    raise ValueError(f'“{text[:18]}”超出单元格，请缩短该项。')

def card_wrap(text,font,width):
    """Break early before a closing mark, keeping it beside the preceding word."""
    result=[]
    while text:
        lo,hi=1,len(text)
        if font.getlength(text[0])>width:raise ValueError('单字超过卡片宽度。')
        while lo<hi:
            mid=(lo+hi+1)//2
            if font.getlength(text[:mid])<=width:lo=mid
            else:hi=mid-1
        if lo<len(text):
            while lo>1 and (text[lo] in '、。，！；：？）》”」】,.!?:;' or text[lo-1] in '（《“「【('):
                lo-=1
            if len(text)-lo<=2 and lo>=7:lo-=3
            while lo>1 and text[lo] in '、。，！；：？）》”」】,.!?:;':lo-=1
        result.append(text[:lo]);text=text[lo:]
    return result

def line(page,text,x,cy,n,c,bold,role,center=False):
    f=layout.font(n,bold)
    left,_,right,height=f.getbbox(text,anchor='lt')
    x=round(x-(left+right)/2 if center else x)
    y=round(cy-height/2)
    if x+left<0 or x+right>page.base.width or y<0 or y+height>page.base.height:
        raise ValueError(f'“{text[:18]}”超出画幅。')
    page.label(x,y,text,n,c,bold)
    page.layers.append(dict(role=role,text=text,rect=[x+left,y,x+right,y+height],n=n,
                            ink=c,font='msyhbd.ttc' if bold else 'msyh.ttc',at=0))
    return round(f.getlength(text))

def measured_lines(text,kind,profile,n,bold,width):
    import hashlib
    if profile and hashlib.sha256(text.encode()).hexdigest()==profile.get(kind+'_key'):
        out=[];i=0
        for count in profile[kind+'_breaks']:
            out.append(text[i:i+count]);i+=count
        if i==len(text) and all(layout.font(max(10,n-3),bold).getlength(v)<=width for v in out):return out
    return card_wrap(text,layout.font(n,bold),width)

def card_text(page,raw,rect,spec,scale,profile=None):
    fields=[s.strip() for s in raw.split('|')]
    if len(fields)!=3 or not all(fields):raise ValueError('每张卡片填写 标题|提示|正文 三项。')
    title,meta,body=fields
    x,y,r,b=(round(i*scale) for i in rect)
    margin=max(3,round((r-x)*.018))
    x+=margin
    width=r-x-margin
    normal=round(width/16)
    for n in range(normal,max(10,round(normal*.76))-1,-1):
        head=measured_lines(title,'title',profile,n+1,True,width)
        rows=measured_lines(body,'body',profile,n,False,width-2)
        if len(head)<=2 and layout.font(n,True).getlength(meta)<=width and (
                (len(head)+len(rows)+1)*n*1.30<=b-y-margin*2):break
    else:raise ValueError('卡片“'+title[:18]+'”内容过多，请压缩正文。')
    dy=min(round(1.44*n),(b-y-margin*2)/(len(head)+len(rows)+1))
    cy=y+margin+dy*.52
    centres=[cy+dy*i for i in range(len(head)+1+len(rows))]
    if profile and len(head)==len(profile['title']) and len(rows)==len(profile['body']):
        measured=[v*scale for key in ('title','meta','body') for v in profile[key]]
        if measured[0]>=y+n*.45 and measured[-1]<=b-n*.43 and min(r-l for l,r in zip(measured,measured[1:]))>n*1.05:
            centres=measured
    for s,cy in zip(head,centres):
        k=fitline(s,width,n+1,True,max(9,n-2))
        line(page,s,x,cy,k,spec['heading'],True,'card_title')
    cy=centres[len(head)]
    label,sep,value=meta.partition('：')
    dx=line(page,label+sep,x,cy,n,spec['red'],True,'card_label')
    if value:line(page,value,x+dx,cy,n,spec['orange'],False,'card_meta')
    for text,cy in zip(rows,centres[len(head)+1:]):
        k=fitline(text,width,n,False,max(9,n-3))
        line(page,text,x,cy,k,spec['body'],False,'card_body')

def cards(page,entry,spec,heading,scale):
    if len(entry['lines'])!=len(spec['rects']):
        raise ValueError(f"此页需要 {len(spec['rects'])} 张卡片，请按填稿样例填写。")
    w,h=page.base.size
    title=heading.splitlines()
    if len(title)>len(spec['title']):raise ValueError('标题行数超过参考片。')
    bands=spec['title'] if len(title)>1 else [(spec['title'][0][0],spec['title'][-1][1])]
    n=round(min(b-a for a,b in spec['title'])*scale*1.02)
    for index,(s,(a,b)) in enumerate(zip(title,bands)):
        cx,cy=w/2,scale*(a+b)/2
        if len(title)==len(spec['title']) and spec.get('title_centres'):
            tx,ty,ht=spec['title_centres'][index]
            cx,cy=tx*scale,ty*scale
            n=round(ht*scale*(1.04 if index else 1.0))
            if s[-1:] in ('！','？','。'):cx+=n*.25
        k=fitline(s,min(w*.92,2*min(cx,w-cx)-8),n,True,round(n*.63))
        width=line(page,s,cx,cy,k,spec['heading'],True,'title',True)
        if index==0 and spec['wave']:
            x0=round(cx-width/2)
            points=[(x,cy+k*.53+k*.085*math.sin((x-x0)*math.tau/(.56*k))) for x in range(x0,x0+round(.71*width))]
            if len(points)>1:ImageDraw.Draw(page.base).line(points,fill='#fa7275',width=max(2,k//12))
    for i,(raw,rect) in enumerate(zip(entry['lines'],spec['rects'])):
        card_text(page,raw,rect,spec,scale,spec['baselines'][i] if spec.get('baselines') else None)
    if entry.get('footer'):
        n=fitline(entry['footer'],.9*w,round(.016*h),False,max(10,round(.011*h)))
        line(page,entry['footer'],w/2,spec['footer']*scale,n,'#929292',False,'footer',True)

def sheet(page,entry,spec,heading,scale):
    xs=[round(x*scale) for x in spec['xs']]
    y,z=[round(v*scale) for v in spec['bars']]
    columns=entry.get('columns',[])
    if len(columns)!=len(xs)-1:raise ValueError(f'表头需要 {len(xs)-1} 列。')
    if len(entry['lines'])>spec['count']:raise ValueError('数据行超出原表行数，请拆页。')
    if entry.get('footer'):raise ValueError('汇总表没有页脚位置。')
    k=fitline(heading,xs[-1]-xs[0]-10,round(y*.77),True,max(9,round(y*.40)))
    line(page,heading,(xs[-1]+xs[0])//2,y/2,k,'#a50a00',True,'title',True)
    stride=spec['pitch']*scale
    for i,row in enumerate([columns]+[s.split('|') for s in entry['lines']]):
        if len(row)!=len(columns):raise ValueError(f'表格第 {i} 行需要 {len(columns)} 列。')
        for j,cell in enumerate(row):
            if not cell.strip():continue
            width=xs[j+1]-xs[j]-(12 if i==0 else 6)
            cy=(y+z)/2 if i==0 else min(page.base.height-.41*stride,z+(i-.5+spec.get('row_shift',0))*stride)
            n=round(stride*(.70 if i==0 else .69))
            try:k=fitline(cell.strip(),width,n,i==0,max(8,round(n*.65)))
            except ValueError as exc:raise ValueError(f'第 {i} 行第 {j+1} 列，{exc}') from None
            line(page,cell.strip(),xs[j]+3,cy,k,'#1e1b1b',i==0,'column' if i==0 else 'sheet_cell')

class DensePage(layout.Page):
    def __init__(self,bg,spec,entry,heading,captions):
        super().__init__('dense',bg)
        self.spec=spec
        self.layers=[]
        self.duration=max(spec['seconds'],entry.get('seconds',0))
        if entry.get('panel')!=spec['mode']:raise ValueError('页类型与提取结果不符，请按填稿样例中的页序填写。')
        scale=bg.width/spec['source'][0]
        (cards if spec['mode']=='cards' else sheet)(self,entry,spec,heading,scale)
        self.captions=[]
        if captions:
            for cue in spec['cues']:
                value=captions[cue['index']]
                n=round(spec['caption_size']*bg.height*spec.get('caption_scale',1.08))
                k=fitline(value,bg.width*.92,n,True,max(10,round(n*.65)))
                font=layout.font(k,True)
                l,t,r,b=font.getbbox(value,anchor='lt')
                cx,cy=bg.width/2,bg.height*spec['caption_y']
                x,y=round(cx-(l+r)/2),round(cy-(t+b)/2)
                stretch=self.duration/spec['seconds']
                start=round(cue['at']*stretch);end=round(cue['until']*stretch)
                data=dict(role='caption',text=value,rect=[x,y,x+r,y+b],n=k,ink='#ffe21e',font='msyhbd.ttc',
                          at=start/30,until=end/30)
                self.captions.append((start,end,data))
                self.layers.append(data)
    def overlay(self,image,index):
        for start,end,s in self.captions:
            if start<=index<end:
                image=image.copy()
                ImageDraw.Draw(image).text(s['rect'][:2],s['text'],anchor='lt',font=layout.font(s['n'],True),
                                           fill=s['ink'],stroke_width=max(2,round(s['n']*.084)),stroke_fill='#080703')
                break
        return image
    def draw(self,upto):
        return self.overlay(super().draw(999),min(round(self.duration*30)-1,round(upto*30)))
    def draft_plate(self):
        paper=self.base.copy()
        # Hundreds of worksheet cells are rendered into one plate for editor performance.
        d=ImageDraw.Draw(paper)
        for s in self.layers:
            if s['role']=='sheet_cell':
                d.text(s['rect'][:2],s['text'],font=layout.font(s['n']),anchor='lt',fill=s['ink'])
        return paper

def compose(doc,assets,plan):
    captions=doc.get('captions',[])
    if len(doc['pages'])!=len(plan['pages']):raise ValueError('密集图文页数须与核对报告一致。')
    if captions and len(captions)!=plan['caption_count']:
        raise ValueError(f"请提供 {plan['caption_count']} 句字幕，或移除 captions 以关闭字幕。")
    for i,(entry,spec) in enumerate(zip(doc['pages'],plan['pages'])):
        with Image.open(assets/spec['bg']) as f:bg=f.convert('RGB')
        yield DensePage(bg,spec,entry,entry.get('heading') or doc['title'],captions)

def write_video(pipe,page,previous):
    """Shift the two freshly typeset pages. Subtitles stay in screen coordinates."""
    plain=layout.Page.draw(page,999)
    offsets=page.spec['offsets'] if previous is not None else []
    w,h=plain.size
    count=round(page.duration*30)
    last=None
    for index in range(count):
        if index<len(offsets):
            x=round(offsets[index]*w)
            image=Image.new('RGB',(w,h),'black')
            gap=round(page.spec['gap']*w)
            mask=page.spec.get('swipe_mask')
            image.paste(previous,(x-w if mask else x-w-gap,0))
            image.paste(plain,(x,0))
            if mask:
                right=round(offsets[index]*(w+gap))
                image.paste((0,0,0),(max(0,right-gap),0,min(right,w),h))
        else:image=plain
        if index<=len(offsets) or any(index in (a,b) for a,b,_ in page.captions):
            last=page.overlay(image,index)
            raw=last.tobytes()
        pipe.write(raw)
    return last,count,plain


def example(plan):
    topics=['确定目标岗位','整理职位要求','列出时间安排','筛选投递渠道','核对申请材料','记录截止日期',
            '整理项目经历','提炼工作成果','精简简历内容','准备作品说明','检查英文表达','核对联系方式',
            '练习自我介绍','整理面试案例','模拟常见问题','练习英文问答','准备反问清单','记录面试复盘']
    actions=[
        '先挑出最感兴趣的岗位，写下你希望在实习中学到什么。再对照日常工作，看看自己是否愿意长期做这些事。',
        '把工作内容、必备条件和加分项分开标记。每个要求旁边写一段能说明你做过类似事情的项目经历。',
        '把课程、考试和返程计划放到同一张日历里。确认最早能到岗的日期、每周可工作的天数和实习周期。',
        '优先查看企业官网与学校就业中心，收藏原始公告。记录信息来源和查看时间，申请前再核对一次。',
        '逐项对照申请页面，标明哪些材料需要翻译、盖章或提前预约。提交前重新下载附件，确认文件可打开。',
        '记下公告里的截止时间和时区，给自己留出整理材料的余量。遇到滚动招聘，按自己的准备进度尽早安排。',
        '挑一个你能讲清楚的项目，分别写出当时的目标、你负责的环节、遇到的困难和最后交付的成果。',
        '把改善前后的情况放在一起，查找能支持结果的项目记录。没有可靠数字时，用具体交付物说明贡献。',
        '先保留最贴近岗位的两三段经历，删去重复的职责说明。每段开头都让读者知道你实际做了什么。',
        '每个案例先放结论，再简述设计选择和修改过程。分享作品前核对权限，移除客户资料和内部数据。',
        '统一岗位名称、动词时态和日期格式。试着大声读一遍，把不自然的长句拆开，保留必要的专业术语。',
        '从导出的文件里复制邮箱和作品链接，逐个测试。确认手机号带有正确的区号，并检查邮箱剩余空间。',
        '准备一段简短的开场，说明申请方向、相关经历和兴趣来源。选一件最有代表性的事作为后续话题。',
        '分别准备一次团队合作、一次独立判断和一次失误复盘。练习区分团队的成果和你自己负责的部分。',
        '请同学围绕简历追问具体细节。遇到没做过的事情，先说明经验边界，再讲自己会怎样着手解决。',
        '用英文介绍一个熟悉的项目，先讲目的和结果，再解释方法。提前练习常用词的发音和简洁的过渡句。',
        '围绕团队协作、实习任务和反馈方式准备问题。面试前浏览公开资料，把已经有明确答案的问题划掉。',
        '结束后趁记忆清晰记下问题、回答和卡住的位置。下一次练习只选一个具体问题，改写答案再试一遍。']
    cues=['实习申请从哪里开始','先整理自己的目标','再把经历写清楚','模拟面试练表达','及时复盘','用一张表跟踪准备进度']
    titles=['阶段','任务编号','准备事项','计划日','进度','优先级','核对重点','备注']
    doc=dict(template_id='list',title='留学生实习申请\n准备清单与进度表',pages=[],fact_check_passed=False,
             risk_notes=['虚构练习示例，不提供真实岗位或截止日期。'])
    if plan['caption_count']:doc['captions']=[cues[i%len(cues)] for i in range(plan['caption_count'])]
    pos=0
    for i,s in enumerate(plan['pages']):
        entry=dict(panel=s['mode'],lines=[])
        if s['mode']=='cards':
            if len(s['title'])==1:entry['heading']='实习申请准备清单'
            entry['footer']='* 仅为个人练习示例'
            for _ in s['rects']:
                name=topics[pos%len(topics)]
                phase=['选岗与规划','材料与作品','面试与复盘'][pos//6%3]
                entry['lines'].append(f'{name}（{phase}）|准备顺序：第{pos+1}项|练习内容：'+actions[pos%len(actions)])
                pos+=1
        else:
            n=len(s['xs'])-1
            entry.update(heading='实习申请准备进度汇总',columns=(titles+['记录']*n)[:n])
            for j in range(s['count']):
                row=[['选岗准备','材料准备','面试练习'][j//6%3],f'记录 {j+1:02d}',topics[j%len(topics)],f'第{j//3+1}天',
                     ['已完成','待检查','准备中'][j%3],['高','中','低'][j%3],['初稿与资料来源','具体行动和结果','同伴反馈与修改','最后一次核对'][j//18%4],'示例']
                entry['lines'].append('|'.join((row+['练习']*n)[:n]))
        doc['pages'].append(entry)
    return doc

def build(result,stage,notify):
    import replica,dense_reader
    size,groups=result
    specs=[spec for spec,_ in groups]
    total=max([q['index']+1 for s in specs for q in s['cues']]+[0])
    plan=dict(version=replica.VERSION,dense=True,dense_version=1,size=size,pages=specs,kind='list',
              caption_count=total,warnings=['密集页面请暂停检查字号和字幕遮挡。表格正文写入剪映底图，换稿请改 JSON。'])
    doc=example(plan)
    for i,(s,rgb) in enumerate(groups):
        notify(f'重建版面 {i+1} / {len(groups)}')
        dense_reader.typography(s,rgb)
        s['caption_scale']=1.17
        if s['mode']=='sheet':s['row_shift']=.13
        s['bg']=f'底图-{i+1:02d}.png'
        bg=plate(s,size)
        bg.save(stage/s['bg'])
        s['sha256']=digest(stage/s['bg'])
        entry=doc['pages'][i]
        page=DensePage(bg.copy(),s,entry,entry.get('heading') or doc['title'],doc.get('captions',[]))
        replica.comparison(stage,i,Image.fromarray(rgb).resize(size),bg,page.draw(s['still']-s['start']),changed=True)
    put(stage/replica.MANIFEST,plan)
    put(stage/'填稿样例.json',doc)
    report="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>密集图文复刻核对</title><style>body{margin:auto;padding:4vw;max-width:1128px;background:#f6f8fa;color:#173640;font:16px/1.7 "Microsoft YaHei",sans-serif}h2{font-size:18px}section{padding:1rem;background:white;margin:1.4rem 0;border:1px solid #dde5e7;border-radius:14px}img{width:100%}a{color:#097a69}</style>
    <h1>密集图文复刻核对</h1><p>左侧为原片，仅供本机核对。中间是程序重画的空底图，右边用练习文案试排。未导入原片岗位数据、字幕或声音。黄字悬浮在页面上方，请检查是否遮挡关键信息。</p>
    <p><a href="填稿样例.json" download>另存填稿样例</a>　卡片每行填“标题|提示|正文”。表格每行用 | 分列，按原顺序填写。</p>"""
    for i,s in enumerate(specs):
        shape=f"{s['rows']} 行 × {s['cols']} 列卡片" if s['mode']=='cards' else f"{len(s['xs'])-1} 列表格 · 最多 {s['count']} 行"
        report+=f'<section><h2>第 {i+1} 页　{shape}　{s["seconds"]:.2f} 秒　横滑 {len(s["offsets"])} 帧</h2><img src="对照-{i+1:02d}.jpg"></section>'
    (stage/'核对.html').write_text(report,encoding='utf8')
    return plan
