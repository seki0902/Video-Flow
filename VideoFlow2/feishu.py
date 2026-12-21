import json,time,uuid,urllib.request as req,urllib.parse as url,urllib.error,re,os
from core import secret,read,PROFILE
from feishu_cli import FeishuCLI
BANK='VF2模板库'
TASK='VF2制作任务'
NAMES={BANK:'模板编号 结构 本机模板目录',TASK:'任务编号 进度 推荐结构 使用模板 参考原文 事实依据 改稿要求 写作轮次 来源 转发 评论 分镜图 人工文案 输出文案 核查提示 预览位置 草稿位置 人工审查 问题'}
EXTRA={TASK:'模板处理 指定版式 套用模板编号 模板备注 模板返工要求',BANK:'来源任务 来源 模板状态 版次 备注 节奏 分镜图'}
def field(k):
    if k=='模板处理':
        return dict(field_name=k,type=3,property=dict(options=[dict(name='仅参考'),dict(name='选作模板')]))
    return dict(field_name=k,type=17 if k=='分镜图' else 1)
def value(o):
    if o is None:return ''
    if isinstance(o,dict):return value(o.get('text',o.get('value','')))
    if isinstance(o,list):return ''.join(value(x) for x in o)
    return str(o)
def col(rec,k):return value(rec['fields'].get(k)).strip()
def ai_copy(rec):
    # OpenAPI omits Object (type 25) shortcuts. A formula can expose the answer
    # as rich text. Prefer a readable shortcut over a potentially stale formula.
    return col(rec,'DS文案.输出结果') or col(rec,'DS文案') or col(rec,'改稿结果')

def row_binding(cfg,table):
    info=read(PROFILE/'production.json',{})
    if (cfg.get('provider')=='飞书字段' and cfg.get('cloud') and cfg.get('lark_cli') and
        info.get('base_token')==cfg.get('base') and info.get('task_table')==table and
        info.get('row_trigger_app') and info['row_trigger_app']==cfg.get('app')):
        return info
    return {}
class Base:
    def __init__(self,c):
        self.c=c;self.b=c['base'];self.token='';self.exp=0;self.ids={}
        if not re.fullmatch('[a-zA-Z0-9_-]+',self.b):raise ValueError('多维表格标识格式有误')
        self.tables='/bitable/v1/apps/'+self.b+'/tables'
        self.cli=FeishuCLI(c) if c.get('lark_cli') else None
    def call(self,path,method='GET',data=None,ctype='application/json; charset=utf-8',auth=True):
        if self.cli:
            return self.cli.request(path,method,data)
        headers={'Content-Type':ctype}
        if auth:
            if time.time()>self.exp:
                password=os.getenv('FLOW_APP_SECRET') or secret(self.c.get('protected',''),True)
                v=self.call('/auth/v3/tenant_access_token/internal','POST',dict(app_id=self.c['app'],app_secret=password),auth=False)
                self.token=v['tenant_access_token'];self.exp=time.time()+v.get('expire',7200)-180
            headers['Authorization']='Bearer '+self.token
        raw=data if isinstance(data,bytes) or data is None else json.dumps(data,ensure_ascii=False).encode()
        request=req.Request('https://open.feishu.cn/open-apis'+path,data=raw,method=method,headers=headers)
        try:
            with req.urlopen(request,timeout=30) as r:result=json.load(r)
        except urllib.error.HTTPError as e:
            if e.code==401:self.exp=0
            try:result=json.loads(e.read())
            except Exception:raise RuntimeError('飞书 HTTP '+str(e.code)) from None
            if not result.get('code'):raise RuntimeError('飞书 HTTP '+str(e.code)) from None
        if result.get('code',0)!=0:
            if result['code'] in (99991663,99991668):self.exp=0
            raise RuntimeError('飞书 '+str(result['code'])+' '+str(result.get('msg',''))[:240])
        return result.get('data',result)
    def pages(self,path,**args):
        args['page_size']=100
        while True:
            v=self.call(path+'?'+url.urlencode(args))
            yield from v.get('items') or []
            if not v.get('has_more'):break
            args['page_token']=v['page_token']
    def init(self,create=False):
        self.fields={}
        existing={t['name']:t['table_id'] for t in self.pages(self.tables)}
        for name,names in NAMES.items():
            if not existing.get(name):
                if not create:raise ValueError('未找到'+name+'，先初始化。')
                fields=[field(k) for k in (names+' '+EXTRA[name]).split()]
                res=self.call(self.tables,'POST',dict(table=dict(name=name,default_view_name='全部',fields=fields)))
                existing[name]=res['table_id']
            self.ids[name]=existing[name]
            path=self.tables+'/'+self.ids[name]+'/fields'
            fields={f['field_name'] for f in self.pages(path)}
            if create:
                for k in (names+' '+EXTRA[name]).split():
                    if k not in fields:
                        self.call(path,'POST',field(k))
                        fields.add(k)
            self.fields[name]=fields
            missing=set(names.split())-fields
            if missing:raise ValueError(name+' 缺少字段 '+'、'.join(sorted(missing)))
            if name==TASK and not create and self.c.get('provider')=='飞书字段' and 'DS文案' not in fields:raise ValueError('请增加 DS文案 字段。')
            review=self.c.get('copy_review')
            if name==TASK and review and self.b==review['base']:
                if self.ids[name]!=review['table'] or self.c['app']!=review['app'] or not {'文案审核','核实说明'}<=fields:
                    raise ValueError('文案审核表或申请人绑定发生变化，已暂停出片。')
    def photo(self,path):
        if self.cli:
            fields=dict(file_name=path.name,parent_type='bitable_image',parent_node=self.b,
                        size=str(path.stat().st_size))
            return self.cli.request('/drive/v1/medias/upload_all','POST',fields,file=path)['file_token']
        raw=path.read_bytes();bd=uuid.uuid4().hex
        items=[('file_name','story.jpg'),('parent_type','bitable_image'),('parent_node',self.b),('size',str(len(raw)))]
        body=b''.join((f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode() for k,v in items)
        body+=(f'--{bd}\r\nContent-Disposition: form-data; name="file"; filename="story.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode()+raw+(f'\r\n--{bd}--\r\n').encode()
        return self.call('/drive/v1/medias/upload_all','POST',body,'multipart/form-data; boundary='+bd)['file_token']
    def path(self,n):return self.tables+'/'+self.ids[n]+'/records'
    def sync_master(self,item,folder):
        data={'模板编号':item['id'],'结构':item['recipe']['kind'],'本机模板目录':str(folder),
              '来源任务':item['uid'],'来源':item['source'],'模板状态':item['status'],
              '版次':str(item['rev']),'备注':item['note'],
              '节奏':str(item['recipe']['seconds'] or '自动')+' · '+json.dumps(item['timeline'],ensure_ascii=False)}
        fields=self.fields[BANK]
        values={k:v for k,v in data.items() if k in fields}
        shot=folder/'参考分镜.jpg' if '分镜图' in fields else None
        rid=self.ensure(BANK,dict(values),shot)
        path=self.path(BANK)+'/'+rid
        row=self.call(path)['record']
        if col(row,'模板编号')!=item['id']:raise ValueError('模板编号不匹配。')
        diff={k:v for k,v in values.items() if col(row,k)!=v}
        if diff:self.call(path,'PUT',dict(fields=diff))
        return rid
    def ensure(self,n,values,picture):
        key=NAMES[n].split()[0];name=values[key];path=self.path(n)
        matches=[r for r in self.pages(path,filter=f'CurrentValue.[{key}]="{name}"') if col(r,key)==name]
        if len(matches)>1:raise ValueError(f'{name} 存在重复记录，请核实')
        if matches:return matches[0]['record_id']
        if self.c['preview'] and picture and picture.is_file():values['分镜图']=[dict(file_token=self.photo(picture))]
        token=str(uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL,path+'/'+name).bytes,version=4))
        return self.call(path+'?client_token='+token,'POST',{'fields':values})['record']['record_id']
    def get(self,rid):return self.call(self.path(TASK)+'/'+rid)['record']
    def trigger_field(self):
        table=self.ids[TASK]
        info=row_binding(self.c,table)
        if not info:return None
        fields={f['field_name']:f for f in self.pages(self.tables+'/'+table+'/fields')}
        answer=fields.get('DS文案.输出结果',{})
        projection=fields.get('改稿结果',{}).get('property') or {}
        if (not info.get('ds_child_id') or not info.get('ds_id') or
            fields.get('DS文案',{}).get('field_id')!=info.get('ds_id') or
            not answer.get('is_extend') or answer.get('field_id')!=info.get('ds_child_id') or
            info['ds_child_id'] not in projection.get('formula_expression','')):
            raise ValueError('飞书捷径或输出字段有变化，请检查「DS文案.输出结果」和「改稿结果」。')
        return info['ds_id']
    def patch(self,rid,values):return self.call(self.path(TASK)+'/'+rid,'PUT',dict(fields=values))

