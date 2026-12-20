"""Offline production and repeatable two-round acceptance. Never uses account settings."""
from pathlib import Path
from tempfile import mkdtemp
import os
import argparse
import shutil
from core import HOME, Archive, digest, put, read, statkey
import draft, editor, layout, recruitment, replica, review_revision, voiceover, worker
from feishu import TASK

SAMPLES = HOME.parent/'交接样例'


class LocalBoard:
    """Only implements task status transitions inside the isolated run directory."""
    ids = {TASK: 'offline'}
    b = 'offline'

    def __init__(self, path):
        self.path = path

    def ensure(self, table, fields, picture):
        if not self.path.exists():
            put(self.path,fields)
        return fields['任务编号']

    def get(self, rid):
        return dict(record_id=rid, fields=read(self.path))

    def patch(self, rid, changes):
        put(self.path,{**read(self.path),**changes})


def trial(root, rows, cfg):
    # Keep the unapproved snapshot outside the template catalog.
    dest = root/'卡片试排'
    assets = dest/'素材'
    assets.mkdir(parents=True)
    replica.install(SAMPLES/'试排版式','75ae4876582bd2c8b04d',assets)
    plan = read(assets/'复刻.json')
    doc = recruitment.compose(rows,plan)
    put(dest/'文案.json',doc)
    editor.parse((dest/'文案.json').read_text(encoding='utf8'))
    recruitment.export(rows,dest)
    voiceover.speak(doc,assets,plan)
    video = layout.render(doc,dest,assets)
    if cfg['drafts']:
        draft.clips(cfg,dest,'招聘试排','首版')
    out = {'预览位置':str(video)}
    status = worker.audit_output(dest,out,{'事实依据':recruitment.evidence(rows),'参考原文':''},{'version':'trial'})
    print('卡片试排',status,video,flush=True)


def run(root, video, rows, city, drafts):
    if os.getenv("FLOW_LOCAL_VLM"):
        raise ValueError("离线验收请先清除 FLOW_LOCAL_VLM，避免向外部服务提交分镜。")
    voiceover.signature()
    cfg = dict(root=str(root/'素材库'),inbox=str(root/'待归档'),cloud=False,
               provider='本地文案',drafts=str(root/'草稿') if drafts else '')
    if drafts:
        Path(cfg['drafts']).mkdir(exist_ok=True)
    arc = Archive(cfg)
    try:
        arc.archive(video,statkey(video))
        uid,rel = arc.rows()[0][:2]
        job = worker.prepare(arc,uid,rel)
        board = LocalBoard(job/'离线看板.json')
        def render(batch, label):
            put(job/'岗位.json',batch)
            status, problem = worker.process(arc,job,board)
            arc.set(uid,status,problem)
            print(label,uid,status,problem,flush=True)
            state = read(job/'状态.json')
            if status not in ('待人工审查','需修改'):
                raise RuntimeError(problem or status)
            path = Path(state['output']['预览位置'])
            put(root/(label+'.json'),dict(任务编号=uid,来源='本地规则',状态=status,
                版本=state['version'],预览=str(path.relative_to(root)),岗位数=len(batch),
                轮次=board.get(uid)['fields']['写作轮次'],校验=digest(path)))
            return path
        first = render(rows,'首稿')
        if city:
            selected = [r for r in rows if r[1]==city]
            if not selected or len(rows)==len(selected):
                raise ValueError('改稿城市须命中部分岗位。')
            board.patch(uid,dict(进度='待重写',改稿要求=f'只保留{city}，明确出勤要求'))
            status,_ = worker.process(arc,job,board)
            if status!='待改稿' or board.get(uid)['fields']['预览位置']:
                raise RuntimeError('旧版交付状态未清空')
            second = render(selected,'改稿')
            if first==second or digest(first)!=read(root/'首稿.json')['校验']:
                raise RuntimeError('版本保留失败')
            folder = review_revision.recheck(second,first.parent/'本地审查',
                script=second.parent/'文案.json',proof=recruitment.evidence(selected),output=root/'改稿复审')
            print('改稿复审',folder,flush=True)
    finally:
        arc.db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--video',type=Path)
    parser.add_argument('--jobs',type=Path)
    parser.add_argument('--city',help='第二轮只保留该城市')
    parser.add_argument('--drafts',action='store_true')
    parser.add_argument('--output',type=Path,default=HOME.parent)
    args = parser.parse_args()
    if bool(args.video)!=bool(args.jobs):
        parser.error('请同时提供 --video 和 --jobs')
    args.output.mkdir(parents=True,exist_ok=True)
    root = Path(mkdtemp(dir=args.output.resolve(),prefix='招聘验收-'))
    print(root,flush=True)
    rows = recruitment.validate(read(args.jobs or SAMPLES/'岗位.json'))
    if args.video:
        run(root,args.video.resolve(strict=True),rows,args.city,args.drafts)
    else:
        video = root/'实习岗位汇总.mp4'
        shutil.copyfile(HOME/'试跑视频.mp4',video)
        run(root,video,[rows[0],rows[5]],'北京',args.drafts)
        trial(root,rows,dict(drafts=str(root/'草稿') if args.drafts else ''))


if __name__=='__main__':
    main()
