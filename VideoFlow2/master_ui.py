"""Manage references, approved recipes and per-job choices without running the worker."""
from pathlib import Path
import os,tkinter as tk,queue,threading
from tkinter import ttk,filedialog,messagebox
from core import Archive,settings,read,statkey,digest
import masters as m
from layout import TYPES
REPLICA='原片复刻'

class Studio:
    def __init__(self,root,arc):
        self.root=root
        self.arc=arc
        self.uid=None
        self.extracting=False
        root.title('VideoFlow   /   选片与模板')
        s=ttk.Style(root)
        s.theme_use('clam')
        s.configure('.',font=('Microsoft YaHei UI',10),background='#f3f6f7',foreground='#213849')
        s.configure('TButton',padding=(9,6),background='white')
        s.configure('Go.TButton',background='#115e59',foreground='white')
        s.map('Go.TButton',background=[('active','#184c47')])
        s.configure('Treeview',rowheight=34,background='white',fieldbackground='white')
        s.map('Treeview',background=[('selected','#d7eeea')],foreground=[('selected','#064c46')])
        b=ttk.Frame(root,padding=16)
        b.pack(fill='both',expand=True)
        b.columnconfigure(0,weight=1)
        b.rowconfigure(1,weight=1)
        top=ttk.Frame(b)
        top.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,12))
        def button(box,name,action,go=False):
            btn=ttk.Button(box,text=name,command=lambda:self.guard(action),style='Go.TButton' if go else 'TButton')
            btn.pack(side='left',padx=(0,6))
            return btn
        ttk.Label(top,text='参考片与模板',font=('Microsoft YaHei UI',15,'bold')).pack(side='left',padx=(0,22))
        button(top,'导入参考片',self.add,True)
        button(top,'刷新',self.reload)
        button(top,'打开原片',lambda:self.show('video'))
        button(top,'查看分镜',lambda:self.show('shot'))
        button(top,'任务文件夹',lambda:self.show('job'))
        button(top,'成片目录',lambda:self.show('out'))
        left=ttk.Frame(b)
        left.grid(row=1,column=0,sticky='nsew',padx=(0,14))
        fields=('片名','收藏状态','本次使用')
        self.tree=ttk.Treeview(left,columns=fields,show='headings',selectmode='browse',height=13)
        for key,w in zip(fields,(206,92,115)):
            self.tree.heading(key,text=key)
            self.tree.column(key,width=w,minwidth=60,stretch=(key=='片名'))
        scroll=ttk.Scrollbar(left,command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        self.tree.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.guard(self.select))
        right=ttk.Frame(b)
        right.grid(row=1,column=1,sticky='nsew')
        right.columnconfigure(1,weight=1)
        self.info=tk.StringVar()
        self.notice=tk.StringVar()
        self.kind=tk.StringVar(value=TYPES['list'])
        self.delay=tk.StringVar(value='0')
        self.master=tk.StringVar()
        self.use=tk.StringVar()
        self.choices={}
        def span(w,row,py=5):
            w.grid(row=row,column=0,columnspan=2,sticky='ew',pady=py)
            return w
        span(ttk.Label(right,textvariable=self.info,wraplength=457,foreground='#225f60'),0)
        span(ttk.Label(right,text='①  是否把这条参考片收入模板库',font=('Microsoft YaHei UI',11,'bold')),1)
        for i,(label,var) in enumerate([('绑定版式',self.kind),('最短秒数 / 页',self.delay),('剪映母版名',self.master)],2):
            ttk.Label(right,text=label).grid(row=i,column=0,sticky='w',padx=(0,8))
            widget=ttk.Combobox(right,state='readonly',values=[REPLICA,*TYPES.values()],textvariable=var) if i==2 else ttk.Entry(right,textvariable=var)
            widget.grid(row=i,column=1,sticky='ew',pady=4)
        tools=span(ttk.Frame(right),5)
        self.extract_btn=button(tools,'复刻原片…',self.extract,True)
        button(tools,'查看对照',self.compare)
        button(tools,'换稿试排…',self.try_copy)
        span(ttk.Label(right,text='设计备注或返工要求'),6,1)
        self.note=span(tk.Text(right,height=3,width=45,wrap='word',relief='flat',font=('Microsoft YaHei UI',10)),7)
        actions=span(ttk.Frame(right),8)
        for text,state in [('选作候选','候选'),('批准复用','可复用'),('退回返工','返工中'),('停用','停用')]:
            button(actions,text,lambda v=state:self.save(v),state=='可复用')
        span(ttk.Separator(right),9,10)
        span(ttk.Label(right,text='②  这次出片使用什么版式',font=('Microsoft YaHei UI',11,'bold')),10)
        self.combo=span(ttk.Combobox(right,state='readonly',textvariable=self.use),11)
        bottom=span(ttk.Frame(right),12)
        button(bottom,'应用到当前任务',self.assign,True)
        button(bottom,'查看版本记录',lambda:self.show('record'))
        span(ttk.Label(right,text='只收藏不会出片。应用后由监听程序处理，保留旧版。'),13)
        ttk.Label(b,textvariable=self.notice,wraplength=950,foreground='#16645e').grid(row=2,column=0,columnspan=2,sticky='w',pady=(12,0))
        self.reload()
        root.protocol('WM_DELETE_WINDOW',self.close)

    def close(self):
        if self.extracting:messagebox.showinfo('正在提取','请等本次提取完成再退出。')
        else:self.root.destroy()

    def guard(self,action):
        try:action()
        except Exception as exc:messagebox.showerror('操作未完成',str(exc),parent=self.root)

    def need(self):
        if not self.uid:raise ValueError('请先选择一条参考片。')
        return self.uid

    def reload(self):
        keep=self.uid
        self.tree.delete(*self.tree.get_children())
        self.choices={'跟随文案': '',**{'内置 · '+label:k for k,label in TYPES.items()}}
        for item in m.records(self.arc):
            if item['status']=='可复用':
                prefix='复刻 · ' if item['recipe'].get('replica') else ''
                self.choices[f"{prefix}{item['filename'][:18]} · v{item['rev']} · {item['id']}"]=item['id']
        self.combo.configure(values=list(self.choices))
        for (uid,) in self.arc.db.execute('select id from assets order by rowid desc'):
            if not m.ID.fullmatch(uid):continue
            _,data=m.source(self.arc,uid)
            item=m.get(self.arc,uid)
            selected=m.choice(self.arc.jobs/uid).get('pick','')
            self.tree.insert('',tk.END,iid=uid,values=(data['filename'],item.get('status','仅参考'),TYPES.get(selected,selected[-10:] or '跟随文案')))
        keys=self.tree.get_children()
        self.notice.set('本机素材库  '+str(self.arc.root))
        self.uid=None
        if keys:
            self.uid=keep if keep in keys else keys[0]
            self.tree.selection_set(self.uid)
            self.tree.see(self.uid)
            self.select()
        else:self.info.set('还没有素材。点击“导入参考片”选择下载完成的视频。')

    def select(self):
        sel=self.tree.selection()
        if not sel:return
        self.uid=uid=sel[0]
        item=m.get(self.arc,uid)
        job=self.arc.jobs/uid
        _,meta=m.source(self.arc,uid)
        rec=item.get('recipe',{})
        rec={**rec,**item.get('proposal',{})}
        kind=rec.get('kind') or read(job/'输入.json',{}).get('推荐结构')
        self.kind.set(REPLICA if rec.get('replica') and kind==item['recipe']['kind'] else TYPES.get(kind,TYPES['list']))
        self.delay.set(str(rec.get('seconds',0)))
        self.master.set(rec.get('master',''))
        self.note.delete('1.0',tk.END)
        self.note.insert('1.0',item.get('note',meta.get('note','')))
        current=m.choice(job)
        self.use.set(next((k for k,v in self.choices.items() if v==current.get('pick','')),'已暂停，请重新选择'))
        try:m.available(self.arc,current)
        except ValueError:self.use.set('版本已变化，请重新选择')
        status=read(job/'状态.json',{}).get('status','已归档')
        self.info.set(f"{uid}  ·  {status}\n"+(f"{item['id']}  ·  v{item['rev']}  ·  {item['status']}" if item else '仅作参考，未登记模板'))

    def add(self):
        paths=filedialog.askopenfilenames(title='选择已下载完成的视频',filetypes=[('视频','*.mp4 *.mov *.m4v *.webm')])
        if not paths:return
        if self.arc.cfg.get('cloud') and not messagebox.askokcancel('已开启飞书','监听程序运行时，导入的任务将按现有设置同步飞书。继续吗？'):return
        for name in paths:
            p=Path(name)
            if not p.is_file() or not p.stat().st_size or any(Path(name+x).exists() for x in ['.part','.crdownload','.tmp','.downloading']):
                raise ValueError('文件还未下载完成。')
            self.arc.archive(p,statkey(p))
            row=self.arc.db.execute('select id from assets where hash=?',(digest(p),)).fetchone()
            if not row:raise ValueError('文件仍在变化，请下载完成后再导入。')
            self.uid=row[0]
        self.reload()
        self.notice.set('已按内容去重归档。选作候选后才会登记到模板库。')

    def show(self,what):
        uid=self.need()
        d,meta=m.source(self.arc,uid)
        path={'video':d/meta['video'],'shot':self.arc.jobs/uid/'参考分镜.jpg','record':m.directory(self.arc,uid)/'记录.json',
              'job':self.arc.jobs/uid,'out':self.arc.root/'04_成片'/uid}[what]
        if what=='job':path.mkdir(exist_ok=True)
        if not path.exists():raise ValueError('暂无对应文件。分镜由监听程序识别视频时生成，也可直接查看原片。')
        os.startfile(str(path))

    def snapshot(self):
        import replica
        uid=self.need()
        recipe=m.get(self.arc,uid).get('recipe',{})
        if not recipe.get('replica'):raise ValueError('请先点击“复刻原片”。')
        return replica.package(m.directory(self.arc,uid),recipe['replica'])

    def compare(self):
        folder,_=self.snapshot()
        os.startfile(str(folder/'核对.html'))

    def try_copy(self):
        import replica,editor
        folder,_=self.snapshot()
        uid=self.need()
        name=filedialog.askopenfilename(title='选择替换文案 JSON，可先用填稿样例.json',initialdir=str(folder),
                                        filetypes=[('VideoFlow 文案','*.json')])
        if not name:return
        item=m.get(self.arc,uid)
        doc=m.apply(editor.parse(Path(name).read_text(encoding='utf-8-sig')),dict(recipe=item['recipe']))
        path=replica.preview(doc,folder,self.arc.jobs/uid/'复刻试排')
        os.startfile(str(path))
        self.notice.set('仅在本地试排。没有改写文案、批准母版或触发制作。')

    def extract(self):
        if self.extracting:return
        uid=self.need()
        home,meta=m.source(self.arc,uid)
        bank=m.directory(self.arc,uid)
        rev=m.get(self.arc,uid).get('rev',0)
        if not messagebox.askokcancel('复刻所选参考片',meta['filename']+
            '\n将保留非文字底图，包括照片、图案和标识。请确认有权复用，并检查去字效果。\n成功后登记为候选，原有批准版本将暂停新制作。旧成片保留。'):return
        feedback=self.note.get('1.0','end').strip()
        self.extracting=True
        self.extract_btn.configure(state='disabled')
        self.notice.set('正在本机分析切页和文字位置…')
        messages=queue.Queue()
        def work():
            try:
                import replica
                messages.put(replica.extract(home/meta['video'],bank,messages.put))
            except Exception as exc:messages.put(exc)
        def poll():
            try:
                event=messages.get_nowait()
            except queue.Empty:
                self.root.after(180,poll);return
            if isinstance(event,str):
                self.notice.set(event)
                self.root.after(100,poll);return
            self.extracting=False
            self.extract_btn.configure(state='normal')
            def finish():
                if isinstance(event,Exception):
                    self.notice.set('提取未完成，之前的母版保留。')
                    raise event
                key,spec=event
                m.save(self.arc,uid,'候选',spec['kind'],feedback,0,'',replica_key=key,expected_rev=rev)
                self.uid=uid
                self.reload()
                self.notice.set(f"已提取 {len(spec['pages'])} 页。先看中间的底图是否有残字，再换稿试排。满意后点“批准复用”。")
                os.startfile(str(bank/'复刻'/key/'核对.html'))
            self.guard(finish)
        threading.Thread(target=work,daemon=True).start()
        self.root.after(180,poll)

    def save(self,status):
        uid=self.need()
        if status=='停用':m.save(self.arc,uid,status)
        else:
            kind=self.kind.get()
            key=''
            if kind==REPLICA:
                folder,plan=self.snapshot()
                key,kind=folder.name,plan['kind']
                if status=='可复用' and plan['warnings'] and not messagebox.askokcancel('确认复用',
                    '\n'.join(plan['warnings'][:4])+'\n已核对底图和试排效果，继续批准吗？'):return
            m.save(self.arc,uid,status,kind,self.note.get('1.0','end').strip(),self.delay.get(),self.master.get(),replica_key=key)
        self.reload()
        self.notice.set('已记录。返工时可重新绑定版式、时长或已有母版，再批准复用。原片及已交付版本保持不变。')
        if status=='返工中':self.notice.set('已暂停套用。上方已按可识别要求预填版式和时长，确认后可批准。复杂设计要求保留在备注里。')

    def assign(self):
        uid=self.need()
        if self.use.get() not in self.choices:raise ValueError('请从下拉列表选择。')
        m.assign(self.arc,uid,self.choices[self.use.get()])
        self.reload()
        self.notice.set('选择已保存。运行 VideoFlow2 下的 start.cmd 即可处理。')

if __name__=='__main__':
    root=tk.Tk()
    try:
        arc=Archive(settings())
        Studio(root,arc)
        root.mainloop()
        arc.db.close()
    except Exception as exc:messagebox.showerror('无法打开素材库',str(exc))
