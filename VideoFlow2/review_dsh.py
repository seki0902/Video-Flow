"""Run one explicitly approved text task through DeepSeek Harness on Windows."""
import functools
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from core import PROFILE
import conversations

WORKSPACE=PROFILE/'VideoFlow'

DISABLE=("""
session-title-llm llm-retry user-questions plan-mode command-goal goal-round-driver tool-plugin-manager plugin-manager agent-instructions
tool-working-directory tool-bash tool-pwsh tool-jobs tool-fs tool-fs-search
skill-filesystem tool-skill tool-agent-team tool-subagent-control tool-subagent
tool-subagent-fork tool-workflow tool-todo tool-goal tool-web web-search-deepseek
web-deepseek-api web-fetch-http mcp-resources session-telemetry-otel llm-deepseek
""").split()

def overlay():
    return ''.join(f'- id: {key}\n  disabled: true\n' for key in DISABLE)+"""
- id: credentials
  disabled: false
- id: authorization
  disabled: false
- id: deepseek-account
  disabled: false
- id: session-persistence-jsonl
  config:
    root: !!js dshHomePath('sessions')
- id: session-title
  config:
    fallbackMaxWords: 3
    fallbackMaxBytes: 60
    maxTitleBytes: 80
- id: agent-default-model
  config:
    provider: deepseek-account
    model: deepseek-flash
    reasoningEffort: 'off'
- id: llm-deepseek-account
  config:
    thinking: disabled
    reasoningEffort: 'off'
    maxTokens: 1200
    retryPolicy:
      mode: normal
      maxRetries: 0
- id: system-prompt
  config:
    includeRuntimeContext: false
    includeHarnessIdentity: false
    personaPrefix: Answer the text only. Do not call tools or use external data.
"""

CLI=['--profile','headless','--patch']
OPTIONS=['--json','--permission-mode','read-only','--approval-policy','never','-']

def executable():
    path=Path(os.environ.get('LOCALAPPDATA',''))/'Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd'
    if not path.is_absolute() or not path.is_file():
        raise FileNotFoundError('没有找到本机 DeepSeek Harness 的 dsh.cmd。')
    return path

def validate_profile(text):
    sections={chunk.splitlines()[0]:chunk for chunk in re.split(r'(?m)^- id: ',text) if chunk.strip()}
    def has(name,field):
        return field in [s.strip() for s in sections.get(name,'').splitlines()]
    if (not all(has(k,'disabled: true') for k in DISABLE)
        or not all(has(k,'disabled: false') for k in ('credentials','authorization','deepseek-account'))
        or not all(has('agent-default-model',x) for x in ('provider: deepseek-account','model: deepseek-flash'))
        or not all(has('llm-deepseek-account',x) for x in ('maxRetries: 0','thinking: disabled','maxTokens: 1200'))
        or not has('system-prompt','includeRuntimeContext: false')
        or not has('session-persistence-jsonl',"root: !!js dshHomePath('sessions')")
        or any(k.startswith('tool-') and k not in ('tool-result-pruner','tool-executor-native','tool-executor-ptc')
               and not has(k,'disabled: true') for k in sections)):
        raise RuntimeError('DeepSeek Harness 配置与预期不符，已停止，未提交任务。')

def failure(data):
    for code,label in (
        ('ACCOUNT_SIGN_IN_REQUIRED','请先在 DeepSeek Harness 桌面版登录'),
        ('ACCOUNT_QUOTA','账号额度不足'),('QUOTA','可用额度不足'),
        ('CLIENT_UPGRADE_REQUIRED','客户端版本过旧'),('MODEL_UNSUPPORTED','模型不可用'),
        ('INVALID_REQUEST','请求参数被拒绝'),('AUTH','账号认证未通过'),
        ('RATE_LIMIT','请求频率受限'),('TIMEOUT','服务响应超时'),('TRANSPORT','服务连接失败'),
        ('SERVER','服务端错误'),('EMPTY_RESPONSE','未返回正文')):
        if re.search(r'\b'+code+r'\b',data,re.I):return code+' · '+label
    return '任务未成功，未自动重试。'

def answer(result,metadata=None):
    final=None
    problems=[]
    for line in result.stdout.splitlines():
        try:event=json.loads(line)
        except (ValueError,UnicodeError):
            raise RuntimeError('命令行返回了无法识别的事件。') from None
        if not isinstance(event,dict):raise RuntimeError('命令行事件结构异常。')
        typ=event.get('type')
        sid=event.get('sessionId')
        if metadata is not None and typ in ('session','final') and isinstance(sid,str) and re.fullmatch(r'session-[0-9a-fA-F-]{36}',sid):
            metadata['session']=sid
        if typ in ('tool_call','tool_result'):raise RuntimeError('检测到意外工具请求，未采纳结果。')
        if typ=='error':problems.append(str(event))
        if typ=='final':
            if final is not None:raise RuntimeError('收到多份结束事件，已停止。')
            final=event
    reason=(final or {}).get('reason') or {}
    if result.returncode or problems or not isinstance(reason,dict) or reason.get('kind')!='completed':
        problems.extend([str(reason),result.stderr.decode('utf8','replace')])
        raise RuntimeError(failure(' '.join(problems)))
    body=final.get('text') or final.get('answer')
    if not isinstance(body,str) or not body.strip():
        raise RuntimeError('任务已结束，但缺少可用的回答。')
    return body.strip()

def call(prompt,*,confirmed=False):
    if confirmed is not True:raise PermissionError('发送前须确认本次内容和可能发生的费用。')
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt.encode('utf8'))>64000:
        raise ValueError('请提供不超过 64000 字节的文字任务。')
    dsh=executable()
    WORKSPACE.mkdir(parents=True,exist_ok=True)
    if (WORKSPACE/'.env').exists():raise RuntimeError('请保留独立的 VideoFlow 工作区，勿在其中放置 .env。')
    with tempfile.TemporaryDirectory(dir=WORKSPACE,prefix='vf-dsh-',ignore_cleanup_errors=True) as work:
        policy=Path(work)/'policy.yml'
        policy.write_text(overlay(),encoding='utf8')
        command=[dsh,*CLI,str(policy.relative_to(WORKSPACE))]
        # Only fixed arguments reach the command interpreter. User content goes via stdin.
        invoke=functools.partial(subprocess.run,cwd=WORKSPACE,capture_output=True,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            check=invoke([*command,'--dump-config'],input=b'',timeout=20)
        except subprocess.TimeoutExpired:
            raise RuntimeError('检查命令行配置超时，未发送。') from None
        if check.returncode:raise RuntimeError('无法确认 DeepSeek Harness 运行配置，未发送。')
        validate_profile(check.stdout.decode('utf8','replace'))
        try:
            result=invoke([*command,*OPTIONS],input=prompt.encode('utf8'),timeout=120)
        except subprocess.TimeoutExpired:
            raise RuntimeError('等待超时，任务可能已经计费，请勿重复提交。') from None
        meta={}
        reply=answer(result,meta)
        conversations.remember('DeepSeek','Harness','deepseek-flash',prompt,reply,session=meta.get('session',''))
        return reply

def main():
    import argparse,sys
    parser=argparse.ArgumentParser(description='DeepSeek Harness 单次文字任务，只接收 UTF-8 标准输入。')
    parser.add_argument('--confirm-send',action='store_true',help='同意发送本次输入并使用当前账号额度')
    args=parser.parse_args()
    if not args.confirm_send:parser.error('本次任务可能计费，需要 --confirm-send。')
    if sys.stdin.isatty():parser.error('请用管道传入本次要发送的文字。')
    try:
        prompt=sys.stdin.buffer.read(64001)
        if len(prompt)>64000:raise ValueError('文字任务不能超过 64000 字节。')
        task=prompt.decode('utf-8-sig')
        if not task.strip():raise ValueError('请提供文字任务。')
        print(call('VideoFlow 开发 '+os.urandom(3).hex()+'\n'+task,confirmed=True))
    except (ValueError,OSError,RuntimeError) as exc:
        parser.exit(1,str(exc)+'\n')

if __name__=='__main__':main()
