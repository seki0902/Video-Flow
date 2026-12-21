"""Use the selected Feishu CLI profile as a bot. Credentials stay in lark-cli."""
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl


class FeishuCLI:
    def __init__(self, config):
        self.app = config['app']
        self.exe = Path(config['lark_cli'])
        if not self.exe.is_absolute() or self.exe.name.lower() != 'lark-cli.exe':
            raise ValueError('请指定本机 lark-cli.exe 的完整路径。')
        if not re.fullmatch(r'cli_[A-Za-z0-9]+', self.app):
            raise ValueError('飞书应用 ID 格式有误。')
        # This binding uses the app ID as the profile name, even if the
        # user's global default changes.
        who = self._run(['whoami', '--as', 'bot'])
        if (who.get('brand') != 'feishu' or who.get('appId') != self.app
                or who.get('profile') != self.app or who.get('identity') != 'bot'
                or not who.get('available')):
            raise RuntimeError('飞书 CLI 应用不匹配或机器人不可用，已停止连接。')

    def _run(self, args, body=None, cwd=None):
        try:
            proc = subprocess.run(
                [str(self.exe), '--profile', self.app, *args], cwd=cwd,
                input=body if body is not None else b'', capture_output=True,
                timeout=40, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError('飞书 CLI 请求超时。') from None
        except OSError:
            raise RuntimeError('无法启动绑定的 lark-cli.exe，请检查文件位置。') from None
        # Never forward raw stderr, API bodies or local credential details to logs.
        try:
            obj = json.loads(proc.stdout or proc.stderr)
        except ValueError:
            raise RuntimeError('飞书 CLI 未返回有效 JSON，请检查配置和网络。') from None
        if not isinstance(obj, dict):
            raise RuntimeError('飞书 CLI 返回格式异常。')
        if proc.returncode or obj.get('ok') is False or obj.get('code') or obj.get('error'):
            error = obj.get('error') or obj
            code = str(error.get('code', '')) if isinstance(error, dict) else ''
            hint = '应用缺少接口权限。' if code == '99991672' else '请检查机器人授权和表格访问权限。'
            raise RuntimeError('飞书 CLI 请求失败 ' + (code if code.isdigit() else '') + ' ' + hint)
        return obj

    def request(self, path, method='GET', data=None, file=None):
        endpoint, _, query = path.partition('?')
        args = ['api', method, '/open-apis' + endpoint, '--as', 'bot', '--json']
        if query:
            args.extend(['--params', json.dumps(dict(parse_qsl(query)), ensure_ascii=False)])
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode('utf-8')
            args.extend(['--data', '-'])
        cwd = None
        if file is not None:
            cwd = file.parent
            args.extend(['--file', 'file=' + file.name])
        result = self._run(args, body, cwd)
        if result.get('identity') != 'bot' or not isinstance(result.get('data'), dict):
            raise RuntimeError('飞书 CLI 未返回机器人请求结果。')
        return result['data']

    def trigger_row(self, base, table, field, record):
        """Submit one existing row to the configured Feishu shortcut, never a column."""
        for value, pattern in ((base, r'[A-Za-z0-9_-]+'), (table, r'tbl\w+'),
                               (field, r'fld\w+'), (record, r'rec\w+')):
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise ValueError('飞书单行更新标识无效。')
        result = self._run(['base', '+field-extension-update-cells',
                            '--base-token', base, '--table-id', table, '--field-id', field,
                            '--type', 'row', '--record-id', record, '--as', 'bot',
                            '--format', 'json', '--yes'])
        if result.get('identity') != 'bot' or not result.get('data', {}).get('task_id'):
            raise RuntimeError('飞书未确认单行生成任务。')

    def verify(self):
        info = self.request('/application/v6/applications/' + self.app + '?lang=zh_cn')['app']
        if info.get('app_id') != self.app:
            raise RuntimeError('飞书返回的应用 ID 与绑定不一致。')
        scopes = [s['scope'] for s in info.get('scopes', [])
                  if 'tenant' in s.get('token_types', []) and s['scope'].startswith(('base:', 'bitable:'))]
        return info['app_name'], scopes
