"""Read-only media inspection. Decode locally, OCR only representative frames."""
import math, subprocess, re, io
import numpy as np
import cv2
from PIL import Image, ImageOps
import split,layout
from review_text import norm,find,check
import review_visual
from difflib import SequenceMatcher

def run(args,timeout=160):
    return subprocess.run([layout.ff(),'-nostdin','-hide_banner','-nostats','-protocol_whitelist','file,pipe',*args],
                          capture_output=True,timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

def plan_frames(small,seconds,timing):
    """Prefer final reveal of each known page, otherwise detect stable cuts."""
    if timing:
        times=[]
        start=0.
        for frames in timing['pages']:
            end=start+frames/timing['fps']
            times.append((max(start,end-min(.48,(end-start)*.14)),end-start))
            start=end
        return times[:12],True
    if not len(small):return [(seconds*.5,seconds)],False
    # One difference every 250 ms. Ignore tiny cursor/compression movement.
    diffs=np.abs(np.diff(small.astype('int16'),axis=0)).mean((1,2))
    edges=[0.]
    for idx in sorted(np.flatnonzero(diffs>8),key=lambda j:-diffs[j]):
        t=(idx+1)/4
        if t<seconds-.55 and all(abs(t-x)>=1.05 for x in edges):edges.append(t)
        if len(edges)>=10:break
    if len(edges)==1 and seconds>4:
        edges.extend(np.arange(0,seconds, max(3.,seconds/8))[1:].tolist())
    edges=sorted(edges)+[seconds]
    return [(a+.80*(b-a),b-a) for a,b in zip(edges,edges[1:]) if b>a],False

def video(r,path,timing):
    # blackdetect runs before the low-rate preview sampler.
    cmd=['-v','info','-xerror','-i',str(path),'-an','-t','180','-vf',
         'scale=144:180,blackdetect=d=0.18:pic_th=0.985:pix_th=0.055,fps=4','-pix_fmt','gray','-f','rawvideo','-']
    proc=run(cmd)
    log=proc.stderr.decode('utf8','replace')
    if proc.returncode:
        find(r,'视频文件','DECODE','整片','FFmpeg 无法完整解码画面。','检查原片是否损坏或还在导出。',True)
        return []
    cap=cv2.VideoCapture(str(path))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS)
        width,height=[int(cap.get(k)) for k in (cv2.CAP_PROP_FRAME_WIDTH,cv2.CAP_PROP_FRAME_HEIGHT)]
        count=cap.get(cv2.CAP_PROP_FRAME_COUNT)
    finally:cap.release()
    small=np.frombuffer(proc.stdout,np.uint8).reshape(-1,180,144)
    secs=count/fps if fps>0 and count>0 else len(small)/4.
    if secs<=0 or not math.isfinite(secs):
        find(r,'视频文件','EMPTY','整片','没有可用的视频帧。','检查导出文件。',True)
        return []
    r['metrics'].update({'画幅':f'{width} × {height}','帧率':round(fps,2),'时长':f'{secs:.2f} 秒'})
    check(r,'视频解码与黑帧','检查前 180 秒，超出部分未检。' if secs>180 else '逐帧解码，检查连续黑场。','未核验' if secs>180 else '已检查')
    for a,b,d in re.findall(r'black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)',log):
        edge=float(a)<.12 or float(b)>secs-.12
        find(r,'连续黑场','BLACK',f'{a}–{b} 秒',f'连续黑场约 {float(d):.2f} 秒。','确认是否为有意的淡入淡出，检查视频轨道空隙。',float(d)>=.5 and (not edge or float(d)>secs*.9))
    if len(small)>4:
        transient=review_visual.transient_cues(small)
        for t in transient[:6]:
            find(r,'短促画面','TRANSIENT',f'{t:.2f} 秒附近',
                 '低频抽样发现画面短暂变化后恢复。','回看此处是否有遮挡、误插帧或有意闪白。')
        signal=np.abs(np.diff(small.astype('int16'),axis=0)).mean((1,2))
        jumps=np.where(signal>24)[0]
        if len(jumps)>2 and np.any(np.diff(jumps,n=1)[:-1]+np.diff(jumps,n=1)[1:]<=4):
            find(r,'剪辑节奏','FLASH','整片','检测到 1 秒内多次强烈画面变化。','回看转场是否有闪屏或误插帧。')
    if 'Audio:' in log:
        p=run(['-v','info','-xerror','-i',str(path),'-vn','-t','180','-af','volumedetect','-f','null','-'])
        audio=p.stderr.decode('utf8','replace')
        m=re.search(r'max_volume: (-?\d+(?:\.\d+)?) dB',audio)
        mean=re.search(r'mean_volume: (-?\d+(?:\.\d+)?) dB',audio)
        if p.returncode or not m:
            check(r,'音轨','未能分析声音。','未核验')
        else:
            peak=float(m[1])
            r['metrics']['音频峰值']=str(peak)+' dBFS'
            if mean:r['metrics']['平均音量']=mean[1]+' dBFS'
            if peak<-50 or (mean and float(mean[1])>-7):
                find(r,'音量','AUDIO','音轨','声音接近静音或平均电平偏高。','确认配乐、配音和导出音量。')
            check(r,'音频电平','检查音轨峰值和平均电平。')
        check(r,'完整音画同步','画面文字匹配只覆盖部分片段。唇形、配乐与转场请回看原视频。','未核验')
    else:
        check(r,'音轨','没有音轨，允许无声图文片。','不适用')
        if timing and timing.get('audio'):
            find(r,'音轨缺失','MISSING_AUDIO','整片','制作记录有音频，成片未检出音轨。','核对配音或配乐导出设置。',True)
    if timing and abs(sum(timing['pages'])/timing['fps']-secs)>.2:
        find(r,'输出核对','DURATION','整片','实际时长与制作时间轴不一致。','核对是否导出了完整视频。')
        timing=None
    plan,known=plan_frames(small,min(180,secs),timing if secs<=180 else None)
    result=[]
    for i,(t,duration) in enumerate(plan):
        def get(at):
            return run(['-v','error','-ss',str(round(at,3)),'-i',str(path),'-frames:v','1','-vf',
                        'scale=840:1120:force_original_aspect_ratio=decrease','-c:v','mjpeg','-q:v','2','-f','image2pipe','-'],30)
        p=get(t)
        if not p.stdout:p=get(max(0,t-.25))
        if p.stdout:
            with Image.open(io.BytesIO(p.stdout)) as im:
                result.append((im.convert('RGB'),t,duration,i if known else None))
        else:check(r,f'抽帧 {t:.1f} 秒','没有取得该帧。','未核验')
    return result

def measure_layout(r,doc,assets):
    # Inspect only coordinates generated by VideoFlow. User styles never compared.
    for i,page in enumerate(layout.compose(doc,assets),1):
        rects=[]
        for _,typ,x,y,a,b,_,bold in page.ops:
            if typ!='t':continue
            f=layout.font(b,bold)
            w=f.getlength(a)
            h=f.getbbox(a,anchor='lt')[3]
            if x<0 or y<0 or x+w>page.base.width+1 or y+h>page.base.height+1:
                find(r,'排版','BOUNDS',f'第{i}页',f'“{a[:20]}”超出画布。','缩短本行文字或调整位置。',True)
            for l,u,right,bot,other in rects:
                area=max(0,min(x+w,right)-max(l,x))*max(0,min(y+h,bot)-max(u,y))
                if area>.16*max(1,min(w*h,(right-l)*(bot-u))):
                    find(r,'排版','OVERLAP_BOX',f'第{i}页',f'“{a[:12]}”与“{other[:12]}”文字区域相交。','检查相邻文字的位置和字号。')
            rects.append((x,y,x+w,y+h,a))
    check(r,'版面坐标','按程序排版结果检查文字之间的重叠和画布边界。')

def compare(r,doc,found,known):
    title=norm(doc['title'])
    alltext=''.join(norm(s) for s in found)
    if not alltext:
        check(r,'成片与文案','没有识别到文字，无法比对。','未核验')
        return
    missing=[]
    common=any(not page.get('heading') for page in doc['pages'])
    if common and title and not any(title in norm(s) for s in found):missing.append(('标题',doc['title']))
    total=int(common)
    for idx,page in enumerate(doc['pages']):
        where=f'第{idx+1}页'
        frames=found[idx:idx+1] if known else found
        samples=[norm(s) for s in frames]
        # A centered row number can be recognized between two lines of a wrapped label.
        if doc.get('template_id')=='list' and not page.get('panel'):
            for frame in frames:
                labels=re.findall(r'(?m)^(0[1-6]) +',frame)
                if labels==[f'{i+1:02}' for i in range(len(page['lines']))]:
                    samples.append(norm(re.sub(r'(?m)^0[1-6] +','',frame)))
        texts=page.get('headers',[])+[cell for line in page['lines'] for cell in line.split('|')]
        if page.get('heading'):texts.append(page['heading'])
        footer=page.get('footer') or doc.get('footer')
        if footer:texts.append(footer)
        for text in texts:
            if norm(text):
                total+=1
                if not any(norm(text) in hay for hay in samples):missing.append((where,text))
    for where,s in missing[:8]:
        find(r,'成片文字','OCR_DIFF',where,f'抽帧未完整匹配“{s[:55]}”。','回看片段，确认文字是否有意调整、未显示完整或识别有误。')
    r['metrics']['匹配文案']=f'{total-len(missing)} / {total} 项'
    check(r,'成片与文案','按页核对标题、表头、正文和页脚。' if known else '在全部抽样帧中匹配，忽略标点和空白。识别偏差只提示。')

def dense_sample(r,doc,words,known):
    """Only claim coverage for the title band, not hundreds of tiny worksheet cells."""
    hits=0
    for i,page in enumerate(doc['pages']):
        expected=page.get('heading') or doc['title']
        samples=words[i:i+1] if known else words
        if any(norm(expected) in norm(s) for s in samples):hits+=1
        else:find(r,'成片文字','OCR_DIFF',f'第{i+1}页','标题未能完整识别。','回看标题、文字边缘与遮挡。')
    r['metrics']['密集页标题匹配']=f'{hits} / {len(doc["pages"])} 项'
    check(r,'密集图文正文','已检查排版坐标，成片 OCR 抽查顶部标题。卡片、表格正文及叠加字幕仍需逐页核对。','未核验')

def inspect(r,src,out,doc=None,timing=None,assets=None,ocr=True):
    dense=bool(doc and any(p.get('panel') for p in doc['pages']))
    still=src.suffix.lower() in {'.jpg','.png','.jpeg','.webp','.bmp'}
    if still:
        with Image.open(src) as img:
            im=ImageOps.exif_transpose(img).convert('RGB')
            r['metrics']['画幅']=f'{im.width} × {im.height}'
            im.thumbnail((1200,1600))
            frames=[(im,0,None,None)]
    else:frames=video(r,src,timing)
    if not frames:
        check(r,'画面抽样','没有可用的画面。','未核验')
        return []
    if doc and assets is not None:
        try:measure_layout(r,doc,assets)
        except Exception as ex:check(r,'版面坐标',type(ex).__name__,'未核验')
    else:check(r,'版面坐标','独立导出素材不与原模板样式作差异比较。','不适用')
    (out/'frames').mkdir(exist_ok=True)
    words=[]
    visual_count=0
    for j,(im,t,duration,idx) in enumerate(frames,1):
        pos=f'第{idx+1}页' if idx is not None else ('图片' if still else f'{t:.2f} 秒')
        filename=f'frames/{j:02d}.jpg'
        im.save(out/filename,quality=90)
        r['frames'].append(dict(image=filename,label=pos,time=round(t,3)))
        if duration:
            start=t-duration+(min(.48,duration*.14) if idx is not None else duration*.2)
            r['frames'][-1].update(start=round(max(0,start),3),end=round(start+duration,3))
        gray=np.asarray(im.convert('L'))
        if gray.std()<2.0:
            find(r,'画面','BLANK',pos,'画面接近单色。','确认是否有意留白或转场。')
        elif cv2.Laplacian(gray,cv2.CV_64F).var()<13:
            find(r,'清晰度','BLUR',pos,'边缘细节偏少，可能模糊。','检查原图和字号，虚化背景可忽略。')
        if not ocr:continue
        try:
            sample=im
            if dense and idx is not None and idx<len(doc['pages']):
                fraction=.06 if doc['pages'][idx].get('panel')=='sheet' else .19
                sample=im.crop((0,0,im.width,round(im.height*fraction)))
            boxes=split.detect(sample)
            s=split.info(t,im,boxes)['text']
        except Exception as e:
            check(r,'文字识别',f'{pos} 未完成，{type(e).__name__}。','未核验')
            s='';boxes=[]
        words.append(s)
        r['frames'][-1]['ocr']=s
        low,small=review_visual.text_cues(im,boxes)
        if visual_count<8 and (low or small):
            if low:
                find(r,'文字对比度','LOW_CONTRAST',pos,
                     f'识别区域明暗差偏低，例如“{low[0]}”。',
                     '放大检查文字与背景的区分，必要时调整颜色或加底。')
                visual_count+=1
            if small and visual_count<8:
                find(r,'文字大小','SMALL_TEXT',pos,
                     f'部分横向文字相对画面较小，例如“{small[0]}”。',
                     '按手机实际观看尺寸确认可读性，必要时放大。')
                visual_count+=1
        if re.search(r'小红书号|抖音号|视频号[:：]|未经授权|禁止转载|仅供预览|样图|watermark|shutterstock|视觉中国',s,re.I):
            find(r,'画面残留','WATERMARK',pos,'检测到可能的来源标志、水印或版权提示。','确认使用权限，检查背景是否仍有旧字。')
        if any(len(norm(x[-1]))>=3 and (x[0]<2 or x[1]<2 or x[0]+x[2]>=im.width-1 or x[1]+x[3]>=im.height-1) for x in boxes):
            find(r,'文字边缘','EDGE',pos,'识别到紧贴画面边界的文字。','检查画面是否有裁字。')
        if duration and idx is not None and doc and idx<len(doc['pages']):
            chars=sum(len(norm(l)) for l in doc['pages'][idx]['lines'])
            if duration<max(1.4,chars/10+.55):
                find(r,'停留时间','PACE',pos,f'{chars} 个正文字符只显示 {duration:.1f} 秒。','建议每秒不超过约 10 个正文字符，并给最后一行留出阅读时间。')
    r['metrics']['抽样画面']=len(frames)
    check(r,'清晰度与留白','抽样观察，边缘强度仅作线索。')
    check(r,'OCR 与残留文字',f'共 {len(words)} 张，{sum(bool(s) for s in words)} 张识别到文字。','已检查' if any(words) else '未核验')
    check(r,'文字可读性','仅按 OCR 区域估算明暗和相对高度，无法确认设计意图；未识别文字及未抽样画面需人工检查。',
          '已检查' if any(words) else '未核验')
    if not still:
        check(r,'短促画面变化','前 180 秒按每秒 4 帧检查孤立变化，可能漏掉更短的遮挡或闪帧。','已检查' if float(r['metrics']['时长'].split()[0])<=180 else '未核验')
    if doc and ocr:
        known=all(x[-1]==i for i,x in enumerate(frames))
        if dense:dense_sample(r,doc,words,known)
        else:compare(r,doc,words,known)
    if not still and not timing:
        unique=list(dict.fromkeys(norm(x) for x in words if norm(x)))
        if unique and duration_limit(r,unique)>0:
            find(r,'阅读速度','FAST','整片','抽样文字量相对时长偏多。','回看末屏和密集段落，确认有时间读完。')
    return [(f'样帧 {r["frames"][i]["time"]:.2f} 秒',s) for i,s in enumerate(words) if s]

def duration_limit(r,unique):
    secs=float(str(r['metrics']['时长']).split()[0])
    new=len(unique[0])
    for old,cur in zip(unique,unique[1:]):
        new+=len(cur)-sum(m.size for m in SequenceMatcher(None,old,cur).get_matching_blocks())
    return new-13*secs-12
