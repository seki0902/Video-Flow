"""Read-only preflight and opt-in two-round probe for the dedicated Feishu test base.

The probe validates slot-JSON output (request_id/base_rev/slots/notes) and
cleans up only the row it created.  It does not touch business tables or
bypass snapshot approval to change draft text.
"""
import json
import os
import re
import sys
import time
import uuid
from urllib.parse import urlsplit

from core import HOME, PROFILE, read, settings
from editor import parse, slot_request
from feishu import Base, TASK, EDIT, SNAPSHOT, col, ai_copy

LABEL = 'VideoFlow｜读写验收'
FIELD = 'DS文案'


def demo_scene():
    return dict(
        version=1, base_rev='test-v1', id='feishu-check', unit='us',
        canvas=dict(w=1080, h=1920, duration_us=2000000, fps_num=30, fps_den=1),
        styles={'s1': dict(font_ref='TEST_ONLY', size_jy=8, bold=False, fill='#FFFFFF',
                           letter_spacing=0, line_spacing=0)},
        slots=[dict(slot_id='T01', role='title', source_text='原标题', z=1, span_us=[0, 2000000],
                    box_px=[180, 190, 900, 290], anchor='center', max_lines=1, safe_width_px=720,
                    runs=[dict(id='r1', range=[0, 3], style_id='s1')],
                    motion=[dict(t_us=0, cx=540, cy=240)])],
        media=[], audio=[])


def connect():
    target = read(PROFILE / 'integration-test.json', {})
    token = target.get('base_token', '')
    link = urlsplit(target.get('url', ''))
    if not (target.get('name') == LABEL and re.fullmatch(r'[A-Za-z0-9_-]+', token)
            and link.scheme == 'https' and re.fullmatch(r'[\w-]+\.feishu\.cn', link.netloc)
            and link.path == '/base/' + token):
        raise ValueError('没有配置专用验收表，未访问业务表。')
    config = settings()
    if config.get('base') == token:
        raise ValueError('验收表已用作日常表，已停止测试。')
    board = Base(dict(config, base=token, provider='本地文案', preview=False))
    board.init()
    for table in (TASK, EDIT, SNAPSHOT):
        if table not in board.ids:
            raise ValueError('验收表缺少 ' + table)
    return board, link._replace(query='table=' + board.ids[TASK], fragment='').geturl()


def check_row(board, rid, identity):
    row = board.get(rid)
    if row.get('record_id') != rid or any(col(row, k) != v for k, v in identity.items()):
        raise RuntimeError('测试行标识有变化，停止写入和清理。')
    return row


def wait_copy(board, rid, identity, turn, request, *, timeout=120):
    deadline = time.monotonic() + timeout
    reason = '未读到新稿'
    scene = demo_scene()
    while True:
        row = check_row(board, rid, identity)
        answer = ai_copy(row)
        if col(row, '写作轮次') == turn and answer:
            try:
                copy_obj = parse(answer, scene, request_id=request['request_id'],
                                 base_rev=request['base_rev'])
                text = copy_obj['slots'][0]['runs'][0]['text']
            except ValueError as exc:
                reason = '已回填，但文字位 JSON 未通过校验: ' + str(exc)[:80]
            else:
                if turn in text:
                    return
                reason = '已回填，但文字未带本轮编号，不能确认更新'
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(reason + '。请检查字段引用、自动更新和可用额度。')
        time.sleep(min(left, 5))


def probe(board, *, confirmed=False):
    if FIELD not in board.fields[TASK]:
        raise ValueError('缺少 DS文案，未写入。')
    if confirmed is not True:
        raise PermissionError('本次测试可能消耗飞书 AI 额度，需要确认。')
    nonce = uuid.uuid4().hex
    identity = {'任务编号': 'VF-CHECK-' + nonce, '来源': 'VideoFlow 虚构文字位验收'}
    first, second = 'A' + nonce[:6], 'B' + nonce[6:12]
    scene = demo_scene()
    req1 = slot_request(scene, identity['任务编号'], first, base_rev='test-v1',
                        brief='标题为“复盘笔记”加上本次写作轮次的完整编号，保留字母和数字；不得添加样式或版式字段。')
    fields = dict(identity, 写作轮次=first, 请求编号=req1['request_id'],
                  文字位清单=json.dumps(req1, ensure_ascii=False),
                  参考原文='原标题', 事实依据='虚构练习，不涉及实际机构或数据。',
                  改稿要求=req1['brief'])
    result = board.call(board.path(TASK) + '?client_token=' + str(uuid.UUID(hex=nonce)),
                        'POST', {'fields': fields})
    rid = result['record']['record_id']
    try:
        wait_copy(board, rid, identity, first, req1)
        print('首稿通过，正在只修改写作轮次与文字位请求。', flush=True)
        req2 = slot_request(scene, identity['任务编号'], second, base_rev='test-v1',
                            brief=req1['brief'])
        board.patch(rid, {'写作轮次': second, '请求编号': req2['request_id'],
                          '文字位清单': json.dumps(req2, ensure_ascii=False)})
        wait_copy(board, rid, identity, second, req2)
        print('改稿通过，两轮编号和文字位 JSON 结构均已核对。', flush=True)
    finally:
        try:
            check_row(board, rid, identity)
            board.call(board.path(TASK) + '/' + rid, 'DELETE')
            if any(col(row, '任务编号') == identity['任务编号'] for row in board.pages(
                    board.path(TASK), filter='CurrentValue.[任务编号]="' + identity['任务编号'] + '"')):
                raise RuntimeError('测试行仍存在。')
            print('已核实测试行清理完成。')
        except Exception:
            print('无法确认清理结果。请仅检查本轮任务', identity['任务编号'])
            raise


def main():
    print('正在只读检查专用表「' + LABEL + '」…', flush=True)
    board, link = connect()
    if FIELD not in board.fields[TASK]:
        print('已连接，VF2制作任务 缺少 DS文案。没有写表或提交 AI 请求。')
        print('请新增名为 DS文案 的 AI 字段，选择 DeepSeek，按 AI字段.txt 插入真实字段引用。')
        print('需引用写作轮次、请求编号、文字位清单并开启引用变化后自动更新。')
        if '--read-only' not in sys.argv and input('输入 1 打开专用表和提示词，回车退出 → ').strip() == '1':
            os.startfile(str(HOME / 'AI字段.txt'))
            os.startfile(link)
        return 2
    print('找到了 DS文案。仅检测到列名，尚未确认自动生成。')
    if '--read-only' in sys.argv:
        return 0
    print('将在专用表新增一条虚构文字位任务，只修改一次写作轮次，结束后清理该行。')
    print('两轮生成可能消耗飞书 AI 额度，每轮最多等待约两分钟，不重提。')
    if input('输入 YES 开始，回车退出 → ').strip() == 'YES':
        probe(board, confirmed=True)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit(1)
    except TimeoutError as exc:
        print('验收未通过。', exc)
        sys.exit(1)
    except Exception as exc:
        print('未完成验收，请检查专用表、机器人权限和网络。', type(exc).__name__)
        sys.exit(1)
