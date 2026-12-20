"""Conservative local fact alignment. Matching is lexical and cannot verify source authority."""
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

DATE = r'(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|\d{4}年\d{1,2}月|\d{4}年|\d{1,2}月'
NUMBER = r'\d+(?:\.\d+)?'
UNIT = r'亿元|万元|元|万人|千人|人|名|个岗位|个名额|个|家|所|条|天|日|小时|分钟|%|倍|岁|名额|份|项|场'
VALUE = re.compile(rf'(?P<n>{NUMBER})\s*(?P<u>{UNIT})')
DATES = re.compile(DATE)
UNCERTAIN = re.compile(r'是否|如果|假设|例如|比如|预计|计划|约|至少|最多|超过|不足|不超过|以内|以上|以下|[？?~～]|可能|左右|近|至\d')
CLAUSE = re.compile(r'[。！？；;\n，,]+')
ROLE = re.compile(r'(截止|截至|报名时间|报名日期|开放时间|开始时间|结束时间|申请时间|截止日期|截止时间|名额|人数|招聘|录取|薪资|工资|费用|学费|比例|通过率|岗位|年龄)')


@dataclass(frozen=True)
class Fact:
    subject: str
    time: str
    unit: str
    value: str
    quote: str
    uncertain: bool


def clean(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s)).lower()


def subject(s):
    s = re.sub(r'^(?:据悉|根据公告|公告显示|据报道|其中|目前|该校|该公司)', '', s)
    s = re.sub(r'(?:为|是|有|共计|共有|共|达到|达|约|于|至|将在|将于|定于|在)$', '', s)
    return s.strip('：:（）()')


def extract(text):
    for raw in CLAUSE.split(text):
        s = clean(raw)
        if not s:
            continue
        uncertain = bool(UNCERTAIN.search(s))
        dates = list(DATES.finditer(s))
        vals = list(VALUE.finditer(s))
        for m in vals:
            if any(m.start() < d.end() and d.start() < m.end() for d in dates):
                continue
            before = s[:m.start()]
            temporal = [d for d in dates if d.end() <= m.start()]
            time = '|'.join(d[0].replace('号', '日') for d in temporal)
            for d in reversed(temporal):
                before = before[:d.start()] + before[d.end():]
            sub = subject(before)
            if len(sub) < 2 or not ROLE.search(sub):
                continue
            try:
                value = str(Decimal(m['n']).normalize())
            except InvalidOperation:
                continue
            yield Fact(sub, time, m['u'], value, raw.strip(), uncertain)
        for d in dates:
            before = s[:d.start()]
            sub = subject(before)
            # Standalone dates and dates serving as numeric context are not deadlines.
            if len(sub) < 2 or not re.search(r'截止|截至|开始|结束|开放|报名时间|报名日期|申请时间|开课|开学|公布|发布', sub):
                continue
            yield Fact(sub, '', '日期', d[0].replace('号', '日'), raw.strip(), uncertain)


def compare(items, proof):
    """Yield (location, claim, evidence, status). Exact subject/time/unit required."""
    sources = list(extract(proof[:50000]))
    for location, text in items:
        for claim in extract(text):
            aligned = [f for f in sources if (f.subject, f.time, f.unit) ==
                       (claim.subject, claim.time, claim.unit)]
            if not aligned:
                yield location, claim.quote, '', '未核验'
                continue
            values = {f.value for f in aligned}
            partial_date = claim.unit == '日期' and any(
                ('年' in f.value) != ('年' in claim.value) for f in aligned)
            if claim.uncertain or any(f.uncertain for f in aligned) or len(values) != 1 or partial_date:
                yield location, claim.quote, aligned[0].quote, '建议复核'
            elif claim.value in values:
                yield location, claim.quote, aligned[0].quote, '已检查'
            else:
                yield location, claim.quote, aligned[0].quote, '冲突'
