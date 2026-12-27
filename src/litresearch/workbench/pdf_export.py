"""A4 文献综述 PDF：嵌入中文字体、目录、页码和原文引注。"""

import html
import io
import os
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    LongTable,
    PageTemplate,
    Paragraph,
    Spacer,
    TableStyle,
)

from .manuscript import CITATION, inline_text, manuscript_tokens, publication_markdown


def font_name():
    name = "ResearchBody"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    path = Path(os.environ.get("LITRESEARCH_PDF_FONT", "C:/Windows/Fonts/msyh.ttc"))
    if not path.is_file() and "LITRESEARCH_PDF_FONT" not in os.environ:
        path = Path("C:/Windows/Fonts/simsun.ttc")
    if path.is_file():
        pdfmetrics.registerFont(TTFont(name, str(path), subfontIndex=0))
        return name
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


class ResearchDocument(BaseDocTemplate):
    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph) and flowable.style.name == "Section":
            key = getattr(flowable, "anchor", "")
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(flowable.getPlainText(), key, level=0)
            self.notify("TOCEntry", (0, flowable.getPlainText(), self.page, key))


def report_pdf(task):
    font = font_name()
    heading_font = font
    if font == "ResearchBody" and not os.environ.get("LITRESEARCH_PDF_FONT"):
        bold = Path("C:/Windows/Fonts/msyhbd.ttc")
        if bold.is_file():
            heading_font = "ResearchHeading"
            if heading_font not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(heading_font, str(bold), subfontIndex=0))
    body = ParagraphStyle(
        "Body",
        fontName=font,
        fontSize=10.5,
        leading=18,
        spaceAfter=9,
        wordWrap="CJK",
        textColor=colors.HexColor("#313237"),
    )
    small = ParagraphStyle(
        "Small",
        parent=body,
        fontSize=9,
        leading=14,
        firstLineIndent=0,
        textColor=colors.HexColor("#526078"),
    )
    heading = ParagraphStyle(
        "Section",
        parent=body,
        fontName=heading_font,
        textColor=colors.HexColor("#1b1c20"),
        fontSize=15,
        leading=23,
        spaceBefore=18,
        spaceAfter=12,
        keepWithNext=True,
        firstLineIndent=0,
    )
    subheading = ParagraphStyle("Subsection", parent=heading, fontSize=12, leading=19)
    title = ParagraphStyle(
        "Title",
        parent=body,
        fontSize=20,
        leading=28,
        spaceAfter=14,
        firstLineIndent=0,
        fontName=heading_font,
        textColor=colors.HexColor("#1b1c20"),
    )
    buffer = io.BytesIO()
    document = ResearchDocument(
        buffer,
        pagesize=A4,
        leftMargin=54,
        rightMargin=54,
        topMargin=54,
        bottomMargin=48,
        title=task["topic"],
        author="文献调研工作台",
    )

    def furniture(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawRightString(A4[0] - 54, 28, str(doc.page))
        canvas.restoreState()

    document.addPageTemplates(
        PageTemplate(
            id="paper",
            frames=[
                Frame(
                    54,
                    48,
                    A4[0] - 108,
                    A4[1] - 102,
                    leftPadding=0,
                    rightPadding=0,
                    topPadding=0,
                    bottomPadding=0,
                )
            ],
            onPage=furniture,
        )
    )

    state = task["state"]
    markdown = publication_markdown(state, task["topic"])
    _, tokens, targets = manuscript_tokens(markdown, state)
    cell_style = ParagraphStyle(
        "Cell",
        parent=small,
        fontSize=8.5,
        leading=12,
        spaceAfter=0,
        textColor=colors.HexColor("#212832"),
    )
    # 根据主字体的字形覆盖情况补齐数学字符，避免 PDF 出现空白。
    glyphs = getattr(pdfmetrics.getFont(font).face, "charToGlyph", {})
    fallback = Path("C:/Windows/Fonts/cambria.ttc")
    if glyphs and fallback.is_file():
        if "ResearchMath" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("ResearchMath", str(fallback), subfontIndex=0))
        math_glyphs = pdfmetrics.getFont("ResearchMath").face.charToGlyph
    else:
        math_glyphs = {}

    def escaped(text):
        return "".join(
            f'<font name="ResearchMath">{html.escape(c)}</font>'
            if ord(c) not in glyphs and ord(c) in math_glyphs
            else html.escape(c)
            for c in text
        )

    def paragraph(token, style):
        text = inline_text(token)
        anchor = token.meta.get("anchor")
        parts = [f'<a name="{anchor}"/>'] if anchor else []
        start = 0
        for match in CITATION.finditer(text):
            parts.append(escaped(text[start : match.start()]))
            target = targets.get(int(match[1]))
            label = match[0]
            if target:
                label = f'<link href="#{target}">{label}</link>'
            parts.append(f'<font color="#4056a1">{label}</font>')
            start = match.end()
        parts.append(escaped(text[start:]))
        return Paragraph("".join(parts), style)

    story = []
    table_rows = []
    in_table = False
    in_references = False
    section = 0
    for index, token in enumerate(tokens):
        if token.type == "table_open":
            in_table = True
            table_rows = []
        elif token.type == "tr_open":
            table_rows.append([])
        elif token.type == "table_close":
            in_table = False
            if not table_rows or not table_rows[0]:
                continue
            count = len(table_rows[0])
            widths = [106, 99, 85, 108, 89] if count == 5 else [487 / count] * count

            # 常规行整体换页，只有单行连同表头超过一页时才允许在单元格内分页。
            def row_height(row):
                return max(cell.wrap(width - 12, A4[1])[1] for cell, width in zip(row, widths)) + 10

            available = A4[1] - 102 - row_height(table_rows[0])
            oversized = any(row_height(row) > available for row in table_rows[1:])
            table = LongTable(
                table_rows, colWidths=widths, repeatRows=1, splitInRow=int(oversized), hAlign="LEFT"
            )
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f6f6f8")),
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#dadce2")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story += [table, Spacer(1, 10)]
        elif token.type == "inline":
            previous = tokens[index - 1]
            if in_table:
                table_rows[-1].append(paragraph(token, cell_style))
            elif previous.type == "heading_open":
                if previous.tag == "h1":
                    story.append(paragraph(token, title))
                elif previous.tag == "h2":
                    in_references = inline_text(token).strip() == "参考文献"
                    section += 1
                    item = paragraph(token, heading)
                    item.anchor = f"section-{section}"
                    story.append(item)
                else:
                    story.append(paragraph(token, subheading))
            elif inline_text(token).strip():
                story.append(paragraph(token, small if in_references else body))
        elif token.type in {"fence", "code_block"}:
            for line in token.content.splitlines():
                story.append(Paragraph(escaped(line), small))
    document.multiBuild(story)
    return buffer.getvalue()
