import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from core import settings, CONFIG, Path, put, secret, Archive
from feishu import Base
from feishu_cli import FeishuCLI
import os, re

c = settings()
app = tk.Tk()
app.title('VideoFlow 2  /  设置')
app.minsize(760, 820)
app.option_add('*Font', ('Microsoft YaHei UI', 10))
p = ttk.Frame(app, padding=22)
p.pack(expand=True, fill='both')
p.columnconfigure(1, weight=1)
v = {}
row = 0


def section(text):
    global row
    ttk.Label(p, text=text, font=('Microsoft YaHei UI', 14, 'bold')).grid(
        row=row, column=0, columnspan=3, sticky='w', pady=8)
    row += 1


def entry(i, k, name, path=False, file_pick=False):
    global row
    v[k] = tk.StringVar(value=c.get(k, ''))
    ttk.Label(p, text=name).grid(row=row, column=0, sticky='w', padx=(0, 15), pady=5)
    state = 'readonly' if k == 'app' and c.get('lark_cli') else 'normal'
    ttk.Entry(p, textvariable=v[k], show='*' if k == 'password' else '', width=52, state=state).grid(
        row=row, column=1, sticky='ew')
    if path or file_pick:
        def pick():
            d = (filedialog.askopenfilename(title=name) if file_pick
                 else filedialog.askdirectory(title=name))
            if d:
                v[k].set(os.path.normpath(d) if not file_pick else d)
        ttk.Button(p, text='选择', command=pick).grid(row=row, column=2, padx=6)
    row += 1


section('01     电脑目录')
entry(row, 'inbox', '下载到这里', True)
entry(row, 'root', '本地素材库', True)
entry(row, 'drafts', '剪映草稿根目录（换字副本输出，必填）', True)

section('02     原稿接入（本地原片重建 / 真实工程包 / 结构化场景 / 供应商接口）')
conv = c.get('conversion') if isinstance(c.get('conversion'), dict) else {}
v['conv_mode'] = tk.StringVar(value=conv.get('mode', '自动'))
ttk.Label(p, text='接入方式').grid(row=row, column=0, sticky='w', padx=(0, 15), pady=5)
ttk.Combobox(p, textvariable=v['conv_mode'], state='readonly',
             values=('自动', '本地原片', '本地工程包', '结构化数据', '供应商接口')).grid(row=row, column=1, sticky='ew')
row += 1
conv_keys = {}
for k, label, is_file in [
    ('package_dir', '本地工程包目录（仅读取其下任务号子目录）', False),
    ('scene_path', '结构化 scene.json 或所在目录（仅读取任务本地文件）', True),
    ('media_root', '结构化场景授权素材目录（可空）', False),
    ('vsr_root', 'VSR 去字幕源码目录（可选；空则本地 OpenCV 补底）', False),
    ('inpaint_engine', '去字引擎 auto/vsr/local（可空=auto）', False),
]:
    conv_keys[k] = tk.StringVar(value=conv.get(k, ''))
    ttk.Label(p, text=label).grid(row=row, column=0, sticky='w', padx=(0, 15), pady=4)
    ttk.Entry(p, textvariable=conv_keys[k], width=52).grid(row=row, column=1, sticky='ew')
    def make_pick(var, filename_only=is_file):
        def pick():
            d = (filedialog.askopenfilename(title=label) if filename_only
                 else filedialog.askdirectory(title=label))
            if d:
                var.set(d)
        return pick
    ttk.Button(p, text='选择', command=make_pick(conv_keys[k])).grid(row=row, column=2, padx=6)
    row += 1
for k, label in [
    ('submit_url', '供应商提交接口（仅填写已验证 HTTPS 地址，不内置端点）'),
    ('status_url', '供应商状态接口（可用 {task_id}）'),
    ('package_url', '供应商工程包下载接口（可空，由状态响应返回）'),
    ('api_key', '供应商 API 密钥（可空）'),
]:
    conv_keys[k] = tk.StringVar(value=conv.get(k, ''))
    ttk.Label(p, text=label).grid(row=row, column=0, sticky='w', padx=(0, 15), pady=4)
    ttk.Entry(p, textvariable=conv_keys[k], width=52).grid(row=row, column=1, sticky='ew')
    row += 1
v['auto_save_master'] = tk.BooleanVar(value=bool(c.get('auto_save_master', False)))
ttk.Checkbutton(p, text='原稿通过验证后自动保存为母版（跳过询问；仍可停用）',
                variable=v['auto_save_master']).grid(row=row, column=0, columnspan=3, sticky='w', pady=3)
row += 1

section('03     飞书连接')
entry(row, 'app', 'App ID')
if c.get('lark_cli'):
    ttk.Label(p, text='认证方式').grid(row=row, column=0, sticky='w', pady=5)
    ttk.Label(p, text='本机飞书 CLI · 机器人身份，已绑定上方应用').grid(row=row, column=1, sticky='w')
    def check_cli():
        try:
            name, scopes = FeishuCLI(c).verify()
            details = '多维表格应用权限：' + '、'.join(scopes) if scopes else '未检测到多维表格应用权限。'
            messagebox.showinfo('飞书连接', name + '\n机器人认证成功。\n' + details + '\n本次检查没有读写表格。')
        except Exception as e:
            messagebox.showerror('检查失败', str(e))
    ttk.Button(p, text='检查连接', command=check_cli).grid(row=row, column=2, padx=6)
    row += 1
else:
    entry(row, 'password', 'App Secret')
entry(row, 'base', '多维表格网址')
hint = '支持独立多维表格的 /base/ 链接或 app_token。未启用同步时可留空。'
ttk.Label(p, text=hint).grid(row=row, column=0, columnspan=3, sticky='w')
row += 1
for k, label in [
    ('cloud', '启用飞书看板同步（只写任务状态与文字位，不上传原视频）'),
    ('preview', '同时上传参考分镜图到飞书（如存在）'),
]:
    v[k] = tk.BooleanVar(value=c.get(k, False))
    ttk.Checkbutton(p, text=label, variable=v[k]).grid(row=row, column=0, columnspan=3, sticky='w', pady=3)
    row += 1
v['provider'] = tk.StringVar(value=c.get('provider', '本地文案'))
ttk.Label(p, text='文案来源').grid(row=row, column=0, sticky='w')
ttk.Combobox(p, textvariable=v['provider'], state='readonly',
             values=('本地文案', '飞书字段', '直连DeepSeek')).grid(row=row, column=1, sticky='ew')
row += 1
ttk.Label(p, text='直连会把文字位原稿、依据和要求发给 DeepSeek 并计费；不提供模板选择。',
          foreground='#985A25').grid(row=row, column=0, columnspan=3, sticky='w')
row += 1


def save(init=False):
    try:
        existing = dict(c)
        d = {k: (s.get().strip() if isinstance(s, tk.StringVar) else s.get()) for k, s in v.items()}
        pw = d.pop('password', '')
        mode = d.pop('conv_mode')
        conversion = dict(conv) if isinstance(conv, dict) else {}
        conversion['mode'] = mode
        for k, var in conv_keys.items():
            conversion[k] = var.get().strip()
        d['conversion'] = conversion
        d['auto_save_master'] = bool(d.get('auto_save_master'))
        if c.get('lark_cli'):
            d['lark_cli'] = c['lark_cli']
        # Preserve keys not shown in this UI (e.g. settle, legacy protected fields).
        merged = dict(existing)
        merged.update(d)
        for k in ['inbox', 'root']:
            if not Path(merged[k]).is_absolute():
                raise ValueError('请选择完整的文件夹路径')
        m = re.search(r'/base/([A-Za-z0-9_-]+)', merged.get('base', ''))
        if m:
            merged['base'] = m[1]
        if pw:
            merged['protected'] = secret(pw)
        if merged.get('cloud') or init:
            if not merged.get('app') or not (merged.get('lark_cli') or merged.get('protected')) or not re.fullmatch('[a-zA-Z0-9_-]+', merged.get('base', '')):
                raise ValueError('请填写飞书应用信息和独立多维表格网址。')
        if merged.get('drafts') and not Path(merged['drafts']).is_dir():
            raise ValueError('请选择剪映设置中现有的草稿根目录。')
        if merged.get('provider') == '飞书字段' and not init and not merged.get('cloud'):
            raise ValueError('飞书字段需要同时启用看板。')
        if merged.get('provider') == '直连DeepSeek' and not os.getenv('DEEPSEEK_API_KEY'):
            raise ValueError('直连模式需要本机环境变量 DEEPSEEK_API_KEY。')
        arc = Archive(merged)
        arc.db.close()
        if init:
            if not messagebox.askyesno('初始化', '将向指定多维表格补齐缺少的表和字段，保留已有记录与自定义列。继续吗？'):
                return
            Base(merged).init(True)
        put(CONFIG, merged)
        c.update(merged)
        if 'password' in v:
            v['password'].set('')
        messagebox.showinfo('完成', '已初始化。飞书字段模式需配置一个 DS文案 字段。' if init else '设置已保存。请启动或重启监听，设置才会生效。')
    except Exception as e:
        messagebox.showerror('设置未完成', str(e))


bar = ttk.Frame(p)
bar.grid(row=row, column=0, columnspan=3, sticky='w', pady=16)
row += 1
for label, cmd in [('保存设置', save), ('初始化飞书表', lambda: save(True)),
                   ('查看 AI 字段说明', lambda: os.startfile(str(Path(__file__).with_name('AI字段.txt'))))]:
    ttk.Button(bar, text=label, command=cmd).pack(side='left', padx=5)
ttk.Label(p, text='先接入真实工程包/结构化 scene.json；未配置时任务停在待转换并保留原片。\n审批通过后仅在剪映副本中修改文字，不生成模板兜底或压字替代。').grid(
    row=row, column=0, columnspan=3, sticky='w')
app.mainloop()
