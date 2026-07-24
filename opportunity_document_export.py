"""Render a Product Opportunity document from Markdown to DOCX or PDF.

This helper is intentionally launched with the bundled document runtime rather
than the FastAPI server interpreter, so the local canvas service stays light.
"""
from __future__ import annotations

import argparse
import html
import re
from pathlib import Path


def markdown_lines(text: str):
    for raw in str(text or '').replace('\r\n', '\n').split('\n'):
        yield raw.rstrip()


def build_docx(markdown: str, target: Path) -> None:
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)

    def set_font(run, size=11, color=None, bold=None):
        run.font.name = 'Microsoft YaHei'
        run._element.rPr.rFonts.set(qn('w:ascii'), 'Microsoft YaHei')
        run._element.rPr.rFonts.set(qn('w:hAnsi'), 'Microsoft YaHei')
        run._element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
        run.font.size = Pt(size)
        if color:
            run.font.color.rgb = RGBColor(*color)
        if bold is not None:
            run.bold = bold

    normal = doc.styles['Normal']
    normal.font.name = 'Microsoft YaHei'
    normal._element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.25

    heading_sizes = {1: 16, 2: 13, 3: 12}
    for level in (1, 2, 3):
        style = doc.styles[f'Heading {level}']
        style.font.name = 'Microsoft YaHei'
        style._element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
        style.font.size = Pt(heading_sizes[level])
        style.font.color.rgb = RGBColor(46, 116, 181) if level < 3 else RGBColor(31, 77, 120)
        style.paragraph_format.space_before = Pt({1: 18, 2: 14, 3: 10}[level])
        style.paragraph_format.space_after = Pt({1: 10, 2: 7, 3: 5}[level])

    first_title = True
    for line in markdown_lines(markdown):
        if not line.strip():
            continue
        heading = re.match(r'^(#{1,3})\s+(.+)$', line)
        if heading:
            level = len(heading.group(1))
            content = heading.group(2).strip()
            if level == 1 and first_title:
                paragraph = doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                paragraph.paragraph_format.space_before = Pt(0)
                paragraph.paragraph_format.space_after = Pt(10)
                set_font(paragraph.add_run(content), size=20, color=(11, 37, 69), bold=True)
                first_title = False
            else:
                paragraph = doc.add_paragraph(style=f'Heading {level}')
                paragraph.add_run(content)
            continue
        first_title = False
        bullet = re.match(r'^\s*[-*]\s+(.+)$', line)
        if bullet:
            paragraph = doc.add_paragraph(style='List Bullet')
            paragraph.paragraph_format.space_after = Pt(4)
            paragraph.paragraph_format.line_spacing = 1.25
            set_font(paragraph.add_run(bullet.group(1).strip()), size=11)
            continue
        numbered = re.match(r'^\s*(\d+)[.)]\s+(.+)$', line)
        if numbered:
            paragraph = doc.add_paragraph(style='List Number')
            paragraph.paragraph_format.space_after = Pt(4)
            paragraph.paragraph_format.line_spacing = 1.25
            set_font(paragraph.add_run(numbered.group(2).strip()), size=11)
            continue
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.paragraph_format.line_spacing = 1.25
        set_font(paragraph.add_run(line), size=11)
    doc.save(target)


def build_pdf(markdown: str, target: Path) -> None:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    doc = SimpleDocTemplate(str(target), pagesize=letter, rightMargin=inch, leftMargin=inch, topMargin=inch, bottomMargin=inch)
    body = ParagraphStyle('OpportunityBody', parent=getSampleStyleSheet()['BodyText'], fontName='STSong-Light', fontSize=10.5, leading=16, textColor=HexColor('#344054'), spaceAfter=7, alignment=TA_LEFT, wordWrap='CJK')
    title = ParagraphStyle('OpportunityTitle', parent=body, fontSize=20, leading=26, textColor=HexColor('#0B2545'), spaceAfter=12, fontName='STSong-Light')
    h1 = ParagraphStyle('OpportunityH1', parent=body, fontSize=16, leading=22, textColor=HexColor('#2E74B5'), spaceBefore=16, spaceAfter=8, fontName='STSong-Light')
    h2 = ParagraphStyle('OpportunityH2', parent=body, fontSize=13, leading=19, textColor=HexColor('#2E74B5'), spaceBefore=12, spaceAfter=6, fontName='STSong-Light')
    h3 = ParagraphStyle('OpportunityH3', parent=body, fontSize=12, leading=17, textColor=HexColor('#1F4D78'), spaceBefore=8, spaceAfter=4, fontName='STSong-Light')
    story = []
    first_title = True
    for line in markdown_lines(markdown):
        if not line.strip():
            story.append(Spacer(1, 3))
            continue
        heading = re.match(r'^(#{1,3})\s+(.+)$', line)
        if heading:
            level = len(heading.group(1)); content = html.escape(heading.group(2).strip())
            style = title if level == 1 and first_title else {1:h1, 2:h2, 3:h3}[level]
            story.append(Paragraph(content, style)); first_title = False; continue
        first_title = False
        bullet = re.match(r'^\s*[-*]\s+(.+)$', line)
        numbered = re.match(r'^\s*(\d+)[.)]\s+(.+)$', line)
        if bullet:
            story.append(Paragraph('&bull; ' + html.escape(bullet.group(1).strip()), body)); continue
        if numbered:
            story.append(Paragraph(html.escape(numbered.group(1) + '. ' + numbered.group(2).strip()), body)); continue
        story.append(Paragraph(html.escape(line), body))
    doc.build(story)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--format', choices=('docx', 'pdf'), required=True)
    args = parser.parse_args()
    source = Path(args.input).read_text(encoding='utf-8')
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    if args.format == 'docx':
        build_docx(source, target)
    else:
        build_pdf(source, target)
    print(target)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
