"""Local copy checks. Only exact, time-aligned conflicts trigger a hard finding."""
import re,unicodedata,difflib
import editor
import review_models as models
import review_facts

def norm(s):
    s=unicodedata.normalize('NFKC',s).lower()
    return re.sub(r'[\W_]+','',re.sub(r'(?<=\d)\.(?=\d)','点',s).replace('%','百分号'))

def find(r,category,code,where,message,suggestion,hard=False):
    item=dict(category=category,code=code,location=where,message=message,suggestion=suggestion,
              severity='必须修改' if hard else '建议复核')
    if item not in r['findings']:r['findings'].append(item)

def check(r,name,detail,state='已检查'):
    r['checks'].append(dict(name=name,detail=detail,status=state))

def parts(d):
    """Read approved/原稿 text units: slot/run array or independent page text."""
    if isinstance(d.get('slots'),list):
        for slot in d['slots']:
            for run in slot.get('runs',[]):
                yield f"{slot.get('id','slot')}/{run.get('id','run')}",run.get('text','')
        return
    if d.get('title'):yield '标题',d['title']
    for k,s in enumerate(d.get('captions',[]),1):yield f'字幕{k}',s
    for i,p in enumerate(d.get('pages',[]),1):
        for k,s in enumerate(p.get('columns',[]),1):yield f'第{i}页列名{k}',s
        if p.get('heading'):yield f'第{i}页标题',p['heading']
        for k,s in enumerate(p.get('headers',[]),1):yield f'第{i}页表头{k}',s
        for k,s in enumerate(p['lines'],1):yield f'第{i}页第{k}行',s
        if p.get('footer'):yield f'第{i}页页脚',p['footer']
    if d.get('footer'):yield '页脚',d['footer']

def chinese_num(s):
    if s.isdigit():return int(s)
    digits='零一二三四五六七八九'
    s=s.replace('两','二')
    if '十' in s:
        a,_,b=s.partition('十')
        if len(a)>1 or len(b)>1 or a not in digits or b not in digits:return 0
        return (digits.index(a) if a else 1)*10+(digits.index(b) if b else 0)
    return digits.index(s) if len(s)==1 else 0

COUNT=re.compile(r'(?<!\d)(\d{1,2}|[一二两三四五六七八九十]{1,3})(?:个|条|项|步|种|家|份|大|点|款|招|所|本)(?!(?:月|人|工作日|小时|工作周|百分点|学期|季度))')
WHEN=r'本周|这周|下周|上周|本月|下月|今日|今天|明天|明日|昨天|本年度|今年|明年|\d{1,2}月\d{1,2}[日号]'
SIGN=re.compile(r'(?P<when>'+WHEN+r')(?P<verb>暂停|停止|暂缓|未开放|暂不开放|已经截止|不接受|不可以|不能|禁止|取消|开放|开始|可以|可|接受|恢复|允许)(?P<what>报名|申请|投递|注册|入场|参加|面试)')
NEG={'暂停','停止','暂缓','未开放','暂不开放','已经截止','不接受','不可以','不能','禁止','取消'}
def signs(s):
    for line in re.split(r'[\n。！？；;，,]',s):
        line=norm(line)
        for m in SIGN.finditer(line):
            t=m['when'].replace('这周','本周').replace('今日','今天').replace('明日','明天')
            yield (line[:m.start()],t,m['what']),m['verb'] in NEG,m[0]

def grams(s):
    s=norm(s)
    return {s[i:i+2] for i in range(len(s)-1)}

def audit_text(r,items,proof='',reference='',doc=None,light=True,ocr=False):
    items=[(pos,s.strip()) for pos,s in items if s.strip()]
    if not items:
        check(r,'文案','没有可审查的文字。','未核验')
        return
    content='\n'.join(s for _,s in items)
    r['metrics']['文字量']=len(norm(content))
    if doc:
        if isinstance(doc.get('slots'),list):
            check(r,'文字位结构',f"共 {len(doc['slots'])} 个文字位，按文字位数组审查，不依赖固定版式编号。")
            for note in doc.get('risk_notes',[]):
                find(r,'原稿标注','AUTHOR','全文',note,'结合依据复核。')
            if doc.get('fact_check_passed') is False:
                find(r,'原稿标注','SELF','全文','写稿方标记了事实疑点。','检查依据，模型的自我判断仅供参考。')
        else:
            pages=doc.get('pages',[])
            # A closing index can show the same jobs again under several sort orders.
            indexed=(len(pages)>1 and pages[-1].get('panel')=='sheet'
                     and re.search(r'汇总|速查|索引|一览',pages[-1].get('heading',''))
                     and all(p.get('panel')=='cards' for p in pages[:-1]))
            n=sum(len(p['lines']) for p in (pages[:-1] if indexed else pages))
            compact=re.sub(r'\s','',doc.get('title',''))
            m=COUNT.search(compact)
            if m and not re.search(r'每天|每周|第[一二三四五六七八九十\d]+|以内|最多|至少|超过|不到|以下|以上|多家|上百|[~至-]',compact):
                k=chinese_num(m[1])
                if k and k!=n and (indexed or not (len(pages)>1 and k==len(pages))):
                    find(r,'数量一致性','COUNT','标题',f'标题写了“{m[0]}”，正文共 {n} 条。','核对清单条数，合并行或分组时以实际内容为准。')
            for i,p in enumerate(pages,1):
                if p.get('highlight') and not any(p['highlight'] in s for s in p['lines']):
                    find(r,'高亮文字','HIGHLIGHT',f'第{i}页','高亮词未在正文中完整出现。','从正文中选择连续的词组。')
            check(r,'结构与条目','检查必填项、可识别的清单数量和高亮词。')
            for note in doc.get('risk_notes',[]):
                find(r,'原稿标注','AUTHOR','全文',note,'结合依据复核。')
            if not doc.get('fact_check_passed',False):
                find(r,'原稿标注','SELF','全文','写稿方标记了事实疑点。','检查依据，模型的自我判断仅供参考。')
    facts=list(signs(proof))
    aligned_count=0
    for pos,claim,evidence,status in review_facts.compare(items,proof):
        aligned_count+=1
        if aligned_count>80:
            check(r,'逐条事实','已列出前 80 条，剩余内容需人工核对。','建议复核')
            break
        detail=f'原句“{claim[:160]}”'
        if evidence:detail+=f'，依据“{evidence[:160]}”'
        else:detail+='，未找到主体、时间和单位一致的依据。'
        check(r,f'事实 · {pos}',detail,'建议复核' if status=='冲突' else status)
        if status=='冲突':
            find(r,'事实冲突','FACT',pos,detail,'核对原始发布内容及适用范围，确认数字或日期。',not ocr)
    if not aligned_count:
        check(r,'逐条事实','未识别到可对齐的明确数字或日期陈述。','不适用')
    for pos,text in items:
        for key,negative,s in signs(text):
            opposite=[(m,k) for k,v,m in facts if k[1:]==key[1:] and v!=negative]
            same=any(k==key and v==negative for k,v,_ in facts)
            if opposite and not same and not re.search('是否|如果|如若|假设|若|[？?]',text):
                m,sk=opposite[0]
                if key[0] and sk[0] and key[0]!=sk[0]:continue
                find(r,'依据冲突','CONFLICT',pos,f'文案写“{s}”，提供的依据写“{m}”。','核实时间和适用对象，再统一表述。',not ocr and sk==key and len(opposite)==1)
        for match in re.finditer(r'保证(?:录用|入职|通过|拿到|就业|上岸|升学)|包过|保录(?:取)?|必拿(?:offer)?|百分百|100[%％](?:录取|通过|就业)|内部名额|付费内推|全网第一|唯一官方|零风险|无门槛|不限专业|我的学员|学员亲测|官方合作|保就业|无需面试|直通面试|全员录用',text,re.I):
            if re.search('不|没|别|谨防|警惕|拒绝|避免|不要相信|勿信',text[max(0,match.start()-6):match.start()]):continue
            find(r,'推广措辞','CLAIM',pos,f'“{match[0]}”涉及承诺、资格或个案背书。','核对服务范围、来源和授权。适用时避免保证录用或培训效果。')
        if re.search(r'加我微信|私信领|扫码加|(?<!\d)1[3-9]\d{9}(?!\d)|[a-z0-9._+-]+@[a-z0-9.-]+\.\w+',text,re.I):
            find(r,'引流与隐私','CONTACT',pos,'发现联系方式或引导私聊的文字。','确认公开授权和平台允许的联系方式。')
        if len(re.findall('赋能|抓手|打破信息差|重磅来袭|降维打击|宝子们|一文带你|解锁|底层逻辑|遥遥领先|不容错过|速速收藏',text))>=2:
            find(r,'表达','TONE',pos,'多处套话集中出现。','换成具体场景、动作和结果。')
        if re.search(r'([，。、！!？?])\1{2,}|(的是|已经|可以|需要|我们|通过|能够)\2|的的|进形|以经|简厉',text):
            find(r,'文字校对','TYPO',pos,'疑似重复或错别字。','核对原句“'+text[:70]+'”。')
        if ocr and re.fullmatch(r'Uoffer\s+\d{2}\s*/\s*\d{2}',text,re.I):
            continue  # VideoFlow's page counter, still present in the OCR record.
        clean=COUNT.sub('',text) if pos=='标题' else text
        # Only suppress labels that are unambiguously ordinal or record identifiers.
        if doc and isinstance(doc.get('pages'),list) and any(p.get('panel') for p in doc['pages']):
            clean=re.sub(r'(?<!\d)第\d{1,3}(?:项|步)(?=$|[|，。 ])','',clean)
            clean=re.sub(r'(^|\|)(?:记录|任务编号)\s*\d{1,3}(?=\||$)',r'\1',clean)
            match=re.fullmatch(r'第(\d+)页第\d+行',pos)
            if match:
                cols=doc['pages'][int(match[1])-1].get('columns',[])
                fields=clean.split('|')
                if len(fields)==len(cols):
                    clean='|'.join('' if col=='计划日' and re.fullmatch(r'第\d{1,3}天',s) else s
                                   for col,s in zip(cols,fields))
        stub=dict(title=clean,pages=[],risk_notes=[],fact_check_passed=True)
        for note in editor.risks(stub,proof):
            if note.startswith(('数字待核对','专名待核对')):
                find(r,'证据线索','ENTITY',pos,note,'对照学校、企业或机构原始发布页核查。')
    check(r,'文字与推广风险','筛查承诺、个案、联系方式、数字、专名及常见重复表达。不能代替平台审核。')
    check(r,'提供的事实依据','对照了输入依据，未独立证明来源真实。' if proof else '没有提供独立依据。','已检查' if proof else '未核验')
    if reference and min(len(norm(reference)),len(norm(content)))>=16:
        a,b=norm(content)[:6000],norm(reference)[:9000]
        match=difflib.SequenceMatcher(None,a,b,autojunk=True)
        n=match.find_longest_match().size
        ratio=round(100*sum(t.size for t in match.get_matching_blocks())/len(a))
        r['metrics']['参考文字重合']=f'{ratio}% · 最长连续 {n} 字'
        if n>=22 or ratio>=78:
            find(r,'原文相似度','OVERLAP','全文',f'与参考片最长连续重合 {n} 字，重合约 {ratio}%。','核对引文、出处和授权，优先用自己的例子解释。')
        check(r,'原文相似度','对照输入的参考文字，不作版权归属判断。')
    else:check(r,'原文相似度','没有足够的对照文字。','不适用')
    if not light:
        check(r,'语言模型','本次只用规则。','未核验')
        return
    try:
        count=0
        for pos,text in items[:80]:
            if 'TYPO' in [f['code'] for f in r['findings'] if f['location']==pos]:continue
            for frag,old,new in models.spell(text[:360]):
                find(r,'拼写建议','SPELL',pos,f'“{frag}”中的“{old}”可能是“{new}”。','确认专名或原句后再决定，不自动改字。')
                count+=1
                if count>=10:break
            if count>=10:break
        check(r,'MacBERT 中文校对','本地小模型抽查前 80 段，每段最多 360 字，最多列 10 处。')
    except Exception as e:check(r,'MacBERT 中文校对','模型未就绪 '+type(e).__name__,'未核验')
    if proof:
        sources=[(s,grams(s)) for s in re.split('[。；\\n！？]',proof[:6000]) if len(s.strip())>=4]
        tested=0
        try:
            for pos,claim in items[:48]:
                if any(x['code']=='CONFLICT' and x['location']==pos for x in r['findings']):continue
                terms=grams(claim)
                if not terms or not sources:continue
                source,other=max(sources,key=lambda x:len(terms&x[1]))
                if len(terms&other)<2 or norm(claim) in norm(source):continue
                score=models.contradiction(source,claim)
                tested+=1
                if score>=.91:
                    find(r,'语义复核','NLI',pos,f'小模型提示“{claim[:55]}”与“{source[:75]}”可能矛盾。','对照原始发布内容确认，本提示不自动退稿。')
                if tested>=16:break
            check(r,'MiniLM 语义复核',f'按词组重合筛选，实际比对 {tested} 对语句。','已检查' if tested else '不适用')
        except Exception as e:check(r,'MiniLM 语义复核','模型未就绪 '+type(e).__name__,'未核验')
