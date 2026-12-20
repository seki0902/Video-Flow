"""One-off, offline production. Keep live settings, template catalog and board untouched."""
from pathlib import Path
from tempfile import mkdtemp
import importlib.util
import os
from tkinter import Tk, filedialog, messagebox, simpledialog

from core import HOME, read
from recruitment import validate
from recruitment_run import run, trial


def main():
    window=Tk()
    window.withdraw()
    try:
        path=filedialog.askopenfilename(title='选择核对后的岗位数据，每行17项',
                                        filetypes=[('岗位数据','*.json')])
        if not path:
            return
        rows=validate(read(Path(path)))
        cities=sorted({row[1] for row in rows})
        if len(rows)>12 and len(rows)!=18:
            raise ValueError('清单版支持1至12岗，卡片试排需要18岗。请筛选数据或调整版式。')
        city=''
        if len(cities)>1 and len(rows)<=12:
            city=simpledialog.askstring('改稿城市','留空只生成首稿。需要第二版时填写一个城市。\n'+'、'.join(cities))
            if city is None:
                return
            city=city.strip()
            if city and city not in cities:
                raise ValueError('城市不在岗位表中。')
        drafts=importlib.util.find_spec('pyJianYingDraft') is not None
        if len(rows)==18:
            if not messagebox.askokcancel('卡片试排','18岗使用随包卡片快照单独试排，不入模板库。'):
                return
        else:
            source=filedialog.askopenfilename(title='选择已获授权的参考视频',
                                              filetypes=[('视频','*.mp4 *.mov *.m4v *.webm')])
            if not source:
                return
        root=Path(mkdtemp(dir=HOME.parent,prefix='招聘制作-'))
        print('输出目录',root,flush=True)
        if len(rows)==18:
            if drafts:
                (root/'草稿').mkdir()
            trial(root,rows,dict(drafts=str(root/'草稿') if drafts else ''))
            folder=root/'卡片试排'
        else:
            run(root,Path(source),rows,city,drafts)
            folder=(root/read(root/('改稿.json' if city else '首稿.json'))['预览']).parent
        os.startfile(str(folder))
        messagebox.showinfo('待人工核对','已保留岗位表、成片和审查报告。未发布。\n'+str(root))
    except Exception as exc:
        messagebox.showerror('招聘制作未完成',str(exc))
    finally:
        window.destroy()


if __name__=='__main__':
    main()
