import logging,time,threading,json,os,shutil,traceback,sys,uuid
from logging.handlers import RotatingFileHandler
from core import Archive,CONFIG,lock,settings,read,put,short,Path,HOME,digest
import split,draft,layout,editor,masters,recruitment,voiceover
from feishu import Base,col,TASK,ai_copy
from layout import TYPES
def prepare(arc,uid,rel):
    folder=arc.root/rel;job=arc.jobs/uid;job.mkdir(exist_ok=True)
    m=read(folder/'record.json');p=folder/m['video']
    if not (job/'输入.json').exists():
        stub=folder/'输入.文案.json'
        if stub.is_file() and not (job/'文案.json').exists():shutil.copyfile(stub,job/'文案.json')
        if (folder/'输入.配音.wav').is_file():shutil.copyfile(folder/'输入.配音.wav',job/'配音.wav')
        notes=[]
        try:
            if (job/'文案.json').is_file():
                try:k=editor.parse((job/'文案.json').read_text(encoding='utf-8-sig'))['template_id']
                except ValueError:k='list'
                a={'pages':[],'template':k}
            else:a=read(job/'分析.json') or split.analyze(p,job,arc.templates)
        except Exception as exc:
            logging.warning('%s 文字提取失败 %s',uid,exc)
            notes.append('未能识别画面文字，请检查视频或提供文案');a={'template':'list','pages':[]}
        if a.get('note'):notes.append(a['note'])
        speech,warn=editor.supplemental(p,folder,job)
        text='\n'.join(z['text'] for z in a['pages']).strip()
        f={'任务编号':uid,'来源':m.get('source') or m['filename'],'转发':m.get('shareText',''),'评论':m.get('commentText',''),
           '参考原文':(text[:8000]+'\n'+speech[:5000]).strip(),'推荐结构':a['template'],'事实依据':m.get('evidence','')}
        f['改稿要求']=editor.writing_brief(f['来源'],f['参考原文'],f['事实依据'])
        put(job/'输入.json',f);put(job/'解析提示.json',notes+warn)
    masters.enrich(arc,uid)
    return job

def connect(base,job,f,arc):
    if not base.ids:
        try:base.init()
        except Exception:base.ids={};raise
    link=job/('同步_'+short(base.b+base.ids[TASK])+'.json')
    rid=read(link)
    if not rid:
        rid=base.ensure(TASK,{k:v for k,v in dict(f,进度='待改稿',写作轮次='1').items() if v},job/'参考分镜.jpg')
        put(link,rid)
    return rid
def sig(x):return short(json.dumps(x,ensure_ascii=False,sort_keys=True),16)
def get_fields(row):
    data={k:col(row,k) for k in ['参考原文','事实依据','改稿要求','写作轮次','推荐结构','人工文案','人工审查']}
    data['DS文案']=ai_copy(row)
    return data

def wait_for_field(base,rid,job,row,state,req,data):
    """Give Feishu its normal generation window. A submitted task is not a result."""
    if time.time()-state['waiting']<=120:return '待改稿',''
    timeout=('待补文案','飞书两分钟未返回新稿。请检查 DS文案 或填入人工文案。')
    if not rid or not hasattr(base,'trigger_field'):return timeout
    marker=job/('飞书单行_'+sig([base.b,base.ids[TASK],rid,req])+'.json')
    if marker.exists():
        try:attempt=read(marker,{})
        except ValueError:attempt={}
        if attempt.get('accepted') and time.time()-attempt['at']<=120:
            return '待改稿','已请求飞书生成本行，等待结果。'
        return '待补文案','本轮已尝试单行生成，不会重复请求。请检查飞书捷径和额度，或填入人工文案。'
    if col(row,'进度')!='待改稿' or data['人工审查'] or not col(row,'改稿输入'):return timeout
    try:field=base.trigger_field()
    except ValueError as ex:return '待补文案',str(ex)
    if not field:return timeout
    # Recheck after reading the schema. Do not submit over a late answer or edit.
    fresh=base.get(rid)
    if (fresh.get('record_id')!=rid or col(fresh,'任务编号')!=job.name or
        col(fresh,'进度')!='待改稿' or get_fields(fresh)!=data or
        col(fresh,'改稿输入')!=col(row,'改稿输入') or (job/'文案.json').exists()):
        return '重读最新版本',''
    # Persist the claim before the network call, even if acknowledgement is lost.
    try:marker.touch(exist_ok=False)
    except FileExistsError:return '重读最新版本',''
    put(marker,dict(at=time.time(),accepted=False))
    try:base.cli.trigger_row(base.b,base.ids[TASK],field,rid)
    except (RuntimeError,ValueError) as ex:
        logging.warning('%s 飞书单行生成未确认 %s',job.name,ex)
        return '待补文案','单行请求未确认，本轮不自动重试。请检查飞书捷径和额度。'
    put(marker,dict(at=time.time(),accepted=True))
    return '待改稿','已请求飞书生成本行，等待结果。'

def create_job(arc,job,doc,version,notes,selection=None,*,rows=None):
    dest=arc.root/'04_成片'/job.name/version
    selection=selection or {}
    bank=masters.bank(arc,doc,selection)
    dest.mkdir(parents=True,exist_ok=True)
    put(dest/'文案.json',doc);put(dest/'核查提示.json',notes)
    if selection:put(dest/'使用版式.json',selection)
    # The MP4 is authoritative. A draft failure cannot roll it back.
    assets=dest/'素材';assets.mkdir(exist_ok=True)
    key=selection.get('recipe',{}).get('replica')
    if key:
        import replica
        replica.install(bank,key,assets)
    for file in ['背景.png','背景.jpg','背景.jpeg','BGM.mp3','配音.wav']:
        src=next((d/file for d in [job,bank] if (d/file).exists()),None)
        if src and not (assets/file).exists():shutil.copyfile(src,assets/file)
    if rows:
        recruitment.export(rows,dest)
        if not (dest/'完成.json').exists():
            voiceover.speak(doc,assets,read(assets/'复刻.json'))
    mp4=layout.render(doc,dest,assets)
    location='';problem=''
    if arc.cfg.get('drafts'):
        try:
            config=read(bank/'模板.json',{})
            t=dict(id=doc['template_id'],kind=TYPES[doc['template_id']],pages=len(doc['pages']),seconds=[s/30 for s in read(dest/'完成.json')['pages']],title_track='标题',body_track='正文',master=selection.get('recipe',{}).get('master') or config.get('master',''))
            if t['master']:
                parts=[doc['title']]+['\n'.join(p['lines']) for p in doc['pages']]
                location=str(draft.build(arc.cfg,t,draft.plan(t,parts),job,version))
            else:location=str(draft.clips(arc.cfg,dest,job.name,version))
        except Exception as e:
            logging.warning('保留 MP4，剪映草稿不可用 %s',e)
            problem='剪映未生成，MP4 可用。'+str(e)[:130]
    return {'使用模板':doc['template_id'],'预览位置':str(mp4),'草稿位置':location,'问题':problem,'输出文案':json.dumps(doc,ensure_ascii=False),'核查提示':'\n'.join('🟡 '+n for n in notes) or '规则未发现疑点，仍需终审'}

def audit_output(job,out,src,state):
    import review
    video=Path(out['预览位置'])
    dest=video.parent
    folder=dest/'本地审查'
    # Keep every completed report. A retry after interruption starts a new folder.
    meta=video.stat()
    key=sig([state['version'],meta.st_size,meta.st_mtime_ns])
    old=state.get('audit',{})
    if old.get('key')==key and Path(old.get('report','')).is_file():
        return old['status']
    if folder.exists():folder=dest/('本地审查-'+str(time.time_ns()))
    r=review.review(video,folder,script=dest/'文案.json',timing=read(dest/'完成.json'),
                    assets=dest/'素材',proof=src['事实依据'],reference=src['参考原文'])
    replica_data=read(dest/'素材'/'复刻.json',{})
    if replica_data:
        note='卡片和表格已重绘。' if replica_data.get('dense') else '复用已选择的图文底图。请核对残留文字、图标与素材授权。'
        review.check(r,'原片底图',note+' '.join(replica_data['warnings']),'建议复核')
        review.finish(r,folder)
    notes=read(job/'解析提示.json',[])
    # Keep findings and excerpts local. Only counts go to the existing board field.
    out['核查提示']='\n'.join([review.summary(r).splitlines()[0],'详见成片目录中的 '+folder.name,*notes])
    put(dest/'核查提示.json',[review.summary(r),*notes])
    state['audit']=dict(key=key,status=r['status'],report=str(folder/review.REPORT))
    return r['status']

def process(arc,job,base=None,make=create_job):
    original=read(job/'输入.json')
    mode=arc.cfg.get('provider','本地文案')
    statepath=job/'状态.json';state=read(statepath,{})
    manual=job/'文案.json'
    local=manual.read_text(encoding='utf-8-sig') if manual.is_file() else ''
    rid=None;row={'fields':dict(original,写作轮次='1')};cloud_error=''
    if base:
        try:
            rid=connect(base,job,original,arc);row=base.get(rid)
            if col(row,'任务编号')!=job.name:raise ValueError('飞书任务编号不匹配')
            put(job/'看板缓存.json',row)
        except Exception as ex:
            cloud_error='看板连接异常 '+str(ex)[:160];rid=None
            row=read(job/'看板缓存.json',row)
            if mode=='飞书字段' and not local:return '看板待连接',cloud_error
    data=get_fields(row)
    def finish(status,problem='',**extra):
        state['status']=status;state['error']=problem
        if status in ('待改稿','待补文案','排版待调整','待确认版式'):
            state.pop('signed',None)
            if data['人工审查']:extra['人工审查']=''
            extra.update({'预览位置':'','草稿位置':'','核查提示':'','输出文案':''})
        put(statepath,state)
        if rid:
            changes={'进度':status,'问题':problem,**extra}
            if any(col(row,k)!=v for k,v in changes.items()):
                base.patch(rid,changes)
        return status,problem or cloud_error
    if rid:
        try:masters.sync(arc,job,row,base)
        except ValueError as exc:return finish('待确认版式',str(exc))
    selection=masters.choice(job)
    if col(row,'进度')=='待重写':
        rnd=str(int(time.time_ns()//1000000))
        state.update(prior=state.get('last_ai',data['DS文案']),waiting=time.time(),before=sig(data))
        put(statepath,state)
        return finish('待改稿',写作轮次=rnd,人工审查='',人工文案='')
    src={k:data[k] for k in ['参考原文','改稿要求','事实依据','推荐结构','写作轮次']}
    req=sig(src)
    if state.get('request')!=req:
        state.update(prior=state.get('last_ai',state.get('prior','')),request=req,waiting=time.time())
    copy=data['人工文案'] or local
    # Explicit opt-in in a local task. Never attach the job dataset to cloud inputs automatically.
    rows=None
    structured=job/'岗位.json'
    structured_sig=digest(structured) if structured.is_file() else None
    local_recruitment=structured_sig and not copy and mode=='本地文案'
    def selected_plan():
        key=selection.get('recipe',{}).get('replica')
        if key:
            import replica
            masters.available(arc,selection)
            bank=masters.bank(arc,{},selection)
            return replica.package(bank,key)[1]
        if selection and selection['recipe']['kind']!='list':
            raise ValueError('招聘岗位数据请用清单或招聘卡片版式。')
        return None
    if local_recruitment:
        try:
            rows=recruitment.validate(read(structured))
            plan=selected_plan()
            copy=json.dumps(recruitment.compose(rows,plan),ensure_ascii=False)
            src=dict(src,事实依据=recruitment.evidence(rows))
        except ValueError as ex:return finish('待确认版式',str(ex))
    if not copy:
        if not src['参考原文'] and not src['事实依据']:return finish('待补文案','未提取到文字。请补参考原文、字幕或人工文案。')
        if mode=='飞书字段':
            if not data['DS文案'] or data['DS文案']==state.get('prior'):
                status,note=wait_for_field(base,rid,job,row,state,req,data)
                if status=='重读最新版本':return status,note
                return finish(status,note)
            copy=data['DS文案']
        elif mode=='直连DeepSeek':
            try:copy=editor.generate(src,job/('生成_'+req+'.json'))
            except Exception as ex:return finish('待补文案',str(ex)[:180])
        else:return finish('待补文案','请在本机任务目录提供 文案.json 或在飞书填人工文案。')
    state['last_ai']=data['DS文案']
    automated=not (data['人工文案'] or local or rows)
    if automated:
        record=job/'写稿记录'/(req+'_'+short(copy)+'.json')
        if not record.exists():
            put(record,dict(来源=mode,任务编号=job.name,输入=src,原始返回=copy,
                            等待秒数=round(time.time()-state['waiting'],2)))
    try:
        doc=editor.parse(copy)
        if automated and structured_sig:
            if not src['事实依据'].strip():
                raise ValueError('AI 套岗前请填写首岗事实依据，不能直接套用未核实的口播。')
            rows=recruitment.validate(read(structured))
            plan=selected_plan()
            if not plan:
                raise ValueError('AI 套岗需选择已批准的招聘卡片版式。')
            if any(value not in src['事实依据'] for value in (rows[0][0],rows[0][1],rows[0][3])):
                raise ValueError('事实依据与岗位表首行的企业、城市或岗位短名不匹配。')
            recruitment.check_copy(doc,src)
            doc=recruitment.with_narration(rows,plan,doc)
            src=dict(src,事实依据=src['事实依据']+'\n'+recruitment.evidence(rows))
        elif automated and (original.get('改稿要求')==editor.RECRUITMENT_BRIEF or
                          editor.writing_brief(original.get('来源',''),src['参考原文'],src['事实依据'])):
            recruitment.check_copy(doc,src)
    except ValueError as ex:
        if automated:put(record.with_suffix('.error.json'),dict(阶段='文案校验',原因=str(ex)[:250]))
        return finish('待补文案',str(ex)[:250])
    try:doc=masters.apply(doc,selection)
    except ValueError as ex:return finish('待确认版式',str(ex))
    notes=read(job/'解析提示.json',[])+editor.risks(doc,src['事实依据'])
    folder=masters.bank(arc,doc,selection)
    deps=[(str(f),f.stat().st_size,f.stat().st_mtime_ns) for d in [job,folder] for f in [d/name for name in ['背景.jpg','背景.png','背景.jpeg','配音.wav','BGM.mp3','模板.json']] if f.exists()]
    version=sig([req,doc,deps,arc.cfg.get('drafts')])
    if selection:version=sig([version,selection])
    if rows:
        try:version=sig([version,rows,voiceover.signature()])
        except (ValueError,OSError) as ex:return finish('排版待调整',str(ex))
    out=state.get('output')
    built=not out or state.get('version')!=version or not Path(out['预览位置']).is_file()
    if built:
        if cloud_error and not local and mode=='飞书字段':return '看板待连接',cloud_error
        try:masters.available(arc,selection)
        except ValueError as exc:return finish('待确认版式',str(exc))
        try:
            out=make(arc,job,doc,version,notes,selection,rows=rows) if make is create_job else make(arc,job,doc,version,notes)
            if selection:out['使用模板']=selection['pick']
        except Exception as ex:
            logging.exception('渲染异常 %s',job.name)
            return finish('排版待调整',str(ex)[:220])
        state.update(output=out,version=version)
    status=''
    if make is create_job:
        try:status=audit_output(job,out,src,state)
        except Exception as exc:
            logging.exception('审查异常 %s',job.name)
            status='审查待重试'
            out['核查提示']='审查未完成，保留预览并稍后重试。'+type(exc).__name__
    if built:
        try:masters.available(arc,selection)
        except ValueError as exc:
            # A withdrawn version may remain on disk, but must not become the next cached delivery.
            state=read(statepath,{})
            state.pop('signed',None)
            return finish('待确认版式',str(exc))
    if built or make is create_job:put(statepath,state)
    if (digest(structured) if structured.is_file() else None)!=structured_sig:
        state.pop('signed',None)
        put(statepath,state)
        return '重读最新版本',''
    if selection!=masters.choice(job) or (manual.read_text(encoding='utf-8-sig') if manual.is_file() else '')!=local:
        state.pop('signed',None)
        put(statepath,state)
        return '重读最新版本',''
    if rid:
        fresh=base.get(rid)
        if get_fields(fresh)!=data or masters.command(fresh)!=masters.command(row) or col(fresh,'进度')=='待重写':
            state.pop('signed',None)
            put(statepath,state)
            return '重读最新版本',''
    if automated:
        delivery=record.with_name(record.stem+'_'+version+'_交付.json')
        if not delivery.exists():
            put(delivery,dict(版本=version,预览=out['预览位置'],草稿=out.get('草稿位置',''),审查=state.get('audit',{})))
    signed=sig([version,state.get('audit',{}).get('key'),{k:v for k,v in data.items() if k!='人工审查'}])
    extra={k:v for k,v in out.items() if k!='问题'}
    if status in ('必须修改','审查待重试'):
        state.pop('signed',None)
        if data['人工审查']:extra['人工审查']=''
        return finish('需修改' if status=='必须修改' else status,out.get('问题',''),**extra)
    if col(row,'进度') in ('待人工审查','已完成') and data['人工审查'] in ('通过','已通过','确认通过') and state.get('signed')==signed:
        return finish('已完成',out.get('问题',''),**extra)
    if state.get('signed')!=signed:
        state.pop('signed',None)
        if data['人工审查']:extra['人工审查']=''
    result=finish('待人工审查',out.get('问题',''),**extra)
    # A failed write must never authorize a stale approval on the next retry.
    if rid and state.get('signed')!=signed:
        state['signed']=signed
        put(statepath,state)
    return result

def produce(c,stop):
    arc=Archive(c);base=None
    while not stop.is_set():
        for uid,rel,old,previous in arc.rows():
            if stop.is_set():return
            try:
                job=prepare(arc,uid,rel)
                if c['cloud'] and base is None:base=Base(c)
                state,msg=process(arc,job,base)
                delay={'已完成':3600,'待人工审查':90,'待补文案':45,'看板待连接':90,'排版待调整':60,'重读最新版本':1}.get(state,18)
            except Exception as e:
                state='异常待重试';msg=str(e)[:350]
                if previous!=msg:logging.exception('%s 执行失败',uid)
                delay=120
            if state!=old or previous!=msg:logging.info('%s %s %s',uid,state,msg)
            arc.set(uid,state,msg,delay);stop.wait(.22)
        stop.wait(2)
def main():
    c=settings();root=Path(c['root']);root.mkdir(parents=True,exist_ok=True)
    with lock(root):
        handlers=[RotatingFileHandler(root/'运行日志.log',maxBytes=1500000,backupCount=2,encoding='utf-8')]
        if sys.stderr is not None:handlers.append(logging.StreamHandler())
        logging.basicConfig(format='%(asctime)s %(message)s',level=logging.INFO,handlers=handlers)
        stop=threading.Event();arc=Archive(c)
        session=uuid.uuid4().hex
        def heartbeat(running):
            put(root/'监听状态.json',dict(pid=os.getpid(),session=session,at=time.time(),running=running))
        with arc.db:arc.db.execute("update assets set retry=0 where state not in ('历史素材','已完成')")
        logging.info('监听 %s | %s',arc.inbox,'已启用飞书' if c['cloud'] else '本地模式（不上传）')
        t=threading.Thread(target=produce,args=(c,stop),daemon=True);t.start()
        try:
            while True:
                if not t.is_alive():raise RuntimeError('处理线程退出，检查设置和日志')
                if read(root/'停止监听.json',{}).get('session')==session:break
                heartbeat(True)
                try:arc.scan()
                except OSError:logging.exception('下载文件夹不可用')
                time.sleep(3)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set();t.join()
            arc.db.close()
            heartbeat(False)
if __name__=='__main__':main()
