# -*- coding: utf-8 -*-
"""生成周会汇报讲稿 Word 文档。"""
from pathlib import Path
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

BASE = Path(__file__).resolve().parent
OUT = BASE / "VideoFlow_周会汇报_讲稿_2026-12-22.docx"

INK = RGBColor(0x11, 0x21, 0x32)
MUTED = RGBColor(0x61, 0x70, 0x7E)
ORANGE = RGBColor(0xD8, 0x46, 0x20)
BLUE = RGBColor(0x24, 0x57, 0xC5)
TEAL = RGBColor(0x0D, 0x8F, 0x7E)
FONT = "Microsoft YaHei"


def set_run_font(run, size=10.5, color=INK, bold=False, italic=False, font=FONT):
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), font)
    rfonts.set(qn("w:hAnsi"), font)
    rfonts.set(qn("w:eastAsia"), font)


def add_para(text="", size=10.5, color=INK, bold=False, italic=False,
             space_before=0, space_after=4, line=1.35, indent=None,
             align=WD_ALIGN_PARAGRAPH.LEFT, keep_with_next=False):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    pf.line_spacing = line
    if keep_with_next:
        pf.keep_with_next = True
    pf.alignment = align
    if indent is not None:
        pf.left_indent = Cm(indent)
    if text:
        r = p.add_run(text)
        set_run_font(r, size=size, color=color, bold=bold, italic=italic)
    return p


def add_bottom_border(p, color="F05A34", size="12", space="2"):
    pPr = p._p.get_or_add_pPr()
    pBdr = pPr.find(qn("w:pBdr"))
    if pBdr is None:
        pBdr = OxmlElement("w:pBdr")
        pPr.append(pBdr)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), space)
    bottom.set(qn("w:color"), color)
    pBdr.append(bottom)


def add_section_heading(text, color=INK, accent="F05A34", size=14.5):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(13)
    pf.space_after = Pt(6)
    pf.keep_with_next = True
    r = p.add_run(text)
    set_run_font(r, size=size, color=color, bold=True)
    add_bottom_border(p, color=accent, size="8", space="3")
    return p


def shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def set_cell_margins(cell, top=120, bottom=120, left=160, right=160):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = tcPr.find(qn("w:tcMar"))
    if tcMar is None:
        tcMar = OxmlElement("w:tcMar")
        tcPr.append(tcMar)
    for tag, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = tcMar.find(qn("w:" + tag))
        if node is None:
            node = OxmlElement("w:" + tag)
            tcMar.append(node)
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")


def add_table(rows, widths_cm, header=False, first_col_bold=True):
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    table.autofit = False
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            cell.width = Cm(widths_cm[j])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_margins(cell)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.2
            r = p.add_run(str(value))
            if header and i == 0:
                set_run_font(r, size=9.6, color=RGBColor(0xFF, 0xFF, 0xFF), bold=True)
                shade(cell, "112132")
            else:
                set_run_font(r, size=10.0, color=INK, bold=(first_col_bold and j == 0))
                if j == 0:
                    shade(cell, "F1E9DD")
                elif i % 2 == 0:
                    shade(cell, "FAF8F4")
    # 去掉外框的双线感：统一细线
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:" + edge)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "E1D7C8")
        borders.append(el)
    tblPr.append(borders)
    return table


def add_quote_box(label, text, fill="FBE6DE"):
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.cell(0, 0)
    cell.width = Cm(16.5)
    shade(cell, fill)
    set_cell_margins(cell, top=180, bottom=180, left=220, right=220)
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.3
    r = p.add_run(label + "  ")
    set_run_font(r, size=9.5, color=ORANGE, bold=True)
    r2 = p.add_run(text)
    set_run_font(r2, size=10.6, color=INK, bold=False)
    return table


doc = Document()
sec = doc.sections[0]
sec.page_width = Cm(21.0)
sec.page_height = Cm(29.7)
sec.top_margin = Cm(1.7)
sec.bottom_margin = Cm(1.6)
sec.left_margin = Cm(2.0)
sec.right_margin = Cm(2.0)
sec.header_distance = Cm(0.8)
sec.footer_distance = Cm(0.8)

style = doc.styles["Normal"]
style.font.name = FONT
style.font.size = Pt(10.5)
style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
style.paragraph_format.line_spacing = 1.35

# 页脚
footer_p = sec.footer.paragraphs[0]
footer_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
fr = footer_p.add_run("VideoFlow  ·  2026-12-22  ·  内部周会资料")
set_run_font(fr, size=8, color=MUTED)

add_para("信息流短视频自动生成项目", size=9.5, color=ORANGE, bold=True, space_after=0)
p = add_para("VideoFlow 周会汇报讲稿", size=25, color=INK, bold=True, space_after=2, line=1.1)
p = add_para("2026 年 12 月 22 日  ·  建议先用 3 分钟版，时间充足再按 PPT 展开", size=9.8, color=MUTED, space_after=9)
add_bottom_border(p, color="E1D7C8", size="6", space="4")

add_quote_box("一句话", "保留版式，只换文案；人负责判断，系统负责重复劳动。")

add_section_heading("1. 3 分钟版（可直接照念）")
opening = [
    "各位，今天用三分钟讲清楚 VideoFlow 这个项目：做什么、怎么做、其他人怎么用。",
    "第一，做什么。我们把一条已经验证过效果的招聘短视频版式，变成可复用的资产；以后有新岗位、新城市、新条件，只换文案，不重做版式。交付物不是一个播放按钮，而是可编辑的剪映草稿、预览和审核留痕。它不是文生视频，也不是自动发片机。",
    "第二，怎么做。一条流水线六道关：收片归档、拆解成原稿、出稿、飞书审核冻结、按位换字、交付通知。前端用原片和岗位事实，后端出审核通过的草稿。三个机制保证不跑偏：原稿和母版按版本冻结；只改审核通过的文字位，其余逐段比对；文字超宽或超行，系统直接停在排版待调整，不缩字也不裁字。",
    "第三，其他人怎么用。运营不用装环境，在飞书里看核实说明、改输出文案，先保存，再把文案审核选成人工审核通过。剪辑等进度到待人工审查，打开预览或草稿复核，人工审查填通过，最后人工发布。本机只需要一个负责人，维护一台电脑和一个监听窗口。文案审核和人工审查是两个关口，通过后的正文不要再改。",
    "最后说进展和边界。本周我们在隔离测试库跑通了：手动校正稿、飞书审核、自动换字、新草稿和完成通知；23 个文字位全部替换成功，单点改字只改 1 段，其余 22 段一致；大标题加全角字触发超宽，被系统拦下。但这次原稿是手动校正版，文案来自本地文件，没有走飞书 AI 字段；剪映 11.8 也还没实机打开、保存、重开。所以现在建议先试点，不直接切生产。",
    "请在座定三件事：一两条已授权素材、审核人和终检人、一次剪映实机验收。谢谢。",
]
for para in opening:
    add_para(para, size=10.5, color=INK, space_after=5)

add_section_heading("2. 8–10 分钟展开（按 PPT 页）")
page_notes = [
    ("P1", "开场：项目解决的是改稿慢、版式难复用、过程不可追溯；右侧是既有成片线已产出的业务样片。"),
    ("P2", "先给结论：版式是资产、文案是变量、审批是放行开关；请周会确认试点素材、审核与终检人、实机验收时段。"),
    ("P3", "做什么：把成品片拆成可编辑资产，再换新文案；边界是不自动发布、不替代事实核实、不承诺任意原片 1:1。"),
    ("P4", "怎么做：六道关，人只做“给依据、改稿、点通过”；V2.3 是日常入口，V2.5 仍在隔离验证。"),
    ("P5", "安全机制：版本冻结、最小改动、超宽/超行拦截；三组实测数字分别是 23/23、1 段改其余 22 段一致、1134/1080 px 被拦。"),
    ("P6", "本周证据：审核快照 → 通过 → 按位换字 → 新草稿 → 通知；同时讲清三项边界，尤其剪映实机仍是 JY_VERIFY_PENDING。"),
    ("P7", "运营四步：看依据、改文字、点通过、做终检；重点强调“先保存正文，再点通过”。"),
    ("P8", "分工与启动：一个本机负责人、一个飞书审核入口、一个剪映草稿入口；不要多人各装一套。"),
    ("P9", "边界与下一步：本周实机验收和审核视图收敛，下周 1–2 条真实素材试点，再决定是否切换生产。"),
    ("P10–P11", "附录：预判问答和演示路线；时间不够可以不讲。"),
]
add_table([("页", "一句话要点")] + page_notes, [2.0, 14.5], header=True, first_col_bold=True)

add_section_heading("3. 关键数字与统一口径")
add_table([
    ("数字 / 状态", "准确口径"),
    ("23 / 23", "全字段加字测试中，23 个可编辑文字位全部替换成功；测试在每段前加了半角字符 i。"),
    ("1 段 / 22 段一致", "单点改字测试只改 1 段，其余 22 段逐段比对与原文一致。"),
    ("1134 / 1080 px", "大标题加一个全角中文字后超出 1080 px，系统停在“排版待调整”，未生成新草稿。"),
    ("V2.3 / V2.5", "V2.3 是当前日常入口；V2.5 的换字链路本周在隔离测试库验证，尚未切换生产。"),
    ("JY_VERIFY_PENDING", "尚未在剪映 11.8 界面实际打开、改字、保存、重开；不要对外说实机验收已通过。"),
    ("不自动发布", "系统停在待人工审查；默认不上传成片；不代发作品。"),
], [4.2, 12.3], header=True, first_col_bold=True)

add_section_heading("4. 预判追问（简短回答）")
qa = [
    ("这是不是就是 AI 自动生成视频？", "不是随机生成。主线是把授权参考片还原成可编辑草稿，模型或人只改文字；版式、节奏和素材来自原片。"),
    ("现在能批量上吗？", "已有母版或可控版式的换稿可以先试点；任意原片全自动复刻还没验收，不能按批量自动上线去承诺。"),
    ("为什么不用现成的自动剪辑工具？", "现成工具多是从素材重新生成一条视频，很难稳定保留授权原片的版式、节奏和可编辑性。我们做的是剪映草稿层面的按位替换，能保留版本和审批边界。"),
    ("成本怎么样？", "当前还没做按条核算。主要成本是飞书 AI 额度、可选的 DeepSeek 等模型调用，以及本机算力；试点时逐条记录再给结论。"),
    ("会不会不小心发出去？", "不会。系统停在待人工审查，默认不上传成片，发布必须由人执行。"),
    ("出问题怎么回退？", "原稿、母版、快照、副本、成片都按版本保留；旧批准不会自动套到新稿。"),
    ("为什么审核要两步？", "文案审核保证上屏内容有依据；人工审查保证成片可交付。两步分开，避免文案通过后成片变了却没人发现。"),
    ("新版审核为什么更复杂？", "V2.5 按文字位改人工稿，并用只读快照锁定版本；更安全，但要减少跨表操作才能给运营日用。这是我们上线前要收敛的点。"),
]
for q, a in qa:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.3
    r1 = p.add_run("问：" + q + "  ")
    set_run_font(r1, size=10.2, color=INK, bold=True)
    r2 = p.add_run("答：" + a)
    set_run_font(r2, size=10.0, color=INK)

doc.save(OUT)
print("saved", OUT)
