from pathlib import Path
from core import Archive,read,HOME
from worker import prepare,process
import shutil,tempfile,draft
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    cfg={'root':str(root/'store'),'inbox':str(root/'drop'),'settle':0,'cloud':False}
    arc=Archive(cfg)
    shutil.copyfile(HOME/'试跑视频.mp4',arc.inbox/'demo.mp4')
    arc.scan();arc.scan()
    uid,rel,*_=arc.rows()[0]
    job=prepare(arc,uid,rel)
    analysis=read(job/'分析.json',{})
    print('分镜页数',len(analysis.get('pages',[])),'预期 2。OCR 失败也会继续测渲染。')
    shutil.copyfile(HOME/'samples'/'table.json',job/'文案.json')
    s,m=process(arc,job)
    arc.db.close()
    assert s=='待人工审查',(s,m)
    dest=Path(read(job/'状态.json')['output']['预览位置'])
    shutil.copyfile(dest,HOME/'本地自检.mp4')
    print('自检视频已保存',HOME/'本地自检.mp4')
    print('渲染器',read(dest.parent/'完成.json'))
    try:import pyJianYingDraft
    except ImportError:print('未安装剪映组件，已跳过')
    else:
        cfg['drafts']=str(root/'testjd');Path(cfg['drafts']).mkdir()
        print('剪映结构自检',draft.clips(cfg,dest.parent,uid,'dryrun'))
print('请播放自检视频确认。本测试不连接飞书、不改动真实剪映工程。')
