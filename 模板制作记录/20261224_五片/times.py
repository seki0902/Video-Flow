import cv2,csv,pathlib,numpy as np
b=pathlib.Path(__file__).parent
for r in csv.DictReader(open(b/'记录.csv',encoding='utf-8-sig')):
 c=cv2.VideoCapture(str(pathlib.Path('视频号下载原片')/r['原片']));fps=c.get(5);n=0;prev=None;events=[]
 while True:
  ok,f=c.read()
  if not ok:break
  a=cv2.resize(f,(135,180),interpolation=3)
  if prev is not None:
   d=cv2.absdiff(a,prev)
   if d.mean()>1.7 or (r['序号']=='3' and d.mean()>.12):events.append((round(n/fps,2),round(d.mean(),1)))
  n+=1;prev=a
 print(r['序号'],n,events[:65])
