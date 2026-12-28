from pathlib import Path
import json,sys,shutil,os,subprocess,time
base=Path(__file__).resolve().parent
test=sys.argv[1:]==['--check']
app=Path.home()/'AppData/Local/JianyingPro'
library=base/'本地导入测试' if test else app/'User Data/Projects/com.lveditor.draft'
if test:library.mkdir(exist_ok=True)
if not library.is_dir():raise RuntimeError('找不到本机剪映草稿目录')
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def write(p,d):p.write_text(json.dumps(d,ensure_ascii=False),encoding='utf8')
roots=sorted((base/'精修').glob('VF25_1224_0?_*_v01'))
assert len(roots)==5
for src in roots:
 dst=library/src.name
 if dst.exists():
  print('跳过同名草稿',dst.name);continue
 doc=read(src/'draft_content.json');meta=read(src/'draft_meta_info.json');scene=read(src/'scene.json')
 for group,s in [('videos','media'),('audios','audio')]:
  for item in doc['materials'][group]+scene[s]:
   name=Path(item['path']).name
   assert (src/'media'/name).is_file()
   item['path']=str(dst/'media'/name)
 meta.update(draft_root_path=str(library),draft_fold_path=str(dst),draft_name=dst.name,tm_draft_modified=int(time.time()*1000000))
 dst.mkdir()
 shutil.copytree(src/'media',dst/'media')
 shutil.copy2(src/'bindings.json',dst/'bindings.json')
 write(dst/'scene.json',scene);write(dst/'draft_content.json',doc);write(dst/'draft_meta_info.json',meta)
 assert all(Path(x['path']).is_file() for k in ['videos','audios'] for x in read(dst/'draft_content.json')['materials'][k])
 print('已复制',dst.name)
if not test:subprocess.Popen([str(app/'Apps/JianyingPro.exe')])

