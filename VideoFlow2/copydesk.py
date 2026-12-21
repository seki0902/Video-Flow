"""Feishu draft approval. Keep the raw shortcut answer, editable text and production artifacts separate."""
import json
import re
import time
import uuid
from urllib.parse import urlencode, urlsplit

from core import HOME, put, short
from feishu import TASK, col, ai_copy

STATUS = '文案审核'
TEXT = '输出文案'
NOTES = '核实说明'
PENDING = '待审核'
APPROVED = '人工审核通过'
REWRITE = '退回重写'
WAIT = '待文案审核'


def brief():
    return (HOME / '文案提示词.txt').read_text(encoding='utf-8-sig').strip()


def formula(table, fields, previous):
    # Preserve the exact computed input for existing production rows.
    def ref(name):
        return 'bitable::$table[' + table + '].$field[' + fields[name]['field_id'] + ']'
    turn = ref('写作轮次')
    parts = [ref('改稿要求'), '"【参考原文】"', ref('参考原文'),
             '"【补充依据，可空】"', ref('事实依据'),
             '"只输出【上屏文案】和【核实说明】两段，保留原片分行，不要 Markdown。以下轮次不上屏。"', turn]
    return ('IF(' + turn + '="导入原稿","",IF(LEFT(' + turn + ',1)="审",'
            + '&CHAR(10)&'.join(parts) + ',' + previous + '))')


def split_result(answer):
    text = answer.strip().replace('\r\n', '\n')
    if not text or text == '|':
        raise ValueError('飞书未返回有效正文。')
    text = re.sub(r'^'+chr(96)+r'{3}(?:json|text|markdown)?\s*|\s*'+chr(96)+r'{3}$', '', text, flags=re.I)
    if text.startswith('{'):
        import editor
        doc = editor.parse(text)
        lines = [doc['title']]
        for page in doc['pages']:
            lines += [page.get('heading'), *page.get('headers', []), *page.get('columns', []),
                      *page['lines'], page.get('footer')]
        lines += [doc.get('footer'), *doc.get('captions', [])]
        return '\n'.join(x for x in lines if x), '\n'.join(doc['risk_notes']) or '未提供核实说明'
    text = re.sub(r'(?m)^[ \t]*(?:>[ \t]*|#{1,6}[ \t]+)', '', text.replace('**', '')).strip()
    # The shortcut sometimes turns the requested field names into Markdown headings.
    parts = re.split(r'【(?:核实说明|真实性说明)】|(?m:^[ \t]*(?:[一二12][.、][ \t]*)?(?:核实说明|真实性说明|核查说明)(?=[ \t（(:：]|$))', text, maxsplit=1)
    body = parts[0].split('【上屏文案】', 1)[-1].strip()
    body = re.sub(r'^(?:[一1][.、]\s*)?上屏文案[ \t]*(?:[:：]|\n|$)', '', body)
    body = re.sub(r'\n[ \t]*(?:---+|___+)$', '', body).lstrip('：:').strip()
    if not body or '【核实说明】' in body:
        raise ValueError('上屏文案和核实说明未分开，请检查原始结果。')
    return body, (parts[1].strip().lstrip('：:').strip() if len(parts) == 2 else '') or '未提供核实说明，请核对正文及来源。'


def notify(board, conf, job, rid, gate):
    if gate.get('sent') or time.time() < gate.get('retry', 0):
        return gate.get('warning', '')
    # The addressee comes only from the locally bound account, never from a row.
    url = urlsplit(conf['url'])
    if (board.b != conf['base'] or board.ids[TASK] != conf['table']
            or board.c['app'] != conf['app'] or not re.fullmatch(r'ou_[a-zA-Z0-9]+', conf['recipient'])
            or url.scheme != 'https' or not re.fullmatch(r'[\w-]+\.feishu\.cn', url.netloc)
            or url.path != '/base/' + board.b):
        raise ValueError('审核提醒绑定不匹配，未发送。')
    link = url._replace(query=urlencode(dict(table=conf['table'], view=conf['view'], record=rid)),
                        fragment='').geturl()
    message = ('有一篇文案等你审核\n' + gate['initial'].splitlines()[0][:45] + '\n'
               + job.name + '\n在「输出文案」里直接改字，查看「核实说明」，确认后把「文案审核」选为「人工审核通过」才会出片。\n' + link)
    try:
        result = board.call('/im/v1/messages?receive_id_type=open_id', 'POST',
                            dict(receive_id=conf['recipient'], msg_type='text',
                                 content=json.dumps(dict(text=message), ensure_ascii=False),
                                 uuid=gate['notice']))
        if not result.get('message_id'):
            raise RuntimeError('飞书未确认')
    except (OSError, RuntimeError) as e:
        gate['attempts'] = gate.get('attempts', 0) + 1
        gate['retry'] = time.time() + (45 if gate['attempts'] < 3 else 10**10)
        gate['warning'] = '文案已保存，飞书私信提醒未确认。' + str(e)[:80]
        return gate['warning']
    gate['sent'] = result['message_id']
    gate.pop('warning', None)
    return ''


def check(board, conf, job, rid, row, state, source_key, answer, finish):
    """Return (early worker result, approved text). Never send an approval with a new draft."""
    gate = state.get('copy_gate', {})
    text, decision = col(row, TEXT), col(row, STATUS)
    key = short(source_key + '\n' + answer, 24)
    if gate.get('key') != key:
        try:
            body, notes = split_result(answer)
        except ValueError as exc:
            return finish('待补文案', str(exc)[:180], 文案审核=PENDING), None
        if gate:
            put(job / ('历史稿_' + gate['notice'] + '.json'), dict(gate=gate, text=text, notes=col(row, NOTES)))
        # A late AI refresh must never overwrite a human edit.
        conflict = bool(text and text!=state.get('output',{}).get(TEXT) and (not gate or text!=gate['initial']))
        gate = dict(key=key, initial=body, notes=notes, notice=str(uuid.uuid4()), conflict=conflict)
        state['copy_gate'] = gate
        state.pop('signed', None)
    if not gate.get('shown'):
        fresh = board.get(rid)
        if ai_copy(fresh) != ai_copy(row):
            return ('重读最新版本', ''), None
        for name in (TEXT, STATUS, '写作轮次', '人工文案', '改稿要求', '参考原文', '事实依据', '进度', '任务编号'):
            if col(fresh, name) != col(row, name):
                return ('重读最新版本', ''), None
        if gate.get('publishing') and text and decision==PENDING and text!=gate['initial']:
            gate['conflict']=True
        gate['publishing']=True
        body = text if gate['conflict'] else gate['initial']
        note = ('已保留手改稿，模型另有更新，核实说明针对新返回。\n' if gate['conflict'] else '') + gate['notes']
        finish(WAIT, 文案审核=PENDING, 核实说明=note,
               预览位置='', 草稿位置='', 核查提示='', 人工审查='', **({} if gate['conflict'] else {TEXT:body}))
        gate['shown'] = True
        put(job/'状态.json', state)
        # Wait for confirmed write before notifying. Never approve on this pass.
        row = board.get(rid)
        if col(row, STATUS) != PENDING or col(row, TEXT) != body:
            return ('重读最新版本', ''), None
        text, decision = body, PENDING
    digest = short(text, 24)
    if gate.get('approved') and (gate['approved'] != digest or decision != APPROVED):
        gate.pop('approved')
        state.pop('signed', None)
        return finish(WAIT, '正文或审核状态有变化，请重新确认。', 文案审核=PENDING,
                      预览位置='', 草稿位置='', 人工审查='', 核查提示=''), None
    if decision != APPROVED or not text:
        problem = notify(board, conf, job, rid, gate) if text else '请填写输出文案后重新审核。'
        changes = {STATUS: PENDING} if not decision or not text and decision == APPROVED else {}
        return finish(WAIT, problem, **changes), None
    if not gate.get('approved'):
        gate['approved'] = digest
        put(job/'状态.json', state)
    return None, text
