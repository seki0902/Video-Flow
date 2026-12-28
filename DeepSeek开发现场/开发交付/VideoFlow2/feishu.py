"""Feishu bitable/messaging client for the slot review workflow.

Slot copy rows and immutable approval snapshots live in separate tables.
`col` trims status-like fields for comparison; `col_raw` preserves spaces and
explicit newlines for approved text and digests.
"""
import json, time, uuid, urllib.request as req, urllib.parse as url, urllib.error, re, os
from core import secret, read, PROFILE
from feishu_cli import FeishuCLI

TASK = 'VF2制作任务'
EDIT = 'VF2文案核对'
SNAPSHOT = 'VF2审核快照'

NAMES = {
    TASK: '任务编号 进度 来源 参考原文 事实依据 改稿要求 写作轮次 分镜图 草稿位置 问题 母版处理 指定母版 输出文案 核查提示',
    EDIT: '记录键 任务编号 轮次 slot_id run_id 用途 原文 建议稿 人工稿 更新序号',
    SNAPSHOT: '快照键 任务编号 轮次 快照摘要 合成稿 母版编号 状态 审核人 决定时间 问题',
}
EXTRA = {
    TASK: '问题诊断 请求编号 母版编号 文字位清单 快照记录 原稿位置',
    EDIT: '字数建议 换行约束',
    SNAPSHOT: '',
}
ASSET_TABLES = (TASK, EDIT, SNAPSHOT)


def field(k):
    if k == '母版处理':
        return dict(field_name=k, type=3, property=dict(options=[dict(name='保存为母版'), dict(name='不保存')]))
    return dict(field_name=k, type=17 if k == '分镜图' else 1)


def value(o):
    if o is None:
        return ''
    if isinstance(o, dict):
        return value(o.get('text', o.get('value', '')))
    if isinstance(o, list):
        return ''.join(value(x) for x in o)
    return str(o)


def col(rec, k):
    return value((rec or {}).get('fields', {}).get(k)).strip()


def col_raw(rec, k):
    """Preserve leading/trailing spaces and explicit newlines."""
    return value((rec or {}).get('fields', {}).get(k))


def ai_copy(rec):
    """Production AI copy comes only from the DS文案 field; empty means no answer yet."""
    return col(rec, 'DS文案')


def row_binding(cfg, table):
    info = read(PROFILE / 'production.json', {})
    if (cfg.get('provider') == '飞书字段' and cfg.get('cloud') and cfg.get('lark_cli') and
        info.get('base_token') == cfg.get('base') and info.get('task_table') == table and
        info.get('row_trigger_app') and info['row_trigger_app'] == cfg.get('app')):
        return info
    return {}


class Base:
    def __init__(self, c):
        self.c = c
        self.b = c['base']
        self.token = ''
        self.exp = 0
        self.ids = {}
        if not re.fullmatch('[a-zA-Z0-9_-]+', self.b):
            raise ValueError('多维表格标识格式有误')
        self.tables = '/bitable/v1/apps/' + self.b + '/tables'
        self.cli = FeishuCLI(c) if c.get('lark_cli') else None

    def call(self, path, method='GET', data=None, ctype='application/json; charset=utf-8', auth=True):
        if self.cli:
            return self.cli.request(path, method, data)
        headers = {'Content-Type': ctype}
        if auth:
            if time.time() > self.exp:
                password = os.getenv('FLOW_APP_SECRET') or secret(self.c.get('protected', ''), True)
                v = self.call('/auth/v3/tenant_access_token/internal', 'POST',
                              dict(app_id=self.c['app'], app_secret=password), auth=False)
                self.token = v['tenant_access_token']
                self.exp = time.time() + v.get('expire', 7200) - 180
            headers['Authorization'] = 'Bearer ' + self.token
        raw = data if isinstance(data, bytes) or data is None else json.dumps(data, ensure_ascii=False).encode()
        request = req.Request('https://open.feishu.cn/open-apis' + path, data=raw, method=method, headers=headers)
        try:
            with req.urlopen(request, timeout=30) as r:
                result = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                self.exp = 0
            try:
                result = json.loads(e.read())
            except Exception:
                raise RuntimeError('飞书 HTTP ' + str(e.code)) from None
            if not result.get('code'):
                raise RuntimeError('飞书 HTTP ' + str(e.code)) from None
        if result.get('code', 0) != 0:
            if result['code'] in (99991663, 99991668):
                self.exp = 0
            raise RuntimeError('飞书 ' + str(result['code']) + ' ' + str(result.get('msg', ''))[:240])
        return result.get('data', result)

    def pages(self, path, **args):
        args['page_size'] = 100
        while True:
            v = self.call(path + '?' + url.urlencode(args))
            yield from v.get('items') or []
            if not v.get('has_more'):
                break
            args['page_token'] = v['page_token']

    def init(self, create=False):
        self.fields = {}
        existing = {t['name']: t['table_id'] for t in self.pages(self.tables)}
        for name, names in NAMES.items():
            if not existing.get(name):
                if not create:
                    raise ValueError('未找到' + name + '，先初始化。')
                fields = [field(k) for k in (names + ' ' + EXTRA[name]).split()]
                res = self.call(self.tables, 'POST', dict(table=dict(name=name, default_view_name='全部', fields=fields)))
                existing[name] = res['table_id']
            self.ids[name] = existing[name]
            path = self.tables + '/' + self.ids[name] + '/fields'
            fields = {f['field_name'] for f in self.pages(path)}
            if create:
                for k in (names + ' ' + EXTRA[name]).split():
                    if k not in fields:
                        self.call(path, 'POST', field(k))
                        fields.add(k)
            self.fields[name] = fields
            missing = set(names.split()) - fields
            if missing:
                raise ValueError(name + ' 缺少字段 ' + '、'.join(sorted(missing)))
        if self.c.get('provider') == '飞书字段' and not create and 'DS文案' not in self.fields[TASK]:
            raise ValueError('请增加 DS文案 字段。')
        review = self.c.get('copy_review')
        if review and self.b == review.get('base') and self.ids[TASK]:
            want = review.get('task_table', review.get('table'))
            missing = [k for k in ('edit_table', 'snapshot_table') if not review.get(k)]
            if missing:
                raise ValueError('文案审核绑定缺少 ' + '、'.join(missing)
                                 + '（copy-review.json），请重新初始化文案审核表绑定。')
            checks = [self.ids[TASK] == want, self.c.get('app') == review.get('app'),
                      self.ids[EDIT] == review['edit_table'],
                      self.ids[SNAPSHOT] == review['snapshot_table']]
            if not all(checks):
                raise ValueError('文案审核表或申请人绑定发生变化，已暂停出片。')

    def photo(self, path):
        if self.cli:
            fields = dict(file_name=path.name, parent_type='bitable_image', parent_node=self.b,
                          size=str(path.stat().st_size))
            return self.cli.request('/drive/v1/medias/upload_all', 'POST', fields, file=path)['file_token']
        raw = path.read_bytes()
        bd = uuid.uuid4().hex
        items = [('file_name', 'shot.jpg'), ('parent_type', 'bitable_image'), ('parent_node', self.b), ('size', str(len(raw)))]
        body = b''.join((f'--{bd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode() for k, v in items)
        body += (f'--{bd}\r\nContent-Disposition: form-data; name="file"; filename="shot.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode() + raw + (f'\r\n--{bd}--\r\n').encode()
        return self.call('/drive/v1/medias/upload_all', 'POST', body, 'multipart/form-data; boundary=' + bd)['file_token']

    def path(self, n):
        return self.tables + '/' + self.ids[n] + '/records'

    def ensure(self, n, values, picture):
        key = NAMES[n].split()[0]
        name = values[key]
        path = self.path(n)
        matches = [r for r in self.pages(path, filter=f'CurrentValue.[{key}]="{name}"') if col(r, key) == name]
        if len(matches) > 1:
            raise ValueError(f'{name} 存在重复记录，请核实')
        if matches:
            return matches[0]['record_id']
        if self.c.get('preview') and picture and picture.is_file():
            values['分镜图'] = [dict(file_token=self.photo(picture))]
        token = str(uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, path + '/' + name).bytes, version=4))
        return self.call(path + '?client_token=' + token, 'POST', {'fields': values})['record']['record_id']

    def get(self, rid):
        return self.call(self.path(TASK) + '/' + rid)['record']

    def get_row(self, table, rid):
        return self.call(self.path(table) + '/' + rid)['record']

    def patch(self, rid, values):
        return self.call(self.path(TASK) + '/' + rid, 'PUT', dict(fields=values))

    def patch_row(self, table, rid, values):
        return self.call(self.path(table) + '/' + rid, 'PUT', dict(fields=values))

    def create_row(self, table, values):
        return self.call(self.path(table) + '/?client_token=' + str(uuid.uuid4()),
                         'POST', {'fields': values})['record']['record_id']

    def delete_row(self, table, rid):
        return self.call(self.path(table) + '/' + rid, 'DELETE')

    def find_rows(self, table, key_field, key_value):
        out = []
        for row in self.pages(self.path(table)):
            if col_raw(row, key_field) == key_value or col(row, key_field) == str(key_value).strip():
                out.append(row)
        return out

    def upsert_row(self, table, key_field, key_value, values):
        matches = self.find_rows(table, key_field, key_value)
        if len(matches) > 1:
            raise ValueError(f'{key_value} 存在重复记录，请核实')
        if matches:
            rid = matches[0]['record_id']
            diff = {k: v for k, v in values.items() if col_raw(matches[0], k) != value(v)}
            if diff:
                self.patch_row(table, rid, diff)
            return rid, False
        values = dict(values)
        values[key_field] = key_value
        return self.create_row(table, values), True

    def trigger_field(self):
        table = self.ids[TASK]
        info = row_binding(self.c, table)
        if not info:
            return None
        fields = {f['field_name']: f for f in self.pages(self.tables + '/' + table + '/fields')}
        field = fields.get('DS文案', {})
        # Live schema may report the bound AI field as 25 (AI) or 1 (Text); both
        # are valid as long as the field_id matches and it is not an extension
        # column such as "DS文案.输出结果".
        if (not info.get('ds_id') or
            field.get('field_id') != info.get('ds_id') or
            field.get('type') not in (1, 25) or
            field.get('is_extend')):
            raise ValueError('DS文案 字段有变化，请检查该字段是否仍为绑定的 AI 字段。')
        return info['ds_id']
