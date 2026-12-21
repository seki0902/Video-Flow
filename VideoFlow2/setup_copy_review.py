"""One-time installation for the locally bound production table. No writes to existing records."""
import json
import shutil
from core import PROFILE, read, settings, put
from feishu import Base, TASK
import copydesk as desk


def install():
    info = read(PROFILE/'production.json')
    cfg = settings()
    board = Base(cfg)
    board.init()
    table = board.ids[TASK]
    if (not board.cli or not board.trigger_field() or info['task_table'] != table
            or info['base_token'] != board.b or info['row_trigger_app'] != cfg['app']):
        raise ValueError('仅适用于已绑定的生产表。')
    account = board.cli._run(['whoami', '--as', 'user'])
    owner = (account.get('onBehalfOf') or {}).get('openId') or account.get('openId')
    app = board.call('/application/v6/applications/'+cfg['app']+'?lang=zh_cn')['app']
    if not owner or owner != app['owner']['owner_id'] or owner != app['creator_id']:
        raise ValueError('无法确认机器人和当前用户属于同一账号。')
    path = board.tables+'/'+table
    fields = {f['field_name']: f for f in board.pages(path+'/fields')}
    previous = fields['改稿输入']
    backup = PROFILE/('审核前公式-'+table+'.json')
    if not backup.exists():
        put(backup, previous)
    initial = read(backup)
    old = initial['property']['formula_expression']
    expression = desk.formula(table, fields, old)
    if (initial['field_id'] != previous['field_id'] or previous['type'] != 20
            or fields[desk.TEXT]['type'] != 1 or fields[desk.TEXT].get('is_extend')
            or previous['property']['formula_expression'].strip() not in (old, expression)):
        raise ValueError('表格结构或原公式已变化。')
    for name, kind in [(desk.NOTES, 1), (desk.STATUS, 3)]:
        if name not in fields:
            body = dict(field_name=name, type=kind)
            if kind == 3:
                body['property'] = dict(options=[dict(name=k, color=c) for k, c in
                                                [(desk.PENDING, 1), (desk.APPROVED, 3), (desk.REWRITE, 0)]])
            fields[name] = board.call(path+'/fields', 'POST', body)['field']
        if fields[name]['type'] != kind:
            raise ValueError(name+'列的类型不符。')
    views = {v['view_name']: v['view_id'] for v in board.pages(path+'/views')}
    view = views.get('文案审核')
    if not view:
        view = board.call(path+'/views', 'POST', dict(view_name='文案审核', view_type='grid'))['view']['view_id']
    def configure(command, data):
        board.cli._run(['base', '+view-set-'+command, '--as', 'bot', '--base-token', board.b,
                        '--table-id', table, '--view-id', view, '--json', json.dumps(data, ensure_ascii=False)])
    configure('visible-fields', dict(visible_fields=['任务编号', desk.TEXT, desk.STATUS, desk.NOTES,
        '进度','问题','来源','参考原文','改稿要求','预览位置','草稿位置','人工审查']))
    configure('filter', dict(logic='or', conditions=[[desk.STATUS, '==', x] for x in
        [desk.PENDING, desk.APPROVED, desk.REWRITE]] + [['进度','==',x] for x in ['待改稿','待补文案']]))
    if previous['property']['formula_expression'] == old:
        body = dict(field_name='改稿输入', type=20, property=dict(formula_expression=expression))
        board.call(path+'/fields/'+previous['field_id'], 'PUT', body)
    updated = {f['field_name']: f for f in board.pages(path+'/fields')}
    if '【上屏文案】' not in updated['改稿输入']['property']['formula_expression']:
        raise ValueError('飞书未确认改稿输入。')
    conf = dict(base=board.b, app=cfg['app'], table=table, view=view, recipient=owner,
                url=info['url'], codex=shutil.which('codex'))
    put(PROFILE/'copy-review.json', conf)
    print('文案审核已绑定', view)


if __name__ == '__main__':
    install()
