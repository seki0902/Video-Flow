"""Offline analysis of authorised, page-based graphic videos. All coordinates are in output pixels."""
from pathlib import Path
import math, os, re, subprocess
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import split

RATE=8
FONT_DIR=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
FACES=('msyh.ttc','msyhbd.ttc','Deng.ttf','Dengb.ttf','simhei.ttf','simsun.ttc',
       'simkai.ttf','arial.ttf','arialbd.ttf','segoeui.ttf','segoeuib.ttf')
BOLD={'msyhbd.ttc','Dengb.ttf','arialbd.ttf','segoeuib.ttf','simhei.ttf'}

@lru_cache(128)
def face(name,n):
    if name not in FACES:raise ValueError('未知字体')
    if (FONT_DIR/name).is_file():return ImageFont.truetype(str(FONT_DIR/name),n)
    import media_tools
    return media_tools.font(n,name in BOLD)

def preview_frames(path):
    cmd=[split.executable(),'-nostdin','-v','error','-xerror','-i',str(path),'-an',
         '-vf',f'fps={RATE},scale=216:288','-frames:v',str(120*RATE+1),'-pix_fmt','gray','-f','rawvideo','-']
    result=subprocess.run(cmd,capture_output=True,timeout=180)
    if result.returncode or not result.stdout:raise ValueError('视频解码失败，原片已保留。')
    frames=np.frombuffer(result.stdout,np.uint8).reshape((-1,288,216))
    if len(frames)>120*RATE:raise ValueError('参考片超过两分钟，请选择代表性片段。')
    return frames

def windows(frames):
    """Split on cuts, taking the last stable view after each group of reveals."""
    changes=[i for i in range(1,len(frames)) if np.mean(cv2.absdiff(frames[i-1],frames[i])>20)>.003]
    spans=[]
    for at in changes:
        if spans and at-spans[-1][1]<=2:spans[-1][1]=at
        else:spans.append([at,at])
    spans.insert(0,[0,0])
    result=[]
    for (start,steady),end in zip(spans,[s[0] for s in spans[1:]]+[len(frames)]):
        if end-steady>=4:
            result.append((start,steady+(end-steady)*2//3))
    if not result or len(result)>24:
        raise ValueError('没有足够稳定的图文页，可能是动态镜头或滚动字幕。请截取稳定片段。')
    if changes and len(changes)>.60*len(frames):
        raise ValueError('大部分画面持续运动，无法可靠提取静态底图。')
    return result

def normal(text):
    return re.sub(r'[\W_]','',text).casefold()

def continued(old,new):
    a=[normal(x[-1]) for x in old if normal(x[-1])]
    b=[normal(x[-1]) for x in new if normal(x[-1])]
    if not a or len(a)>len(b):return False
    return all(any(x==y or (len(x)>5 and split.sim(x,y)>.9) for y in b) for x in a)

def analyse(path,notify):
    small=preview_frames(path)
    picks=windows(small)
    capture=cv2.VideoCapture(str(path))
    try:
        fps=capture.get(cv2.CAP_PROP_FPS)
        duration=capture.get(cv2.CAP_PROP_FRAME_COUNT)/fps if fps>0 else 0
        if not math.isfinite(duration) or abs(duration-len(small)/RATE)>.3:duration=len(small)/RATE
        pages=[]
        for i,(start,idx) in enumerate(picks):
            notify(f'正在识别稳定画面 {i+1} / {len(picks)}')
            capture.set(cv2.CAP_PROP_POS_MSEC,idx*1000/RATE)
            ok,frame=capture.read()
            if not ok:raise ValueError('参考片定位失败，请重新导出为 MP4。')
            h,w=frame.shape[:2]
            scale=min(1080/min(w,h),1920/max(w,h))
            size=tuple(int(round(k*scale/2))*2 for k in (w,h))
            if min(size)<360:raise ValueError('画幅过窄，请选择正常图文视频。')
            rgb=cv2.cvtColor(cv2.resize(frame,size,interpolation=cv2.INTER_CUBIC),cv2.COLOR_BGR2RGB)
            boxes=split.detect(Image.fromarray(rgb))
            if not boxes:
                if len(picks)>1 and (i==0 or i==len(picks)-1):continue
                raise ValueError('有画面没有可用文字，请选择文字清晰的图文片。')
            if len(boxes)>70:raise ValueError('单页超过 70 个文字框，请按区域拆分参考片。')
            if pages and continued(pages[-1]['boxes'],boxes):
                start=pages.pop()['start']
            pages.append(dict(frame=rgb,boxes=boxes,start=start,still=idx))
            if len(pages)>12:raise ValueError('超过 12 页，建议分段提取。')
        if not pages:raise ValueError('未识别到图文页。')
        pages[0]['start']=0
        for i,page in enumerate(pages):
            page['end']=pages[i+1]['start']/RATE if i+1<len(pages) else duration
        return small,pages
    finally:capture.release()

def appearance(small,start,still,rect,size):
    w,h=size
    x,y,r,b=rect
    cropped=small[start:still+1,max(0,int(y*288/h)):math.ceil(b*288/h),max(0,int(x*216/w)):math.ceil(r*216/w)]
    if len(cropped)<2:return 0.
    last=cropped[-1].astype(np.float32)
    # Look for the first sustained match, so a later reveal doesn't move an earlier title.
    delta=np.mean(np.abs(cropped-last),axis=(1,2))
    limit=max(4,float(np.max(delta))*.32)
    wrong=np.flatnonzero(delta>limit)
    return round((int(wrong[-1])+1)/RATE,3) if len(wrong) else 0.

def color(arr):
    return '#%02x%02x%02x'%tuple(int(i) for i in arr)

def glyph(patch):
    """Estimate ink from contrast to the neighbourhood. Ignore outlying compression pixels."""
    border=np.vstack([patch[:2].reshape(-1,3),patch[-2:].reshape(-1,3),
                      patch[:,:2].reshape(-1,3),patch[:,-2:].reshape(-1,3)])
    bg=np.median(border,axis=0)
    delta=patch.astype('float32')-bg.astype('float32')
    dist=np.linalg.norm(delta,axis=2)
    peak=np.percentile(dist,97)
    if peak<24:raise ValueError('文字与背景对比过低，请改用清晰原片。')
    ink=np.median(patch[dist>=peak*.91],axis=0)
    direction=ink-bg
    project=(delta@direction)/max(1,float(direction@direction))
    mask=(project>.49).astype('uint8')
    components,labels,stats,_=cv2.connectedComponentsWithStats(mask)
    valid=(stats[:,4]>=max(2,patch.shape[0]*.045))
    valid[0]=False
    mask=valid[labels].astype('uint8')
    if not mask.any():raise ValueError('无法分离文字，请检查底色。')
    x,y,w,h=cv2.boundingRect(mask)
    diffs=np.linalg.norm(border-bg,axis=1)
    return ink,bg,mask,(x,y,w,h),float(np.percentile(diffs,72)),float(np.percentile(diffs,97))

def closest_face(mask,text):
    """Compare local glyph silhouettes at the same scale, including weight and aspect ratio."""
    h,w=mask.shape
    target=cv2.resize(mask.astype('float32'),(min(420,w),min(52,h)),interpolation=cv2.INTER_AREA)
    best=(1e8,'msyhbd.ttc',h)
    for name in FACES:
        if not (FONT_DIR/name).is_file() and name not in FACES[:2]:continue
        if name.startswith(('arial','segoe')) and not text.isascii():continue
        f=face(name,60)
        box=f.getbbox(text,anchor='lt')
        if not 0<box[2]-box[0]<16000 or box[3]<1:continue
        im=Image.new('L',(box[2]-box[0],box[3]))
        ImageDraw.Draw(im).text((-box[0],0),text,font=f,fill=255,anchor='lt')
        if im.getbbox() is None:continue
        im=im.crop(im.getbbox())
        rendered=cv2.resize(np.asarray(im),(target.shape[1],target.shape[0]),interpolation=cv2.INTER_AREA)
        score=float(np.mean((target-rendered/255.)**2))+.16*abs(math.log(w*im.height/(h*im.width)))
        n=round(60*(h/im.height*.62+w/im.width*.38))
        best=min(best,(score,name,max(10,min(n,h*2))))
    # A one-pixel size error accumulates over a long line. Refit the best local
    # face in native coordinates rather than stretching the glyphs to the box.
    name=best[1]
    ref=face(name,60)
    trial=[best[2],round(60*w/max(1,ref.getlength(text)))]
    sizes={size+k for size in trial for k in range(-2,3) if 10<=size+k<=h*2}
    def loss(size):
        f=face(name,size)
        if f.getlength(text)>w*1.3+30:return 10000
        raster=f.getmask(text,mode='L')
        if not raster.getbbox():return 10000
        shape=np.array(raster,dtype='uint8').reshape(raster.size[::-1])
        x,y,r,b=raster.getbbox()
        shape=shape[y:b,x:r]
        fit=cv2.resize(shape,(target.shape[1],target.shape[0]),interpolation=cv2.INTER_AREA)
        return (abs(shape.shape[1]-w)+.7*abs(shape.shape[0]-h))/max(w,h)+np.mean((target-fit/255.)**2)
    return name,min(sorted(sizes),key=loss) if sizes else best[2]

def extract(frame,boxes,small,start,still):
    height,width=frame.shape[:2]
    clean=frame.copy()
    slots=[]
    warnings=[]
    for x,y,w,h,text in boxes:
        if w<5 or h<5:continue
        pad=max(2,round(h*.08))
        l,t=max(0,x-pad),max(0,y-pad)
        patch=frame[t:min(height,y+h+pad),l:min(width,x+w+pad)]
        if min(patch.shape[:2])<4:continue
        ink,bg,mask,(u,v,a,b),spread,outer=glyph(patch)
        if re.fullmatch(r'\d+\s*[/／]\s*\d+',text):
            text=re.sub(r'\s*[/／]\s*','   /   ',text)
        font,n=closest_face(mask[v:v+b,u:u+a],text)
        if spread<18:
            # Solid cards are rebuilt with the local paper colour, including anti-aliased edges.
            keep=clean[t:t+patch.shape[0],l:l+patch.shape[1]]
            if outer<12:
                # A uniformly flat border lets us remove even the faint JPEG ringing
                # outside the stroke mask. Never fill across borders or photographs.
                keep[:]=np.rint(bg).astype('uint8')
            else:
                thick=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(9,9))).astype(bool)
                keep[thick]=np.rint(bg).astype('uint8')
        else:
            zone=clean[t:t+patch.shape[0],l:l+patch.shape[1]]
            zone[:]=cv2.inpaint(zone,cv2.dilate(mask,np.ones((7,7),'uint8'))*255,4,cv2.INPAINT_TELEA)
            warnings.append('有纹理底图，请放大确认文字边缘和残留。')
        highlight=None
        # Find a second, continuous colour beneath the glyph baseline.
        if spread<18 and w>h*1.4:
            x0,y0=max(0,x-pad),y+round(h*.6)
            strip=frame[y0:min(height,y+round(1.22*h)),x0:x+w+pad].astype('float32')
            d=strip-bg
            axis=ink-bg
            secondary=np.linalg.norm(d-np.clip(d@axis/max(1,axis@axis),0,1)[:,:,None]*axis,axis=2)>50
            bands=np.flatnonzero(secondary.mean(axis=1)>.34)
            if len(bands)>=max(3,h*.11):
                pixels=strip[bands][secondary[bands]]
                other=np.median(pixels,axis=0)
                if np.linalg.norm(other-bg)>55 and np.linalg.norm(other-ink)>55:
                    highlight=color(other)
                    clean[y0:y0+len(strip),x0:x0+strip.shape[1]][cv2.dilate(
                        secondary.astype('uint8'),np.ones((7,7),'uint8')).astype(bool)]=bg
        rect=[l+u,t+v,l+u+a,t+v+b]
        when=appearance(small,start,still,rect,(width,height))
        slots.append(dict(rect=rect,font=font,n=n,ink=color(ink),paper=color(bg),at=when,source_text=text,highlight=highlight))
    if not slots:raise ValueError('未得到有效文字区域。')
    return clean, slots, list(dict.fromkeys(warnings))
