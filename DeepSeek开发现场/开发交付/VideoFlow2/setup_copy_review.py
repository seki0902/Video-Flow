"""One-time installation for slot review tables, views and DS slot formula.

Does not write existing records or create AI fields automatically.  All table
IDs and the bound reviewer are stored locally in copy-review.json.
"""
import json
import shutil
from core import PROFILE, read, settings, put
from feishu import Base, TASK, EDIT, SNAPSHOT
import copydesk as desk


def _ensure_field(board, table, fields, name, kind=1, property=None):
    if name in fields:
        if fields[name].get('type') != kind:
            raise ValueError(name + ' 列的类型不符。')
        return fields[name]
    body = dict(field_name=name, type=kind)
    if property:
        body['property'] = property
    created = board.call(board.tables + '/' + table + '/fields', 'POST', body)['field']
    fields[name] = created
    return created


def install():
    info = read(PROFILE / 'production.json')
    cfg = settings()
    board = Base(cfg)
    board.init()
    table = board.ids[TASK]
    if (not board.cli or not board.trigger_field() or info.get('task_table') != table
            or info.get('base_token') != board.b or info.get('row_trigger_app') != cfg.get('app')):
        raise ValueError('仅适用于已绑定的生产表与 DS文案 单行触发配置。')
    account = board.cli._run(['whoami', '--as', 'user'])
    owner = (account.get('onBehalfOf') or {}).get('openId') or account.get('openId')
    app = board.call('/application/v6/applications/' + cfg['app'] + '?lang=zh_cn')['app']
    if not owner or owner != app['owner']['owner_id'] or owner != app['creator_id']:
        raise ValueError('无法确认机器人和当前用户属于同一账号。')
    path = board.tables + '/' + table
    fields = {f['field_name']: f for f in board.pages(path + '/fields')}
    if '改稿输入' not in fields:
        # Create the formula holder field (type 20) if the table was initialised fresh.
        fields['改稿输入'] = board.call(path + '/fields', 'POST',
            dict(field_name='改稿输入', type=20, property=dict(formula_expression='""')))['field']
    previous = fields['改稿输入']
    backup = PROFILE / ('审核前公式-' + table + '.json')
    if not backup.exists():
        put(backup, previous)
    initial = read(backup)
    old = initial['property']['formula_expression']
    for name, kind in [('文字位清单', 1), ('请求编号', 1), ('母版编号', 1),
                       ('快照记录', 1), ('问题诊断', 1), ('原稿位置', 1)]:
        _ensure_field(board, table, fields, name, kind)
    fields = {f['field_name']: f for f in board.pages(path + '/fields')}
    expression = desk.formula(table, fields, old)
    if previous['field_id'] != fields['改稿输入'].get('field_id') or previous['type'] != 20:
        raise ValueError('改稿输入公式字段结构已变化。')
    if previous['property']['formula_expression'] == old:
        body = dict(field_name='改稿输入', type=20, property=dict(formula_expression=expression))
        board.call(path + '/fields/' + previous['field_id'], 'PUT', body)
    updated = {f['field_name']: f for f in board.pages(path + '/fields')}
    formula = updated['改稿输入']['property']['formula_expression']
    if '文字位清单' not in formula or 'request_id/base_rev/slots/notes' not in formula:
        raise ValueError('飞书未确认文字位改稿公式。')

    def get_view(table_id, name, visible_fields, conditions=None):
        vpath = board.tables + '/' + table_id
        views = {v['view_name']: v['view_id'] for v in board.pages(vpath + '/views')}
        view = views.get(name)
        if not view:
            view = board.call(vpath + '/views', 'POST', dict(view_name=name, view_type='grid'))['view']['view_id']
        def configure(command, data):
            board.cli._run(['base', '+view-set-' + command, '--as', 'bot', '--base-token', board.b,
                            '--table-id', table_id, '--view-id', view, '--json',
                            json.dumps(data, ensure_ascii=False)])
        configure('visible-fields', dict(visible_fields=visible_fields))
        if conditions:
            configure('filter', dict(logic='or', conditions=conditions))
        return view

    task_view = get_view(table, '文案审核',
        ['任务编号', '快照记录', '进度', '问题', '来源', '参考原文', '改稿要求',
         '文字位清单', '写作轮次', '母版编号', '原稿位置', '草稿位置', '输出文案', '核查提示', '问题诊断'],
        [['进度', '==', x] for x in ['待改稿', '待补文案', '待审核', '待决定母版']])
    edit_view = get_view(board.ids[EDIT], '文案核对', list(('记录键 任务编号 轮次 slot_id run_id 用途 原文 建议稿 人工稿 更新序号 字数建议 换行约束').split()))
    snapshot_view = get_view(board.ids[SNAPSHOT], '审核快照',
        ['快照键', '任务编号', '轮次', '快照摘要', '合成稿', '母版编号', '状态', '审核人', '决定时间', '问题'])
    conf = dict(base=board.b, app=cfg['app'], task_table=table,
                edit_table=board.ids[EDIT], snapshot_table=board.ids[SNAPSHOT],
                view=task_view, edit_view=edit_view, snapshot_view=snapshot_view,
                recipient=owner, url=info['url'])
    put(PROFILE / 'copy-review.json', conf)
    print('文案审核快照已绑定', task_view, edit_view, snapshot_view)


if __name__ == '__main__':
    install()
