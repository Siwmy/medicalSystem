from __future__ import annotations

import re
import argparse
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_MD = ROOT / "SYSTEM_DESIGN_IMPLEMENTATION_REPORT.md"
DEFAULT_OUT_DOCX = ROOT / "云边端协同智能医疗数据处理系统设计实现报告.docx"
ASSET_DIR = ROOT / "build" / "word_report_assets"
ARCH_IMG = ASSET_DIR / "architecture.png"


FONT_BODY = "Microsoft YaHei"
FONT_CODE = "Consolas"
BLUE = "2E74B5"
DARK_BLUE = "1F4D78"
TABLE_HEADER = "F2F4F7"
BORDER = "B8C2CC"


def set_run_font(run, font_name=FONT_BODY, size=None, bold=None, color=None):
    run.font.name = font_name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), font_name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = RGBColor.from_string(color)


def set_paragraph_spacing(paragraph, before=0, after=6, line=1.10):
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, v in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(v))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=BORDER):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        node = borders.find(qn(f"w:{edge}"))
        if node is None:
            node = OxmlElement(f"w:{edge}")
            borders.append(node)
        node.set(qn("w:val"), "single")
        node.set(qn("w:sz"), "6")
        node.set(qn("w:space"), "0")
        node.set(qn("w:color"), color)


def set_table_width(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_pr = table._tbl.tblPr
    tbl_w = tbl_pr.first_child_found_in("w:tblW")
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(sum(widths)))
    tbl_w.set(qn("w:type"), "dxa")

    tbl_grid = table._tbl.tblGrid
    if tbl_grid is None:
        tbl_grid = OxmlElement("w:tblGrid")
        table._tbl.insert(0, tbl_grid)
    for child in list(tbl_grid):
        tbl_grid.remove(child)
    for width in widths:
        grid_col = OxmlElement("w:gridCol")
        grid_col.set(qn("w:w"), str(width))
        tbl_grid.append(grid_col)

    for row in table.rows:
        for idx, cell in enumerate(row.cells):
            width = widths[min(idx, len(widths) - 1)]
            cell.width = width
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.first_child_found_in("w:tcW")
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.append(tc_w)
            tc_w.set(qn("w:w"), str(width))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER


def setup_document(doc: Document, header_text: str):
    section = doc.sections[0]
    section.orientation = WD_ORIENT.PORTRAIT
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT_BODY
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10

    for name, size, color, before, after in [
        ("Heading 1", 16, BLUE, 16, 8),
        ("Heading 2", 13, BLUE, 12, 6),
        ("Heading 3", 12, DARK_BLUE, 8, 4),
    ]:
        style = styles[name]
        style.font.name = FONT_BODY
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.line_spacing = 1.10

    for name in ("List Bullet", "List Number"):
        style = styles[name]
        style.font.name = FONT_BODY
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY)
        style.font.size = Pt(11)
        style.paragraph_format.left_indent = Inches(0.5)
        style.paragraph_format.first_line_indent = Inches(-0.25)
        style.paragraph_format.space_after = Pt(8)
        style.paragraph_format.line_spacing = 1.167

    header = section.header.paragraphs[0]
    header.text = header_text
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_paragraph_spacing(header, after=0)
    for run in header.runs:
        set_run_font(run, FONT_BODY, 9, color="666666")


def draw_text_center(draw, box, text, font, fill="#0B2545", line_gap=6):
    x1, y1, x2, y2 = box
    lines = text.split("\n")
    heights = [draw.textbbox((0, 0), line, font=font)[3] for line in lines]
    total_h = sum(heights) + line_gap * (len(lines) - 1)
    y = y1 + ((y2 - y1) - total_h) / 2
    for line, h in zip(lines, heights):
        w = draw.textbbox((0, 0), line, font=font)[2]
        draw.text((x1 + ((x2 - x1) - w) / 2, y), line, font=font, fill=fill)
        y += h + line_gap


def arrow(draw, start, end, color="#4B5563"):
    draw.line([start, end], fill=color, width=4)
    sx, sy = start
    ex, ey = end
    if ex >= sx:
        pts = [(ex, ey), (ex - 16, ey - 8), (ex - 16, ey + 8)]
    else:
        pts = [(ex, ey), (ex + 16, ey - 8), (ex + 16, ey + 8)]
    draw.polygon(pts, fill=color)


def create_architecture_image():
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1600, 900), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    try:
        title_font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 42)
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 28)
        small = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 22)
    except OSError:
        title_font = font = small = ImageFont.load_default()

    draw.text((70, 45), "云边端协同系统总体架构", font=title_font, fill="#0B2545")

    boxes = {
        "terminal": (70, 190, 380, 390),
        "broker": (470, 220, 710, 360),
        "edge": (800, 170, 1160, 410),
        "uploader": (820, 530, 1140, 690),
        "cloud": (1240, 190, 1530, 390),
        "storage": (1230, 540, 1540, 720),
    }
    colors = {
        "terminal": "#E8F2FF",
        "broker": "#F8FAFC",
        "edge": "#EBF7EF",
        "uploader": "#FFF7E6",
        "cloud": "#F0EDFF",
        "storage": "#F4F6F9",
    }
    texts = {
        "terminal": "终端\n智能手表 / ECG\n模拟采集与上报",
        "broker": "MQTT Broker\nMosquitto :1883",
        "edge": "边缘端\nMQTTHandler / Flask\n清洗、分析、告警、ECG 推理",
        "uploader": "CloudUploader\n脱敏、队列、批量上传、重试",
        "cloud": "云端 FastAPI\n接收上传\n查询 / 报告生成",
        "storage": "云端存储\nInfluxDB 时序\nMySQL 业务数据",
    }
    for key, box in boxes.items():
        draw.rounded_rectangle(box, radius=24, fill=colors[key], outline="#94A3B8", width=3)
        draw_text_center(draw, box, texts[key], font)

    arrow(draw, (380, 290), (470, 290))
    draw.text((405, 245), "telemetry/status", font=small, fill="#4B5563")
    arrow(draw, (710, 290), (800, 290))
    draw.text((725, 245), "health/device/#", font=small, fill="#4B5563")
    arrow(draw, (980, 410), (980, 530))
    draw.text((1000, 455), "处理结果", font=small, fill="#4B5563")
    arrow(draw, (1140, 610), (1240, 310))
    draw.text((1130, 445), "HTTP REST", font=small, fill="#4B5563")
    arrow(draw, (1390, 390), (1390, 540))
    draw.text((1410, 455), "写入/查询", font=small, fill="#4B5563")

    img.save(ARCH_IMG, quality=95)


def add_inline_markdown(paragraph, text, base_font=FONT_BODY, size=11):
    parts = re.split(r"(`[^`]+`)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(part[1:-1])
            set_run_font(run, FONT_CODE, size - 0.5, color="0B2545")
        else:
            run = paragraph.add_run(part)
            set_run_font(run, base_font, size)


def add_code_block(doc, text, language):
    if language == "mermaid":
        doc.add_picture(str(ARCH_IMG), width=Inches(6.35))
        cap = doc.add_paragraph("图 1 云边端协同系统总体架构")
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_paragraph_spacing(cap, before=3, after=8)
        for run in cap.runs:
            set_run_font(run, FONT_BODY, 9, color="666666")
        return

    table = doc.add_table(rows=1, cols=1)
    set_table_borders(table, color="DADCE0")
    set_table_width(table, [9360])
    cell = table.cell(0, 0)
    set_cell_shading(cell, "F7F9FB")
    para = cell.paragraphs[0]
    set_paragraph_spacing(para, after=0, line=1.0)
    for line_no, line in enumerate(text.rstrip().splitlines()):
        if line_no:
            para.add_run("\n")
        run = para.add_run(line)
        set_run_font(run, FONT_CODE, 8.5, color="1F2937")


def parse_table(lines, start):
    rows = []
    idx = start
    while idx < len(lines) and lines[idx].strip().startswith("|"):
        row = [cell.strip() for cell in lines[idx].strip().strip("|").split("|")]
        rows.append(row)
        idx += 1
    if len(rows) >= 2 and all(set(cell) <= {"-", ":"} for cell in rows[1]):
        rows.pop(1)
    return rows, idx


def add_table(doc, rows):
    if not rows:
        return
    cols = max(len(row) for row in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    set_table_borders(table)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    # Give narrow label/status columns less width while preserving the 9360 DXA total.
    if cols == 2:
        widths = [2600, 6760]
    elif cols == 3:
        widths = [1900, 2500, 4960]
    elif cols == 4:
        widths = [2100, 1600, 2600, 3060]
    else:
        base = 9360 // cols
        widths = [base] * cols
        widths[-1] += 9360 - sum(widths)
    set_table_width(table, widths)

    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            cell = table.cell(r_idx, c_idx)
            text = row[c_idx] if c_idx < len(row) else ""
            para = cell.paragraphs[0]
            set_paragraph_spacing(para, after=0, line=1.05)
            add_inline_markdown(para, text, size=9.3)
            if r_idx == 0:
                set_cell_shading(cell, TABLE_HEADER)
                for run in para.runs:
                    run.bold = True
            if c_idx < 2 and len(text) < 28:
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER

    spacer = doc.add_paragraph()
    set_paragraph_spacing(spacer, after=4)


def build_docx(source_md: Path, out_docx: Path, subtitle: str | None = None):
    create_architecture_image()
    markdown = source_md.read_text(encoding="utf-8")
    lines = markdown.splitlines()

    doc = Document()
    title = lines[0].lstrip("#").strip()
    setup_document(doc, title)

    title_para = doc.add_paragraph()
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_spacing(title_para, before=0, after=10)
    title_run = title_para.add_run(title)
    set_run_font(title_run, FONT_BODY, 22, bold=True, color="0B2545")

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_spacing(sub, after=18)
    sub_run = sub.add_run(subtitle or "基于 D:\\medical-system 项目源码与运行文档整理")
    set_run_font(sub_run, FONT_BODY, 10.5, color="666666")

    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_spacing(meta, after=24)
    meta_run = meta.add_run(f"生成日期：{date.today().isoformat()}")
    set_run_font(meta_run, FONT_BODY, 10.5, color="666666")

    in_code = False
    code_lang = ""
    code_lines = []
    i = 1
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        if stripped.startswith("```"):
            if not in_code:
                in_code = True
                code_lang = stripped[3:].strip()
                code_lines = []
            else:
                add_code_block(doc, "\n".join(code_lines), code_lang)
                in_code = False
                code_lang = ""
                code_lines = []
            i += 1
            continue

        if in_code:
            code_lines.append(raw)
            i += 1
            continue

        if not stripped:
            i += 1
            continue

        if stripped.startswith("|"):
            table_rows, next_i = parse_table(lines, i)
            add_table(doc, table_rows)
            i = next_i
            continue

        if stripped.startswith("### "):
            p = doc.add_paragraph(stripped[4:].strip(), style="Heading 3")
            p.style = doc.styles["Heading 3"]
            i += 1
            continue
        if stripped.startswith("## "):
            p = doc.add_paragraph(stripped[3:].strip(), style="Heading 2")
            p.style = doc.styles["Heading 2"]
            i += 1
            continue
        if stripped.startswith("# "):
            i += 1
            continue

        if re.match(r"^\d+\.\s+", stripped):
            text = re.sub(r"^\d+\.\s+", "", stripped)
            p = doc.add_paragraph(style="List Number")
            add_inline_markdown(p, text)
            i += 1
            continue

        if stripped.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            add_inline_markdown(p, stripped[2:].strip())
            i += 1
            continue

        p = doc.add_paragraph()
        set_paragraph_spacing(p, after=6, line=1.10)
        add_inline_markdown(p, stripped)
        i += 1

    doc.save(out_docx)
    print(out_docx)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE_MD)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DOCX)
    parser.add_argument("--subtitle", default=None)
    args = parser.parse_args()
    build_docx(args.source, args.out, args.subtitle)
