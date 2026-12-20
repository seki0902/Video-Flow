"""Detect repeated panels, worksheet rules, scene moves and independent subtitle cues."""
import math
import cv2
import numpy as np
from replica_vision import color

def runs(test,gap=0):
    indices=np.flatnonzero(test)
    if not len(indices):return []
    return [(int(a[0]),int(a[-1])+1) for a in np.split(indices,np.flatnonzero(np.diff(indices)>gap+1)+1)]

def ink(rgb,mask,default):
    pixels=rgb[mask]
    return color(np.median(pixels,axis=0)) if len(pixels)>12 else default

def cards(rgb):
    h,w=rgb.shape[:2]
    # Recover repeated pastel panels by projecting their paper colour, bridging text gaps.
    hsv=cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    paper=(hsv[:,:,1]>16)&(hsv[:,:,1]<96)&(hsv[:,:,2]>211)
    bands=[r for r in runs(paper.mean(1)>.25,max(3,h//63)) if r[1]-r[0]>.09*h]
    if not 2<=len(bands)<=5:return
    cols=[r for r in runs(paper.mean(0)>.26,max(3,w//63)) if r[1]-r[0]>.17*w]
    if not 2<=len(cols)<=3 or len(bands)*len(cols)>12:return
    if any(np.std([b-a for a,b in v])>.026*h for v in (bands,cols)):return
    if any(paper[t:b,x:r].mean()<.35 for t,b in bands for x,r in cols):return
    first=bands[0][0]
    g=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    title=[row for row in runs((g[:first]<150).mean(1)>.035,2) if row[1]-row[0]>h*.018]
    if not 1<=len(title)<=3:return
    area=rgb[:first].astype('int16')
    blue=(area[:,:,2]-area[:,:,0]>60)&(area[:,:,0]<35)
    if blue.sum()<100:return
    rects=[[x,t,r,b] for t,b in bands for x,r in cols]
    patch=rgb[first:bands[-1][1]].astype('int16')
    red=(patch[:,:,0]>165)&(patch[:,:,1]<78)&(patch[:,:,2]<85)
    orange=(patch[:,:,0]>170)&(patch[:,:,1]>78)&(patch[:,:,1]<159)&(patch[:,:,2]<68)
    body=(patch.max(2)<60)
    # Only accept repeated text panels. Ordinary decorative shapes stay on the standard path.
    if body.mean()<.009 or red.sum()<.00045*h*w:return
    ft=runs((g[bands[-1][1]+2:]<192).mean(1)>.015,2)
    footer=round(h*.976) if not ft else min(h-3,round(bands[-1][1]+2+sum(ft[-1])/2))
    return dict(mode='cards',rects=rects,rows=len(bands),cols=len(cols),title=title,footer=footer,
                paper=ink(rgb,paper,'#faffdf'),heading=ink(area,blue,'#034983'),
                red=ink(patch,red,'#e52118'),orange=ink(patch,orange,'#da5d18'),
                body=ink(patch,body,'#141611'),wave=bool(((area[:,:,0]-area[:,:,1])>70).sum()>w*.38))

def sheet(rgb):
    h,w=rgb.shape[:2]
    g=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    bars=[(a+b-1)//2 for a,b in runs((g[:h//4]<145).mean(1)>.6) if a>h*.008]
    if len(bars)<2:return
    y,z=bars[:2]
    if not h*.012<=z-y<h*.09:return
    bounds=runs((g<45).mean(0)>.94)
    left=next((b for a,b in bounds if a==0),0)
    right=next((a for a,b in bounds if b==w),w)
    separators=runs((g[y+1:z]<155).mean(0)>.82,1)
    xs=[left]+[(a+b-1)//2 for a,b in separators if a>left+w*.024 and b<right-w*.024]+[right]
    if not 5<=len(xs)<=17 or min(np.diff(xs))<w*.028:return
    # Autocorrelation of row ink estimates a fractional baseline pitch without reading every cell.
    profile=(g[z+2:,left:right]<140).mean(1)
    profile=np.clip(profile,0,.32);profile-=profile.mean()
    lo=max(6,int(h*.009));hi=int(h*.055)
    scores=np.correlate(profile,profile,'full')[len(profile)-1:]
    if not scores[0]:return
    peaks=[i for i in range(lo,hi) if scores[i-1]<scores[i]>=scores[i+1]]
    if not peaks:return
    pitch=next((j for j in peaks if scores[j]>.45*scores[0]),max(peaks,key=lambda j:scores[j]))
    if scores[pitch]<.25*scores[0]:return
    # Fit a long baseline to avoid drifting a few pixels per row.
    n=min(12,len(profile)//(2*pitch))
    pitch=round((int(np.argmax(scores[int(n*pitch-.45*pitch):int(n*pitch+.45*pitch)]))+int(n*pitch-.45*pitch))/n,3)
    count=math.floor((h-z-1)/pitch)
    if not 12<=count<=90:return
    def paper(a,b):
        patch=rgb[a:b,left:right]
        return ink(patch,patch.mean(2)>181,'#fff3c7')
    return dict(mode='sheet',xs=xs,bars=[y,z],pitch=pitch,count=count,
                title_bg=paper(1,y),header_bg=paper(y+1,z),side=color(rgb[h//2,0]))

def identify(rgb):
    return cards(rgb) or sheet(rgb)

def motion(frames,start,end):
    # Phase correlation recovers the incoming panel offset, including non-linear easing.
    if end-start<3:return [],0
    ref=frames[min(len(frames)-1,end+3)]
    h,w=ref.shape
    offsets=[];gaps=[]
    for k in range(start,end):
        now=frames[k]
        (dx,dy),score=cv2.phaseCorrelate(ref[:h//2].astype('float32'),now[:h//2].astype('float32'))
        gap=(now.mean(0)<24).mean()
        if dx<-w*.075:dx+=w
        if not np.isfinite(dx) or score<.06 or abs(dy)>h*.04:return [],0
        gaps.append(float(gap))
        offsets.append(round(max(0,min(1,dx/w)),5))
    if offsets[0]<.36 or offsets[-1]>.20 or any(b>a+.05 for a,b in zip(offsets,offsets[1:])):return [],0
    return offsets,round(min(.2,max(gaps)),4)

def swipe_mask(frames,start,offsets):
    """Distinguish a moving separator from a blank gap between two full pages."""
    samples=[];numerator=denominator=0.
    for j,offset in enumerate(offsets):
        if not .25<offset<.90:continue
        g=frames[start+j]
        w=g.shape[1]
        for x,r in runs((g<45).mean(0)>.9):
            gap=(r-x)/w
            if not (0<x<r<w and .035<gap<=.2):continue
            # Mask travels the width of the screen plus its own width.
            if abs(r/w-offset*(1+gap))<.016 and r/w-offset>.016:
                samples.append(gap)
                numerator+=(offset-.5)*((x+r)/(2*w)-offset)
                denominator+=(offset-.5)**2
                break
    if len(samples)<3 or np.std(samples)>.013:return 0.
    estimate=numerator/denominator if denominator>.02 else np.median(samples)
    if not .025<estimate<=.2 or abs(estimate-np.median(samples))>.02:return 0.
    return round(float(estimate),2)

def scan(path,notify):
    cap=cv2.VideoCapture(str(path))
    try:
        ok,frame=cap.read()
        if not ok or identify(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)) is None:return
        fps=cap.get(cv2.CAP_PROP_FPS)
        if not 5<=fps<=120:return
        if cap.get(cv2.CAP_PROP_FRAME_COUNT)>fps*120:raise ValueError('参考片超过两分钟，请分段。')
        notify('正在分别测量翻页、横向滑动和字幕变化…')
        h,w=frame.shape[:2]
        frames=[];changes=[];subtitles=[0];ys=[];heights=[]
        prev=None;source_count=0
        while ok:
            if source_count>120*fps:raise ValueError('参考片超过两分钟。')
            count=round((source_count+1)*30/fps)
            source_count+=1
            if count>len(frames):
                reduced=cv2.resize(frame,(180,240),interpolation=cv2.INTER_AREA)
                g=cv2.cvtColor(reduced,cv2.COLOR_BGR2GRAY)
                b,green,r=cv2.split(reduced)
                yellow=(b<115)&(green>176)&(r>190)
                yellow[:96]=False
                visible=np.flatnonzero(yellow.sum(1)>5)
                if len(visible)>3:
                    ys.append(float(np.median(visible)));heights.append(int(visible[-1]-visible[0]+1))
                if frames:
                    if (cv2.absdiff(g,frames[-1])>22).mean()>.063:changes.append(len(frames))
                    if np.count_nonzero(prev!=yellow)>max(62,.26*max(prev.sum(),yellow.sum())):
                        if len(frames)-subtitles[-1]>5:subtitles.append(len(frames))
                prev=yellow
                frames.extend([g]*(count-len(frames)))
            ok,frame=cap.read()
        groups=[]
        for k in changes:
            if groups and k-groups[-1][1]<=3:groups[-1][1]=k+1
            else:groups.append([k,k+1])
        if len(groups)>=12:raise ValueError('密集图文超过 12 页或持续运动，请分段提取。')
        transitions=[[0,0]]+groups
        if len(ys)<.33*len(frames):subtitles=[]
        caption_y=round(float(np.median(ys))/240,5) if subtitles else 0
        caption_size=round(float(np.median(heights))/240,5) if subtitles else 0
        scale=min(1080/min(h,w),1920/max(h,w))
        pages=[]
        for i,(start,stop) in enumerate(transitions):
            end=transitions[i+1][0] if i+1<len(transitions) else len(frames)
            if end-stop<6:raise ValueError('有一页停留时间过短，请截取稳定画面。')
            at=(stop+end)//2
            cap.set(cv2.CAP_PROP_POS_FRAMES,round(at*fps/30))
            ok,frame=cap.read()
            if not ok:raise ValueError('密集图文定位失败。')
            rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)
            spec=identify(rgb)
            if not spec:raise ValueError(f'第 {i+1} 页不是可识别的重复卡片或多列表格，请分段提取。')
            offsets,gap=motion(frames,start,stop)
            overlay=swipe_mask(frames,start,offsets)
            if overlay:
                gap=overlay
                spec['swipe_mask']=True
            cues=[]
            for j,k in enumerate(subtitles):
                next_k=subtitles[j+1] if j+1<len(subtitles) else len(frames)
                if k<end and next_k>start:
                    cues.append(dict(index=j,at=max(k,start)-start,until=min(next_k,end)-start))
            spec.update(start=round(start/30,5),still=round(at/30,5),seconds=round((end-start)/30,5),
                        source=[w,h],offsets=offsets,gap=gap,cues=cues,caption_y=caption_y,caption_size=caption_size)
            pages.append((spec,rgb))
        return [round(w*scale/2)*2,round(h*scale/2)*2],pages
    finally:cap.release()
