from pathlib import Path
import re,json,unicodedata,tempfile
from core import read,put

def units(s):return sum(1 if unicodedata.east_asian_width(c) in 'WF' else .55 for c in s if c!='\n')
def wrap(s,width,maxlines):
    rows=[]
    for line in s.splitlines():
        out=''
        for token in line:
            if out and units(out+token)>width:rows.append(out.rstrip());out=''
            out+=token
        if out.strip():rows.append(out.strip())
    if len(rows)>maxlines or not rows:raise ValueError('分行过多或正文为空，请压缩文案')
    return '\n'.join(rows)
def plan(t,parts):
    title=wrap(parts[0],12,2);pages=[];at=0
    for i,part in enumerate(parts[1:]):
        words=wrap(part,19,9)
        length=max(t['seconds'][i],round(units(part)/7+.85,2))
        pages.append(dict(start=round(at,2),seconds=length,text=words));at+=length
    return dict(title=title,pages=pages,duration=round(at,2),template=t['id'])

def render(directory,name,t,p,job,template_dir):
    import pyJianYingDraft as jy
    from PIL import Image,ImageDraw,ImageOps,ImageEnhance
    folder=jy.DraftFolder(str(directory));master=t.get('master','').strip()
    if master:
        if Path(master).name!=master or master in ('.','..') or '/' in master or '\\' in master or ':' in master:raise ValueError('母版只能填草稿名')
        script=folder.duplicate_as_template(master,name,allow_replace=False)
        title=script.get_imported_track(jy.TrackType.text,name=t['title_track'])
        body=script.get_imported_track(jy.TrackType.text,name=t['body_track'])
        if len(title.segments)!=1 or len(body.segments)!=len(p['pages']):raise ValueError('母版标题或正文轨片段数与文案不一致')
        script.replace_text(title,0,p['title'])
        for i,page in enumerate(p['pages']):script.replace_text(body,i,page['text'])
    else:
        bg=job/(name+'.png')
        own=next((template_dir/x for x in ['背景.jpg','背景.png'] if (template_dir/x).exists()),None)
        grid=t.get('kind')=='对照表'
        many=t.get('kind')=='多页图文'
        center=float(t.get('body_center',.615))
        center=max(.59,min(.65,center))
        if own:
            with Image.open(own) as src:canvas=ImageOps.fit(src.convert('RGB'),(1080,1440))
            canvas=ImageEnhance.Brightness(canvas).enhance(.48)
        else:canvas=Image.new('RGB',(1080,1440),'#122438' if grid else ('#142b40' if many else '#133e3a'))
        draw=ImageDraw.Draw(canvas);draw.rounded_rectangle((54,96,1026,384),28,fill='#882437' if many else '#1d5262')
        if grid:draw.rounded_rectangle((42,490,1038,1350),32,fill='#fffaf1')
        draw.rounded_rectangle((472,446,608,453),3,fill='#edc77f')
        canvas.save(bg)
        script=folder.create_draft(name,1080,1440,30,allow_replace=False)
        tracks=[(jy.TrackType.video,'背景'),(jy.TrackType.text,'标题'),(jy.TrackType.text,'正文')]
        if hasattr(script,'append_tracks') and hasattr(jy,'TrackSpec'):
            script.append_tracks([jy.TrackSpec(k,v) for k,v in tracks])
        else:
            for kind,track in tracks:script.add_track(kind,track_name=track)
        full=jy.trange_seconds(0,duration=p['duration'])
        script.add_segment(jy.VideoSegment(str(bg),full),'背景')
        def textlayer(content,span,is_title):
            style=jy.TextStyle(size=7.0 if is_title else 4.6,bold=is_title,align=1 if is_title else 0,
                     auto_wrapping=True,max_line_width=.85,color=(1,.94,.81) if is_title else ((.08,.16,.24) if grid else (1,1,1)))
            clip=jy.ClipSettings(transform_y=.66 if is_title else (1-2*center))
            s=jy.TextSegment(content,span,style=style,clip_settings=clip)
            s.add_animation(jy.TextIntro.渐显,duration=jy.tim('0.35s'))
            script.add_segment(s,'标题' if is_title else '正文')
        textlayer(p['title'],full,True)
        for i,row in enumerate(p['pages']):
            phases=t.get('reveals',[[] for _ in p['pages']])[i]
            gap=min(1.1,phases[1]) if len(phases)>1 else (.48 if i==0 else 0)
            textlayer(row['text'],jy.trange_seconds(row['start']+gap,duration=row['seconds']-gap),False)
    script.save()
    data=read(directory/name/'draft_content.json')
    if not data or not data.get('tracks'):raise ValueError('草稿轨道写入失败')
    texts=[]
    for obj in data.get('materials',{}).get('texts',[]):
        x=obj.get('content')
        if isinstance(x,str):
            try:x=json.loads(x)
            except ValueError:continue
        if isinstance(x,dict):texts.append(x.get('text',''))
    for word in [p['title']]+[x['text'] for x in p['pages']]:
        if word not in texts:raise ValueError('文字回读未通过，未提交草稿')
    return directory/name

def build(cfg,t,p,job,revision):
    directory=Path(cfg['drafts'])
    if not cfg['drafts'] or not directory.is_dir():raise ValueError('请先在设置中选择剪映的草稿根目录')
    name='VF_'+job.name+'_'+revision
    marker=job/(name+'.done.json')
    if marker.exists() and (directory/name/'draft_content.json').is_file():return directory/name
    if (directory/name).exists():raise ValueError('目标草稿已存在且未完成校验，保留原文件，请调整改稿要求后重试')
    put(job/(name+'.json'),p)
    if t.get('master'):
        # The copy must be made under the actual Jianying directory for a named master.
        import shutil
        master=t['master'].strip()
        if master in ('','.','..') or any(c in master for c in '/\\\\:'):raise ValueError('请填写同一草稿目录中的母版名')
        src=directory/master
        if not src.is_dir(): raise ValueError('找不到母版 '+master)
        with tempfile.TemporaryDirectory(prefix='.vf-master-',dir=directory) as td:
            work=Path(td)
            shutil.copytree(src,work/master)
            out=render(work,name,t,p,job,Path(cfg['root'])/'02_模板母版'/t['id'])
            if (directory/name).exists():raise FileExistsError(name)
            out.rename(directory/name)
    else:
        with tempfile.TemporaryDirectory(prefix='.vf-stage-',dir=directory) as td:
            out=render(Path(td),name,t,p,job,Path(cfg['root'])/'02_模板母版'/t['id'])
            if (directory/name).exists():raise FileExistsError(name)
            out.rename(directory/name)
    put(marker,{'name':name,'revision':revision})
    return directory/name

def editable_pages(jy,sc,dest,meta):
    """Recreate independent text segments, retaining only the cleaned graphics underneath."""
    import layout,subprocess
    from replica_vision import BOLD
    layers=read(dest/'文字图层.json')
    doc=read(dest/'文案.json')
    width,height=meta['size']
    if len(layers)!=len(meta['pages']) or len(layers)!=len(doc['pages']):
        raise ValueError('复刻图层与时间轴页数不一致。')
    editable=lambda row:[s for s in row if s['role']!='sheet_cell']
    plan=read(dest/'素材'/'复刻.json',{})
    motion=plan['pages'] if plan.get('dense') and any(s.get('offsets') for s in plan['pages']) else []
    lanes=2 if motion else 1
    count=max(len(editable(row)) for row in layers)
    def lane(i):
        return '图文底图' if i%lanes==0 else '图文底图 B'
    tracks=[(jy.TrackType.video,lane(i)) for i in range(lanes)]
    tracks.extend((jy.TrackType.text,'文字 '+str(i+1)) for i in range(count*lanes))
    if any(s.get('swipe_mask') for s in motion):tracks.append((jy.TrackType.video,'翻页分隔带'))
    if motion:tracks.append((jy.TrackType.text,'悬浮字幕'))
    if meta.get('audio'):tracks.append((jy.TrackType.audio,'配音或配乐'))
    if hasattr(sc,'append_tracks'):sc.append_tracks([jy.TrackSpec(k,n) for k,n in tracks])
    else:
        for kind,name in tracks:sc.add_track(kind,track_name=name)
    pos=0
    us=lambda f:round(f*1000000/30)
    for i,page in enumerate(layout.compose(doc,dest/'素材')):
        if page.layers!=layers[i]:raise ValueError('文字图层与当前排版不一致，请重新生成版本。')
        # Underlines are graphics. Avoid baking any of the copy into the plate.
        page.ops=[op for op in page.ops if op[1]=='b']
        plate=dest/'素材'/f'剪映底图-{i+1:02d}.png'
        (page.draft_plate() if hasattr(page,'draft_plate') else page.draw(999)).save(plate)
        start=us(pos)
        pos+=meta['pages'][i]
        end=us(pos)
        # Adjacent pages overlap during the swipe. Move all their text together,
        # but keep the captions on a stationary track in screen coordinates.
        offsets=motion[i]['offsets'] if motion and i else []
        after=motion[i+1] if i+1<len(motion) else {}
        outgoing=after.get('offsets',[])
        page_end=us(pos+len(outgoing))
        def movement(segment,cx):
            def point(t,shift):
                segment.add_keyframe(jy.KeyframeProperty.position_x,t,cx+2*shift)
            for f,dx in enumerate(offsets):point(us(f),dx)
            if offsets:point(us(len(offsets)),0.)
            if outgoing:
                point(us(pos-1)-start,0.)
                gap=0 if after.get('swipe_mask') else after['gap']
                for f,dx in enumerate(outgoing):point(us(pos+f)-start,dx-1-gap)
            return segment
        sc.add_segment(movement(jy.VideoSegment(str(plate),jy.trange(start,page_end-start)),0.),lane(i))
        if offsets and motion[i].get('swipe_mask'):
            from PIL import Image
            gap=motion[i]['gap']
            strip=Image.new('RGBA',(width,height),(0,0,0,0))
            left=round(width*(1-gap)/2)
            strip.paste((0,0,0,255),(left,0,left+round(width*gap),height))
            file=dest/'素材'/f'翻页分隔带-{i+1:02d}.png'
            strip.save(file)
            layer=jy.VideoSegment(str(file),jy.trange(start,us(len(offsets))))
            for f,dx in enumerate(offsets):
                layer.add_keyframe(jy.KeyframeProperty.position_x,us(f),(dx*2-1)*(1+gap))
            sc.add_segment(layer,'翻页分隔带')
        for index,layer in enumerate(editable(layers[i])):
            left,top,right,bot=layer['rect']
            color=tuple(x/255 for x in bytes.fromhex(layer['ink'][1:]))
            style=jy.TextStyle(size=round(layer['n']*108/min(width,height),2),
                               bold=layer['font'] in BOLD,align=1,color=color,auto_wrapping=False)
            clip=jy.ClipSettings(transform_x=(left+right)/width-1,transform_y=1-(top+bot)/height)
            at=us(pos-meta['pages'][i]+round(layer['at']*30))
            if at>=end:raise ValueError('文字起点超出当前页面。')
            until=min(end,us(pos-meta['pages'][i]+round(layer['until']*30))) if 'until' in layer else page_end
            border=jy.TextBorder() if layer['role']=='caption' else None
            segment=jy.TextSegment(layer['text'],jy.trange(at,until-at),style=style,clip_settings=clip,border=border)
            if motion and layer['role']=='caption':
                sc.add_segment(segment,'悬浮字幕')
            else:
                if motion:movement(segment,clip.transform_x)
                sc.add_segment(segment,'文字 '+str(index+1+count*(i%lanes)))
    if meta.get('audio'):
        audio=dest/'素材'/'剪映音轨.wav'
        subprocess.run([layout.ff(),'-nostdin','-v','error','-y','-i',str(dest/'预览.mp4'),'-vn',
                        '-c:a','pcm_s16le',str(audio)],check=True,timeout=120)
        track=jy.AudioMaterial(str(audio))
        sc.add_segment(jy.AudioSegment(track,jy.trange(0,min(track.duration,us(pos)))),'配音或配乐')

def clips(cfg,dest,uid,version):
    import pyJianYingDraft as jy
    root=Path(cfg['drafts'])
    if not root.is_dir():raise ValueError('剪映草稿目录不存在')
    name='VF2_'+uid+'_'+version
    if (root/name/'draft_content.json').exists() and (dest/'剪映完成.json').is_file():return root/name
    if (root/name).exists():raise ValueError('同名草稿已存在，未覆盖')
    meta=read(dest/'完成.json')
    frames=meta['pages']
    width,height=meta.get('size',[1080,1440])
    with tempfile.TemporaryDirectory(dir=root,prefix='.flow-') as work:
        sc=jy.DraftFolder(work).create_draft(name,width,height,30,allow_replace=False)
        if meta.get('renderer')=='原片复刻':
            editable_pages(jy,sc,dest,meta)
        else:
            if hasattr(sc,'append_tracks'):sc.append_tracks([jy.TrackSpec(jy.TrackType.video,'页面')])
            else:sc.add_track(jy.TrackType.video,track_name='页面')
            pos=0
            for n in frames:
                start=round(pos*1000000/30);pos+=n
                span=jy.trange(start,round(pos*1000000/30)-start)
                sc.add_segment(jy.VideoSegment(str(dest/'预览.mp4'),span,source_timerange=span),'页面')
        sc.save()
        out=Path(work)/name
        if not read(out/'draft_content.json').get('tracks'):raise ValueError('未检出轨道')
        out.rename(root/name)
    put(dest/'剪映完成.json',dict(name=name))
    return root/name
