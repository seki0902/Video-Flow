from refine import *
import shutil
notes=['7.77秒两页换页，原初稿把品牌与下一行算法合并，拆为两页各14行双栏，字幕独立。翻页用淡变近似。英伟达、索尼音乐两行被字幕遮挡，部分文字待核。','2.30秒及4.80秒，初稿缺品牌卡，恢复三页12家企业和横移关键帧。8.70秒后保持原表模糊，去字幕处有轻微模糊。','0.55至7.14秒，清除重复香港段及K等碎片，用空白首帧和逐行渐显重建，末尾留【粤】单独可改。','2秒切页，删除照片内UCSB等重复OCR层，修正“州国际人才双选会”为“加州国际人才双选会”，恢复线上线下清单。扫入改渐显。','1.03秒由会场转白卡，封面三层描边，三场日期分红色独立文本。封面擦字处轻微模糊，正文以渐显近似。']
ids=set()
for i,r in enumerate(rows,1):
 root=next((b/'精修').glob(f'*_{i:02}_*'))
 meta=read(root/'draft_meta_info.json');doc=read(root/'draft_content.json')
 test=next((b/'试填').glob(f'*_{i:02}_*'))
 sc=read(root/'scene.json')
 for d in (root,test):
  mid=read(d/'draft_meta_info.json')['draft_id'];assert mid not in ids;ids.add(mid)
  assert not draft.missing_assets(read(d/'draft_content.json'),d)
 auto=read(b/f'初稿/auto{i}/scene.json')
 for kind,items in [('videos','media'),('audios','audio')]:
  for x,y in zip(doc['materials'][kind],sc[items]):
   src=Path(x['path']);dest=root/'media'/src.name;dest.parent.mkdir(exist_ok=True)
   if src!=dest:shutil.copy2(src,dest)
   x['path']=str(dest);y['path']=str(dest)
 for slot in sc['slots']:
  if i==1 and '企业' in slot['role'] or i==3 and '正文' in slot['role'] and len(slot['runs'])>=2:
   for run in slot['runs']:
    st=sc['styles'][run['style_id']]
    if st['fill'] in ['#101010','#005d61']:st['bold']=True
 for t in doc['materials']['texts']:
  a=json.loads(t['content']);slot=next(x for x in sc['slots'] if x['source_text']==a['text'])
  for u,v in zip(a['styles'],slot['runs']):u['bold']=sc['styles'][v['style_id']]['bold']
  t['content']=json.dumps(a,ensure_ascii=False)
 write(root/'draft_content.json',doc);write(root/'scene.json',sc)
 assert not draft.missing_assets(doc,root)
 write(root/'manifest.json',draft.project_manifest(root))
 r.update(模板号=root.name,版本='v01',输出路径=str(root),状态='已精修，待剪映实机验收',证据=f'核对/{i}_*.jpg',草稿ID=meta['draft_id'],初稿文字数=len(auto['slots']),精修文字数=len(sc['slots']),修改记录=notes[i-1],试填=str(test))
 print(i,len(sc['slots']),[x['path'].split(chr(92))[-1] for x in doc['materials']['videos']])
with open(b/'记录.csv','w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)

