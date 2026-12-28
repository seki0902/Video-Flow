# -*- coding: utf-8 -*-
"""生成 VideoFlow 周会汇报 PPT。"""
from pathlib import Path
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.oxml.ns import qn
from pptx.oxml import parse_xml
from lxml import etree

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
OUT = BASE / "VideoFlow_周会汇报_2026-12-22.pptx"

# 视觉规范
BG = "F7F3EC"
WHITE = "FFFFFF"
INK = "112132"
INK_2 = "1B2D3E"
MUTED = "61707E"
BORDER = "E1D7C8"
ORANGE = "F05A34"
ORANGE_DARK = "CC3F1C"
ORANGE_SOFT = "FBE6DE"
ORANGE_BRIGHT = "FF8A66"
BLUE = "2457C5"
BLUE_SOFT = "E5EEFF"
TEAL = "0D8F7E"
TEAL_SOFT = "DCF3ED"
DARK = "0C1A29"
DARK_SOFT = "162E42"
LIGHT_TEXT = "D8E3EE"
MUTED_ON_DARK = "93A8BC"

FONT = "Microsoft YaHei"
MONO = "Consolas"

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
prs.core_properties.title = "VideoFlow 周会汇报（2026-12-22）"
prs.core_properties.subject = "信息流短视频自动生成项目"
prs.core_properties.author = "VideoFlow 项目组"

TOTAL = 11


def rgb(hex_str):
    return RGBColor.from_string(hex_str)


def set_east_asian(run, typeface=FONT):
    rpr = run._r.get_or_add_rPr()
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(rpr, qn("a:ea"))
        latin = rpr.find(qn("a:latin"))
        if latin is not None:
            latin.addnext(ea)
    ea.set("typeface", typeface)


def style_run(run, size=14, color=INK, bold=False, italic=False,
              latin_font=FONT, ea_font=FONT):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = rgb(color)
    run.font.name = latin_font
    set_east_asian(run, ea_font)


def add_text(slide, x, y, w, h, text, size=14, color=INK, bold=False,
             align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, line_spacing=1.12,
             italic=False, latin_font=FONT, ea_font=FONT, margins=(0, 0, 0, 0)):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left, tf.margin_top, tf.margin_right, tf.margin_bottom = [Inches(v) for v in margins]
    lines = str(text).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        p.space_before = Pt(0)
        p.space_after = Pt(0)
        r = p.add_run()
        r.text = line
        style_run(r, size=size, color=color, bold=bold, italic=italic,
                  latin_font=latin_font, ea_font=ea_font)
    return box


def add_runs(slide, x, y, w, h, runs, size=14, align=PP_ALIGN.LEFT,
             anchor=MSO_ANCHOR.TOP, line_spacing=1.08):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_top = tf.margin_right = tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = align
    p.line_spacing = line_spacing
    p.space_before = Pt(0)
    p.space_after = Pt(0)
    for item in runs:
        text, color, bold = item[0], item[1], item[2]
        font = item[3] if len(item) > 3 else FONT
        r = p.add_run()
        r.text = text
        style_run(r, size=size, color=color, bold=bold, latin_font=font, ea_font=FONT)
    return box


def add_rect(slide, x, y, w, h, fill=None, line=None, line_width=0.8,
             shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08, dash=None):
    shp = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.shadow.inherit = False
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = rgb(fill)
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = rgb(line)
        shp.line.width = Pt(line_width)
        if dash is not None:
            shp.line.dash_style = dash
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            shp.adjustments[0] = radius
        except Exception:
            pass
    return shp


def add_line(slide, x1, y1, x2, y2, color=BORDER, width=0.8, dash=None):
    line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    line.line.color.rgb = rgb(color)
    line.line.width = Pt(width)
    if dash is not None:
        line.line.dash_style = dash
    return line


def add_pill(slide, x, y, w, h, text, fill, color, size=10.5, bold=True, line=None):
    add_rect(slide, x, y, w, h, fill=fill, line=line, radius=0.5)
    add_text(slide, x, y + 0.01, w, h - 0.01, text, size=size, color=color, bold=bold,
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.0)


def add_number(slide, x, y, d, n, fill, color=WHITE, size=12):
    add_rect(slide, x, y, d, d, fill=fill, line=None, shape=MSO_SHAPE.OVAL)
    add_text(slide, x, y + 0.005, d, d - 0.005, str(n), size=size, color=color, bold=True,
             align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.0)


def add_header(slide, eyebrow, title, subtitle, appendix=False):
    add_text(slide, 0.65, 0.36, 11.0, 0.24, eyebrow, size=9.5, color=ORANGE, bold=True)
    add_text(slide, 0.65, 0.6, 12.0, 0.62, title, size=28, color=INK, bold=True, line_spacing=1.0)
    add_text(slide, 0.65, 1.25, 11.9, 0.4, subtitle, size=12.5, color=MUTED, line_spacing=1.05)
    if appendix:
        add_pill(slide, 11.72, 0.42, 0.97, 0.31, "附录", "ECE4D8", MUTED, size=9.5)
    # 页眉装饰
    add_rect(slide, 0.65, 0.30, 0.32, 0.045, fill=ORANGE, line=None, shape=MSO_SHAPE.RECTANGLE, radius=0)


def add_footer(slide, idx):
    add_line(slide, 0.65, 7.12, 12.68, 7.12, color=BORDER, width=0.55)
    add_text(slide, 0.65, 7.18, 8.4, 0.2, "VideoFlow  ·  信息流短视频自动生成项目  ·  内部周会", size=8.2, color=MUTED)
    add_text(slide, 11.35, 7.18, 1.33, 0.2, f"{idx:02d} / {TOTAL:02d}", size=8.2, color=MUTED, align=PP_ALIGN.RIGHT)


def add_notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text.strip()


def new_slide(bg=BG):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(bg)
    return slide


def add_card(slide, x, y, w, h, fill=WHITE, line=BORDER, radius=0.07):
    return add_rect(slide, x, y, w, h, fill=fill, line=line, line_width=0.75, radius=radius)


def add_bullets(slide, x, y, w, items, size=12.3, color=INK, bullet_color=ORANGE,
                row_h=0.38, bold_first=False):
    for i, item in enumerate(items):
        cy = y + i * row_h
        add_text(slide, x, cy - 0.005, 0.18, 0.28, "•", size=size + 1, color=bullet_color, bold=True)
        add_text(slide, x + 0.2, cy, w - 0.2, row_h - 0.05, item, size=size, color=color, bold=bold_first)


# ----------------------------------------------------------------------------
# 01 Cover
# ----------------------------------------------------------------------------
s = new_slide(DARK)
# 装饰
add_rect(s, 8.05, -1.7, 6.9, 6.9, fill="102536", line=None, shape=MSO_SHAPE.OVAL)
add_rect(s, 10.65, 3.35, 4.2, 4.2, fill="122B3B", line=None, shape=MSO_SHAPE.OVAL)
add_text(s, 0.72, 0.48, 7.2, 0.3, "信息流短视频自动生成项目  /  周会汇报", size=10, color=MUTED_ON_DARK, bold=True)
add_runs(s, 0.68, 0.89, 7.1, 1.15, [("Video", "FFFFFF", True), ("Flow", ORANGE_BRIGHT, True)], size=58)
add_text(s, 0.72, 2.03, 7.2, 1.25, "保留版式，只换文案。", size=29, color=WHITE, bold=True, line_spacing=1.0)
add_text(s, 0.72, 2.68, 7.3, 0.82, "把一条参考片，变成一条\n可交付的招聘短视频草稿。", size=22, color="E5EDF5", line_spacing=1.15)
add_text(s, 0.72, 3.85, 7.0, 0.4, "人负责判断，系统负责重复劳动。", size=17, color="B9C9D8")
add_text(s, 0.72, 4.3, 7.0, 0.36, "不自动发布  ·  不替代事实核查  ·  不承诺任意原片 1:1 复刻", size=11.8, color=MUTED_ON_DARK)

chips = [("可编辑剪映草稿", 1.72), ("飞书审核留痕", 1.52), ("版本可回溯", 1.32)]
cx = 0.72
for label, cw in chips:
    add_pill(s, cx, 5.05, cw, 0.38, label, "122B3C", "D6E2EE", size=10.6, line="23465A")
    cx += cw + 0.18

add_text(s, 0.72, 6.28, 6.8, 0.28, "2026.12.22  ·  周会  ·  本机工作版", size=11, color=MUTED_ON_DARK)
add_text(s, 0.72, 6.64, 7.2, 0.28, "业务样片：元气森林 / 百度  ·  1080 × 1440  ·  30 fps", size=10.3, color="71899D")

# 右侧三张真实样片卡
add_text(s, 8.42, 0.58, 4.2, 0.25, "已有业务样片", size=10, color=MUTED_ON_DARK, bold=True)
card_positions = [
    ("card2.png", 8.47, 1.05, 2.03, -5.0),
    ("card3.png", 10.34, 0.94, 2.03, 4.5),
    ("card1.png", 9.28, 2.02, 2.22, 0.0),
]
for name, x, y, w, rot in card_positions:
    pic = s.shapes.add_picture(str(ASSETS / name), Inches(x), Inches(y), width=Inches(w))
    pic.rotation = rot
add_pill(s, 8.62, 5.42, 1.48, 0.34, "2 条样片已认可", "1A3B4A", "9DDCCB", size=9.6, line="2A5260")
add_text(s, 8.47, 5.92, 4.25, 0.55, "真实成片画面；不是效果示意图。\n既有成片线（V2.3）产出。", size=9.6, color="7D93A6", line_spacing=1.15)
add_notes(s, """
建议总时长 10–12 分钟；若只有 6 分钟，只讲第 2、4、6、7、9 页。开场 30 秒：
这个项目解决的是信息流短视频“改稿慢、版式难复用、过程不可追溯”的问题。一句话——保留版式，只换文案；人负责判断，系统负责重复劳动。
右侧是现有日常成片线已经产出的招聘样片（元气森林、百度），用户已认可剪辑效果。注意口径：这两条是既有成片线（V2.3）的业务样片，不是本周新换字链路的最终输出。
""")

# ----------------------------------------------------------------------------
# 02 Executive summary
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "01 / 先给结论", "版式是资产，文案是变量，审批是放行开关",
           "给周会的一句话：我们做的不是“AI 随机生成视频”，而是一条能被审核、能被复用的生产线。")

card_data = [
    dict(x=0.65, fill=WHITE, label="做什么", no="01", title="把版式做成资产",
         body="把已验证的版式做成可复用资产；\n新任务只换文案，不重做版式。",
         tag="输出：草稿 / 预览 / 版本", tag_fill=BLUE_SOFT, tag_color=BLUE, dark=False),
    dict(x=4.74, fill=DARK, label="本周到哪", no="02", title="只改字链路跑通",
         body="手动校正稿 → 飞书审核 → 自动换字；\n23/23 个文字位验证成功。",
         tag="测试库隔离 · 未切生产", tag_fill="1D3B45", tag_color="93D8CA", dark=True),
    dict(x=8.83, fill=WHITE, label="其他人怎么用", no="03", title="运营审稿，剪辑复核",
         body="运营在飞书看依据、改稿、点通过；\n剪辑在剪映复核。系统不自动发布。",
         tag="无需安装 · 不写代码", tag_fill=ORANGE_SOFT, tag_color=ORANGE_DARK, dark=False),
]
for d in card_data:
    add_card(s, d["x"], 1.9, 3.85, 2.62, fill=d["fill"], line=None if d["dark"] else BORDER)
    label_color = ORANGE_BRIGHT if d["dark"] else ORANGE
    title_color = WHITE if d["dark"] else INK
    body_color = "C6D5E3" if d["dark"] else INK_2
    add_text(s, d["x"] + 0.27, 2.09, 2.5, 0.28, d["label"], size=11.2, color=label_color, bold=True)
    add_text(s, d["x"] + 2.92, 2.04, 0.62, 0.42, d["no"], size=22, color=("385469" if d["dark"] else "CDBFB0"),
             bold=True, align=PP_ALIGN.RIGHT, latin_font="Arial", ea_font=FONT)
    add_text(s, d["x"] + 0.27, 2.45, 3.25, 0.36, d["title"], size=18.5, color=title_color, bold=True)
    add_text(s, d["x"] + 0.27, 2.92, 3.26, 1.0, d["body"], size=12.6, color=body_color, line_spacing=1.18)
    add_pill(s, d["x"] + 0.27, 4.0, 2.0 if len(d["tag"]) > 12 else 1.62, 0.3, d["tag"], d["tag_fill"], d["tag_color"], size=9.8)

add_rect(s, 0.65, 4.83, 12.03, 1.24, fill=INK, line=None)
add_text(s, 0.95, 4.99, 1.42, 0.28, "周会请确认", size=12, color=ORANGE_BRIGHT, bold=True)
ask_items = [
    ("①", "1–2 条真实授权素材试点"),
    ("②", "1 位审核人 + 1 位终检人"),
    ("③", "一次剪映 11.8 实机验收"),
]
for i, (n, text) in enumerate(ask_items):
    ax = 2.42 + i * 3.42
    add_text(s, ax, 4.93, 0.25, 0.36, n, size=18, color=ORANGE_BRIGHT, bold=True)
    add_text(s, ax + 0.3, 4.98, 3.0, 0.35, text, size=14.3, color=WHITE, bold=True)

add_text(s, 0.65, 6.33, 12.05, 0.5,
         "现状：现有日常线（V2.3）继续运行；本周新链路（V2.5）只在隔离验证环境验收，尚未切换生产。",
         size=11.2, color=MUTED)
add_footer(s, 2)
add_notes(s, """
如果只记一页，就记这一页。三个结论：
1）做什么：把已验证的版式沉淀成可复用的剪映草稿，新任务按文字位换稿；
2）本周到哪：只改字链路在隔离测试库跑通，23/23 个文字位验证成功；
3）其他人怎么用：运营在飞书审稿，剪辑在剪映复核，本机负责人维护监听；不自动发布。
最后请周会确认三件事：试点素材、审核与终检的人、剪映 11.8 的实机验收时段。
口径提醒：V2.3 是现在日常在用的线，V2.5 是本周在验证的新链路，还没切生产。
""")

# ----------------------------------------------------------------------------
# 03 What
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "02 / 做什么", "做什么：把成品片拆成可编辑资产，再换上新文案",
           "输入：已授权参考片 + 岗位事实与来源；输出：新的剪映草稿、预览和审核留痕。")

# 公式式三块
add_card(s, 0.65, 1.82, 3.38, 2.02, fill=WHITE)
add_text(s, 0.92, 2.0, 2.2, 0.26, "版式", size=11.2, color=BLUE, bold=True)
add_text(s, 0.92, 2.28, 2.8, 0.55, "保留", size=28, color=INK, bold=True)
add_text(s, 0.92, 2.86, 2.82, 0.74, "文字位置、字号、颜色、\n节奏、动效与分层素材。", size=13, color=INK_2, line_spacing=1.18)
add_pill(s, 0.92, 3.55, 1.22, 0.25, "来自授权原片", BLUE_SOFT, BLUE, size=8.8)
add_text(s, 4.13, 2.55, 0.35, 0.48, "＋", size=28, color=MUTED, bold=True, align=PP_ALIGN.CENTER)

add_card(s, 4.56, 1.82, 3.38, 2.02, fill=ORANGE_SOFT, line=None)
add_text(s, 4.83, 2.0, 2.2, 0.26, "文案", size=11.2, color=ORANGE_DARK, bold=True)
add_text(s, 4.83, 2.28, 2.8, 0.55, "按位替换", size=26, color=INK, bold=True)
add_text(s, 4.83, 2.86, 2.82, 0.74, "标题、正文、行动引导；\n模型或人工改，逐位审核。", size=13, color=INK_2, line_spacing=1.18)
add_pill(s, 4.83, 3.55, 1.24, 0.25, "事实依据单列", "F8D5C8", ORANGE_DARK, size=8.8)
add_text(s, 8.04, 2.68, 0.45, 0.4, "→", size=25, color=ORANGE, bold=True, align=PP_ALIGN.CENTER)

add_card(s, 8.48, 1.82, 4.2, 2.02, fill=DARK, line=None)
add_text(s, 8.75, 2.0, 2.5, 0.26, "可交付物", size=11.2, color=ORANGE_BRIGHT, bold=True)
add_text(s, 8.75, 2.26, 3.5, 0.5, "新的剪映草稿", size=25, color=WHITE, bold=True)
add_text(s, 8.75, 2.82, 3.45, 0.74, "文字可改、底片/原声分层；\n旧版保留，交付可追溯。", size=12.8, color="C9D7E5", line_spacing=1.18)
add_pill(s, 8.75, 3.55, 1.36, 0.25, "不自动发布", "1A3B45", "93D8CA", size=8.8)

# 三类资产
asset_cards = [
    ("01", "原稿资产", "可编辑工程：文字、底片、原声分层；源文件和版本都保留。"),
    ("02", "文案资产", "每个文字位有 ID、原文和样式约束；AI 或人只改文字。"),
    ("03", "审批资产", "只读快照 + 审核人 + 时间 + 版本；改过就要重新确认。"),
]
for i, (no, title, body) in enumerate(asset_cards):
    ax = 0.65 + i * 4.095
    add_card(s, ax, 4.12, 3.86, 1.52, fill="F1EBE2", line=None)
    add_text(s, ax + 0.23, 4.28, 0.35, 0.3, no, size=15, color=ORANGE, bold=True, latin_font="Arial")
    add_text(s, ax + 0.63, 4.27, 2.9, 0.3, title, size=15.2, color=INK, bold=True)
    add_text(s, ax + 0.23, 4.7, 3.4, 0.76, body, size=12.2, color=INK_2, line_spacing=1.18)

add_rect(s, 0.65, 5.92, 12.03, 0.62, fill="F1E8DC", line=None)
add_text(s, 0.86, 6.04, 1.2, 0.26, "项目边界", size=10.6, color=ORANGE_DARK, bold=True)
add_text(s, 1.88, 6.02, 10.55, 0.28,
         "不自动发布  ·  不替代事实核实  ·  不承诺任意复杂原片 1:1 复刻", size=12.2, color=INK_2)
add_footer(s, 3)
add_notes(s, """
讲清“做什么”：我们不是做一个文生视频工具，而是把已经验证过效果的原片版式，拆成可编辑的剪映草稿资产；以后换新岗位、新城市、新条件时，只替换文案，不重做版式。
版式 = 位置、字号、颜色、节奏、动效和分层素材，是资产。文案 = 标题、正文、行动引导，是变量。审批快照是放行开关。
三类资产：原稿资产、文案资产、审批资产。边界也要先说：系统不自动发布，不替代事实核实，也不承诺任意复杂原片都能 1:1 复刻。
""")

# ----------------------------------------------------------------------------
# 04 How
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "03 / 怎么做", "怎么做：六道关，一条可审核的生产线",
           "系统做重复劳动，人只在关键点做判断；现有日常线 V2.3 与验证线 V2.5 共用这条思路。")

steps = [
    ("01", "接入与归档", "专属下载夹；稳定 12 秒后归档；按内容去重；保留原件与事实依据。", "系统 + 运营", BLUE, BLUE_SOFT),
    ("02", "拆解成原稿", "识别文字位、底图、时长与节奏，生成可编辑原稿或工程。", "系统", BLUE, BLUE_SOFT),
    ("03", "出稿与核对", "AI 按文字位写稿，或人工改稿；核实说明与上屏文案分开。", "AI + 人", ORANGE, ORANGE_SOFT),
    ("04", "审核并冻结", "生成只读快照；看合稿、改文字；只对当前版本点通过。", "人 + 飞书", ORANGE, ORANGE_SOFT),
    ("05", "按位换字", "只改批准的文字位，保留其他内容和样式；超宽/超行先拦截。", "系统", BLUE, BLUE_SOFT),
    ("06", "交付与通知", "输出草稿副本和预览；发飞书通知；保留旧版，不自动发布。", "系统", TEAL, TEAL_SOFT),
]
for i, (no, title, body, tag, tag_color, tag_fill) in enumerate(steps):
    row, col = divmod(i, 3)
    x = 0.65 + col * 4.095
    y = 1.78 + row * 2.0
    add_card(s, x, y, 3.86, 1.78, fill=WHITE)
    add_number(s, x + 0.22, y + 0.2, 0.38, no, tag_color, size=11.2)
    add_text(s, x + 0.72, y + 0.19, 2.8, 0.32, title, size=16.2, color=INK, bold=True)
    add_text(s, x + 0.22, y + 0.67, 3.4, 0.74, body, size=12.2, color=INK_2, line_spacing=1.17)
    add_pill(s, x + 0.22, y + 1.4, 1.3, 0.25, tag, tag_fill, tag_color, size=8.8)

# 行间小箭头
for row in range(2):
    yy = 1.78 + row * 2.0 + 0.86
    for col in range(2):
        ax = 0.65 + col * 4.095 + 3.9
        arrow = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(ax), Inches(yy), Inches(0.16), Inches(0.16))
        arrow.shadow.inherit = False
        arrow.fill.solid()
        arrow.fill.fore_color.rgb = rgb("C5B9AA")
        arrow.line.fill.background()

add_text(s, 0.65, 5.78, 4.6, 0.25, "人只做三件事：给依据  ·  改稿  ·  点通过", size=11.8, color=INK, bold=True)
legend = [("系统自动", BLUE), ("人工决定", ORANGE), ("飞书协作", TEAL)]
lx = 7.15
for label, color in legend:
    add_rect(s, lx, 5.84, 0.1, 0.1, fill=color, line=None, shape=MSO_SHAPE.OVAL)
    add_text(s, lx + 0.16, 5.79, 1.0, 0.24, label, size=10.2, color=MUTED)
    lx += 1.32

add_text(s, 0.65, 6.22, 12.03, 0.45,
         "当前状态：V2.3 为日常入口；V2.5 在隔离验证环境验收，尚未切换生产。",
         size=11.2, color=MUTED)
add_footer(s, 4)
add_notes(s, """
按六步过一遍：接入、拆解、出稿、审核、换字、交付。
现有日常线 V2.3 在前面略有不同：它用模板重排生成 MP4，并可选择生成剪映草稿；本周验证的 V2.5 是从原片/原稿还原可编辑草稿，审核通过后只改文字。两者共用下载归档、去重、飞书写稿/人工稿、审核、通知这些外层流程。
对同事来说不用记技术细节，只记三个动作：给依据、改稿、点通过。剩下的重复劳动由系统完成。
""")

# ----------------------------------------------------------------------------
# 05 Safety
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "04 / 怎么做", "怎么做：安全不靠小心，靠机制",
           "版式与文案分开管；批准的是哪一版，就只能改哪一版。")

# 顶部流程图
flow = [
    (0.82, "原稿 / 母版", "rev1 · 冻结摘要", WHITE, BORDER, INK),
    (4.72, "审核快照", "只读 · 绑定原稿版本", "F1E8DC", None, INK),
    (8.62, "换字副本", "v01 · 只改批准文字", DARK, None, WHITE),
]
for x, title, sub, fill, line, title_color in flow:
    add_card(s, x, 1.78, 3.1, 0.94, fill=fill, line=line)
    add_text(s, x + 0.22, 1.92, 2.65, 0.28, title, size=15.2, color=title_color, bold=True)
    add_text(s, x + 0.22, 2.26, 2.65, 0.25, sub, size=10.5, color=(MUTED if fill != DARK else "A9BDCE"))
for ax in (4.05, 7.95):
    arrow = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(ax), Inches(2.01), Inches(0.42), Inches(0.28))
    arrow.shadow.inherit = False
    arrow.fill.solid()
    arrow.fill.fore_color.rgb = rgb(ORANGE)
    arrow.line.fill.background()
add_text(s, 4.05, 2.34, 0.45, 0.22, "冻结", size=8.8, color=MUTED, align=PP_ALIGN.CENTER)
add_text(s, 7.92, 2.34, 0.5, 0.22, "校验", size=8.8, color=MUTED, align=PP_ALIGN.CENTER)

mechanisms = [
    ("1", "版本冻结", "原稿、母版、快照、副本各自留版本；快照绑定摘要，来源或母版变化，旧批准自动作废。"),
    ("2", "最小改动", "按文字轨、片段、素材 ID 定位；只改审核过的文本和样式区间，其余逐段比对。"),
    ("3", "两道闸门", "改完未重新确认不出片；超宽/超行停在《排版待调整》，不自动缩字、不裁字。"),
]
for i, (no, title, body) in enumerate(mechanisms):
    x = 0.65 + i * 4.095
    add_card(s, x, 3.02, 3.86, 2.05, fill=WHITE)
    add_number(s, x + 0.23, 3.2, 0.42, no, INK, size=12.5)
    add_text(s, x + 0.78, 3.19, 2.65, 0.32, title, size=16, color=INK, bold=True)
    add_text(s, x + 0.23, 3.73, 3.4, 1.16, body, size=12.4, color=INK_2, line_spacing=1.2)

stat_cards = [
    ("23 / 23", "个文字位可改", "全字段加字测试"),
    ("1 段", "其余 22 段一致", "单点改字测试"),
    ("1134 / 1080", "px · 超宽被拦截", "大标题加全角中文字"),
]
for i, (big, label, sub) in enumerate(stat_cards):
    x = 0.65 + i * 4.095
    add_card(s, x, 5.35, 3.86, 1.1, fill="EEF3F2", line=None)
    add_text(s, x + 0.22, 5.47, 2.35, 0.44, big, size=22.5, color=TEAL, bold=True, latin_font="Arial")
    add_text(s, x + 0.22, 5.94, 2.3, 0.26, label, size=11.2, color=INK, bold=True)
    add_text(s, x + 1.95, 5.57, 1.7, 0.28, sub, size=9.2, color=MUTED, align=PP_ALIGN.RIGHT)

add_text(s, 0.65, 6.66, 12.03, 0.28, "以上为验证环境的实测结果，不是设计目标。", size=10.2, color=MUTED)
add_footer(s, 5)
add_notes(s, """
这一页回答“为什么改了文案不会把版式弄坏”。三道机制：
1）版本冻结：原稿、母版、审核快照、换字副本各自留档；快照绑定项目摘要。来源或母版一变，旧批准自动作废，旧批准不能套到新稿。
2）最小改动：按文字轨/片段/素材 ID 定位，只改审核通过的文本和样式区间，其余逐段比对。单点测试里只改 1 段，其余 22 段完全一致。
3）两道闸门：改完必须重新确认才出片；按原字号测量，超宽/超行停在“排版待调整”，不自动缩字、不裁字。大标题加全角中文字触发 1134/1080 px 超宽，被系统挡下；换成半角字符才通过。
结论：安全不是靠操作员小心，而是靠系统边界。
""")

# ----------------------------------------------------------------------------
# 06 Evidence
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "05 / 本周验证", "本周验证：换字链路跑通了，全自动复刻还没",
           "隔离测试库  ·  手动校正稿作为原稿  ·  不碰生产素材库")

# 三组指标
metrics = [
    ("23 / 23", "个文字位全部替换", "全字段加字（+i）"),
    ("1 段", "其余 22 段一致", "单点改字测试"),
    ("1134 / 1080", "px 超宽被拦截", "大标题加全角中文字"),
]
for i, (big, label, sub) in enumerate(metrics):
    x = 0.65 + i * 2.35
    add_card(s, x, 1.78, 2.17, 1.22, fill=WHITE)
    add_text(s, x + 0.18, 1.9, 1.85, 0.42, big, size=20.5 if len(big) < 9 else 17.5,
             color=TEAL, bold=True, latin_font="Arial")
    add_text(s, x + 0.18, 2.35, 1.85, 0.26, label, size=10.7, color=INK, bold=True)
    add_text(s, x + 0.18, 2.65, 1.8, 0.22, sub, size=8.8, color=MUTED)

# 边界
add_rect(s, 0.65, 3.25, 6.9, 1.62, fill=ORANGE_SOFT, line=None)
add_text(s, 0.88, 3.39, 2.8, 0.26, "验证边界（必须一起讲）", size=11.2, color=ORANGE_DARK, bold=True)
add_bullets(s, 0.88, 3.72, 6.25, [
    "原稿是手动校正版，不是从原片自动拆解。",
    "文案来自本地 文案.json，未走飞书 DS 文案 AI 字段。",
    "未在剪映 11.8 界面打开、保存、重开；状态仍是 JY_VERIFY_PENDING。",
], size=10.9, color=INK_2, bullet_color=ORANGE, row_h=0.34)

# 通过路径
add_text(s, 0.65, 5.07, 3.0, 0.25, "实际跑通的链路", size=10.5, color=TEAL, bold=True)
nodes = [
    ("原稿", "23 段"), ("审核快照", "只读"), ("人工通过", "审核人"), ("换字副本", "逐段比对"), ("飞书通知", "已发送"),
]
for i, (label, sub) in enumerate(nodes):
    nx = 0.65 + i * 1.38
    add_number(s, nx + 0.14, 5.42, 0.28, "✓", TEAL, size=9.5)
    add_text(s, nx, 5.78, 1.28, 0.26, label, size=11.2, color=INK, bold=True)
    add_text(s, nx, 6.04, 1.28, 0.22, sub, size=9.4, color=MUTED)
    if i < len(nodes) - 1:
        add_line(s, nx + 0.45, 5.56, nx + 1.33, 5.56, color="B8CDC7", width=1.0)

# 右侧：实际完成通知
add_text(s, 7.9, 1.74, 3.9, 0.24, "实际完成通知（节选）", size=10.2, color=MUTED)
add_card(s, 7.9, 2.02, 4.78, 3.48, fill=DARK, line=None)
add_text(s, 8.17, 2.22, 4.2, 0.26, "飞书完成通知 · 新剪映草稿已生成", size=10.3, color=ORANGE_BRIGHT, bold=True)
add_line(s, 8.17, 2.58, 12.4, 2.58, color="294355", width=0.7)
rows = [
    ("片名", "i香港字节跳动", True),
    ("任务号", "V20261221-baa23ead36", False),
    ("版本", "v1", False),
    ("工程名", "VF_V20261221-baa23ead36_M002_v01", False),
    ("剪映实机验证", "JY_VERIFY_PENDING", False),
]
ry = 2.75
for label, value, big in rows:
    add_text(s, 8.17, ry, 1.0, 0.26, label, size=9.4, color="8299AC")
    is_code = label in ("任务号", "工程名") or value == "v1"
    color = "F2A58D" if value == "JY_VERIFY_PENDING" else "F1F5F9"
    add_text(s, 9.2, ry - 0.012, 3.2, 0.3, value, size=(12.7 if big else 10.8) if not is_code else 10.3,
             color=color, bold=big, latin_font=(MONO if is_code else FONT), ea_font=FONT)
    ry += 0.51
add_text(s, 8.17, 5.15, 4.15, 0.25, "待审提醒 + 完成通知均已收到", size=9.3, color="83BDAE")
add_text(s, 7.9, 5.65, 4.78, 0.5,
         "完成通知由交付模块发送；消息含草稿位置、版本和剪映实机状态。",
         size=9.7, color=MUTED, line_spacing=1.12)

add_text(s, 0.65, 6.55, 6.9, 0.28,
         "另：业务样片（元气森林 / 百度）已验证内容呈现，但属于既有成片线。",
         size=9.8, color=MUTED)
add_footer(s, 6)
add_notes(s, """
这是本周最硬的证据，但一定要带着边界讲。
测试任务 V20261221-baa23ead36，在隔离测试库运行，不碰生产素材库和原生产任务。原稿是手动校正版（23 个可编辑文字片段），不是从原片自动拆出来的。
验证了三组：① 全字段加字：23/23 个文字位全部替换成功；为了逐段核对，测试在每个文字位前加了半角字符 i，所以片名显示为“i香港字节跳动”；② 单点改字：只把第二页主标题的“扩招”改成“招聘”，其余 22 段逐段一致；③ 超宽保护：最大标题加一个全角中文字后 1134/1080 px 超宽，系统停在“排版待调整”，没有生成新草稿。
边界：改稿来自本地 文案.json，不是飞书 DS 文案 AI 字段；没有在剪映 11.8 界面打开、保存、重开，所以实机状态还是 JY_VERIFY_PENDING。业务样片（元气森林/百度）是旧成片线的成果，不能拿来证明新链路。
测试任务：https://ucnhmpe9xg0w.feishu.cn/base/VBwHbDCn3aNcf8sFgzgcVNLhnTR?table=tblYfFKraqQlIE2f&view=vewhNrcH4h&record=reczz28oDLCXel8d
审核快照：https://ucnhmpe9xg0w.feishu.cn/base/VBwHbDCn3aNcf8sFgzgcVNLhnTR?table=tblXKH35lBZbHYIB&view=vewg7oICTj&record=reczz28oDOt2LxeP
""")

# ----------------------------------------------------------------------------
# 07 How to use - operator
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "06 / 其他人怎么用", "运营只需记住 4 步：看依据、改文字、点通过、做终检",
           "当前日常入口（V2.3）已可用；不需要装 Python，不需要改代码。")

operator_steps = [
    ("01", "看依据", "收到飞书私信后，打开《文案审核视图》；先看《核实说明》和来源，核实说明不会进入画面。"),
    ("02", "改文字", "在《输出文案》里直接改标题、正文和结尾；每行对应一处上屏文字。"),
    ("03", "点通过", "先保存正文，再把《文案审核》选为《人工审核通过》；要重写就选《退回重写》。"),
    ("04", "做终检", "进度变为《待人工审查》后，打开《预览位置》《草稿位置》；在《人工审查》填《通过》。"),
]
for i, (no, title, body) in enumerate(operator_steps):
    y = 1.78 + i * 1.03
    add_number(s, 0.68, y + 0.02, 0.42, no, ORANGE if i == 2 else INK, size=11.8)
    add_text(s, 1.23, y - 0.02, 1.5, 0.31, title, size=15.2, color=INK, bold=True)
    add_text(s, 1.23, y + 0.33, 5.35, 0.56, body, size=11.8, color=INK_2, line_spacing=1.14)

add_rect(s, 0.65, 5.96, 6.25, 0.48, fill=ORANGE_SOFT, line=None)
add_text(s, 0.86, 6.05, 5.8, 0.28, "关键：先保存正文，再点通过；通过后别改正文，否则系统会要求重新确认。",
         size=10.6, color=ORANGE_DARK, bold=True)

# 右侧界面示意
add_text(s, 7.2, 1.71, 4.0, 0.23, "文案审核视图（界面示意）", size=9.8, color=MUTED)
add_card(s, 7.2, 1.98, 5.45, 4.35, fill=WHITE)
add_rect(s, 7.2, 1.98, 5.45, 0.5, fill=BLUE, line=None, radius=0.12)
add_rect(s, 7.2, 2.32, 5.45, 0.16, fill=BLUE, line=None, shape=MSO_SHAPE.RECTANGLE, radius=0)
add_text(s, 7.42, 2.09, 4.35, 0.27, "VF2制作任务  /  文案审核", size=11.4, color=WHITE, bold=True)
add_text(s, 8.4, 2.17, 3.9, 0.2, "字段以实际表为准", size=8.3, color="D7E4FF", align=PP_ALIGN.RIGHT)
# fields
add_text(s, 7.43, 2.62, 1.0, 0.22, "核实说明", size=9.2, color=MUTED)
add_text(s, 8.27, 2.62, 3.0, 0.22, "岗位来源已核对，未核实项已标注", size=10.0, color=INK_2)
add_text(s, 7.43, 3.0, 1.0, 0.22, "输出文案", size=9.2, color=MUTED)
add_rect(s, 7.43, 3.25, 4.95, 1.2, fill="F4F1EB", line=None)
add_text(s, 7.6, 3.37, 4.55, 0.9, "留学生找国内实习\n元气森林这岗能远程！\n评论【实习】领取岗位表", size=11.2, color=INK, line_spacing=1.22)
add_text(s, 7.43, 4.62, 1.0, 0.22, "文案审核", size=9.2, color=MUTED)
add_pill(s, 8.2, 4.57, 1.53, 0.3, "人工审核通过", TEAL_SOFT, TEAL, size=9.6)
add_text(s, 7.43, 5.03, 1.0, 0.22, "人工审查", size=9.2, color=MUTED)
add_pill(s, 8.2, 4.98, 0.72, 0.3, "通过", TEAL_SOFT, TEAL, size=9.6)
add_text(s, 7.43, 5.45, 1.0, 0.22, "草稿位置", size=9.2, color=MUTED)
add_text(s, 8.2, 5.44, 4.1, 0.44, "…\\VF_V20261221-…_M002_v01", size=9.4, color=INK_2, latin_font=MONO, ea_font=FONT)
add_text(s, 7.43, 5.92, 4.75, 0.22, "状态：进度 → 待人工审查 → 人工审查通过 → 已完成", size=9.1, color=MUTED)

add_text(s, 0.65, 6.62, 12.03, 0.4,
         "V2.5 验证中的审核：逐文字位改《人工稿》，只对最新《审核快照》点《通过》。当前运营入口不变，收敛后再切换。",
         size=9.7, color=MUTED)
add_footer(s, 7)
add_notes(s, """
这是给运营的日常操作，按 V2.3 现在的入口：
1）收到飞书私信后，打开 VF2制作任务的“文案审核”视图，先看核实说明和来源；
2）在“输出文案”直接改标题、正文、结尾，每行对应一个上屏文字；核实说明不进入画面；
3）先保存正文，再把“文案审核”选为“人工审核通过”；要重写就选“退回重写”；
4）进度变为待人工审查后，打开预览位置/草稿位置，复核后在“人工审查”填通过。
重点：通过后再改正文，系统会要求重新确认。完成状态也不会触发发布。
新版 V2.5 的审核更严格：文字位在《VF2文案核对》的“人工稿”里改，审批只对最新的《VF2审核快照》生效。这个体验还在收敛，当前先不改变运营入口。
日常文案审核视图：https://ucnhmpe9xg0w.feishu.cn/base/VBwHbDCn3aNcf8sFgzgcVNLhnTR?table=tblYfFKraqQlIE2f&view=vewhNrcH4h
""")

# ----------------------------------------------------------------------------
# 08 Roles
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "07 / 其他人怎么用", "怎么跑起来：一个人维护，三类人协作",
           "不要多人各装一套：维护一台机器、一个素材库、一张飞书表。")

# 入口条
entries = [
    ("运营 / 审核人", "飞书《文案审核》", ORANGE),
    ("本机负责人", "投片制作.cmd", BLUE),
    ("剪辑 / 发布", "通知里的《草稿位置》", TEAL),
]
for i, (role, entry, color) in enumerate(entries):
    x = 0.65 + i * 4.095
    add_card(s, x, 1.75, 3.86, 0.72, fill=WHITE, line=BORDER)
    add_text(s, x + 0.22, 1.86, 1.25, 0.23, role, size=9.4, color=MUTED)
    add_text(s, x + 0.22, 2.08, 3.35, 0.28, entry, size=13.6, color=color, bold=True)

roles = [
    ("运营 / 审核人", "提供授权视频与岗位来源；在飞书改稿、点通过；完成后做人工终检；不碰本机配置。", ORANGE, ORANGE_SOFT),
    ("本机负责人", "维护一台常开 Windows 电脑；安装/设置/启动监听；处理《待补文案》《排版待调整》。", BLUE, BLUE_SOFT),
    ("剪辑 / 发布", "打开草稿，调字号、节奏、配乐；导出并复核；由人决定是否发布。", TEAL, TEAL_SOFT),
]
for i, (title, body, color, soft) in enumerate(roles):
    x = 0.65 + i * 4.095
    add_card(s, x, 2.72, 3.86, 1.88, fill=WHITE)
    add_rect(s, x, 2.72, 3.86, 0.08, fill=color, line=None, shape=MSO_SHAPE.RECTANGLE, radius=0)
    add_text(s, x + 0.23, 2.96, 3.2, 0.31, title, size=15.6, color=INK, bold=True)
    add_text(s, x + 0.23, 3.38, 3.4, 0.95, body, size=12.1, color=INK_2, line_spacing=1.18)
    add_pill(s, x + 0.23, 4.21, 1.36, 0.24, "一个入口", soft, color, size=8.6)

# 运行清单
add_rect(s, 0.65, 4.94, 12.03, 1.52, fill="EEE8DE", line=None)
add_text(s, 0.91, 5.1, 3.5, 0.26, "本机运行清单", size=11.8, color=INK, bold=True)
add_text(s, 0.91, 5.47, 3.2, 0.24, "首次", size=9.3, color=MUTED)
add_text(s, 1.38, 5.44, 3.2, 0.3, "解压 → install.cmd → settings.cmd", size=10.5, color=INK, latin_font=MONO, ea_font=FONT)
add_text(s, 4.3, 5.47, 2.2, 0.24, "日常", size=9.3, color=MUTED)
add_text(s, 4.77, 5.44, 3.3, 0.3, "投片制作.cmd 启动监听", size=10.5, color=INK, bold=True, latin_font=MONO, ea_font=FONT)
add_text(s, 8.0, 5.47, 2.2, 0.24, "停止", size=9.3, color=MUTED)
add_text(s, 8.47, 5.44, 3.3, 0.3, "停止监听.cmd", size=10.5, color=INK, latin_font=MONO, ea_font=FONT)
add_text(s, 0.91, 5.93, 11.35, 0.4,
         "监听窗口要开着，电脑要联网；验证新链路请用独立测试库，不要改生产和素材库。",
         size=10.7, color=INK_2)
add_text(s, 0.65, 6.62, 12.03, 0.35,
         "换机：先解压整个文件夹，再双击 install.cmd；设置改动后重启监听。",
         size=9.8, color=MUTED)
add_footer(s, 8)
add_notes(s, """
分工一句话：一个人维护本机，运营和剪辑都只在飞书和剪映里协作。
运营/审核人：提供授权素材与岗位依据，飞书改稿、点通过、做人工终检，不碰本机配置。
本机负责人：一台常开的 Windows 电脑，负责安装、设置、启动/停止监听，处理“待补文案”“排版待调整”。
剪辑/发布：收到通知后打开草稿，精修字号/节奏/配乐，导出、复核并决定是否发布。
首次使用：解压 → install.cmd → settings.cmd；日常：投片制作.cmd 启动监听；停止：停止监听.cmd。监听窗口要保持开启，电脑要联网。
注意：验证 V2.5 使用独立测试库，别改生产素材库和正式任务。
""")

# ----------------------------------------------------------------------------
# 09 Boundaries and next
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "08 / 边界与下一步", "边界与下一步：先验收，再扩量",
           "能稳定交付什么，就承诺什么；不把验证链路说成全自动上线。")

add_card(s, 0.65, 1.78, 5.85, 2.85, fill=TEAL_SOFT, line=None)
add_text(s, 0.92, 1.96, 4.8, 0.32, "已确认  /  可用于试点", size=15.2, color=TEAL, bold=True)
add_bullets(s, 0.92, 2.44, 5.15, [
    "已有版式或手动校正母版 → 换稿",
    "飞书审核、审批与版本留存",
    "23/23 文字位替换、超宽拦截、完成通知",
    "现有招聘样片已验证内容呈现",
], size=12.4, color=INK_2, bullet_color=TEAL, row_h=0.44)

add_card(s, 6.83, 1.78, 5.85, 2.85, fill=ORANGE_SOFT, line=None)
add_text(s, 7.1, 1.96, 4.8, 0.32, "未验收  /  暂不承诺", size=15.2, color=ORANGE_DARK, bold=True)
add_bullets(s, 7.1, 2.44, 5.15, [
    "任意原片全自动 1:1 还原（字体、复杂动效、去字质量）",
    "剪映 11.8 打开、改字、保存、重开",
    "飞书 DS 文案 AI 自动写稿的整链路",
    "自动发布（始终人工）",
], size=12.4, color=INK_2, bullet_color=ORANGE, row_h=0.44)

# 下一步时间线
add_text(s, 0.65, 4.94, 3.0, 0.28, "下一步 3 步", size=11.0, color=INK, bold=True)
timeline = [
    ("本周", "剪映实机验收；收敛审核视图，减少跨表操作。", ORANGE),
    ("下周", "1–2 条真实授权素材，试点“手动校正母版换稿”。", BLUE),
    ("再下一周", "看返工次数、用时与审核通过率，决定是否切换生产。", TEAL),
]
for i, (when, what, color) in enumerate(timeline):
    x = 0.65 + i * 4.095
    add_card(s, x, 5.28, 3.86, 1.13, fill=WHITE)
    add_rect(s, x, 5.28, 0.08, 1.13, fill=color, line=None, shape=MSO_SHAPE.RECTANGLE, radius=0)
    add_text(s, x + 0.24, 5.42, 1.2, 0.26, when, size=10.5, color=color, bold=True)
    add_text(s, x + 0.24, 5.72, 3.38, 0.5, what, size=11.2, color=INK_2, line_spacing=1.15)

add_text(s, 0.65, 6.62, 12.0, 0.3,
         "周会需要支持：1 位审核人  ·  1 位终检人  ·  1 次剪映实机验收时段  ·  1–2 条已授权素材",
         size=10.6, color=INK, bold=True)
add_footer(s, 9)
add_notes(s, """
这一页定调，避免过度承诺。
已经确认的：已有版式或手动校正母版可以做换稿；飞书审核、快照、版本留存；23/23 换字、超宽拦截、完成通知；现有的元气森林/百度样片内容呈现得到认可。
还不能承诺的：任意原片全自动 1:1 复刻，因为字体、复杂动效、去字质量仍有缺口；剪映 11.8 的打开、改字、保存、重开还没有实机验收；飞书 DS 文案 AI 自动写稿的整链路还没有在最新验收里跑通；自动发布永远不做。
下一步三步：本周完成剪映实机验收并收敛审核视图；下周选 1–2 条真实授权素材，从手动校正母版换稿开始试点；再下一周根据返工次数、用时和审核通过率决定是否把新链路切到生产。
需要周会给的支持：一个审核人、一个终检人、一次剪映实机验收时段、1–2 条授权素材。
""")

# ----------------------------------------------------------------------------
# 10 FAQ
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "09 / 附录", "被追问时，这样答", "先把“能做什么”和“还没做什么”分开说。", appendix=True)

faqs = [
    ("这是 AI 自动生成视频吗？", "主线不是随机生成。把授权参考片还原成可编辑草稿，再按文字位改稿。"),
    ("现在能批量上吗？", "已有母版/可控版式的换稿可以试点；任意原片全自动复刻还没验收。"),
    ("其他人要装环境吗？", "不用。审核在飞书，精修在剪映；本机只留一个负责人维护监听。"),
    ("怎么防止事实写错？", "事实依据单列；核实说明不进片；系统标疑点，最终由人核实并点通过。"),
    ("会误发布吗？", "不会。系统停在待人工审查；默认不上传成片；不代发作品。"),
    ("出问题能回退吗？", "能。原稿、母版、快照、副本和成片按版本保留，旧版不覆盖。"),
]
for i, (q, a) in enumerate(faqs):
    row, col = divmod(i, 3)
    x = 0.65 + col * 4.095
    y = 1.8 + row * 2.24
    add_card(s, x, y, 3.86, 1.98, fill=WHITE)
    add_text(s, x + 0.24, y + 0.2, 0.35, 0.3, f"Q{i+1}", size=13.0, color=ORANGE, bold=True, latin_font="Arial")
    add_text(s, x + 0.24, y + 0.56, 3.35, 0.38, q, size=14.3, color=INK, bold=True, line_spacing=1.06)
    add_text(s, x + 0.24, y + 1.02, 3.38, 0.8, a, size=11.7, color=INK_2, line_spacing=1.17)

add_text(s, 0.65, 6.63, 12.03, 0.35,
         "一句话口径：我们做的是“可审核的版式换稿生产线”，不是“无人值守的自动发片机”。",
         size=11.0, color=ORANGE_DARK, bold=True)
add_footer(s, 10)
add_notes(s, """
附录页，时间不够可以跳过。几个高频追问：
- 是不是 AI 自动生成视频：不是随机生成，而是把授权参考片还原成可编辑草稿，再按位改稿；
- 能不能批量：已有母版或可控版式的换稿可以试点，任意原片全自动复刻还没验收；
- 别人要不要装环境：不用，飞书审稿，剪映精修，本机一个负责人维护；
- 怎么防事实错误：事实依据单列，核实说明不进片，系统标疑点，最终由人核实并点通过；
- 会不会误发布：不会，停在待人工审查，默认不上传成片；
- 能否回退：原稿、母版、快照、副本、成片都按版本保留。
""")

# ----------------------------------------------------------------------------
# 11 Demo route
# ----------------------------------------------------------------------------
s = new_slide()
add_header(s, "10 / 附录", "现场演示路线（3 分钟）", "建议只演示已验收部分；不要现场修改生产任务。", appendix=True)

demo_steps = [
    ("1", "飞书《文案审核视图》", "展示依据、输出文案、审核状态；点出“先保存再通过”。", 25),
    ("2", "飞书《审核快照》", "只读完整合稿、审核人、决定时间；说明旧快照批准会失效。", 65),
    ("3", "任务行 / 完成通知", "草稿位置已回填；核查提示仍在，提醒人工终检。", 105),
    ("4", "本机草稿目录", "对比原稿预览与换字副本：只改文字，底片/原声仍在。", 145),
]
for i, (no, title, body, mm) in enumerate(demo_steps):
    x = 0.65 + i * 3.06
    add_card(s, x, 1.78, 2.86, 2.65, fill=WHITE)
    add_number(s, x + 0.22, 1.98, 0.42, no, ORANGE if i in (0, 1) else BLUE, size=12.3)
    add_text(s, x + 0.22, 2.5, 2.4, 0.42, title, size=14.0, color=INK, bold=True, line_spacing=1.05)
    add_text(s, x + 0.22, 3.02, 2.4, 0.8, body, size=11.3, color=INK_2, line_spacing=1.17)
    add_pill(s, x + 0.22, 3.92, 0.6, 0.24, f"{mm // 60}:{mm % 60:02d}", "EEE8DE", MUTED, size=8.5)

add_card(s, 0.65, 4.72, 5.85, 1.75, fill=ORANGE_SOFT, line=None)
add_text(s, 0.92, 4.9, 4.9, 0.28, "演示前检查", size=12.0, color=ORANGE_DARK, bold=True)
add_bullets(s, 0.92, 5.26, 5.25, [
    "测试任务 / 快照记录还在，草稿目录没有被移动；",
    "不要现场审批生产任务，也不要删测试任务；",
    "网络、监听窗口、飞书权限都正常。",
], size=11.0, color=INK_2, bullet_color=ORANGE, row_h=0.32)

add_card(s, 6.83, 4.72, 5.85, 1.75, fill=BLUE_SOFT, line=None)
add_text(s, 7.1, 4.9, 4.9, 0.28, "如果实机验收还没过", size=12.0, color=BLUE, bold=True)
add_text(s, 7.1, 5.26, 5.2, 0.9,
         "别现场承诺剪映打开效果。只演示飞书审核、完成通知和草稿目录；等实机验收通过后再演示打开、改字、保存、重开。",
         size=11.0, color=INK_2, line_spacing=1.18)

add_text(s, 0.65, 6.66, 12.03, 0.3,
         "测试任务：V20261221-baa23ead36  ·  最终草稿：VF_V20261221-baa23ead36_M002_v01",
         size=9.3, color=MUTED, latin_font=MONO, ea_font=FONT)
add_footer(s, 11)
add_notes(s, """
演示备用。3 分钟路线：飞书文案审核视图 → 审核快照 → 任务行/完成通知 → 本机草稿目录，对比原稿预览与换字副本。
演示前确认：测试任务、快照记录还在；草稿目录没有被移动；网络、监听窗口、飞书权限正常；不要现场审批生产任务或删除测试记录。
如果剪映实机验收还没完成，不要现场承诺打开效果，只演示飞书和目录部分。等实机验收通过后再演示在剪映里打开、改字、保存、重开。
可用测试对象（如仍在）：任务 V20261221-baa23ead36；快照 S36d87787657e47f1b034；最终草稿 VF_V20261221-baa23ead36_M002_v01；原稿预览 VF_V20261221-baa23ead36_原稿_rev1。
""")

prs.save(OUT)
print("saved", OUT, "slides", len(prs.slides))
