from pathlib import Path
import sys,json,cv2,shutil,subprocess,os,uuid
from PIL import Image,ImageDraw,ImageFont,ImageFilter
R=Path(__file__).resolve().parent
A=R/'模板生成验收_20261221'
os.environ['PATH']=str(A/'依赖/bin')+os.pathsep+os.environ['PATH']
sys.path.insert(0,str(R/'DeepSeek开发现场/开发交付/VideoFlow2'))
import draft
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2),'utf8')
def read(p):return json.loads(p.read_text('utf-8-sig'))
def font(z):return ImageFont.truetype('C:/Windows/Fonts/msyhbd.ttc',z)
def fit(t,z,w):
 while font(z).getlength(t)>w:z-=1
 return z
def line(t,x,y,w,z,c='#15171c',a=0,b=None,center=False,stroke=None,under=False):
 z=fit(t,z,w)
 l=round(font(z).getlength(t))
 if center:x+=(w-l)//2
 rows.append((t,x,y,l,z,c,a,b or dur,stroke,under))
def para(t,x,y,w,z,h,c,a,b):
 s=''
 for ch in t:
  if font(z).getlength(s+ch)>w:
   cut=len(s)-1 if ch in '，。、；：！？”' or (s.endswith('C') and ch=='S') else len(s)
   if i==3:cut-=3
   if s.endswith('CS'):cut-=2

   if s[-1].isdigit() and ch=='.':cut-=1
   line(s[:cut],x,y,w,z,c,a,b);s=s[cut:];y+=h
  s+=ch
 line(s,x,y,w,z,c,a,b)
 return y+h
W='#ffffff';B='#2146ac';K='#111419';T='#006e81';D='#921c32'
out=R/sys.argv[1];out.mkdir(exist_ok=False)
gallery=[]
for i,d in enumerate(sorted(A.glob('0*')),1):
 p=out/d.name;p.mkdir(exist_ok=True)
 v=cv2.VideoCapture(str(next((R/'视频号下载原片').glob(d.name[3:]+'*.mp4'))))
 fps=round(v.get(5));n=int(v.get(7));dur=n/fps
 def frame(t):
  v.set(1,round(t*fps));return Image.fromarray(cv2.cvtColor(v.read()[1],cv2.COLOR_BGR2RGB))
 C=read(d/'原片分析_复核.json')['manual_visual_observations']['full_original_copy_from_frames']
 rows=[];im=frame(0);g=ImageDraw.Draw(im)
 if i==1:
  im=frame(.3);g=ImageDraw.Draw(im)
  g.rectangle((0,248,1079,461),T);g.rectangle((50,475,838,1370),'#f0faff');g.rectangle((0,1380,837,1439),T)
  line(C[0],78,253,870,86,W,stroke='#123f49');line(C[1],78,359,830,80,'#ff8521',under=True)
  for j,y in enumerate([490,783,1085]):
   k=2+4*j;w=[942,810,797][j];g.rectangle((51,y-7,586,y+52),T)
   line(C[k],65,y,512,37,W)
   for m in [1,2]:
    t=C[k+m];yy=y+69+(m-1)*48
    line(t[:5],62,yy,176,35,K,.55+m*.62+j*.18,under=True);line(t[5:],244,yy,w-182,35,'#d71a22',.55+m*.62)
   para(C[k+3],62,y+166,w,32,43,K,2.7,dur)
  line(C[-1],100,1391,730,28,K,center=True)
 if i==2:
  g.rectangle((0,1390,1079,1439),'#eef3f9')
  for j in range(3):line(C[j],48,72+j*107,958,[64,58,39][j],K if not j else B,.15+j*.13)
  for k,y in [(3,436),(7,932)]:
   g.rectangle((53,y,1022,y+462),'#e6e7eb');g.rectangle((53,y,319,y+65),B)
   line(C[k],66,y+8,245,40,W,.38)
  for j,t in enumerate(['招聘会名称',C[4].split('：')[1],'举办时间','线下：12月12日 09:30 – 12月13日 18:00','线上：12.12 – 12.31，线上持续投递','举办地点',C[6].split('：')[1]]):
   line(t,78,510+j*54,920,36,B if j in [3,4] else K,.42,under=j in [0,2,5])
  y=1012
  for t in C[8:12]:
   a,b=t[1:].split('：',1);line(a,76,y,148,33,B,.42,under=True)
   if '联合主办' in b:
    line(b.split('，官方')[0]+'，',239,y,760,32,K,.42);b='官方'+b.split('，官方')[1];y+=50
   if '4.1' in b:
    line(b.split('，招聘')[0]+'，',239,y,760,32,K,.42);b='招聘'+b.split('，招聘')[1];y+=50
   y=para(b,239,y,760,32,50,K,.42,dur)
  line(C[-1],485,1404,575,22,K)
 if i==3:
  for y,h in [(0,405),(1310,130)]:
   im.paste(im.crop((0,y,186,y+h)).resize((1080,h)).filter(ImageFilter.GaussianBlur(7)),(0,y))
  im.paste(Image.blend(im.crop((0,577,1080,1310)),Image.new('RGB',(1080,733),'white'),.58),(0,577))
  g.rectangle((0,405,1079,576),'#ffe000')
  for j in range(3):line(C[j],58,68+102*j,964,79,[W,'#ffe879','#e71312'][j],center=True,stroke=K if j<2 else W)
  line(C[3],40,440,1000,71,K,center=True)
  line(C[-1],80,1340,920,50,W,center=True,stroke=K)
  for a,b,start,end in [(.33,3.25,4,9),(3.25,6.43,9,17),(6.43,dur,17,24)]:
   y=608
   for t in C[start:end]:
    t=t.replace('✅','◆').replace('▪','·')
    y=para(t,52,y,974,39 if start==9 else 42,64 if start==9 else 74,K if t.startswith('·') else '#095699',a,b)
   print(i,start,y)
 if i==4:
  im.paste(Image.blend(im.crop((0,0,1080,395)).filter(ImageFilter.GaussianBlur(45)),Image.new('RGB',(1080,395),'#77092b'),.62),(0,0))
  g.rectangle((118,41,131,376),'#ffde21')
  line(C[0],0,3,1080,16,W,center=True)
  for j in range(3):line(C[1+j],161,50+j*112,883,68,'#ffe734' if j==1 else W,under=j==1)
  g.rounded_rectangle((50,492,1029,1252),26,W)
  for a,b,start,end in [(.55,6,5,10),(6.55,dur,11,15)]:
   y=518
   for k in range(start,end):
    y=para(C[k],69,y,941,35,49 if k<10 else 58,D if k in [8,13] else K,a,b)
   print(i,start,y)
 im.save(p/'底板.png')
 def preview(ch,t):
  pic=im.copy();q=ImageDraw.Draw(pic)
  for j,(s,x,y,l,z,c,a,b,stroke,u) in enumerate(rows):
   if a<=t<b:
    s=ch.get(j,s);x+=round((l-font(z).getlength(s))/2);q.text((x,y),s,font=font(z),fill=c,anchor='lt',stroke_width=4 if stroke else 0,stroke_fill=stroke)
    if u:q.line((x,y+z+3,x+font(z).getlength(s),y+z+3),fill=c,width=3)
  return pic
 times=[[4],[4],[2,5,8],[4,10]][i-1]
 for h,t in enumerate(times):preview({},t).resize((360,480)).save(p/f'p{h}.png')

 changes=[['留学生大湾区求职','三场招聘会怎么选'],['大湾区招聘会参会指南','线上线下怎么参加'],['海归求职看这里','四类工作方向','先看岗位再投递'],['女儿在海外','同学回国工作后','两个人聊起了选择']][i-1]
 ids=[1,2,3] if i==4 else list(range(len(changes)))
 ch=dict(zip(ids,changes))
 for j,(s,x,y,l,z,c,a,b,stroke,u) in enumerate(rows):
  for before,after in [('活动亮点','活动看点'),('会议亮点','活动看点'),('岗位多','岗位数'),('适合人群','适合对象'),('核心业务','主要业务'),('申请方式','申请路径'),('我印象特别深','我记得很清楚'),('我心里','我心中')]:
   if before in s:ch[j]=s.replace(before,after)
 scene=read(next(d.glob('*/scene.json')))
 scene.update(id='VF25_'+str(i),base_rev='manual-v2-'+str(i),styles={},slots=[],meta={'source':scene['meta']['source']})
 scene['canvas']['duration_us']=round(dur*1e6)
 audio=next(d.glob('*/original_audio.m4a'));shutil.copy(audio,p/audio.name)
 for key,file in [('media','底板.png'),('audio',audio.name)]:
  scene[key]=[dict(path=file,name=key,start_us=0,duration_us=round(dur*1e6))]
 orig={};changed={}
 for j,(s,x,y,l,z,c,a,b,stroke,u) in enumerate(rows):
  sid='S%03d'%(j+1)
  orig[sid]={'r1':s};changed[sid]={'r1':ch.get(j,s)}
  assert font(z).getlength(changed[sid]['r1'])<=l+3,(s,ch.get(j))
  scene['styles'][sid]=dict(font_ref='DEFAULT',size_jy=round(z/9.6,2),bold=True,fill=c,underline=u,letter_spacing=0,line_spacing=0,**(dict(stroke_fill=stroke,stroke_width=30) if stroke else {}))
  scene['slots'].append(dict(slot_id=sid,role='title' if j in ids else 'text',source_text=s,z=j+1,span_us=[round(a*1e6),round(b*1e6)],box_px=[x,y,x+l,y+z],anchor='center',max_lines=1,safe_width_px=l,runs=[dict(id='r1',range=[0,len(s)],style_id=sid)],motion=[],keys=[]))
 if len(sys.argv)>2 and (Path(sys.argv[2])/d.name/'换稿.json').exists():
  changed=read(Path(sys.argv[2])/d.name/'换稿.json')
  ch={j:changed['S%03d'%(j+1)]['r1'] for j in range(len(rows))}
  for j,t in ch.items():
   if '\\n' in t or font(rows[j][4]).getlength(t)>rows[j][3]+3:raise ValueError(d.name+' 请缩短 S%03d'%(j+1))
 save(p/'原稿.json',orig);save(p/'换稿.json',changed)
 base=p/('VF25_'+d.name)
 if not base.exists():
  built=draft.build_original(scene,base,media_root=p)
  save(base/'scene.json',scene);save(base/'bindings.json',built['bindings']);save(base/'manifest.json',draft.project_manifest(base))
 bindings=read(base/'bindings.json')
 target=p/('试稿_'+d.name)
 if not target.exists():
  draft.stage_copy(base,target,bindings,changed)
  draft._finalize_draft_identity(target,round(dur*1e6))
  copy=read(target/'scene.json')
  for slot in copy['slots']:
   slot['source_text']=changed[slot['slot_id']]['r1'];slot['runs'][0]['range'][1]=len(slot['source_text'])
  save(target/'scene.json',copy)
  save(target/'manifest.json',draft.project_manifest(target))
  meta=read(target/draft.SIDECAR);meta['manifest_sha256']=draft.project_manifest(target)['sha256'];save(target/draft.SIDECAR,meta)
 for path,data in [(target,changed),(base,orig)]:
  doc=read(path/'draft_content.json')
  assert not draft.missing_assets(doc,path)
  assert sorted(json.loads(m['content'])['text'] for m in doc['materials']['texts'])==sorted(r['r1'] for r in data.values())
  assert all(0<=y and y+z<=1440 and x>=0 and x+l<=1080 for s,x,y,l,z,*_ in rows)
  assert all(y+z<=1310 for s,x,y,l,z,*_ in rows if i==3 and y<1310)

 for h,t in enumerate(times):preview(ch,t).resize((360,480)).save(p/f'q{h}.png')
 print(p,len(rows),len(ch))

 for j,sub in enumerate([{},ch]):
  name=['原稿','换稿'][j]
  proc=subprocess.Popen(['ffmpeg','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1080x1440','-r',str(fps),'-i','-','-i',str(audio),'-c:a','copy','-c:v','libx264','-preset','veryfast','-crf','16','-pix_fmt','yuv420p','-movflags','+faststart',str(p/(name+'.mp4'))],stdin=subprocess.PIPE)
  last=None
  for f in range(n):
   t=f/fps;state=tuple(a<=t<b for s,x,y,l,z,c,a,b,*_ in rows)
   if state!=last:buf=preview(sub,t).tobytes();last=state
   proc.stdin.write(buf)
  proc.stdin.close();assert proc.wait()==0
  v2=cv2.VideoCapture(str(p/(name+'.mp4')));assert int(v2.get(7))==n;v2.release()
 for t in times:gallery.append([frame(t),preview({},t),preview(ch,t)])
sheet=Image.new('RGB',(1080,480*len(gallery)))
for y,row in enumerate(gallery):
 for x,pic in enumerate(row):sheet.paste(pic.resize((360,480)),(360*x,480*y))
sheet.save(out/'原片-修订-换稿.jpg',quality=94)

