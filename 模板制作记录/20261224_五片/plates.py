from pathlib import Path
import csv,subprocess as sp
b=Path(__file__).resolve().parent
a=b/'素材';a.mkdir(exist_ok=True)
rows=list(csv.DictReader(open(b/'记录.csv',encoding='utf-8-sig')))
def box(x,y,w,h,c):return f'drawbox={2*x}:{2*y}:{2*w}:{2*h}:0x{c}:t=fill'
def video(i,name,start,dur,filters,still=False):
 out=a/(name+'.mp4')
 if out.exists() and out.stat().st_size:return
 src=Path('视频号下载原片')/rows[i-1]['原片']
 vf=(['trim=end_frame=1','loop=-1:1:0','setpts=N/FRAME_RATE/TB'] if still else [])+filters
 sp.run(['ffmpeg','-v','error','-ss',str(start),'-i',str(src),'-vf',','.join(vf),'-t',str(dur),'-an','-c:v','libx264','-threads','3','-preset','veryfast','-crf','15','-pix_fmt','yuv420p','-y',str(out)],check=True)
video(1,'名单',0,13.75,[box(0,0,540,720,'fefefe'),box(39,87,462,42,'f8ebe8')],True)
for j,s in enumerate([1,3.3,6]):
 fs=[box(20,22,500,67,'e8f5ef'),box(179,27,113,58,'18b27c'),box(76,111,329,31,'ffffff'),box(408,114,84,26,'16ad78'),box(0,390,540,36,'fcfcfc'),box(20,666,504,39,'fcfcfc')]
 for k in range(4):
  y=[197,322,446,570][k]
  fs.extend([box(208,y-15,275,79,'f7fbf9' if k==0 else 'fcfcfc'),box(316,y-11,82,23,'bee8d5')])
 video(2,'品牌'+str(j),s,4.8,fs,True)
video(2,'名单尾页',8.7,3.5,['delogo=x=230:y=777:w=620:h=79:show=0'])
video(3,'湾区',0,10.1,[box(89,74,362,41,'a93020'),box(69,626,402,43,'003448')],True)
video(4,'加州封面',0,2,[box(0,0,540,303,'a40204'),box(0,36,540,83,'ffffff')])
fs=[box(10,18,520,584,'540301'),box(63,630,414,56,'ffdc08')]
for y in [26,116,206]:fs.append(box(198,y,135,34,'2c56c9'))
for y in [255,435]:fs.append(box(231,y,69,29,'ffffff'))
video(4,'加州内页',6,6.2,fs,True)
video(5,'江浙沪封面',0,1.1,['delogo=x=249:y=409:w=580:h=141','delogo=x=165:y=633:w=750:h=101','delogo=x=46:y=833:w=989:h=95'],True)
video(5,'江浙沪内页',6,7,[box(18,21,504,678,'fefefe')],True)
