"""Five fixed designs. Every block has explicit coordinates and a reveal time."""
import math, os, re, json, html, base64, subprocess, tempfile, logging, io, shutil
from functools import lru_cache
from pathlib import Path
from PIL import Image,ImageFont,ImageDraw,ImageOps,ImageEnhance
from core import put,short,read
W,H=1080,1440
TYPES={'story':'照片故事','list':'编号清单','table':'对照表','quote':'观点卡片','steps':'分步指南'}
def ff():
    if shutil.which('ffmpeg'):return shutil.which('ffmpeg')
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()
@lru_cache(None)
def font(n,b=False):
    if isinstance(b,str):
        from replica_vision import face
        return face(b,n)
    path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/('msyhbd.ttc' if b else 'msyh.ttc')
    if path.exists():return ImageFont.truetype(str(path),n)
    name='Bold' if b else 'Regular'
    return ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-'+name+'.ttc',n,index=2)
def fold(s,n,b,w):
    f=font(n,b);rows=[]
    for line in s.splitlines():
        x=''
        for tok in re.findall(r'[a-zA-Z0-9_\-+./]+|.',line):
            if f.getlength(x+tok)>w and x:rows.append(x.rstrip());x=''
            for a in tok:
                if f.getlength(x+a)>w and x:rows.append(x);x=''
                x+=a
        if x.strip():rows.append(x.strip())
    return rows
class Page:
    def __init__(self,kind,base):
        self.kind=kind;self.base=base;self.ops=[]
    def box(self,x,y,w,h,c,r=0,t=0):
        self.ops.append((t,'b',x,y,w,h,c,r))
    def label(self,x,y,s,n,c,b=True,t=0,hot='',ink=None):
        # PIL and HTML share the same measured positions, including the emphasized span.
        f=font(n,b)
        if hot and hot in s:
            left,_,right=s.partition(hot)
            at=x+round(f.getlength(left));size=round(f.getlength(hot))
            self.box(at-2,y+int(n*.68),size+4,int(n*.43),ink or '#ffda76',4,t)
        if s:self.ops.append((t,'t',x,y,s,n,c,b))
    def block(self,s,x,y,w,h,n,c,b=False,t=0,hot='',ink=None,minimum=35):
        fit=None
        for k in range(n,minimum-1,-2):
            lines=fold(s,k,b,w-14);lh=round(k*1.46)
            if not lines or len(lines)*lh>h:continue
            if fit is None:fit=(lines,lh,k)
            # Keep hard breaks and prefer the largest size without a stranded last glyph.
            if len(lines)>1 and len(lines[-1])==1 and len(s.splitlines())==1:continue
            fit=(lines,lh,k)
            break
        if fit is None:raise ValueError('文字过长，请拆分区域或短句，未截断原文：'+s[:25])
        lines,lh,k=fit
        for i,line in enumerate(lines):self.label(x,y+(h-len(lines)*lh)//2+i*lh+int(k*.15),line,k,c,b,t,hot,ink)
    def draw(self,upto):
        canvas=self.base.copy();d=ImageDraw.Draw(canvas)
        for time,typ,x,y,a,b,c,v in self.ops:
            if time>upto:continue
            if typ=='b':d.rounded_rectangle((x,y,x+a,y+b),v,fill=c)
            else:d.text((x,y),a,font=font(b,v),fill=c,anchor='lt')
        return canvas
    def markup(self):
        buf=io.BytesIO();self.base.save(buf,'PNG')
        bg=base64.b64encode(buf.getvalue()).decode()
        out=['<div class="page"><img width="1080" height="1440" src="data:image/png;base64,'+bg+'">']
        for t,typ,x,y,a,b,c,v in self.ops:
            if typ=='b':style=f'width:{a}px;height:{b}px;background:{c};border-radius:{v}px';txt=''
            else:style=f'font-weight:{700 if v else 400};font-size:{b}px;color:{c};line-height:1;top:{y-round(b*.06)}px';txt=html.escape(a)
            out.append(f'<div data-at="{t}" style="left:{x}px;top:{y}px;{style}">{txt}</div>')
        return ''.join(out)+'</div>'
def compose(doc,folder):
    if (folder/'复刻.json').is_file():
        profile=read(folder/'复刻.json')
        if profile.get('design'):
            import screen_layout
            yield from screen_layout.compose(doc,profile)
            return
        from replica import compose as reproduce
        yield from reproduce(doc,folder)
        return
    if doc.get('captions') or any('panel' in p for p in doc['pages']):
        raise ValueError('请先选中刚提取并批准的密集图文母版，再应用到当前任务。')
    kind=doc['template_id'];total=len(doc['pages'])
    paper={'story':'#132F33','list':'#FAF7F0','table':'#112843','quote':'#55344A','steps':'#ECF3F0'}[kind]
    bg=Image.new('RGB',(W,H),paper)
    if kind=='story':
        for ext in ('png','jpg','jpeg'):
            f=folder/('背景.'+ext)
            if f.exists():
                with Image.open(f) as im:bg=ImageOps.fit(im.convert('RGB'),(W,H),centering=(.52,.52))
                break
        shade=Image.new('L',(1,H));shade.putdata([int(15+209*min(1,max(0,(j-300)/460))) for j in range(H)])
        bg.paste('#071B29',(0,0,W,H),shade.resize((W,H)))
    for i,entry in enumerate(doc['pages']):
        p=Page(kind,bg);rows=entry['lines'];dark=kind in ('story','table','quote')
        text='#FFFDF4' if dark else '#142F35';strong='#FFDD86' if dark else '#006754'
        hot=entry.get('highlight','');accent='#8B404C' if dark else '#F8D971'
        if kind=='story':p.box(0,0,W,365,'#801E32')
        brand=doc.get('brand','Uoffer')
        p.label(72,64,brand,36,text);p.label(833,67,f'{i+1:02d}   /   {total:02d}',30,text)
        if kind=='story':
            p.box(75,117,927,2,'#BC7178')
            p.block(entry.get('heading') or doc['title'],76,127,925,224,71,text,True,0,doc.get('focus',''),'#CC563C',47)
        else:
            p.box(74,144,81,10,strong,4)
            p.block(entry.get('heading') or doc['title'],70,185,938,217,73,text,True,0,doc.get('focus',''),accent,47)
        n=len(rows)
        if kind=='table':
            heads=entry.get('headers',['主题','怎么做','关注点'])
            if not all(len(x.split('|'))==3 for x in rows):raise ValueError('表格每行需要三列，以 | 分隔')
            rw=696//n;xs=[65,320,669,1015]
            p.box(65,456,950,97,'#A0DDCB',14,.30)
            for j,k in enumerate(heads):p.block(k,xs[j]+18,456,xs[j+1]-xs[j]-32,96,36,'#123339',True,.3,minimum=28)
            for j,l in enumerate(rows):
                t=round(.55+.18*j,2);y=552+j*rw
                p.box(65,y,950,rw-2,'#FFFDF8' if j%2==0 else '#EAF1F5',0,t)
                for k,cell in enumerate(l.split('|')):
                    if k:p.box(xs[k],y,2,rw,'#CFDDE1',0,t)
                    p.block(cell.strip(),xs[k]+17,y,xs[k+1]-xs[k]-29,rw-8,38,'#962D32' if k==2 else '#15324D',k!=1,t,hot,minimum=28)
        elif kind=='quote':
            p.label(62,433,'“',175,'#F3BD91',True,.32)
            p.block('\n'.join(rows),77,576,930,522,61,text,True,.52,hot,'#AD5063')
            p.box(78,1164,913,3,'#B38C9B',0,1.1)
        else:
            top=600 if kind=='story' else 442
            dy=(1240-top)//n
            for j,line in enumerate(rows):
                t=round(.42+j*.46,2);y=top+j*dy
                if kind=='story':
                    p.box(75,y+18,7,dy-42,'#FFD170',3,t)
                    p.block(line,115,y,872,dy-8,47,text,True,t,hot,'#A04446')
                elif kind=='steps':
                    if j<n-1:p.box(115,y+dy//2,5,dy,'#8CAFA6',2,t)
                    p.box(77,y+dy//2-40,80,80,'#086353',40,t)
                    p.label(106,y+dy//2-20,str(j+1),36,'#FFFFFF',True,t)
                    p.box(192,y+9,810,dy-18,'#FFFFFF',22,t)
                    p.block(line,228,y+10,744,dy-24,43,text,True,t,hot)
                else:
                    p.label(72,y+dy//2-27,f'{j+1:02d}',51,'#AB4D32',True,t)
                    p.block(line,192,y,803,dy-12,44,text,True,t,hot)
                    p.box(76,y+dy-3,919,2,'#D5CCC0',0,t)
        foot=entry.get('footer') or doc.get('footer') or TYPES[kind]
        p.block(foot,76,1294,926,83,36,strong,True,1.45,minimum=28)
        p.duration=max(5.3,round(sum(len(s) for s in rows)/7.5+1.5,1),entry.get('seconds',0))
        yield p

def htmlpage(p):
    return '''<!doctype html><meta charset="utf-8"><style>body{background:#111;margin:0}.page{width:1080px;height:1440px;position:relative;transform-origin:top left;overflow:hidden}div[data-at]{position:absolute;white-space:pre;font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;animation:show .36s both} @keyframes show{from{opacity:0;transform:translateY(9px)}to{opacity:1}}</style>'''+p.markup()+'''<script>const page=document.querySelector('.page');function fit(){page.style.transform='scale('+Math.min(innerWidth/1080,innerHeight/1440)+')'}fit();window.onresize=fit;for(let e of document.querySelectorAll('[data-at]'))e.style.animationDelay=e.dataset.at+'s';window.frame=t=>{for(let e of document.querySelectorAll('[data-at]')){e.style.animation='none';e.style.opacity=Number(e.dataset.at)<=t?'1':'0'}};</script>'''
def frames(p,htmlpath,browser):
    if browser:
        browser.goto(htmlpath.resolve().as_uri());browser.evaluate('document.fonts.ready')
        if browser.evaluate("""[...document.querySelectorAll('[data-at]')].some(e=>e.offsetLeft+e.offsetWidth>1078||e.offsetTop+e.offsetHeight>1438)"""):raise ValueError('排版越界')
    for t in sorted({0}|{op[0] for op in p.ops}):
        if browser:
            browser.evaluate('t=>window.frame(t)',t)
            with Image.open(io.BytesIO(browser.screenshot())) as im:img=im.convert('RGB')
        else:img=p.draw(t)
        yield t,img

def write_video(w,p,browser,path):
    prev=None;index=0;n=round(p.duration*30)
    for t,img in frames(p,path,browser):
        if prev is not None:
            raw=prev.tobytes()
            target=min(round(t*30),n-1)
            while index<target:
                w.write(raw);index+=1
            transition=4 if p.kind=='replica' else 10
            fade=min(transition,max(0,target+transition-index),n-index)
            for j in range(1,fade+1):
                w.write(Image.blend(prev,img,1-(1-j/fade)**3).tobytes());index+=1
        prev=img
    raw=prev.tobytes()
    while index<n:w.write(raw);index+=1
    return prev,index

def render(doc,out,assets,engine='auto'):
    out.mkdir(exist_ok=True,parents=True)
    if (out/'完成.json').exists() and (out/'预览.mp4').exists():return out/'预览.mp4'
    profile=read(assets/'复刻.json',{})
    width,height=profile.get('size',[W,H])
    if profile:engine='local'
    browser=driver=web=None
    if engine!='local':
        try:
            from playwright.sync_api import sync_playwright
            driver=sync_playwright().start()
            web=driver.chromium.launch(channel='msedge' if os.name=='nt' else None)
            browser=web.new_page(viewport={'width':1080,'height':1440})
        except Exception as exc:
            logging.warning('切换至本地字体排版 %s',str(exc).splitlines()[0])
    stream=None;count=0
    try:
        tmp=out/'render.tmp.mp4'
        music=next((f for f in [assets/'配音.wav',assets/'BGM.mp3'] if f.is_file()),None)
        cmd=[ff(),'-nostdin','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{width}x{height}','-r','30','-i','-']
        if music:
            bgm=music.suffix=='.mp3'
            cmd+=(['-stream_loop','-1'] if bgm else [])+['-i',str(music),'-af','volume=0.17' if bgm else 'apad','-shortest','-c:a','aac']
        cmd+=['-c:v','libx264','-threads','4','-preset','veryfast','-crf','16','-pix_fmt','yuv420p','-movflags','+faststart',str(tmp)]
        info=[];layers=[];previous=None
        with (out/('浏览器编码日志.txt' if browser else '编码日志.txt')).open('w') as log:
            stream=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=log)
            for i,p in enumerate(compose(doc,assets)):
                page=out/f'{i+1:02d}.html'
                if profile:
                    layers.append(p.layers)
                    page.write_text(f'<!doctype html><meta charset="utf-8"><body style="margin:0;background:#111"><img style="display:block;max-width:100%;max-height:100vh;margin:auto" src="{i+1:02d}.png">',encoding='utf8')
                else:page.write_text(htmlpage(p),encoding='utf8')
                try:
                    if profile.get('dense'):
                        import dense_layout
                        still,sz,previous=dense_layout.write_video(stream.stdin,p,previous)
                    else:still,sz=write_video(stream.stdin,p,browser,page)
                except Exception:
                    if not browser:raise
                    logging.warning('浏览器截帧失败，整条切回本地绘制。')
                    stream.kill();stream.wait()
                    return render(doc,out,assets,'local')
                still.save(page.with_suffix('.png'));count+=sz;info.append(sz)
            stream.stdin.close()
            if stream.wait(timeout=180):raise ValueError('编码失败，检查编码日志')
        subprocess.run([ff(),'-v','error','-xerror','-i',str(tmp),'-f','null','-'],check=True,timeout=180)
        os.replace(tmp,out/'预览.mp4')
        if profile:put(out/'文字图层.json',layers)
        put(out/'完成.json',dict(frames=count,pages=info,size=[width,height],renderer='原片复刻' if profile else ('Playwright' if browser else 'Pillow'),fps=30,audio=music.name if music else None))
        return out/'预览.mp4'
    finally:
        if stream and stream.poll() is None:stream.kill();stream.wait()
        if web:web.close()
        if driver:driver.stop()
