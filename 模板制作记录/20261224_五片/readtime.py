import cv2,numpy as np,csv,pathlib
b=pathlib.Path(__file__).parent
for i,r in enumerate(csv.DictReader(open(b/'记录.csv',encoding='utf-8-sig')),1):
 if i>3:break
 c=cv2.VideoCapture(str(pathlib.Path('视频号下载原片')/r['原片']));fps=c.get(5);n=0;prev=None;events=[]
 while True:
  ok,f=c.read()
  if not ok:break
  if i==3:
   if n%6==0:print(round(n/fps,2),[int((f[2*y-12:2*y+12,90:990,2]<140).mean()*100) for y in (178,205,231,257,292,319,345,372,408,434,460,486,522,548,575,646)])
  else:
   a=f[1070:1180] if i==1 else f[778:852]
   m=(a[:,:,2]>165)&(a[:,:,0]<120)&(a[:,:,1]>150)
   if prev is not None and np.count_nonzero(m!=prev)>1800:events.append(round(n/fps,2))
   prev=m
  n+=1
 print(i,events)
