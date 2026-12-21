"""Isolated test support: synthetic scene, workspace temp dirs and fake jy library.

No video, network, real Jianying folder or real Feishu is used here.
"""
import contextlib
import json
import os
import shutil
import tempfile
import types
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent


@contextlib.contextmanager
def temp_root():
    # Keep test scratch data outside the delivered source directory: the
    # delivery copy may be read-only for child processes, and tests must not
    # leave runtime artifacts in the code tree.  VF2_TEST_TMP can pin a disk.
    override = os.environ.get('VF2_TEST_TMP', '').strip()
    parent = Path(override) if override else Path(tempfile.gettempdir()) / 'vf2-test-tmp'
    parent.mkdir(parents=True, exist_ok=True)
    root = parent / uuid.uuid4().hex
    root.mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def sample_scene(base_rev='source-v1'):
    return {
        'version': 1, 'base_rev': base_rev, 'id': 'job01', 'unit': 'us',
        'canvas': {'w': 1080, 'h': 1920, 'duration_us': 2000000, 'fps_num': 30, 'fps_den': 1},
        'styles': {
            's1': {'font_ref': 'TEST_ONLY', 'size_jy': 8, 'bold': False, 'fill': '#FFFFFF',
                   'letter_spacing': 0, 'line_spacing': 0},
            's2': {'font_ref': 'TEST_ONLY', 'size_jy': 5, 'bold': False, 'fill': '#FFFFFF',
                   'letter_spacing': 0, 'line_spacing': 0},
        },
        'slots': [
            {'slot_id': 'T01', 'role': 'title', 'source_text': '原标题', 'z': 4,
             'span_us': [0, 2000000], 'box_px': [180, 190, 900, 290],
             'anchor': 'center', 'max_lines': 1, 'safe_width_px': 720,
             'runs': [{'id': 'r1', 'range': [0, 3], 'style_id': 's1'}],
             'motion': [{'t_us': 0, 'cx': 360, 'cy': 240}, {'t_us': 100000, 'cx': 500, 'cy': 240},
                        {'t_us': 200000, 'cx': 540, 'cy': 240}]},
            {'slot_id': 'B01', 'role': 'body', 'source_text': '原始正文', 'z': 5,
             'span_us': [500000, 2000000], 'box_px': [180, 600, 900, 680],
             'anchor': 'center', 'max_lines': 1, 'safe_width_px': 720,
             'runs': [{'id': 'r1', 'range': [0, 4], 'style_id': 's2'}],
             'motion': [{'t_us': 500000, 'cx': 360, 'cy': 640}, {'t_us': 600000, 'cx': 500, 'cy': 640},
                        {'t_us': 700000, 'cx': 540, 'cy': 640}]},
        ],
        'media': [], 'audio': [],
    }


def sample_copy(text_title='新标题', text_body='原始正文', request_id='job01-r1',
                base_rev='source-v1'):
    return {'request_id': request_id, 'base_rev': base_rev,
            'slots': [{'id': 'T01', 'runs': [{'id': 'r1', 'text': text_title}]},
                      {'id': 'B01', 'runs': [{'id': 'r1', 'text': text_body}]}],
            'notes': '核实说明只在飞书展示'}


def fake_measure(slot, text, style):
    return dict(width_px=10, height_px=10, lines=1)


def fake_jy():
    class TrackType:
        text = 'text'
        video = 'video'
        audio = 'audio'

    class KeyframeProperty:
        position_x = 'position_x'
        position_y = 'position_y'

    class TrackSpec:
        def __init__(self, kind, name):
            self.kind = kind
            self.name = name

    class TextStyle:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class ClipSettings:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class TextBorder:
        pass

    class Shadow:
        pass

    class TextSegment:
        def __init__(self, text, trange, **kw):
            self.text = text
            self.trange = trange
            self.kw = kw
            self.keyframes = []
            self.kind = 'text'
            self.segment_id = None
            self.material_id = None

        def add_keyframe(self, prop, t, val):
            self.keyframes.append((prop, t, val))

    class VideoSegment:
        def __init__(self, path, trange, **kw):
            self.path = path
            self.trange = trange
            self.kind = 'video'
            self.segment_id = None
            self.material_id = None
            self.keyframes = []

        def add_keyframe(self, prop, t, val):
            self.keyframes.append((prop, t, val))

    class AudioMaterial:
        def __init__(self, path):
            self.path = path
            self.duration = 1000

    class AudioSegment:
        def __init__(self, mat, trange):
            self.mat = mat
            self.trange = trange
            self.kind = 'audio'
            self.segment_id = None
            self.material_id = None

    class Track:
        def __init__(self, kind, name, idx):
            self.kind = kind
            self.name = name
            self.track_id = f'track-{idx}'

    class Script:
        def __init__(self, w, h, fps, save_dir=None, name=None):
            self.w, self.h, self.fps = w, h, fps
            self.save_dir, self.name = save_dir, name
            self.tracks = []
            self.materials = {'texts': [], 'videos': [], 'audios': []}
            self._n = 0
            self._tn = 0
            self.duration = 0

        def append_track(self, spec):
            self._tn += 1
            t = Track(spec.kind, spec.name, self._tn)
            self.tracks.append({'id': t.track_id, 'type': spec.kind, 'name': spec.name,
                                'segments': []})
            return t

        def add_segment(self, seg, track):
            tname = track.name if isinstance(track, Track) else track
            tid = (track.track_id if isinstance(track, Track)
                   else next(t['id'] for t in self.tracks if t['name'] == tname))
            tr = self.tracks[[t['id'] for t in self.tracks].index(tid)]
            self._n += 1
            seg.segment_id = f'seg-{self._n}'
            seg.material_id = f'mat-{self._n}'
            tr['segments'].append({
                'id': seg.segment_id, 'material_id': seg.material_id,
                'target_timerange': {'start': seg.trange[0], 'duration': seg.trange[1]},
                'common_keyframes': [{'property': p, 'time_offset': t, 'value': v} for p, t, v in seg.keyframes],
                'clip': {}})
            if seg.kind == 'text':
                style = seg.kw.get('style')
                st = {'range': [0, len(seg.text)], 'size': getattr(style, 'size', 8),
                      'bold': getattr(style, 'bold', False), 'fill': '#FFFFFF'}
                self.materials['texts'].append({
                    'id': seg.material_id,
                    'content': json.dumps({'text': seg.text, 'styles': [st]}, ensure_ascii=False)})
            elif seg.kind == 'video':
                self.materials['videos'].append({'id': seg.material_id, 'path': seg.path})
            else:
                self.materials['audios'].append({'id': seg.material_id, 'path': seg.mat.path})
            self.duration = max(self.duration, seg.trange[0] + seg.trange[1])

        def dumps(self):
            return json.dumps({
                'tracks': self.tracks, 'materials': self.materials,
                'canvas_config': {'width': self.w, 'height': self.h},
                'fps': self.fps, 'duration': self.duration}, ensure_ascii=False)

        def save(self):
            d = Path(self.save_dir) / self.name
            d.mkdir(parents=True, exist_ok=True)
            (d / 'draft_content.json').write_text(self.dumps(), encoding='utf-8')
            (d / 'draft_meta_info.json').write_text(
                json.dumps({'draft_name': self.name, 'draft_id': uuid.uuid4().hex}), encoding='utf-8')

    class DraftFolder:
        def __init__(self, root):
            self.root = Path(root)

        def create_draft(self, name, w, h, fps, allow_replace=False):
            d = self.root / name
            if d.exists() and not allow_replace:
                raise FileExistsError(name)
            return Script(w, h, fps, self.root, name)

    return types.SimpleNamespace(
        TrackType=TrackType, KeyframeProperty=KeyframeProperty, TrackSpec=TrackSpec,
        TextStyle=TextStyle, ClipSettings=ClipSettings, TextBorder=TextBorder, Shadow=Shadow,
        TextSegment=TextSegment, VideoSegment=VideoSegment, AudioMaterial=AudioMaterial,
        AudioSegment=AudioSegment, DraftFolder=DraftFolder, Script=Script,
        trange=lambda start, duration: (start, duration))


class FakeBoard:
    """In-memory Feishu board for isolated slot review workflow tests."""
    TASK = 'VF2制作任务'
    EDIT = 'VF2文案核对'
    SNAPSHOT = 'VF2审核快照'

    def __init__(self):
        self.b = 'baseTEST'
        self.c = {'app': 'appTEST'}
        self.ids = {self.TASK: 'tblTask', self.EDIT: 'tblEdit', self.SNAPSHOT: 'tblSnap'}
        self.tables = {'tblTask': {}, 'tblEdit': {}, 'tblSnap': {}}
        self.task_for_job = {}
        self.messages = []
        self.fail_messages = 0
        self.cli = None
        self._n = 0
        self.fields = {self.TASK: set('任务编号 进度 来源 参考原文 事实依据 改稿要求 写作轮次 分镜图 草稿位置 问题 母版处理 指定母版 输出文案 核查提示 问题诊断 请求编号 母版编号 文字位清单 快照记录 原稿位置'.split()),
                       self.EDIT: set('记录键 任务编号 轮次 slot_id run_id 用途 原文 建议稿 人工稿 更新序号 字数建议 换行约束'.split()),
                       self.SNAPSHOT: set('快照键 任务编号 轮次 快照摘要 合成稿 母版编号 状态 审核人 决定时间 问题'.split())}

    def _id(self, prefix):
        self._n += 1
        return f'{prefix}{self._n}'

    def path(self, table):
        return '/records/' + (self.ids.get(table) or table)

    def _table(self, path):
        part = str(path).split('/records/')[1].split('/')[0].split('?')[0]
        return part

    def pages(self, path, **kw):
        tid = self._table(path)
        for rid, rec in self.tables.get(tid, {}).items():
            yield {'record_id': rid, 'fields': dict(rec['fields'])}

    def call(self, path, method='GET', data=None, **kw):
        if path.startswith('/im/v1/messages'):
            if self.fail_messages:
                self.fail_messages -= 1
                raise RuntimeError('feishu send failed')
            rid = self._id('om_')
            self.messages.append({'message_id': rid, 'data': data})
            return {'message_id': rid}
        raise AssertionError('unexpected call ' + path)

    def _populate_task(self, rid):
        if rid not in self.task_for_job:
            self.task_for_job[rid] = rid
        return rid

    def get(self, rid):
        rec = self.tables['tblTask'].get(rid)
        if not rec:
            raise KeyError(rid)
        return {'record_id': rid, 'fields': dict(rec['fields'])}

    def get_row(self, table, rid):
        rec = self.tables[self.ids[table]].get(rid)
        if not rec:
            raise KeyError(rid)
        return {'record_id': rid, 'fields': dict(rec['fields'])}

    def create_row(self, table, values):
        rid = self._id('rec')
        self.tables[self.ids[table]][rid] = {'fields': dict(values)}
        return rid

    def patch_row(self, table, rid, values):
        self.tables[self.ids[table]][rid]['fields'].update(values)

    def patch(self, rid, values):
        self.tables['tblTask'][rid]['fields'].update(values)

    def find_rows(self, table, field, value):
        out = []
        for rid, rec in self.tables[self.ids[table]].items():
            if str(rec['fields'].get(field, '')) == str(value):
                out.append({'record_id': rid, 'fields': dict(rec['fields'])})
        return out

    def ensure(self, table, values, picture):
        key = '任务编号' if table == self.TASK else '记录键'
        for rid, rec in self.tables[self.ids[table]].items():
            if rec['fields'].get(key) == values[key]:
                self._populate_task(rid)
                return rid
        rid = self.create_row(table, values)
        self._populate_task(rid)
        return rid

    def set_human(self, job_id, turn, slot_id, run_id, text=None, update_suggestion=None):
        key = f'{job_id}|{turn}|{slot_id}|{run_id}'
        for rid, rec in self.tables['tblEdit'].items():
            if rec['fields'].get('记录键') == key:
                if text is not None:
                    rec['fields']['人工稿'] = text
                if update_suggestion is not None:
                    rec['fields']['建议稿'] = update_suggestion
                return rid
        raise KeyError(key)

    def snapshot_rows(self, job_id=None):
        out = []
        for rid, rec in self.tables['tblSnap'].items():
            if job_id is None or rec['fields'].get('任务编号') == job_id:
                out.append((rid, rec['fields']))
        return out
