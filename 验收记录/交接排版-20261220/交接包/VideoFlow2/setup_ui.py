import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from core import settings,CONFIG,Path,put,secret,Archive
from feishu import Base
from feishu_cli import FeishuCLI
import os,re,sys
c=settings()
app=tk.Tk();app.title('VideoFlow 2  /  设置');app.minsize(735,635)
app.option_add('*Font',('Microsoft YaHei UI',10))
p=ttk.Frame(app,padding=22);p.pack(expand=True,fill='both');p.columnconfigure(1,weight=1)
ttk.Label(p,text='01     电脑目录',font=('Microsoft YaHei UI',14,'bold')).grid(row=0,column=0,columnspan=3,sticky='w',pady=6)
v={}
def entry(i,k,name,path=False):
    v[k]=tk.StringVar(value=c.get(k,''))
    ttk.Label(p,text=name).grid(row=i,column=0,sticky='w',padx=(0,15),pady=6)
    state='readonly' if k=='app' and c.get('lark_cli') else 'normal'
    ttk.Entry(p,textvariable=v[k],show='*' if k=='password' else '',width=49,state=state).grid(row=i,column=1,sticky='ew')
    def pick():
        d=filedialog.askdirectory(title=name)
        if d:v[k].set(os.path.normpath(d))
    if path:ttk.Button(p,text='选择',command=pick).grid(row=i,column=2,padx=6)
entry(1,'inbox','下载到这里',True);entry(2,'root','本地素材库',True);entry(3,'drafts','草稿根目录（可选）',True)
ttk.Label(p,text='02     飞书连接',font=('Microsoft YaHei UI',14,'bold')).grid(row=4,column=0,columnspan=3,sticky='w',pady=8)
entry(5,'app','App ID')
def check_cli():
    try:
        name,scopes=FeishuCLI(c).verify()
        details='多维表格应用权限：'+'、'.join(scopes) if scopes else '未检测到多维表格应用权限。'
        messagebox.showinfo('飞书连接',name+'\n机器人认证成功。\n'+details+'\n本次检查没有读写表格。')
    except Exception as e:messagebox.showerror('检查失败',str(e))
if c.get('lark_cli'):
    ttk.Label(p,text='认证方式').grid(row=6,column=0,sticky='w',pady=6)
    ttk.Label(p,text='本机飞书 CLI · 机器人身份，已绑定上方应用').grid(row=6,column=1,sticky='w')
    ttk.Button(p,text='检查连接',command=check_cli).grid(row=6,column=2,padx=6)
else:
    entry(6,'password','App Secret')
entry(7,'base','多维表格网址')
hint='支持独立多维表格的 /base/ 链接或 app_token。'
hint+='未启用同步时可留空。' if c.get('lark_cli') else '已保存的密钥留空即可沿用。'
ttk.Label(p,text=hint).grid(row=8,column=0,columnspan=3,sticky='w')
for i,k,label in [(9,'cloud','启用飞书看板同步（会把提取文字、来源、草稿路径等写入指定表）'),(10,'preview','同时上传参考分镜图到飞书（不上传原视频）')]:
    v[k]=tk.BooleanVar(value=c.get(k,False))
    ttk.Checkbutton(p,text=label,variable=v[k]).grid(row=i,column=0,columnspan=3,sticky='w',pady=3)
v['provider']=tk.StringVar(value=c.get('provider','本地文案'))
ttk.Label(p,text='文案来源').grid(row=11,column=0,sticky='w')
ttk.Combobox(p,textvariable=v['provider'],state='readonly',values=('本地文案','飞书字段','直连DeepSeek')).grid(row=11,column=1,sticky='ew')
ttk.Label(p,text='直连会把原文、依据和要求发给 DeepSeek 并计费，默认关闭。',foreground='#985A25').grid(row=12,column=0,columnspan=3,sticky='w')
def save(init=False):
    try:
        d={k:(s.get().strip() if isinstance(s,tk.StringVar) else s.get()) for k,s in v.items()}
        pw=d.pop('password','')
        if c.get('lark_cli'):d['lark_cli']=c['lark_cli']
        for k in ['inbox','root']:
            if not Path(d[k]).is_absolute():raise ValueError('请选择完整的文件夹路径')
        m=re.search(r'/base/([A-Za-z0-9_-]+)',d['base'])
        if m:d['base']=m[1]
        if pw:d['protected']=secret(pw)
        elif c.get('protected'):d['protected']=c['protected']
        if d['cloud'] or init:
            if not d['app'] or not (d.get('lark_cli') or d.get('protected')) or not re.fullmatch('[a-zA-Z0-9_-]+',d['base']):raise ValueError('请填写飞书应用信息和独立多维表格网址。')
        if d['drafts'] and not Path(d['drafts']).is_dir():raise ValueError('请选择剪映设置中现有的草稿根目录。')
        if d['provider']=='飞书字段' and not init and not d['cloud']:raise ValueError('飞书字段需要同时启用看板。')
        if d['provider']=='直连DeepSeek' and not os.getenv('DEEPSEEK_API_KEY'):raise ValueError('直连模式需要本机环境变量 DEEPSEEK_API_KEY。')
        arc=Archive(d);arc.db.close()
        if init:
            if not messagebox.askyesno('初始化','将向指定多维表格补齐缺少的表和字段，保留已有记录与自定义列。继续吗？'):return
            Base(d).init(True)
        put(CONFIG,d);c.update(d)
        if 'password' in v:v['password'].set('')
        messagebox.showinfo('完成','已初始化。飞书字段模式需配置一个 DS文案 字段。' if init else '设置已保存。请启动或重启监听，设置才会生效。')
    except Exception as e:messagebox.showerror('设置未完成',str(e))
bar=ttk.Frame(p);bar.grid(row=13,column=0,columnspan=3,sticky='w',pady=16)
for label,cmd in [('保存设置',save),('初始化飞书表',lambda:save(True)),('查看 AI 字段说明',lambda:os.startfile(str(Path(__file__).with_name('AI字段.txt'))))]:
    ttk.Button(bar,text=label,command=cmd).pack(side='left',padx=5)
ttk.Label(p,text='首次可仅保存两个本地目录。监听窗口需保持运行，关闭后停止。\\n先出 MP4，剪映可选，停在待人工审查，不会自动发布。'.replace('\\n','\n')).grid(row=14,column=0,columnspan=3,sticky='w')
app.mainloop()
