"""Local OCR of an extracted grid. No source image or audio is stored in a template."""
import os
import re


def recognize(crops):
    import cv2
    from rapidocr_onnxruntime import RapidOCR
    engine=RapidOCR(intra_op_num_threads=min(4,os.cpu_count() or 1),inter_op_num_threads=1)
    results=[]
    for i in range(0,len(crops),48):
        batch=[]
        for crop in crops[i:i+48]:
            img=cv2.cvtColor(crop,cv2.COLOR_RGB2BGR)
            ratio=min(4,52/img.shape[0])
            if ratio>1:img=cv2.resize(img,None,fx=ratio,fy=ratio,interpolation=cv2.INTER_CUBIC)
            batch.append(img)
        values,_=engine.text_rec(batch)
        results.extend((s.replace('|','｜').strip(),round(float(conf),3)) for s,conf in values)
    return results


def caption_mask(rgb,spec):
    import cv2
    y=spec.get('caption_y',0)*len(rgb)
    r=spec.get('caption_size',0)*len(rgb)
    if not r:return None
    # The text fill gives the extent of the subtitle independently of black body copy.
    red,green,blue=cv2.split(rgb)
    mask=(red>180)&(green>155)&(blue<125)
    mask[:max(0,int(y-r))]=False
    mask[round(y+r):]=False
    if mask.sum()<30:return None
    return mask


def bands(rgb,rect,spec):
    import numpy as np
    from dense_vision import runs
    x,y,r,b=rect
    h,w=rgb.shape[:2]
    patch=rgb[y:b,x+2:r-2]
    dark=(patch.min(2)<130)&(patch.mean(2)<180)
    mask=caption_mask(rgb,spec)
    if mask is not None:
        ys=np.where(mask)[0]
        dark[max(0,ys.min()-y-2):max(0,ys.max()-y+3)]=False
    items=[]
    for i,j in runs(dark.sum(1)>=max(3,round(w*.005)),1):
        if j-i<h*.009:continue
        row=patch[i:j].astype('int16')
        blue=(row[:,:,2]-row[:,:,0]>50)&(row[:,:,0]<85)
        red=(row[:,:,0]-row[:,:,1]>63)&(row[:,:,0]>140)
        kind='title' if blue.sum()>12 else ('meta' if red.sum()>12 else 'body')
        items.append((kind,y+i,y+j))
    return items


def read_video(path,plan,notify=lambda s:None):
    import cv2
    cap=cv2.VideoCapture(str(path))
    fps=cap.get(cv2.CAP_PROP_FPS)
    tasks=[];crops=[];cue_frames={};geometry=[]
    def frame(t):
        cap.set(cv2.CAP_PROP_POS_FRAMES,round(t*fps))
        ok,v=cap.read()
        if not ok:raise ValueError('无法读取原片取样帧。')
        return cv2.cvtColor(v,cv2.COLOR_BGR2RGB)
    def add(key,img):
        if img.size==0:raise ValueError('识别区域为空。')
        tasks.append(key)
        crops.append(img.copy())
    try:
        for pi,s in enumerate(plan['pages']):
            notify('核对原片文字 %s / %s'%(pi+1,len(plan['pages'])))
            rgb=frame(s['still'])
            h,w=rgb.shape[:2]
            for cue in s['cues']:
                ix=cue['index'];span=cue['until']-cue['at']
                if ix not in cue_frames or cue_frames[ix][0]<span:
                    cue_frames[ix]=(span,s,s['start']+(cue['at']+cue['until'])/60)
            boxes=[]
            if s['mode']=='cards':
                for ti,(a,b) in enumerate(s['title']):
                    add((pi,'heading',ti),rgb[max(0,a-5):b+4])
                for ci,rect in enumerate(s['rects']):
                    x,y,r,b=rect
                    rows=bands(rgb,rect,s)
                    boxes.append(rows)
                    for li,(kind,t,u) in enumerate(rows):
                        add((pi,'card',ci,li,kind),rgb[max(y,t-3):min(b,u+3),x+2:r-2])
                fy=s['footer']
                add((pi,'footer'),rgb[max(0,fy-round(h*.014)):min(h,fy+round(h*.014)),w//5:4*w//5])
            else:
                y,z=s['bars'];xs=s['xs'];pitch=s['pitch']
                add((pi,'heading',0),rgb[1:y,xs[0]+2:xs[-1]-1])
                # Pick a stable frame with the shortest overlaid caption.
                choices=[rgb]
                for cue in s['cues']:
                    k=max(cue['at'],len(s['offsets']))
                    if cue['until']-k>=3:choices.append(frame(s['start']+(k+cue['until'])/60))
                def width(im):
                    mask=caption_mask(im,s)
                    return int(mask.any(0).sum()) if mask is not None else 0
                sheet=min(choices,key=width)
                mask=caption_mask(sheet,s)
                if mask is not None:
                    yy,xx=np.where(mask)
                    cover=(xx.min()-2,yy.min()-2,xx.max()+3,yy.max()+3)
                else:cover=None
                for row in range(s['count']+1):
                    top=max(z+1,round(z+(row-1)*pitch+2)) if row else y+2
                    end=min(h,round(z+row*pitch+2)) if row else z-1
                    for j,(left,right) in enumerate(zip(xs,xs[1:])):
                        obscured=bool(cover and top<cover[3] and end>cover[1] and left<cover[2] and right>cover[0])
                        add((pi,'cell',row,j,obscured),sheet[top:end,left+1:right-1])
            geometry.append(boxes)
        for ix,(_,s,t) in sorted(cue_frames.items()):
            rgb=frame(t)
            mask=caption_mask(rgb,s)
            if mask is None:continue
            yy,xx=np.where(mask)
            crop=(~mask[max(0,yy.min()-6):yy.max()+7,max(0,xx.min()-5):xx.max()+6]).astype('uint8')*255
            add((-1,'caption',ix),cv2.cvtColor(crop,cv2.COLOR_GRAY2RGB))
    finally:cap.release()
    notify('本机分区识别，共 %s 个文字区域'%len(tasks))
    values=recognize(crops)
    if len(values)!=len(tasks):raise ValueError('返回的识别区域数不一致。')
    return dict(items=[dict(key=k,text=t,confidence=q) for k,(t,q) in zip(tasks,values)],geometry=geometry)


def assemble(plan,result,corrections=None):
    """Build one independent text slot per recognised region/cell.

    No fixed template id or default list layout is emitted.  Occluded cells and
    links are not inferred; each text cell keeps its own slot_id and source_text.
    """
    corrections=corrections or {}
    values={}
    for item in result['items']:
        key=tuple(item['key'])
        s=corrections.get('/'.join(map(str,key)),item['text']).strip()
        if len(key)==5 and key[1]=='cell':
            if key[-1] and '/'.join(map(str,key)) not in corrections:s='原片遮挡'
            elif re.match('^ht+ps?[:/]',s,re.I) or '://' in s or s.lower().startswith('http'):
                s=corrections.get('/'.join(map(str,key)),'https://…（原片链接省略）')
        values[key]=s
    slots=[]
    def add(slot_id,role,text):
        if not text.strip():return
        # Copy-compatible slot: one independent text unit per recognised cell/part.
        slots.append(dict(id=slot_id,runs=[dict(id='r1',text=text)]))
    for key in values:
        pi=key[0]
        if pi<0:continue
        kind=key[1] if len(key)>1 else 'text'
        suffix='_'.join(str(x) for x in key[2:])
        slot_id=('P%d_%s_%s'%(pi+1,kind.upper(),suffix)).replace('-','0')
        slot_id=re.sub(r'[^A-Za-z0-9_]','_',slot_id)[:24]
        if not slot_id[0].isalpha():slot_id='S'+slot_id
        text=values[key]
        if kind=='card':
            # Each line/part remains its own text slot (title/meta/body are not merged).
            add(slot_id,key[-1] if isinstance(key[-1],str) else 'card',text)
        else:
            add(slot_id,kind,text)
    caption_values=[values[k] for k in sorted(values) if k[0]==-1]
    if caption_values and all(caption_values) and len(caption_values)==plan.get('caption_count',0):
        for i,text in enumerate(caption_values):
            add(f'CAP{i+1:02d}','caption',text)
    doc=dict(request_id='ocr-transcription',base_rev='ocr',
             slots=slots,
             notes='原片转录，仅供核对。招聘情况、时间及细小文字未核实；表格链接已省略，被字幕遮挡的字段未推断。')
    return doc


def typography(s,rgb):
    """Measure line centres without keeping the source bitmap or the original words."""
    import cv2
    import numpy as np
    if s['mode']!='cards':return
    headings=[]
    w=rgb.shape[1]
    for a,b in s['title']:
        r,g,blue=cv2.split(rgb[a:b].astype('int16'))
        ys,xs=np.where((blue-r>48)&(r<100))
        if len(xs)<50:return
        headings.append([round(float(xs.min()+xs.max())/2,1),round(a+float(ys.min()+ys.max())/2,1),
                         int(ys.max()-ys.min()+1)])
    profiles=[]
    for x,y,right,bot in s['rects']:
        rows=bands(rgb,(x,y,right,bot),s)
        roles=[row[0] for row in rows]
        if not (roles.count('meta')==1 and roles.count('title') in (1,2) and 'body' in roles):return
        if roles!=sorted(roles,key=('title','meta','body').index):return
        profiles.append({k:[round((a+b)/2,1) for kind,a,b in rows if kind==k] for k in ['title','meta','body']})
    s.update(title_centres=headings,baselines=profiles)


def preserve_breaks(plan,result,corrections=None):
    """Line lengths are useful for the transcription pass. Different text reflows normally."""
    import hashlib
    corrections=corrections or {}
    for pi,s in enumerate(plan['pages']):
        if not s.get('baselines'):continue
        for ci,profile in enumerate(s['baselines']):
            for kind in ['title','body']:
                lines=[]
                for item in result['items']:
                    k=item['key']
                    if k[:3]==[pi,'card',ci] and k[-1]==kind:
                        lines.append(corrections.get('/'.join(map(str,k)),item['text']).strip())
                if len(lines)==len(profile[kind]) and all(lines):
                    profile[kind+'_breaks']=[len(x) for x in lines]
                    profile[kind+'_key']=hashlib.sha256(''.join(lines).encode()).hexdigest()
