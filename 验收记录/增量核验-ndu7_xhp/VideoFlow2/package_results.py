"""Collect offline acceptance results and check draft portability, without account files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import shutil
from html import escape
from zipfile import ZipFile, ZIP_DEFLATED

from core import HOME, digest, read, put
import portable_drafts


def collect(run, output):
    output.mkdir(parents=True,exist_ok=False)
    cards=[]
    for tag,title in [('首稿','北京和广州 · 2 个岗位'),('改稿','北京 · 元气森林'),('卡片试排','5 城 · 18 个岗位')]:
        if tag=='卡片试排':
            src=run/tag
        else:
            meta=read(run/(tag+'.json'))
            video=run/meta['预览']
            if not video.resolve().is_relative_to(run.resolve()) or digest(video)!=meta['校验']:
                raise ValueError('成片校验失败')
            src=video.parent
            put(output/(tag+'记录.json'),dict(meta,预览=tag+'/预览.mp4'))
        dest=output/tag
        dest.mkdir()
        for name in ('预览.mp4','文案.json','口播.json','岗位.json','岗位表.html','完成.json','01.png'):
            shutil.copyfile(src/name,dest/name)
        shutil.copyfile(src/'素材'/'配音.wav',dest/'配音.wav')
        shutil.copytree(src/'本地审查',dest/'本地审查')
        data=read(dest/'本地审查'/'审查结果.json')
        if data['sha256']!=digest(dest/'预览.mp4'):
            raise ValueError('审查版本不符')
        findings=data['findings']
        hard=sum(f['severity']=='必须修改' for f in findings)
        detail=f"{data['metrics']['时长']} · 必改 {hard} · 建议 {len(findings)-hard}"
        print(tag,detail,flush=True)
        cards.append(f"""<article><small>{tag}</small><h2>{title}</h2>
<video controls playsinline preload="metadata" poster="{tag}/01.png" src="{tag}/预览.mp4"></video>
<p>{escape(detail)}</p><nav><a href="{tag}/岗位表.html">查岗位</a>
<a href="{tag}/本地审查/审查报告.html">审查报告</a><a href="{tag}/口播.json">口播稿</a></nav></article>""")
    folder=next((run/'改稿复审').glob('*/审查结果.json')).parent
    revision=read(folder/'审查结果.json')['revision']
    for key,tag in [('previous_sha256','首稿'),('current_sha256','改稿')]:
        if revision[key]!=digest(output/tag/'预览.mp4'):
            raise ValueError('复审版本不符')
    shutil.copytree(folder,output/'改稿复审')
    drafts=output/'剪映草稿'
    drafts.mkdir()
    shutil.copyfile(HOME/'portable_drafts.py',drafts/'导入草稿.py')
    (drafts/'导入草稿.cmd').write_bytes(b'@echo off\r\ncd /d "%~dp0"\r\nchcp 65001 >nul\r\npy -3.11 -X utf8 "'+'导入草稿.py'.encode()+b'"\r\npause\r\n')
    with TemporaryDirectory() as work:
        for source in (run/'草稿').glob('VF2_*'):
            portable_drafts.collect(source,drafts/source.name,run)
            target=portable_drafts.restore(drafts/source.name,Path(work))
            doc=read(target/'draft_content.json')
            if not doc['tracks'] or not all(Path(item['path']).is_file() for item in portable_drafts.paths(doc)):
                raise ValueError('草稿迁移失败')
            print(source.name,len(doc['tracks']),'轨道，素材重新定位通过')
    page="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VideoFlow · 招聘样片审阅</title><style>
body{font:16px/1.55 system-ui;color:#163432;background:#f1f3f0;margin:4% auto;width:min(92%,1180px)}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:20px;margin:24px 0}
article{border-radius:16px;padding:20px;background:white;border:1px solid #dee6df}
h1,h2{margin:4px 0 12px;line-height:1.25}h2{font-size:21px}small{color:#99602e;font-weight:bold}
video{width:100%;aspect-ratio:3/4;background:#f9f7ef;border-radius:8px}a{color:#006558;text-underline-offset:4px}
nav{display:flex;gap:16px;flex-wrap:wrap}p{color:#465d57}header{border-bottom:1px solid #bccbc3;padding-bottom:20px}
</style><header><small>VideoFlow　/　2026.12.20</small><h1>招聘样片审阅</h1>
同一任务由两城改为北京一城。卡片版为独立试排。三条均用本地规则写稿，尚未发布。</header>
<main>"""+''.join(cards)+"""</main><a href="改稿复审/审查报告.html">查看两版差异与复审报告</a>
<p>请核对企业原页、出勤要求、语音和字幕。卡片翻页较快，建议暂停查看。素材来自交接包，岗位是否仍开放有待核实。</p>
<p>Windows 上关闭剪映，在解压后的「剪映草稿」文件夹运行「导入草稿.cmd」，选择剪映草稿根目录。需 Python 3.11。每次导入会新增副本。卡片版可编辑文字，表格正文在底图上，清单版按页剪辑。尚未在剪映桌面实测。</p></html>"""
    (output/'打开审阅.html').write_text(page,encoding='utf-8')
    with ZipFile(output.with_suffix('.zip'),'w',ZIP_DEFLATED) as archive:
        for p in output.rglob('*'):
            if p.is_file():
                archive.write(p,p.relative_to(output.parent))
    with ZipFile(output.with_suffix('.zip')) as archive:
        if archive.testzip():raise ValueError('交付压缩包校验失败')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('run',type=Path)
    parser.add_argument('output',type=Path)
    opts=parser.parse_args()
    collect(opts.run,opts.output)
