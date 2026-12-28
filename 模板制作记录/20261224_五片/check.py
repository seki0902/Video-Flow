from refine import *
import subprocess as sp
base=b/'核对';base.mkdir(exist_ok=True)
def asscolor(s):return '&H'+s[5:7]+s[3:5]+s[1:3]+'&'
def run(args):sp.run(['ffmpeg','-v','error','-y']+args,cwd=base,check=True)
for i,ts in enumerate([[1,11],[1,3.5,6,10],[9],[1.5,6],[.4,6]],1):
 roots=list((b/'精修').glob(f'*_{i:02}_*'))
 if not roots:continue
 root=roots[0];scene=read(root/'scene.json');doc=read(root/'draft_content.json')
 original=Path.cwd()/'视频号下载原片'/rows[i-1]['原片']
 for k,t in enumerate(ts):
  key=f'{i}_{k}';layers=['[Script Info]','ScriptType: v4.00+','PlayResX: 1080','PlayResY: 1440','[V4+ Styles]','Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding','Style: Default,Microsoft YaHei,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1','[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
  media=next(x for x in scene['media'] if x['start_us']<=us(t)<x['start_us']+x['duration_us'])
  for x in scene['slots']:
   if not x['span_us'][0]<=us(t)<x['span_us'][1]:continue
   l,u,r,d=x['box_px'];line=r'{\pos(%d,%d)}'%((l+r)/2,(u+d)/2)
   for part in x['runs']:
    st=scene['styles'][part['style_id']];c=asscolor(st['fill'])
    line+=r'{\fs%.2f\b%d\1c%s\bord%d\3c%s\u%d}'%(st['size_jy']*9.6*1.32,int(st['bold']),c,4 if st.get('stroke_fill') else 0,asscolor(st.get('stroke_fill','#ffffff')),int(st['underline']))+x['source_text'][slice(*part['range'])]
   layers.append('Dialogue: %s,0:00:00.00,0:00:30.00,Default,,0,0,0,,%s'%(x['z'],line))
  (base/(key+'.ass')).write_text('\n'.join(layers),encoding='utf-8-sig')
  auto=b/f'初稿/auto{i}_素材/clean_video.mp4'
  run(['-ss',str(t),'-i',str(original),'-ss',str(t-media['start_us']/1e6),'-i',media['path'],'-filter_complex',f'[1:v]ass={key}.ass[v];[0:v][v]hstack,scale=864:576','-frames:v','1',key+'.jpg'])
 print(root.name,len(doc['materials']['texts']),len(doc['materials']['audios']))

