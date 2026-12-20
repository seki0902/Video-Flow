"""Read-only preflight and opt-in two-round probe for the dedicated Feishu test base."""
import os
import re
import sys
import time
import uuid
from urllib.parse import urlsplit
from core import HOME, PROFILE, read, settings
from editor import parse
from feishu import Base, TASK, col, ai_copy

LABEL = 'VideoFlow｜读写验收'
FIELD = 'DS文案'

def connect():
    target = read(PROFILE/'integration-test.json', {})
    token = target.get('base_token', '')
    link = urlsplit(target.get('url', ''))
    if not (target.get('name') == LABEL and re.fullmatch(r'[A-Za-z0-9_-]+', token)
            and link.scheme == 'https' and re.fullmatch(r'[\w-]+\.feishu\.cn',link.netloc)
            and link.path == '/base/'+token):
        raise ValueError('没有配置专用验收表，未访问业务表。')
    config = settings()
    if config.get('base') == token:
        raise ValueError('验收表已用作日常表，已停止测试。')
    board = Base(dict(config, base=token, provider='本地文案', preview=False))
    board.init()
    return board, link._replace(query='table='+board.ids[TASK],fragment='').geturl()

def check_row(board, rid, identity):
    row = board.get(rid)
    if row.get('record_id') != rid or any(col(row,k)!=v for k,v in identity.items()):
        raise RuntimeError('测试行标识有变化，停止写入和清理。')
    return row

def wait_copy(board, rid, identity, turn, *, timeout=120):
    deadline = time.monotonic()+timeout
    reason = '未读到新稿'
    while True:
        row = check_row(board,rid,identity)
        answer=ai_copy(row)
        if col(row,'写作轮次') == turn and answer:
            try:
                title = parse(answer)['title']
            except ValueError:
                reason = '已回填，但文案结构未通过校验'
            else:
                if turn in title:
                    return
                reason = '已回填，但标题未带本轮编号，不能确认更新'
        left = deadline-time.monotonic()
        if left <= 0:
            raise TimeoutError(reason+'。请检查字段引用、自动更新和可用额度。')
        time.sleep(min(left,5))

def probe(board, *, confirmed=False):
    if FIELD not in board.fields[TASK]:
        raise ValueError('缺少 DS文案，未写入。')
    if confirmed is not True:
        raise PermissionError('本次测试可能消耗飞书 AI 额度，需要确认。')
    nonce = uuid.uuid4().hex
    identity = {'任务编号':'VF-CHECK-'+nonce,'来源':'VideoFlow 虚构文案验收'}
    first, second = 'A'+nonce[:6], 'B'+nonce[6:12]
    fields = dict(identity, 写作轮次=first, 推荐结构='list',
                  参考原文='整理模拟面试笔记，先列出问题，再写改进办法。',
                  事实依据='虚构练习，不涉及实际机构或数据。',
                  改稿要求='标题为“复盘笔记”加上本次写作轮次的完整编号，保留字母和数字。正文两行。')
    # No upsert or reuse. Only the ID returned by this create can be cleaned up.
    result = board.call(board.path(TASK)+'?client_token='+str(uuid.UUID(hex=nonce)),
                        'POST',{'fields':fields})
    rid = result['record']['record_id']
    try:
        wait_copy(board,rid,identity,first)
        print('首稿通过，正在只修改写作轮次。',flush=True)
        board.patch(rid,{'写作轮次':second})
        wait_copy(board,rid,identity,second)
        print('改稿通过，两轮编号和 JSON 结构均已核对。',flush=True)
    finally:
        try:
            check_row(board,rid,identity)
            board.call(board.path(TASK)+'/'+rid,'DELETE')
            if any(col(row,'任务编号')==identity['任务编号'] for row in board.pages(
                    board.path(TASK),filter='CurrentValue.[任务编号]="'+identity['任务编号']+'"')):
                raise RuntimeError('测试行仍存在。')
            print('已核实测试行清理完成。')
        except Exception:
            print('无法确认清理结果。请仅检查本轮任务',identity['任务编号'])
            raise

def main():
    print('正在只读检查专用表「'+LABEL+'」…',flush=True)
    board, link = connect()
    if FIELD not in board.fields[TASK]:
        print('已连接，VF2制作任务 缺少 DS文案。没有写表或提交 AI 请求。')
        print('请新增名为 DS文案 的 AI 字段，选择 DeepSeek，按 AI字段.txt 插入真实字段引用。')
        print('需引用写作轮次并开启引用变化后自动更新。普通文本列不会生成文案。')
        if '--read-only' not in sys.argv and input('输入 1 打开专用表和提示词，回车退出 → ').strip()=='1':
            os.startfile(str(HOME/'AI字段.txt'))
            os.startfile(link)
        return 2
    print('找到了 DS文案。仅检测到列名，尚未确认自动生成。')
    if '--read-only' in sys.argv:
        return 0
    print('将在专用表新增一条虚构面试笔记，只修改一次写作轮次，结束后清理该行。')
    print('两轮生成可能消耗飞书 AI 额度，每轮最多等待约两分钟，不重提。')
    if input('输入 YES 开始，回车退出 → ').strip()=='YES':
        probe(board,confirmed=True)
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt,EOFError):
        sys.exit(1)
    except TimeoutError as exc:
        print('验收未通过。',exc)
        sys.exit(1)
    except Exception as exc:
        print('未完成验收，请检查专用表、机器人权限和网络。',type(exc).__name__)
        sys.exit(1)
