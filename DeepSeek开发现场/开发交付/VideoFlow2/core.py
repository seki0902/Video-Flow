"""Local archive and job database. No cloud calls."""
from pathlib import Path
from datetime import datetime
import os, sys, json, sqlite3, uuid, shutil, hashlib, time, re, logging, contextlib
import state as state_db

HOME=Path(__file__).resolve().parent
PROFILE=Path(os.environ.get("LOCALAPPDATA",str(Path.home())))/'SekiVideoFlow2'
CONFIG=PROFILE/'config.json'
DOWNLOADS=PROFILE/'downloads.json'
VIDEO_EXTS={'.mp4','.mov','.m4v','.webm'}
TEMP_SUFFIXES=('.partial','.part','.tmp','.crdownload','.downloading')
JOB_VIDEO=re.compile(r'留学|海归|海外应届|海外毕业|招聘|应届生|求职|找工作|找实习|实习|校招|秋招|春招|社招|网申|双选会|人才引进|宣讲会|就业|国企|央企|大厂|港硕|海本|海硕',re.I)
def read(p,default=None):
    p=Path(p)
    if not p.exists(): return default
    return json.loads(p.read_text(encoding='utf-8-sig'))
def put(p,obj):
    p=Path(p)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name('.'+p.name+uuid.uuid4().hex)
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(tmp,p)
def digest(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def short(s,n=12): return hashlib.sha256(s.encode()).hexdigest()[:n]
def settings():
    base=Path.home()/'视频号素材库V2'
    cfg=read(CONFIG,dict(root=str(base),inbox=str(base/'00_待归档'),drafts='',app='',base='',cloud=False,preview=False,settle=12,
                         conversion=dict(mode='自动',package_dir='',scene_path='',media_root='',
                                         submit_url='',status_url='',package_url=''),
                         auto_save_master=False,original_preview=True))
    review=read(PROFILE/'copy-review.json',{})
    if review and cfg.get('base')==review['base'] and cfg.get('cloud'):
        cfg['copy_review']=review
    # Download listening is independent from Feishu availability.  Directory
    # boundaries are validated in Archive before any scanning.
    watch=read(DOWNLOADS,{})
    if (isinstance(watch,dict) and watch.get('scope') in ('jobs','all')
            and isinstance(watch.get('path'),str) and Path(watch['path']).is_absolute()):
        cfg['watch_downloads']=watch
    # Production enables the editable original preview before master decision.
    # Legacy offline tests build cfg dictionaries directly and keep it disabled.
    cfg.setdefault('original_preview',True)
    return cfg
def secret(s='',decode=False):
    if not decode and not s: return ''
    import base64,ctypes as ct
    from ctypes import wintypes as w
    class Blob(ct.Structure): _fields_=[('size',w.DWORD),('data',ct.POINTER(ct.c_ubyte))]
    raw=base64.b64decode(s) if decode else s.encode()
    blob=Blob(len(raw),(ct.c_ubyte*len(raw)).from_buffer_copy(raw)); out=Blob()
    fn=ct.windll.crypt32.CryptUnprotectData if decode else ct.windll.crypt32.CryptProtectData
    if not fn(ct.byref(blob),None,None,None,None,1,ct.byref(out)): raise ct.WinError()
    try:
        data=ct.string_at(out.data,out.size)
        return data.decode() if decode else base64.b64encode(data).decode()
    finally: ct.windll.kernel32.LocalFree(out.data)
@contextlib.contextmanager
def lock(root):
    with (root/'.flow.lock').open('a+b') as f:
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def statkey(p):
    s=p.stat();return f'{s.st_size}-{s.st_mtime_ns}'
def sidecar(p):
    data={}
    for q in [p.with_suffix('.json'),p.with_name(p.name+'.json')]:
        if q.is_file() and q.stat().st_size<1000000:
            try:
                data=read(q)
                if isinstance(data,dict):break
            except (ValueError,OSError): pass
    if not isinstance(data,dict):data={}
    def get(*keys):
        for k in keys:
            v=data.get(k)
            if type(v) in (str,int,float) and str(v).strip():return str(v).strip()[:800]
        return ''
    result={'source':get('source','author','来源','作者','url'),'note':get('note','备注'),'evidence':get('evidence','事实依据')}
    proof=p.with_suffix('.txt')
    if proof.is_file() and proof.stat().st_size<=20000:
        try:result['evidence']=proof.read_text(encoding='utf-8-sig').strip()[:6000]
        except UnicodeError: logging.warning('事实文件请用 UTF-8 格式 %s',proof)
    for k,keys in [('share',('shares','shareCount','forwardCount','转发')),('comment',('comments','commentCount','评论'))]:
        txt=get(*keys);raw=txt.replace(',','').rstrip('+')
        result[k+'Text']=txt
        result[k+'s']=round(float(raw.rstrip('万'))*(10000 if raw.endswith('万') else 1)) if re.fullmatch(r'\d{1,12}(?:\.\d{1,4})?万?',raw) else None
    return result

class Archive:
    def __init__(self,cfg):
        self.cfg=cfg; self.root=Path(cfg['root']).resolve();self.inbox=Path(cfg['inbox']).resolve()
        self.refs=self.root/'01_参考片';self.templates=self.root/'02_母版库';self.jobs=self.root/'03_制作任务'
        if self.root.is_relative_to(self.inbox) or any(self.inbox.is_relative_to(x) for x in [self.refs,self.templates,self.jobs,self.root/'04_成片']):
            raise ValueError('下载夹不能包含素材库，也不能设在归档输出目录。')
        for d in [self.refs,self.templates,self.inbox,self.jobs,self.root/'04_成片']:d.mkdir(exist_ok=True,parents=True)
        self.db=sqlite3.connect(self.root/'任务V2.sqlite3',timeout=20)
        self.db.executescript("""CREATE TABLE IF NOT EXISTS seen(path TEXT PRIMARY KEY,sig TEXT);
        CREATE TABLE IF NOT EXISTS assets(hash TEXT PRIMARY KEY,id TEXT UNIQUE,rel TEXT,state TEXT,error TEXT,retry REAL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,detail TEXT);
        CREATE TABLE IF NOT EXISTS watch_baseline(path TEXT PRIMARY KEY,value TEXT);""")
        state_db.init(self.db)
        self.pending={}
        self.downloads=None
        watch=cfg.get('watch_downloads')
        if watch and watch.get('scope') in ('jobs','all') and Path(watch['path']).is_absolute():
            extra=Path(watch['path']).resolve()
            if extra!=self.inbox and not extra.is_relative_to(self.root) and not self.root.is_relative_to(extra):
                self.downloads=extra
        self._baseline_downloads()
        for p in self.refs.glob('????-??-??/V*/record.json'):
            try:
                v=read(p);vid=v['id']
                if not re.fullmatch('V[0-9]{8}-[0-9a-f]{10}',vid) or p.parent.name!=vid:continue
                with self.db:self.db.execute('INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?)',(v['hash'],vid,str(p.parent.relative_to(self.root)),'已归档' if v.get('worker_v2') else '历史素材','',0))
            except Exception:logging.exception('跳过无效旧索引 %s',p)
    def _baseline_downloads(self):
        folder=self.downloads
        if folder is None:return
        key=str(folder)
        try:
            if self.db.execute('select 1 from watch_baseline where path=?',(key,)).fetchone():return
            with self.db:
                if folder.is_dir():
                    for p in folder.iterdir():
                        try:
                            if p.name.startswith(('.','~')) or p.suffix.lower() not in VIDEO_EXTS or p.is_symlink() or not p.is_file():continue
                            self.db.execute('insert or replace into seen values(?,?)',(str(p),statkey(p)))
                        except OSError:continue
                    self.db.execute('insert or replace into watch_baseline values(?,?)',(key,'done'))
                else:
                    # Folder not available at first watch: do not treat files as
                    # history later when it appears (keeps legacy restart flow).
                    self.db.execute('insert or replace into watch_baseline values(?,?)',(key,'missing'))
        except Exception:logging.exception('初始化下载监听基线失败 %s',folder)
    def scan(self):
        for folder in (self.inbox,self.downloads):
            if folder is None:continue
            try:self.scan_folder(folder)
            except OSError:logging.exception('监听目录暂不可用 %s',folder)
    def scan_folder(self,folder):
        now=time.monotonic()
        downloads=folder==self.downloads
        present=set()
        for p in folder.iterdir():
            try:
                if p.name.startswith(('.','~')) or p.suffix.lower() not in VIDEO_EXTS or p.is_symlink() or not p.is_file():continue
                if downloads and self.cfg['watch_downloads']['scope']=='jobs' and not JOB_VIDEO.search(p.stem):continue
                sig=statkey(p)
                if self.db.execute('select 1 from seen where path=? and sig=?',(str(p),sig)).fetchone():continue
                if not p.stat().st_size or any(Path(str(p)+x).exists() for x in TEMP_SUFFIXES):continue
                present.add(p)
                if self.pending.get(p,(None,))[0]!=sig:self.pending[p]=(sig,now);continue
                if now-self.pending[p][1]<self.cfg.get('settle',12):continue
                self.archive(p,sig,include_sidecars=not downloads);self.pending.pop(p,None)
            except Exception:logging.exception('稍后重试归档 %s',p.name)
        for p in list(self.pending):
            if p.parent==folder and p not in present:self.pending.pop(p,None)
    def archive(self,p,sig,include_sidecars=True):
        h=digest(p)
        if statkey(p)!=sig:return None
        uid=None
        with self.db:
            row=self.db.execute('select id from assets where hash=?',(h,)).fetchone()
            if row:
                uid=row[0]
            else:
                now=datetime.now().astimezone(); day=now.date().isoformat();uid='V'+day.replace('-','')+'-'+h[:10]
                dest=self.refs/day/uid;dest.parent.mkdir(exist_ok=True)
                stage=dest.parent/('.'+uuid.uuid4().hex+'.partial');stage.mkdir()
                try:
                    video='原片'+p.suffix.lower();shutil.copyfile(p,stage/video)
                    if statkey(p)!=sig or digest(stage/video)!=h:return None
                    meta=dict(id=uid,hash=h,filename=p.name,video=video,proof='',worker_v2=True,time=now.isoformat(),path=dest.relative_to(self.root).as_posix()+'/')
                    if include_sidecars:meta.update(sidecar(p))
                    for ext in (['.png','.jpg','.jpeg','.webp'] if include_sidecars else []):
                        pic=p.with_suffix(ext)
                        if pic.is_file() and not pic.is_symlink():
                            meta['proof']='截图'+ext;shutil.copyfile(pic,stage/meta['proof']);break
                    for suffix in (['.文案.json','.字幕.txt','.srt','.配音.wav'] if include_sidecars else []):
                        extra=p.with_suffix(suffix)
                        if extra.is_file() and not extra.is_symlink():shutil.copyfile(extra,stage/('输入'+suffix))
                    put(stage/'record.json',meta);stage.rename(dest)
                    self.db.execute('insert into assets values(?,?,?,?,?,?)',(h,uid,str(dest.relative_to(self.root)),'已归档','',0))
                    logging.info('%s 自动归档 %s',uid,p.name)
                finally:
                    if stage.exists():shutil.rmtree(stage)
            self.db.execute('insert or replace into seen values(?,?)',(str(p),sig))
        return uid
    def set(self,uid,status,error='',delay=0):
        with self.db:self.db.execute('update assets set state=?,error=?,retry=? where id=?',(status,error[:500],time.time()+delay,uid))
    def rows(self):
        return self.db.execute("select id,rel,state,error from assets where state!='历史素材' and retry<=? order by retry,id",(time.time(),)).fetchall()
