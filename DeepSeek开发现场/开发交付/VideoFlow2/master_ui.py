"""Manage archived sources, verified master catalog and per-job explicit choice.

No fixed layout/template selection and no manual "replicate" extraction button.
The former replicate button now opens conversion/diagnostic records; only a
verified original project (原稿.json with structural/assets/text_layers checks)
can be frozen into the master catalog.
"""
from pathlib import Path
import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from core import Archive, settings, read, statkey, digest, put
import masters as m


class Studio:
    def __init__(self, root, arc):
        self.root = root
        self.arc = arc
        self.uid = None
        root.title('VideoFlow   /   原稿与母版')
        s = ttk.Style(root)
        s.theme_use('clam')
        s.configure('.', font=('Microsoft YaHei UI', 10), background='#f3f6f7', foreground='#213849')
        s.configure('TButton', padding=(9, 6), background='white')
        s.configure('Go.TButton', background='#115e59', foreground='white')
        s.configure('Treeview', rowheight=34, background='white', fieldbackground='white')
        b = ttk.Frame(root, padding=16)
        b.pack(fill='both', expand=True)
        b.columnconfigure(0, weight=1)
        b.rowconfigure(1, weight=1)
        top = ttk.Frame(b)
        top.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 12))

        def button(box, name, action, go=False):
            btn = ttk.Button(box, text=name, command=lambda: self.guard(action),
                             style='Go.TButton' if go else 'TButton')
            btn.pack(side='left', padx=(0, 6))
            return btn
        ttk.Label(top, text='原稿与母版', font=('Microsoft YaHei UI', 15, 'bold')).pack(side='left', padx=(0, 22))
        button(top, '导入参考片', self.add, True)
        button(top, '刷新', self.reload)
        button(top, '打开原片', lambda: self.show('video'))
        button(top, '任务文件夹', lambda: self.show('job'))
        button(top, '成片目录', lambda: self.show('out'))
        left = ttk.Frame(b)
        left.grid(row=1, column=0, sticky='nsew', padx=(0, 14))
        fields = ('片名', '原稿状态', '本次母版')
        self.tree = ttk.Treeview(left, columns=fields, show='headings', selectmode='browse', height=14)
        for key, w in zip(fields, (206, 120, 115)):
            self.tree.heading(key, text=key)
            self.tree.column(key, width=w, minwidth=60, stretch=(key == '片名'))
        scroll = ttk.Scrollbar(left, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.guard(self.select))
        right = ttk.Frame(b)
        right.grid(row=1, column=1, sticky='nsew')
        right.columnconfigure(1, weight=1)
        self.info = tk.StringVar()
        self.notice = tk.StringVar()
        self.use_master = tk.StringVar(value='不使用母版（仅用本条原稿）')
        self.master_choice = tk.StringVar()
        ttk.Label(right, textvariable=self.info, wraplength=457, foreground='#225f60').grid(
            row=0, column=0, columnspan=2, sticky='ew', pady=5)
        ttk.Label(right, text='①  原稿诊断与母版入库', font=('Microsoft YaHei UI', 11, 'bold')).grid(
            row=1, column=0, columnspan=2, sticky='ew', pady=5)
        tools = ttk.Frame(right)
        tools.grid(row=2, column=0, columnspan=2, sticky='ew', pady=5)
        button(tools, '查看诊断', self.diagnostics, True)
        button(tools, '冻结为母版', self.freeze, True)
        button(tools, '查看版本记录', self.show_record)
        ttk.Label(right, text='入库只接受已校验的原文工程；保存为母版/不保存也可在飞书决定。',
                  wraplength=457, foreground='#7a4a18').grid(row=3, column=0, columnspan=2, sticky='ew', pady=4)
        ttk.Separator(right).grid(row=4, column=0, columnspan=2, sticky='ew', pady=10)
        ttk.Label(right, text='②  指定母版复用（明确选择，不做相似度匹配）',
                  font=('Microsoft YaHei UI', 11, 'bold')).grid(row=5, column=0, columnspan=2, sticky='ew', pady=5)
        self.combo = ttk.Combobox(right, state='readonly', textvariable=self.use_master)
        self.combo.grid(row=6, column=0, columnspan=2, sticky='ew', pady=5)
        actions = ttk.Frame(right)
        actions.grid(row=7, column=0, columnspan=2, sticky='ew', pady=5)
        button(actions, '应用到当前任务', self.assign, True)
        button(actions, '停用所选母版', self.disable)
        button(actions, '启用所选母版', self.enable)
        ttk.Label(right, text='停用后阻止新写入；旧成片与旧审批保留原修订。',
                  wraplength=457, foreground='#555').grid(row=8, column=0, columnspan=2, sticky='ew')
        ttk.Label(b, textvariable=self.notice, wraplength=950, foreground='#16645e').grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(12, 0))
        self.reload()
        root.protocol('WM_DELETE_WINDOW', self.close)

    def close(self):
        self.root.destroy()

    def guard(self, action):
        try:
            action()
        except Exception as exc:
            messagebox.showerror('操作未完成', str(exc), parent=self.root)

    def need(self):
        if not self.uid:
            raise ValueError('请先选择一条原稿记录。')
        return self.uid

    def _states(self, uid):
        job = self.arc.jobs / uid
        conv = read(job / '转换状态.json', {})
        source = read(job / '原稿.json', {})
        st = read(job / '状态.json', {})
        if source:
            ver = source.get('verification') or {}
            label = '原稿已校验' if ver.get('structural') and ver.get('assets') and ver.get('text_layers') else '原稿待核验'
        elif conv.get('status') == 'PENDING':
            label = '待转换(' + str(conv.get('code', '')) + ')'
        else:
            label = st.get('status', '已归档')
        return job, conv, source, st, label

    def reload(self):
        keep = self.uid
        self.tree.delete(*self.tree.get_children())
        masters_list = m.records(self.arc)
        self.master_map = {'不使用母版（仅用本条原稿）': ''}
        for item in masters_list:
            tag = f"M{int(item['number']):03d} · rev{item['rev']} · {'停用' if not item['enabled'] else '可用'}"
            self.master_map[tag] = f"{item['number']}:{item['rev']}"
        self.combo.configure(values=list(self.master_map))
        for (uid,) in self.arc.db.execute('select id from assets order by rowid desc'):
            if not m.ID.fullmatch(uid):
                continue
            try:
                _, meta = self.source_meta(uid)
                job, conv, source, st, label = self._states(uid)
                chosen = m.choice(job).get('selector', '')
                self.tree.insert('', tk.END, iid=uid,
                                 values=(meta.get('filename', uid), label, chosen or '跟随原稿'))
            except Exception:
                continue
        keys = self.tree.get_children()
        self.notice.set('本机素材库  ' + str(self.arc.root) + '；母版库编号由 SQLite 事务分配。')
        self.uid = None
        if keys:
            self.uid = keep if keep in keys else keys[0]
            self.tree.selection_set(self.uid)
            self.tree.see(self.uid)
            self.select()
        else:
            self.info.set('还没有素材。点击“导入参考片”选择下载完成的视频。')

    def source_meta(self, uid):
        row = self.arc.db.execute('select rel from assets where id=?', (uid,)).fetchone()
        if not row:
            raise ValueError('请先归档参考片。')
        folder = (self.arc.root / row[0]).resolve()
        if not folder.is_relative_to(self.arc.refs) or folder.name != uid:
            raise ValueError('参考片位置无效。')
        return folder, read(folder / 'record.json', {})

    def select(self):
        sel = self.tree.selection()
        if not sel:
            return
        self.uid = uid = sel[0]
        job, conv, source, st, label = self._states(uid)
        ver = source.get('verification') or {}
        text = f"{uid}  ·  {st.get('status', '已归档')}\n{label}"
        if source:
            text += f"  ·  {source.get('source_id', '')} rev{source.get('rev', '')}"
            text += f"\n剪映实机打开：{ver.get('jianying_open', 'UNVERIFIED')}；几何标定：{ver.get('geometry')}"
        if conv.get('status') == 'PENDING':
            text += f"\n{conv.get('code')}: {conv.get('message', '')[:120]}"
        self.info.set(text)
        chosen = m.choice(job).get('selector', '')
        chosen_no = chosen.lstrip('M').lstrip('0') if chosen else ''
        self.use_master.set(next((k for k, v in self.master_map.items()
                                  if (v and chosen_no and v.split(':')[0] == chosen_no)
                                  or (not v and not chosen)), '不使用母版（仅用本条原稿）'))
        self.master_choice.set('')

    def add(self):
        paths = filedialog.askopenfilenames(title='选择已下载完成的视频',
                                            filetypes=[('视频', '*.mp4 *.mov *.m4v *.webm')])
        if not paths:
            return
        if self.arc.cfg.get('cloud') and not messagebox.askokcancel(
                '已开启飞书', '监听程序运行时，导入的任务将按现有设置同步飞书。继续吗？'):
            return
        for name in paths:
            p = Path(name)
            if not p.is_file() or not p.stat().st_size or any(
                    Path(name + x).exists() for x in ('.partial', '.part', '.crdownload', '.tmp', '.downloading')):
                raise ValueError('文件还未下载完成。')
            self.arc.archive(p, statkey(p))
            row = self.arc.db.execute('select id from assets where hash=?', (digest(p),)).fetchone()
            if not row:
                raise ValueError('文件仍在变化，请下载完成后再导入。')
            self.uid = row[0]
        self.reload()
        self.notice.set('已按内容去重归档。原稿接入与验证状态见“查看诊断”。')

    def show(self, what):
        uid = self.need()
        folder, meta = self.source_meta(uid)
        path = {'video': folder / meta.get('video', '原片.mp4'),
                'job': self.arc.jobs / uid,
                'out': self.arc.root / '04_成片' / uid}[what]
        if what == 'job':
            path.mkdir(exist_ok=True)
        if not path.exists():
            raise ValueError('暂无对应文件。')
        os.startfile(str(path))

    def diagnostics(self):
        uid = self.need()
        job, conv, source, st, label = self._states(uid)
        job.mkdir(parents=True, exist_ok=True)
        path = job / '转换诊断.txt'
        lines = [f'任务 {uid}', f'状态 {label}', f'当前进度 {st.get("status", "")}']
        if conv:
            lines.append('转换状态: ' + str(conv))
        if source:
            lines.append('原稿: ' + str(source))
        if not conv and not source:
            lines.append('尚未接入真实工程包或结构化 scene.json；未配置供应商接口时不编造端点，原片已保留。')
        path.write_text('\n'.join(lines), encoding='utf-8')
        os.startfile(str(path))

    def show_record(self):
        uid = self.need()
        job = self.arc.jobs / uid
        path = job / '母版记录.json'
        if not path.exists():
            raise ValueError('暂无母版版本记录。')
        os.startfile(str(path))

    def freeze(self):
        uid = self.need()
        job = self.arc.jobs / uid
        source = read(job / '原稿.json', {})
        if not source:
            raise ValueError('尚未取得并校验原文工程，禁止入库。请先通过真实工程包或结构化数据接入。')
        if not messagebox.askokcancel('冻结母版', '仅当原稿工程已通过结构、素材与文字层校验。剪映实机打开验证仍需另行确认。继续吗？'):
            return
        info = m.freeze_master(self.arc, source)
        put(job / '母版记录.json', info)
        self.reload()
        self.notice.set(f"已冻结母版 M{int(info['number']):03d} rev{info['rev']}。")

    def assign(self):
        uid = self.need()
        selected = self.master_map.get(self.use_master.get(), '')
        selector = ''
        if selected:
            number, rev = selected.split(':')
            selector = f'M{int(number):03d}'
        m.assign_master(self.arc, self.arc.jobs / uid, selector)
        self.reload()
        self.notice.set('母版选择已保存（明确指定，不做相似度匹配）。启用出片时原稿仍保持只读。')

    def _master_number(self):
        selected = self.master_map.get(self.use_master.get(), '')
        if not selected:
            raise ValueError('请先在下拉列表选择具体母版。')
        return int(selected.split(':')[0])

    def disable(self):
        number = self._master_number()
        m.disable(self.arc, number)
        self.reload()
        self.notice.set(f'母版 M{number:03d} 已停用，之后阻止新写入；旧审批指向旧修订。')

    def enable(self):
        number = self._master_number()
        m.enable(self.arc, number)
        self.reload()
        self.notice.set(f'母版 M{number:03d} 已启用。')


if __name__ == '__main__':
    root = tk.Tk()
    try:
        arc = Archive(settings())
        Studio(root, arc)
        root.mainloop()
        arc.db.close()
    except Exception as exc:
        messagebox.showerror('无法打开素材库', str(exc))
