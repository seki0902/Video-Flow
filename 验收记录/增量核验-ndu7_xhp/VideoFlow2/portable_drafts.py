"""Rebuild local paths for a portable copy of VideoFlow drafts. Standard library only."""
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4


def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')),encoding='utf-8')


def paths(doc):
    for key in ('videos','audios'):
        for item in doc['materials'].get(key,[]):
            if item.get('path'):
                yield item


def collect(source, target, run):
    """Make a self-contained package without machine-specific media paths."""
    target.mkdir(parents=True)
    shutil.copyfile(source/'draft_meta_info.json',target/'draft_meta_info.json')
    doc=json.loads((source/'draft_content.json').read_text(encoding='utf-8-sig'))
    files={}
    for item in paths(doc):
        path=Path(item['path']).resolve(strict=True)
        if not path.is_relative_to(run.resolve()) or path.suffix.lower() not in ('.png','.wav','.mp4'):
            raise ValueError('草稿素材不在本轮输出目录。')
        if path not in files:
            files[path]=f'{len(files)+1:02}-{path.name}'
            shutil.copyfile(path,target/files[path])
        item['path']=files[path]
    save(target/'draft_content.json',doc)


def restore(source, directory):
    if not source.name.startswith('VF2_') or not directory.is_dir():
        raise ValueError('请检查草稿目录。')
    target=directory/(source.name+'_'+uuid4().hex[:6])
    doc=json.loads((source/'draft_content.json').read_text(encoding='utf-8-sig'))
    with TemporaryDirectory(dir=directory,prefix='.vf-') as td:
        stage=Path(td)/target.name
        stage.mkdir()
        for item in paths(doc):
            name=item['path']
            file=source/name
            if (Path(name).name!=name or ':' in name or file.is_symlink() or
                file.suffix.lower() not in ('.png','.wav','.mp4') or not file.is_file()):
                raise ValueError('素材路径无效或文件缺失。')
            if not (stage/name).exists():
                shutil.copyfile(file,stage/name)
            item['path']=str(target/name)
        shutil.copyfile(source/'draft_meta_info.json',stage/'draft_meta_info.json')
        save(stage/'draft_content.json',doc)
        stage.rename(target)
    return target


if __name__=='__main__':
    from tkinter import Tk,filedialog,messagebox
    ui=Tk()
    ui.withdraw()
    folder=Path(__file__).resolve().parent
    directory=filedialog.askdirectory(title='选择剪映草稿根目录，将新增独立副本')
    if directory:
        outputs=[]
        try:
            for source in folder.glob('VF2_*'):
                if source.is_dir() and not source.is_symlink():
                    outputs.append(restore(source,Path(directory).resolve()))
            messagebox.showinfo('VideoFlow',f'已新增 {len(outputs)} 个草稿。请在剪映中核对。')
        except Exception as exc:
            messagebox.showerror('VideoFlow',f'已新增 {len(outputs)} 个草稿。后续导入失败。{exc}')
