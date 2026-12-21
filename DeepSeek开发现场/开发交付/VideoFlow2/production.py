"""Selected downloads -> watched inbox. The worker uses the same queue as the folder watcher."""
import os,sys,subprocess,time,shutil,uuid
from pathlib import Path
from core import HOME,Archive,read,settings,statkey,digest,put

def heartbeat(root):
    info=read(root/'监听状态.json',{})
    return info if info.get('running') and 0<=time.time()-info.get('at',0)<25 else {}

def service(cfg,operation='start'):
    root=Path(cfg['root'])
    state=heartbeat(root)
    if operation=='stop':
        if state:put(root/'停止监听.json',dict(session=state['session']))
        return state
    if state:return state
    exe=Path(sys.executable).with_name('pythonw.exe')
    child=subprocess.Popen([str(exe if exe.exists() else sys.executable),'-X','utf8',str(HOME/'worker.py')],
                           cwd=HOME,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for _ in range(60):
        state=heartbeat(root)
        if state:return state
        if child.poll() is not None:break
        time.sleep(.25)
    raise RuntimeError('监听没有就绪，请查看素材库中的运行日志或从 start.cmd 打开。')

def submit(arc,path):
    p=Path(path).resolve(strict=True)
    if p.suffix.lower() not in ('.mp4','.mov','.m4v','.webm') or not p.is_file() or not p.stat().st_size:
        raise ValueError('请选择下载完成的视频。')
    if any(Path(str(p)+ext).exists() for ext in ('.partial','.part','.tmp','.crdownload','.downloading')):
        raise ValueError('视频尚未下载完。')
    # Keep a single temp suffix convention (.partial) for staged copies.
    if p.is_relative_to(arc.root) and p.parent!=arc.inbox:
        raise ValueError('为避免把成片再次导入，请从原始下载位置选片。')
    sig=statkey(p)
    checksum=digest(p)
    old=arc.db.execute('select id from assets where hash=?',(checksum,)).fetchone()
    if old:return old[0]
    if p.parent==arc.inbox:return '待归档'
    target=arc.inbox/p.name
    if target.exists():
        if digest(target)==checksum:return '待归档'
        target=target.with_name(p.stem[:110]+'_'+checksum[:10]+p.suffix)
        if target.exists():
            if digest(target)!=checksum:raise FileExistsError('同名文件冲突，请更换文件名。')
            return '待归档'
    stage=arc.inbox/('.vf-'+uuid.uuid4().hex+'.partial')
    try:
        shutil.copyfile(p,stage)
        if statkey(p)!=sig or digest(stage)!=checksum:raise ValueError('下载文件还在变化，请稍后重试。')
        # Windows rename refuses to overwrite a same-name file from another submission.
        stage.rename(target)
    finally:
        if stage.exists():stage.unlink()
    return '待归档'

def main():
    from tkinter import Tk,filedialog,messagebox
    root=Tk();root.withdraw()
    cfg=settings()
    try:
        if sys.argv[1:]==['--stop']:
            state=service(cfg,'stop')
            messagebox.showinfo('VideoFlow','当前任务结束后停止监听。' if state else '监听已停止。')
            return
        paths=sys.argv[1:] or filedialog.askopenfilenames(title='选择要交给 VideoFlow 的已下载视频',initialdir=cfg.get('watch_downloads',{}).get('path',str(Path.home()/'Downloads')),
                                    filetypes=[('视频','*.mp4 *.mov *.m4v *.webm')])
        if not paths:return
        quota=''
        if cfg.get('cloud') and cfg.get('provider')=='飞书字段':
            quota='\n飞书捷径可能消耗 AI 额度。'
            from core import PROFILE
            from feishu import row_binding
            if row_binding(cfg,read(PROFILE/'production.json',{}).get('task_table')):
                quota+='两分钟未收到新稿时，每轮最多再请求本行一次。'
        if cfg.get('cloud') and not messagebox.askokcancel('提交制作',
              f'本次选择了 {len(paths)} 条视频。识别文字、来源、文案、审查状态及本机路径会同步到已绑定的飞书表。'
              +('同时上传分镜图。' if cfg.get('preview') else '不上传视频或分镜图。')+quota):return
        arc=Archive(cfg)
        try:
            service(cfg)
            states=[submit(arc,p) for p in paths]
        finally:arc.db.close()
        text=f'已提交 {states.count("待归档")} 条，已归档 {len(states)-states.count("待归档")} 条。'
        if cfg.get('cloud'):
            text+='\n打开飞书看板查看进度？新任务需先等待文件稳定和文字识别。'
            if messagebox.askyesno('VideoFlow',text):
                os.startfile(board_url(cfg))
        else:messagebox.showinfo('VideoFlow',text)
    except Exception as exc:messagebox.showerror('未完成提交',str(exc))
    finally:root.destroy()

def board_url(cfg):
    from core import PROFILE
    from urllib.parse import urlsplit
    import re
    info=read(PROFILE/'production.json',{})
    u=urlsplit(info.get('task_url',''))
    token=cfg.get('base','')
    if not re.fullmatch('[A-Za-z0-9_-]+',token):raise ValueError('尚未绑定飞书生产表。')
    if u.scheme=='https' and re.fullmatch(r'[\w-]+\.feishu\.cn',u.netloc) and u.path=='/base/'+token:
        review=cfg.get('copy_review')
        if review and review['base']==token:
            return u._replace(query='table='+review['table']+'&view='+review['view'],fragment='').geturl()
        return u.geturl()
    return 'https://www.feishu.cn/base/'+token

if __name__=='__main__':
    main()
