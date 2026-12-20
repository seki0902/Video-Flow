"""Build a reviewable recruitment package from the 17-column handoff format."""
from html import escape
from urllib.parse import urlsplit
import re
from core import put

NOTE = '开放状态待核实，投递前请核对企业招聘页'
HEADER = ['招聘企业','城市','实习岗位','业务方向','语言','工作内容','官网检索词','编号']


def validate(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError('没有岗位数据，请补充来源。')
    seen = set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != 17 or any(
                not isinstance(v, str) or not v.strip() or re.search(r'[|\x00-\x1f]', v) for v in row):
            raise ValueError(f'岗位第{i}行须有17个非空字段，不得有竖线或换行。')
        url = urlsplit(row[-1])
        if url.scheme != 'https' or not url.hostname or url.username or '\\' in row[-1]:
            raise ValueError(f'岗位第{i}行需要有效的 HTTPS 来源。')
        key = tuple(v.strip() for v in row[:3])
        if key in seen:
            raise ValueError(f'岗位第{i}行重复，请合并条件。')
        seen.add(key)
    return rows


def evidence(rows):
    return f'岗位数据共{len(rows)}个岗位，开放状态待核实。\n' + '\n'.join(
        f'编号{n:02} '+ ' '.join(row[:-1]) for n,row in enumerate(rows,1))


def sheet(rows):
    lines = []
    for fields, header in [
        ([7,8,9,4], None),
        ([9,10,11,15], '工作内容一|工作内容二|工作内容三|投递关注点'),
        ([12,13,14,5], '投递参考|要求或偏好|重点|岗位提示')]:
        if header:
            lines.extend(['|||||||', '招聘企业|城市|实习岗位|'+header+'|编号'])
        for n, row in sorted(enumerate(rows, 1), key=lambda item: item[1][1]):
            lines.append('|'.join([row[j] for j in [0,1,3,*fields]] + [f'{n:02}']))
    return dict(panel='sheet', heading=f'{len(rows)}个实习岗 · 城市、工作内容与投递条件速查',
                columns=HEADER, lines=lines)


def compose(rows, plan=None):
    validate(rows)
    doc = dict(template_id='list', fact_check_passed=False, risk_notes=[NOTE],
               title=f'孩子想找实习？\n先看这{len(rows)}个岗位', pages=[])
    if plan:
        specs = plan.get('pages', [])
        if (not plan.get('dense') or len(specs)<2 or specs[-1]['mode']!='sheet'
                or len(specs[-1]['xs'])!=9 or any(s['mode']!='cards' for s in specs[:-1])
                or plan.get('caption_count')!=6):
            raise ValueError('请选择六句字幕、卡片加八列索引的招聘版式。')
        total = sum(len(s['rects']) for s in specs[:-1])
        if total!=len(rows) or 3*total+4>specs[-1]['count']:
            raise ValueError(f'版式需{total}岗和至少{3*total+4}行索引，现有{len(rows)}岗，请调整版式。')
        start = 0
        for spec in specs[:-1]:
            end = start+len(spec['rects'])
            lines = [f'{r[0]}（{r[1]}）{r[3]}|看点：{r[5]}|{r[6]}' for r in rows[start:end]]
            doc['pages'].append(dict(panel='cards', lines=lines, footer=NOTE))
            start = end
        doc['pages'].append(sheet(rows))
        r = rows[0]
        doc['captions'] = ['孩子想找实习？', f'先看{r[1]}的{r[0]}', r[3].replace('HRBP','人力资源')+'岗', r[5], '再看条件', '请到企业官网核实']
    else:
        if len(rows)>12:
            raise ValueError('清单版最多12岗，请筛选城市或套用匹配的卡片模板。')
        if len(rows)==1:
            doc['title']=rows[0][0]+' · '+rows[0][1]+'实习'
        for r in rows:
            doc['pages'].append(dict(heading=f'{r[0]} · {r[1]}\n{r[3]}',
                lines=['工作内容：'+'、'.join(r[9:12]), '投递参考：'+'、'.join(r[12:15]),
                       '岗位看点：'+r[5], '官网搜索：'+r[4]], footer=NOTE))
    return doc


def export(rows, dest):
    put(dest/'岗位.json', rows)
    body = []
    for n, r in enumerate(rows, 1):
        values = [f'{n:02}',r[0],r[1],r[2],r[5],r[6],' · '.join(r[12:15]),r[4]]
        cells = ''.join('<td>'+escape(v)+'</td>' for v in values)
        body.append('<tr>'+cells+'<td><a target="_blank" rel="noreferrer" href="'+escape(r[-1])+'">职位来源 ↗</a></td></tr>')
    html = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>实习岗位速查</title><style>body{font:16px/1.6 system-ui;margin:4%;background:#f5f7f4;color:#143931}
input{padding:12px;border:1px solid #97aaa1;border-radius:8px;width:min(85%,340px)}
table{border-collapse:collapse;min-width:1150px;background:white}th,td{padding:14px;text-align:left;border-bottom:1px solid #dae6e1}
td:nth-child(6){width:28%}th{position:sticky;top:0;background:#174f44;color:white}a{color:#126657}
div{margin-top:18px;overflow:auto;max-height:70vh}tr:hover{background:#f3f9f7}</style>
<h1>实习岗位速查</h1><p>开放状态待核实，投递前请核对企业招聘页。优先条件不等于硬性要求。</p>
<input type="search" aria-label="筛选岗位" placeholder="搜索城市、企业、岗位或条件"> <output></output>
<div><table><thead><tr><th>编号<th>企业<th>城市<th>岗位<th>看点<th>工作与条件<th>投递参考<th>搜索词<th>核实</thead><tbody>"""
    html += ''.join(body)+r"""</tbody></table></div><script>
const q=document.querySelector('input')
q.oninput=()=>{let n=0; for(const row of document.querySelectorAll('tbody tr')){
row.hidden=!q.value.toLowerCase().trim().split(/\s+/).every(s=>row.textContent.toLowerCase().includes(s))
if(!row.hidden)n++}document.querySelector('output').value=n+' 个岗位'}
q.oninput()</script></html>"""
    (dest/'岗位表.html').write_text(html, encoding='utf-8')


def check_copy(doc, src):
    """Conservative checks before sending an automatic recruitment draft to rendering."""
    from review_text import parts
    text = '\n'.join(s for _,s in parts(doc))
    if re.search(r'(作品集|简历|面试)(教学|攻略|技巧|教程|怎么写)|包录用|保证录用|保录取',text):
        raise ValueError('招聘稿跑题或包含录用保证，请重写。')
    if not src['事实依据'].strip():
        if (doc['fact_check_passed'] or not doc['risk_notes'] or
            not re.search('待核|未核|需核',text) or not re.search('检索|搜索|查询|官网',text)
            or re.search(r'在招|急招|截止[至到]?\d|留学生专属|每周\d|[0-9]月[0-9]',text)):
            raise ValueError('缺少事实依据，仅可列检索方向、官网查询方式和待核项。')


def with_narration(rows, plan, script):
    """Use exactly the six model lines for spoken copy. Data owns all on-screen rows."""
    if script.get('captions') or script['template_id']!='list' or any(
            set(page)!={'lines'} for page in script['pages']):
        raise ValueError('AI 套岗请用 list，pages 中只写 lines，共六句口播。')
    cues = [line for page in script['pages'] for line in page['lines']]
    if len(cues)!=6 or any(len(line)>18 for line in cues):
        raise ValueError('AI 套岗需要六句短口播，每句不超过18字。')
    lead = rows[0]
    full = ''.join(cues)
    if any(term not in full for term in (lead[0],lead[1],lead[3])):
        raise ValueError('口播须明确首行企业、城市、岗位短名。')
    if not any(term in full for term in [lead[5],*lead[12:15]]):
        raise ValueError('口播至少保留一项已给出的岗位条件或看点。')
    doc = compose(rows,plan)
    doc.update(title=script['title'], captions=cues,
               risk_notes=[NOTE,*script['risk_notes'][:14]])
    return doc
