"""Local review UI. The user decides what to share with a desktop assistant."""
import os,sys,queue,threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import review,review_share

class Window:
    def __init__(self,root,initial=''):
        self.root=root
        root.title('VideoFlow  /  本地审查')
        root.configure(bg='#f4f6fa')
        style=ttk.Style(root)
        style.theme_use('clam')
        style.configure('.',font=('Microsoft YaHei UI',10),background='#f4f6fa',foreground='#1f344d')
        style.configure('TButton',padding=(10,6),background='white',bordercolor='#cbd4de')
        style.configure('Go.TButton',background='#115e59',foreground='white',padding=(18,8))
        style.map('Go.TButton',background=[('active','#0c4a46'),('disabled','#8899a6')])
        style.configure('TEntry',padding=6)
        style.configure('Note.TLabel',foreground='#536881',font=('Microsoft YaHei UI',9))
        self.body=b=ttk.Frame(root,padding=(24,16,24,16))
        b.pack(fill='both',expand=True)
        b.columnconfigure(1,weight=1)
        self.folder=None
        self.events=queue.Queue()
        self.busy=False
        self.actions=[]
        self.source=tk.StringVar(value=initial)
        self.script=tk.StringVar()
        self.status=tk.StringVar(value='选择要检查的文件，也可拖动一个文件到「开始审查.cmd」。')
        def span(widget,row,py=4):
            widget.grid(row=row,column=0,columnspan=3,sticky='ew',pady=py)
            return widget
        span(ttk.Label(b,text='文案与成片审查',font=('Microsoft YaHei UI',17,'bold')),0)
        span(ttk.Label(b,text='默认在本机处理。可以检查剪映精修后的导出文件，原片和草稿保持不变。',style='Note.TLabel'),1)
        for i,(desc,var,ext) in enumerate([('检查文件',self.source,review.SUPPORTED),('对照文案',self.script,{'.txt','.json'})],2):
            ttk.Label(b,text=desc).grid(row=i,column=0,sticky='w',padx=(0,14))
            ttk.Entry(b,textvariable=var,width=49).grid(row=i,column=1,sticky='ew',pady=4)
            ttk.Button(b,text='选择文件',command=lambda v=var,e=ext:self.pick(v,e)).grid(row=i,column=2,padx=(8,0))
        span(ttk.Label(b,text='图片、视频可附 TXT 或 VideoFlow JSON 对照。检查文案时只需选择第一个文件。',style='Note.TLabel'),4)
        for i,key,label in [(5,'proof','事实依据'),(6,'reference','参考原文')]:
            ttk.Label(b,text=label+'\n（可选）').grid(row=i,column=0,sticky='w')
            box=tk.Text(b,height=2,font=('Microsoft YaHei UI',10),wrap='word',relief='flat',padx=7,pady=4,undo=True)
            box.grid(row=i,column=1,columnspan=2,pady=4,sticky='nsew')
            b.rowconfigure(i,weight=1)
            setattr(self,key,box)
        ttk.Label(b,text='公开网页').grid(row=7,column=0,sticky='w')
        self.link=tk.Text(b,height=2,wrap='none',font=('Microsoft YaHei UI',9),relief='flat')
        self.link.grid(row=7,column=1,columnspan=2,sticky='ew',pady=4)
        span(ttk.Label(b,text='每行一条 HTTPS 链接，或填“查：公开关键词”交给 Bing 搜索政府和高校网站。留空离线。',style='Note.TLabel'),8)
        bar=span(ttk.Frame(b),9,8)
        def button(frame,title,cmd,primary=False,report=True):
            btn=ttk.Button(frame,text=title,command=cmd,style='Go.TButton' if primary else 'TButton')
            btn.pack(side='left',padx=(0,8))
            self.actions.append((btn,report))
            return btn
        button(bar,'开始审查',self.run,True,False)
        button(bar,'精修复审',self.recheck)
        button(bar,'打开报告',lambda:self.open(self.folder/review.REPORT))
        button(bar,'报告目录',lambda:self.open(self.folder))
        button(bar,'载入已有报告',self.previous,report=False)
        button(bar,'对话记录',self.history,report=False)
        self.progress=span(ttk.Progressbar(b,mode='indeterminate',length=200),10,2)
        span(ttk.Label(b,textvariable=self.status,wraplength=610),11,7)
        span(ttk.Separator(b),12,6)
        span(ttk.Label(b,text='外部复核（可选）',font=('Microsoft YaHei UI',11,'bold')),13)
        span(ttk.Label(b,text='直审会先预览，确认后可能扣费。选择手动复核可复制提示词，自行粘贴发送。',style='Note.TLabel'),14)
        ext=span(ttk.Frame(b),15)
        button(ext,'DeepSeek 直审…',self.direct)
        button(ext,'DeepSeek 手动',lambda:self.handoff('deepseek'))
        button(ext,'导入剪贴板回答',self.import_reply)
        self.refresh()
        root.protocol('WM_DELETE_WINDOW',self.close)

    def close(self):
        if self.busy:messagebox.showinfo('正在审查','请等待当前审查结束。')
        else:self.root.destroy()

    def refresh(self):
        for btn,report in self.actions:
            btn.configure(state='disabled' if self.busy or (report and not self.folder) else 'normal')

    def pick(self,var,extensions):
        value=filedialog.askopenfilename(filetypes=[('支持的文件',' '.join('*'+x for x in sorted(extensions)))])
        if value:var.set(value)

    def open(self,p):
        try:os.startfile(str(p))
        except OSError as exc:messagebox.showerror('无法打开',str(exc))

    def history(self):
        import conversations
        try:self.open(conversations.refresh())
        except OSError as exc:messagebox.showerror('无法打开对话记录',str(exc))

    def previous(self):
        p=filedialog.askopenfilename(title='选择报告中的审查结果.json',initialdir=str(review.HOME.parent),filetypes=[('审查结果','*.json')])
        if p:
            try:
                folder=Path(p).parent
                if Path(p).name!=review.DATA:raise ValueError('请选择审查结果.json。')
                self.display(folder)
            except Exception as exc:messagebox.showerror('载入失败',str(exc))

    def display(self,folder):
        r=review_share.load(folder)
        self.folder=folder
        self.status.set(r['filename'][:46]+'  ·  '+review.summary(r).splitlines()[0]+'\n报告编号 '+r['id'])
        self.refresh()

    def run(self):
        source=self.source.get().strip().strip('"')
        if not source or not Path(source).is_file():
            messagebox.showerror('缺少文件','请选择一个存在的文件。')
            return
        script=self.script.get().strip().strip('"') or None
        url=self.link.get('1.0','end').strip()
        proof=self.proof.get('1.0','end').strip()
        ref=self.reference.get('1.0','end').strip()
        self.folder=None
        self.start_job('正在检查 '+Path(source).name[:46]+'，视频识别需要一些时间…',
                       lambda:review.standalone(source,script=script,proof=proof,reference=ref,url=url))

    def recheck(self):
        from review_revision import recheck
        old=self.folder
        if not old or self.busy:return
        video=filedialog.askopenfilename(title='选择精修后导出的新视频',filetypes=[('成片',' '.join('*'+x for x in review.VIDEO))])
        if not video:return
        script=None
        if messagebox.askyesno('精修复审','是否另选精修后的最新版文案？\n选“否”只检查新视频。不会把旧版文案或样式作为标准。\n本次沿用旧报告的依据与参考文字，不重新联网。'):
            script=filedialog.askopenfilename(title='仅选择最新文案',filetypes=[('文案','*.json *.txt')])
            if not script:return
        self.source.set(video)
        self.script.set(script or '')
        self.start_job('正在复审精修成片，将保留两份独立报告…',lambda:recheck(video,old,script=script))

    def start_job(self,description,action):
        if self.busy:return
        self.busy=True
        self.refresh()
        self.progress.start(15)
        self.status.set(description)
        def worker():
            try:self.events.put(action())
            except Exception as exc:self.events.put(exc)
        threading.Thread(target=worker,daemon=True).start()
        self.root.after(180,self.poll)

    def poll(self):
        try:result=self.events.get_nowait()
        except queue.Empty:
            self.root.after(180,self.poll)
            return
        self.busy=False
        self.progress.stop()
        self.refresh()
        try:
            if isinstance(result,Exception):raise result
            self.display(result)
            self.open(result/review.REPORT)
        except Exception as exc:
            text='外部复核未完成，仍可查看本地报告。' if self.folder else '审查未完成。'
            self.status.set(text)
            messagebox.showerror(text,str(exc))

    def preview(self,prompt,filename):
        dialog=tk.Toplevel(self.root)
        dialog.title('预览发送内容 · DeepSeek Harness')
        dialog.transient(self.root)
        body=ttk.Frame(dialog,padding=18)
        body.pack(fill='both',expand=True)
        ttk.Label(body,text='仅发送下面的文字',font=('Microsoft YaHei UI',13,'bold')).pack(anchor='w')
        ttk.Label(body,text=filename[:65]+'  ·  deepseek-flash',style='Note.TLabel').pack(anchor='w',pady=4)
        box=scrolledtext.ScrolledText(body,width=70,height=15,wrap='word',relief='flat',
                                     font=('Microsoft YaHei UI',10),padx=10,pady=10)
        box.insert('1.0',prompt)
        box.configure(state='disabled')
        box.pack(fill='both',expand=True,pady=6)
        note='使用本机 DeepSeek 账号，可能扣除余额。仅提交一次，无自动重试。\n会话将保存在 Harness 中，本机对话记录也会保留提问和回答。'
        ttk.Label(body,text=note).pack(anchor='w',pady=6)
        bar=ttk.Frame(body)
        bar.pack(fill='x')
        approved=False
        def yes():
            nonlocal approved
            approved=True
            dialog.destroy()
        ttk.Button(bar,text='确认发送一次',style='Go.TButton',command=yes).pack(side='right')
        cancel=ttk.Button(bar,text='取消',command=dialog.destroy)
        cancel.pack(side='right',padx=8)
        dialog.bind('<Escape>',lambda e:dialog.destroy())
        cancel.focus_set()
        dialog.grab_set()
        self.root.wait_window(dialog)
        return approved

    def direct(self):
        if self.busy or not self.folder:return
        folder=self.folder
        try:
            from review_dsh import executable
            executable()
            prompt,_,_=review_share.export(folder,'deepseek')
            if not self.preview(prompt,review_share.load(folder)['filename']):return
            self.start_job('正在等待 DeepSeek 复核这份报告的文字…',
                           lambda:review_share.harness(folder,prompt,confirmed=True))
        except Exception as exc:messagebox.showerror('无法准备 DeepSeek 复核',str(exc))

    def handoff(self,provider):
        try:
            prompt,path,target=review_share.export(self.folder,provider)
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.status.set('已复制提示词。请粘贴到 '+review_share.NAMES[provider]+(' 并附上 '+path.name if path else '')+'，确认后自行发送。复制完整回答，再点「导入剪贴板回答」。')
            self.open(target)
        except Exception as exc:messagebox.showerror('准备复核失败',str(exc))

    def import_reply(self):
        try:
            review_share.merge(self.folder,self.root.clipboard_get(),manual=True)
            self.display(self.folder)
            self.open(self.folder/review.REPORT)
        except tk.TclError:messagebox.showerror('导入失败','请先复制完整的文字回答。')
        except Exception as exc:messagebox.showerror('导入失败',str(exc))

if __name__=='__main__':
    root=tk.Tk()
    Window(root,sys.argv[1] if len(sys.argv)>1 else '')
    root.mainloop()
