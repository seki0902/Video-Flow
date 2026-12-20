"""Explicit opt-in catalog. Selection never mutates the source, submitted script or delivered files."""
import re,copy,shutil,json
from datetime import datetime
from core import put,read,short,Path,lock
from layout import TYPES

ID=re.compile(r'V\d{8}-[0-9a-f]{10}')
STATES=('候选','可复用','返工中','停用')
def directory(arc,uid):
    if not ID.fullmatch(uid):raise ValueError('素材编号无效。')
    return arc.templates/'手选'/('M'+uid)
def get(arc,uid):
    return read(directory(arc,uid)/'记录.json',{})
def records(arc):
    for file in sorted((arc.templates/'手选').glob('MV*/记录.json')):
        uid=file.parent.name[1:]
        if ID.fullmatch(uid):yield get(arc,uid)
def source(arc,uid):
    directory(arc,uid)
    row=arc.db.execute('select rel from assets where id=?',(uid,)).fetchone()
    if not row:raise ValueError('请先归档参考片。')
    f=(arc.root/row[0]).resolve()
    if not f.is_relative_to(arc.refs) or f.name!=uid:raise ValueError('参考片位置无效。')
    return f,read(f/'record.json')
def kind_of(k):
    if k in TYPES:return k
    for code,label in TYPES.items():
        if k==label:return code
    raise ValueError('请选择已有版式。')

def proposal(note,kind,seconds):
    """Only propose settings that the local renderer can implement."""
    labels={'清单':'list','步骤':'steps','分步':'steps','故事':'story','观点':'quote','表格':'table','对照表':'table'}
    names={v for k,v in labels.items() if re.search(r'(?:用|换成|改成|换为|改为|选择)(?:编号|照片|对照|分步)?'+k,note)}
    if len(names)==1 and not re.search(r'不要|别|禁止|不想|避免',note):kind=names.pop()
    sec=re.search(r'(?:(?:每页|每屏|停留|时长|改成|调到)\s*)(\d+(?:\.\d+)?)\s*秒',note)
    if sec and 2<=float(sec[1])<=30:seconds=float(sec[1])
    elif '慢一点' in note or '太快' in note:seconds=min(30,max(5.3,seconds)+1.5)
    return dict(kind=kind,seconds=seconds)

def enrich(arc,uid):
    if not ID.fullmatch(uid) or not get(arc,uid):return
    d=directory(arc,uid)
    job=arc.jobs/uid
    with lock(d):
        record=get(arc,uid)
        shot=job/'参考分镜.jpg'
        if shot.is_file() and not (d/'参考分镜.jpg').exists():shutil.copyfile(shot,d/'参考分镜.jpg')
        if not record['timeline']:
            analysis=read(job/'分析.json',{})
            if analysis.get('pages'):
                record['timeline']=[{k:p.get(k) for k in ('start','end','still')} for p in analysis['pages']]
                put(d/'记录.json',record)
def save(arc,uid,status,kind='',note=None,seconds=None,master=None,replica_key=None,expected_rev=None):
    if status not in STATES:raise ValueError('未知模板状态。')
    d=directory(arc,uid)
    home,meta=source(arc,uid)
    job=arc.jobs/uid
    analysis=read(job/'分析.json',{})
    original=read(job/'输入.json',{})
    if not (d/'记录.json').exists() and status=='停用':return {}
    d.mkdir(exist_ok=True,parents=True)
    with lock(d):
        old=get(arc,uid)
        if expected_rev is not None and old.get('rev',0)!=expected_rev:
            raise ValueError('提取期间模板已改变，保留现有版本，请刷新后再试。')
        if not old and status!='候选':raise ValueError('先选作候选，再决定是否批准。')
        if old.get('status')=='停用' and status!='候选' and status!='停用':raise ValueError('请先重新收藏。')
        recipe=old.get('recipe',{})
        base=kind_of(kind or recipe.get('kind') or analysis.get('template') or original.get('推荐结构') or 'list')
        delay=float(seconds if seconds is not None else recipe.get('seconds',0))
        if not (delay==0 or 2<=delay<=30):raise ValueError('每页最短时长填 0 或 2 至 30 秒。')
        named=(master if master is not None else recipe.get('master','')).strip()
        if named in ('.','..') or re.search(r'[/\\:\x00-\x1f]',named):raise ValueError('只填剪映已有草稿的名称。')
        feedback=(old.get('note',meta.get('note','')) if note is None else note).strip()
        if status=='返工中' and not feedback:raise ValueError('请说明哪里不满意。')
        if status=='可复用' and named and (not arc.cfg.get('drafts') or not (Path(arc.cfg['drafts'])/named).is_dir()):
            raise ValueError('请选择已经存在的剪映草稿，或留空仅使用内置版式。')
        shot=job/'参考分镜.jpg'
        if shot.is_file() and not (d/'参考分镜.jpg').exists():shutil.copyfile(shot,d/'参考分镜.jpg')
        current=dict(status=status,recipe=dict(kind=base,seconds=delay,master=named),note=feedback,
                     proposal=proposal(feedback,base,delay) if status=='返工中' else {})
        timeline=[{k:p.get(k) for k in ('start','end','still')} for p in analysis.get('pages',[])]
        key=recipe.get('replica') if replica_key is None else replica_key
        if key:
            import replica
            _,spec=replica.package(d,key)
            if base!=spec['kind'] or named:
                raise ValueError('原片复刻独立保存版式。请清空剪映母版名，或选择内置版式。')
            current['recipe']['replica']=key
            timeline=[dict(start=p['start'],end=round(p['start']+p['seconds'],4),still=p['still']) for p in spec['pages']]
        if all(old.get(k)==v for k,v in current.items()) and old.get('timeline')==timeline:return old
        history=old.get('history',[])
        if old:history.append({k:old[k] for k in ('rev','date','status','recipe','note')})
        record=dict(id='M'+uid,uid=uid,filename=meta['filename'],source=meta.get('source') or meta['filename'],
                    original=str(home/meta['video']),timeline=timeline,rev=old.get('rev',0)+1,
                    date=datetime.now().astimezone().isoformat(timespec='seconds'),history=history,**current)
        put(d/'记录.json',record)
        return record

def choice(job):
    return read(job/'套用.json',{})
def assign(arc,uid,pick=''):
    source(arc,uid)
    job=arc.jobs/uid
    pick=pick.strip()
    if pick.startswith('M'):
        item=get(arc,pick[1:])
        if item.get('status')!='可复用':raise ValueError('这条母版尚未批准、已停用或正在返工。')
        selected=dict(pick=pick,rev=item['rev'],recipe=item['recipe'])
    elif pick:
        base=kind_of(pick)
        selected=dict(pick=base,recipe=dict(kind=base,seconds=0,master=''))
    else:selected={}
    if choice(job)!=selected:
        put(job/'套用.json',selected)
        with arc.db:arc.db.execute("update assets set retry=0 where id=? and state!='历史素材'",(uid,))
    return selected

def available(arc,sel):
    key=sel.get('pick','')
    if key.startswith('M'):
        live=get(arc,key[1:])
        if live.get('status')!='可复用' or live.get('rev')!=sel.get('rev') or live.get('recipe')!=sel.get('recipe'):
            raise ValueError('已选母版已更新或暂停。旧成片保留，请明确重新选择后再制作。')
        if sel['recipe'].get('replica'):
            import replica
            replica.package(directory(arc,key[1:]),sel['recipe']['replica'])
    elif sel.get('recipe',{}).get('replica'):
        raise ValueError('请选择已批准的复刻版本。')

def apply(doc,sel):
    if not sel:return doc
    doc=copy.deepcopy(doc)
    recipe=sel['recipe']
    kind=kind_of(recipe['kind'])
    if kind!=doc['template_id'] and 'table' in (kind,doc['template_id']):
        if kind!='table' or not all(len(x.split('|'))==3 and all(v.strip() for v in x.split('|')) for p in doc['pages'] for x in p['lines']):
            raise ValueError('三列表格与普通段落不能无损互转。请提供匹配版式的文案，原稿未改。')
    doc['template_id']=kind
    if recipe.get('seconds'):
        for p in doc['pages']:p['seconds']=max(p.get('seconds',0),recipe['seconds'])
    return doc

def bank(arc,doc,sel):
    key=sel.get('pick','')
    if key.startswith('M'):return directory(arc,key[1:])
    return arc.templates/doc['template_id']

def command(row):
    from feishu import col
    return {k:col(row,k) for k in ('模板处理','模板备注','指定版式','套用模板编号','模板返工要求')}

def sync(arc,job,row,base):
    """Consume only changed board commands, so a blank or stale row cannot cancel a local choice."""
    from feishu import BANK,TASK
    if not ID.fullmatch(job.name):return
    uid=job.name
    cache=job/('模板操作_'+short(base.b+base.ids[TASK])+'.json')
    last=read(cache,{})
    prev=last.get('command',{})
    cmd=command(row)
    item=get(arc,uid)
    action=cmd['模板处理']
    if action and action!=prev.get('模板处理'):
        if action=='选作模板' and (not item or item['status']=='停用'):
            item=save(arc,uid,'候选',note=cmd['模板备注'] or None)
        elif action=='仅参考' and prev.get('模板处理')=='选作模板' and item:
            item=save(arc,uid,'停用')
        elif action not in ('仅参考','选作模板'):raise ValueError('模板处理请填仅参考或选作模板。')
    if item and item['status']!='停用':
        if cmd['模板返工要求'] and cmd['模板返工要求']!=prev.get('模板返工要求'):
            item=save(arc,uid,'返工中',note=cmd['模板返工要求'])
        elif cmd['模板备注'] and cmd['模板备注']!=prev.get('模板备注') and item['status']=='候选':
            item=save(arc,uid,'候选',note=cmd['模板备注'])
    if item and last.get('rev')!=item['rev'] and hasattr(base,'sync_master'):
        base.sync_master(item,directory(arc,uid))
        last['rev']=item['rev']
    if any(cmd[k]!=prev.get(k,'') for k in ('指定版式','套用模板编号')):
        if cmd['套用模板编号'] and cmd['指定版式']:raise ValueError('指定版式、套用模板编号只填一项。')
        assign(arc,uid,cmd['套用模板编号'] or cmd['指定版式'])
    if last.get('command')!=cmd or read(cache,{})!=last:
        put(cache,dict(last,command=cmd))
