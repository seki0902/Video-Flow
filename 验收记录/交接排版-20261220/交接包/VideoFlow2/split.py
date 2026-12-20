import subprocess,tempfile,shutil,os,difflib,re,json
from pathlib import Path
from core import read,put,short
_engine=None

def executable():
    if shutil.which('ffmpeg'):return shutil.which('ffmpeg')
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def detect(im):
    global _engine
    if os.getenv('FLOW_TEST_ENG')=='1':
        import io,csv
        buf=io.BytesIO();im.save(buf,'PNG')
        data=subprocess.check_output(['tesseract','stdin','stdout','--psm','6','tsv'],input=buf.getvalue(),stderr=subprocess.DEVNULL).decode()
        return [(int(r['left']),int(r['top']),int(r['width']),int(r['height']),r['text']) for r in csv.DictReader(data.splitlines(),delimiter='\t') if r['text'] and float(r['conf'])>40]
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR
    if _engine is None:
        _engine=RapidOCR(intra_op_num_threads=min(4,os.cpu_count() or 1),inter_op_num_threads=1)
    result,_=_engine(np.asarray(im)[:,:,::-1].copy())
    found=[]
    for box,s,confidence in result or []:
        if confidence<.60 or not s.strip():continue
        xx,yy=zip(*box);found.append((int(min(xx)),int(min(yy)),int(max(xx)-min(xx)),int(max(yy)-min(yy)),s.strip()))
    return found

def sim(a,b):return difflib.SequenceMatcher(None,a,b,autojunk=False).ratio()
def info(t,im,boxes):
    w,h=im.size;lines=[]
    for x,y,bw,bh,txt in sorted(boxes,key=lambda z:z[1]):
        if not lines or abs(y-lines[-1][0])>max(6,bh*.58):lines.append([y,[]])
        lines[-1][1].append((x,txt))
    text='\n'.join(' '.join(s for _,s in sorted(items)) for _,items in lines)
    key=re.sub(r'[\W_]','',text).lower()
    return dict(t=t,boxes=boxes,key=key,text=text,lines=len(lines),columns=sum(len(items)>=2 for _,items in lines),ys=[round(y/h,3) for y,_ in lines],w=w,h=h)

def group(samples,end):
    pages=[]
    for z in samples:
        if len(z['key'])<2:continue
        if pages:
            b=pages[-1]['best'];a=b['key'];c=z['key']
            same=(a in c or c in a or sim(a,c)>.65 or (len(c)>len(a) and sim(a,c[:len(a)])>.71))
            if same:
                if len(c)>=len(a):pages[-1]['best']=z
                pages[-1]['frames']+=1
                continue
        pages.append(dict(start=z['t'],best=z,frames=1))
    if not pages:raise ValueError('未检测到可用文字，检查下载是否完整或图片是否过小。')
    pages=[p for p in pages if p['frames']>1 or len(p['best']['key'])>=8] or [max(pages,key=lambda p:len(p['best']['key']))]
    if len(pages)>12:raise ValueError('检测到超过12页，疑似滚动字幕或高频转场，保留原片供另行适配。')
    pages[0]['start']=0
    for i,p in enumerate(pages):
        z=p.pop('best');p['end']=pages[i+1]['start'] if i+1<len(pages) else end
        p.update(still=z['t'],text=z['text'],ys=z['ys'],columns=z['columns'],boxes=z['boxes'],lines=z['lines'])
    return pages

def identify(text,pages):
    if text.count('|')>=4 or sum(p.get('columns',0)>=3 for p in pages)>len(pages)/2:return 'table'
    if re.search('步骤|第[一二三]步|流程|Step ',text,re.I):return 'steps'
    if re.search('清单|合集|个工具|个技巧|个网站|必看',text):return 'list'
    if len(pages)==1 and len(text.strip())<=44:return 'quote'
    return 'story'

def choose(frames):
    import numpy as np
    # Compare coarse high-contrast edge maps rather than individual pixels.
    scores=[];previous=None
    for i,img in enumerate(frames):
        x=np.asarray(img,dtype=np.int16)
        edge=(np.abs(x[:,1:]-x[:,:-1])>35)
        if previous is not None:
            a=np.mean(edge!=previous)
            if a>.018:scores.append((a,i))
        previous=edge
    n=len(frames);selected={0,n-1}
    for score,i in sorted(scores,reverse=True):
        for k in (i-1,min(n-1,i+1)):
            if all(abs(j-k)>1 for j in selected):selected.add(k)
            if len(selected)>=14:break
        if len(selected)>=14:break
    # Include a sparse safety sample for very gradual reveals, cap OCR calls.
    for i in range(7,n,8):
        if len(selected)>=18:break
        if all(abs(j-i)>3 for j in selected):selected.add(i)
    return sorted(selected)
def dense_summary(video,job):
    """Read stable card pages; avoid treating hundreds of tiny worksheet cells as prose."""
    from PIL import Image,ImageOps
    import dense_vision
    result=dense_vision.scan(video,lambda _:None)
    if not result:return
    size,frames=result
    pages=[]
    cols=min(3,len(frames))
    sheet=Image.new('RGB',(cols*300,((len(frames)+cols-1)//cols)*400),'#eeeae4')
    for i,(spec,rgb) in enumerate(frames):
        im=Image.fromarray(rgb)
        sheet.paste(ImageOps.pad(im,(296,396)),(i%cols*300+2,i//cols*400+2))
        # The input to the writer is a topic reference, never an employment database.
        if spec['mode']=='cards':
            edge=spec['rects'][0][3]
            part=im.crop((0,0,im.width,edge))
        else:part=im.crop((0,0,im.width,spec['bars'][-1]+1))
        z=info(spec['still'],im,detect(part))
        pages.append(dict(start=spec['start'],end=spec['start']+spec['seconds'],still=spec['still'],
                          text=z['text'],boxes=z['boxes'],columns=z['columns'],lines=z['lines'],ys=z['ys']))
    sheet.save(job/'参考分镜.jpg',quality=86)
    data=dict(template='list',width=im.width,height=im.height,seconds=pages[-1]['end'],pages=pages,
              ocr_frames=len(pages),decoded=round(pages[-1]['end']*30),
              note='密集图文只摘取各页标题、首排卡片或表头作为选题，招聘状态与日期需独立核实。')
    put(job/'分析.json',data)
    return data

def analyze(video,job,bank):
    from PIL import Image,ImageOps,ImageFilter
    job.mkdir(exist_ok=True,parents=True)
    try:summary=dense_summary(video,job)
    except (ValueError,OSError,RuntimeError):summary=None
    if summary:return summary
    with tempfile.TemporaryDirectory() as td:
        args=[executable(),'-nostdin','-hide_banner','-loglevel','error','-xerror','-i',str(video),'-an','-vf','fps=2,scale=640:960:force_original_aspect_ratio=decrease','-frames:v','241','-q:v','3',str(Path(td)/'%04d.jpg')]
        r=subprocess.run(args,capture_output=True,timeout=240)
        files=sorted(Path(td).glob('*.jpg'))
        if r.returncode or not files:raise ValueError('不能解码视频，请检查下载是否完整')
        if len(files)>240:raise ValueError('只处理两分钟内的短视频，原文件已归档')
        samples=[]
        for f in files:
            with Image.open(f) as img:samples.append(img.convert('L').resize((144,180)).filter(ImageFilter.GaussianBlur(.65)))
        picks=choose(samples)
        seq=[]
        for i in picks:
            with Image.open(files[i]) as src:im=src.convert('RGB')
            seq.append(info(i/2,im,detect(im)))
        try:pages=group(seq,len(files)/2)
        except ValueError:
            pages=[dict(start=0,end=len(files)/2,still=0,text='',ys=[],columns=0,boxes=[],lines=0)]
        cols=min(len(pages),3);sheet=Image.new('RGB',(cols*300,((len(pages)+cols-1)//cols)*400),'#eeeae4')
        for i,p in enumerate(pages):
            with Image.open(files[int(2*p['still'])]) as im:
                sheet.paste(ImageOps.pad(im.convert('RGB'),(296,396)),(i%3*300+2,i//3*400+2))
        sheet.save(job/'参考分镜.jpg',quality=86)
        text='\n'.join(p['text'] for p in pages)
        tid=identify(text,pages)
        data=dict(template=tid,width=seq[0]['w'],height=seq[0]['h'],seconds=len(files)/2,pages=pages,ocr_frames=len(picks),decoded=len(files))
        put(job/'分析.json',data)
        return data
