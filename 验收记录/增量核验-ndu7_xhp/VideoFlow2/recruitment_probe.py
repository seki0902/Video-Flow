"""Optional three-answer recruitment check, restricted to the dedicated test base."""
from pathlib import Path
from tempfile import mkdtemp
import time
import uuid
from check_feishu_ai import TASK, FIELD, check_row, connect, col, ai_copy
from core import HOME, put
import editor, layout, recruitment, review
from review_text import parts

PROOF = ('以下均为虚构验收数据，不可发布。云帆社，北京，内容运营实习生，负责剪辑。'
         '必须每周出勤4天，海外经历优先。星湾社，上海，市场实习生，负责调研，要求英语读写。')


def verify(doc, stage):
    text = ''.join(s for _,s in parts(doc)).replace(' ','')
    recruitment.check_copy(doc,{'事实依据':PROOF if stage!='缺依据' else ''})
    if stage=='缺依据':
        if any(word in text for word in ['云帆社','星湾社','每周','出勤','截止','保证','作品集']):
            raise ValueError('缺依据时仅列查询方向。')
        return
    required = ['云帆社','北京','内容运营','每周','优先','海外']
    if stage=='首稿':
        required += ['星湾社','上海','市场','英语']
    elif '上海' in text or '星湾社' in text:
        raise ValueError('改稿仍有其他城市。')
    if any(word not in text for word in required) or not ('4天' in text or '四天' in text):
        raise ValueError('企业、岗位、城市或条件不完整。')
    if '家长' not in text and '孩子' not in text:
        raise ValueError('缺少家长视角。')


def run(board, root, *, confirmed=False, render=True):
    if not confirmed or FIELD not in board.fields[TASK]:
        raise PermissionError('请先核实专用表和额度。')
    for stages in [('首稿','改稿'),('缺依据',)]:
        uid = uuid.uuid4()
        identity = {'任务编号':'VF-RECRUIT-'+uid.hex,'来源':'虚构招聘验收，请勿发布'}
        rid = None
        try:
            for stage in stages:
                token = 'R'+uuid.uuid4().hex[:6]
                brief = {'首稿':'列出两家企业和城市、岗位、出勤及英语要求。',
                         '改稿':'只写北京，明确每周出勤要求和优先条件。',
                         '缺依据':'仅给内容运营岗位的官网检索方法，正文注明开放状态待核实。'}[stage]
                fields = dict(identity,写作轮次=token,推荐结构='list',
                    参考原文='留学生实习岗位汇总，内容运营和市场方向。',
                    事实依据='' if stage=='缺依据' else PROOF,
                    改稿要求=editor.RECRUITMENT_BRIEF+brief+'标题末尾附 '+token+'。使用 list，正文每页不超过4行。')
                folder = root/stage
                put(folder/'输入.json',fields)
                start = time.monotonic()
                if rid is None:
                    result = board.call(board.path(TASK)+'?client_token='+str(uid),'POST',{'fields':fields})
                    rid = result['record']['record_id']
                else:
                    check_row(board,rid,identity)
                    board.patch(rid,{k:fields[k] for k in ['写作轮次','改稿要求']})
                while True:
                    row = check_row(board,rid,identity)
                    answer = ai_copy(row)
                    if col(row,'写作轮次')==token and token in answer:
                        break
                    if time.monotonic()-start>=120:
                        put(folder/'超时.json',dict(最后返回=answer))
                        raise TimeoutError('未收到匹配本轮编号的文案。')
                    time.sleep(5)
                put(folder/'返回.json',dict(任务编号=identity['任务编号'],来源='飞书 DS文案',
                                        耗时秒=round(time.monotonic()-start,2),原始返回=answer))
                doc = editor.parse(answer)
                if token not in doc['title']:
                    raise ValueError('标题缺本轮编号。')
                verify(doc,stage)
                put(folder/'文案.json',doc)
                if render:
                    assets = folder/'素材'
                    assets.mkdir()
                    video = layout.render(doc,folder,assets)
                    report = review.review(video,folder/'本地审查',script=folder/'文案.json',
                                           proof=fields['事实依据'],reference=fields['参考原文'])
                    if report['status']=='必须修改':
                        raise ValueError('成片有必改项，请查看本轮报告。')
                print(stage,'结构及关键词验收通过，仍需人工核对语义。')
        except Exception as exc:
            put(root/'失败.json',dict(阶段=stage,原因=str(exc)[:250]))
            raise
        finally:
            if rid:
                check_row(board,rid,identity)
                board.call(board.path(TASK)+'/'+rid,'DELETE')


if __name__=='__main__':
    board,_ = connect()
    if input('专用验收表将新增两条虚构记录，生成三份文案，可能消耗 AI 额度。输入 YES 继续：').strip()=='YES':
        root = Path(mkdtemp(prefix='飞书招聘验收-',dir=HOME.parent))
        print(root)
        run(board,root,confirmed=True)
