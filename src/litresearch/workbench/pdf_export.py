"""A4 文献综述 PDF：嵌入中文字体、目录、页码和实际覆盖图。"""

import html
import io
import os
import re
from pathlib import Path

from markdown_it import MarkdownIt
from reportlab.graphics.shapes import Drawing, Rect, String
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
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    TableStyle,
)


def publication_markdown(state):
    """仅整理阅读版；原始报告与证据数据保持完整，未知引用不静默丢弃。"""
    papers = state.get("papers", [])
    numbers = {paper["id"]: i + 1 for i, paper in enumerate(papers)}
    evidence = {e["id"]: e for e in state.get("evidence", [])}

    def references(match):
        ids = re.findall(r"\[(E-[^\]\s]+)\]", match.group())
        refs = sorted(
            {
                numbers[evidence[eid]["paper_id"]]
                for eid in ids
                if eid in evidence and evidence[eid]["paper_id"] in numbers
            }
        )
        unknown = any(
            eid not in evidence or evidence[eid]["paper_id"] not in numbers for eid in ids
        )
        return ("[" + ", ".join(map(str, refs)) + "]" if refs else "") + (
            "（引用待核验）" if unknown else ""
        )

    def clean(text):
        text = re.sub(r"(?:\[E-[^\]\s]+\][ \t]*)+", references, text)
        # 保留推断属性，去掉面向内部抽取的分类标签。
        return re.sub(
            r"【(直接证据[^】]*|综合推断[^】]*)】",
            lambda m: "综合分析认为，" if "推断" in m[1] else "",
            text,
        )

    parts = re.split(r"^##\s+(.+)$", state["report"], flags=re.M)
    sections = [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts), 2)]
    if not sections:
        return clean(state["report"])
    main, conclusion, refs, appendix = [], [], [], []
    for title, content in sections:
        if title == "摘要":
            if state.get("frontmatter"):
                main.append((title, clean(content)))
                continue
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
            keywords = next((p for p in paragraphs if p.startswith("关键词")), "")
            # 从已有文字提取完整句子，不调用模型，不增加未经验证的结论。
            sentences = []
            for paragraph in paragraphs:
                if paragraph.startswith("关键词"):
                    continue
                plain = clean(paragraph)
                plain = re.sub(r"\[[\d, ]+\]", "", plain).strip()
                for sentence in re.findall(r"[^。！？]+[。！？]|[^。！？]+$", plain):
                    sentence = sentence.strip()
                    if sentence and sum(map(len, sentences)) + len(sentence) <= 320:
                        sentences.append(sentence)
                    if len(sentences) >= 3:
                        break
                if len(sentences) >= 3:
                    break
            # 极长单句不截断以免改变含义，改用任务资料概述。
            abstract = "".join(sentences) or (
                f"本报告围绕所选主题，对 {len(papers)} 篇候选文献进行整理，"
                "按研究问题、方法、实验条件与局限开展比较。结论以实际取得的材料为依据。"
            )
            terms = []
            for term in re.split(r"[；;]", keywords.partition("：")[2]):
                term = re.sub(r"[（(].*?[）)]", "", term).split("的")[0].strip()
                if term and len(term) <= 30:
                    terms.append(term)
            main.append(
                (title, abstract + ("\n\n关键词：" + "；".join(terms[:5]) if terms else ""))
            )
        elif title == "调研范围与来源":
            lines = content.splitlines()
            main.append(
                (
                    "检索范围与分析方法",
                    clean("\n".join(line for line in lines if not line.startswith("- 检索来源"))),
                )
            )
            logs = [line for line in lines if line.startswith("- 检索来源")]
            if logs:
                appendix.append(("附录 A  检索记录", "\n".join(logs)))
        elif title == "证据索引":
            continue  # 根据结构化证据重新生成可读编号，避免内部 ID 外露。
        elif title == "文献比较":
            overview, separator, details = content.partition("### 研究方法与实验条件")
            main.append((title, clean(overview)))
            if separator and details.strip():
                appendix.append(("附录 C  方法与实验条件明细", clean(details)))
        elif title == "参考文献":
            if papers:
                entries = []
                for paper in papers:
                    authors = paper.get("authors", [])
                    byline = ", ".join(authors[:3]) + (", et al." if len(authors) > 3 else "")
                    entries.append(
                        f"[{numbers[paper['id']]}] "
                        + (byline + ". " if byline else "")
                        + f"{paper['title']}. "
                        f"{paper.get('year') or '年份未知'}. {paper.get('url', '')}"
                        + (f" DOI: {paper['doi']}" if paper.get("doi") else "")
                    )
                refs.append((title, "\n\n".join(entries)))
            else:
                refs.append((title, clean(content)))
        elif title == "结论与展望":
            conclusion.append((title, clean(content)))
        elif title == "局限与运行说明":
            appendix.append(("附录 B  阅读覆盖与核验说明", clean(content)))
        else:
            main.append((title, clean(content)))
    entries = []
    for paper in papers:
        for i, item in enumerate((e for e in evidence.values() if e["paper_id"] == paper["id"]), 1):
            location = f"第 {item['page']} 页" if item.get("page") else "摘要/示例段落"
            entries.append(
                f"[{numbers[paper['id']]}-{i}] 文献 [{numbers[paper['id']]}] · "
                f"{location} · {item.get('dimension', '')}\n\n{item.get('quote', '')}"
            )
    if entries:
        appendix.append(("附录 D  原文证据", "\n\n".join(entries)))
    if papers and not refs:
        refs.append(
            (
                "参考文献",
                "\n\n".join(
                    f"[{numbers[paper['id']]}] {paper['title']}. {paper.get('url', '')}"
                    for paper in papers
                ),
            )
        )
    return "\n\n".join(
        f"## {title}\n\n{content}" for title, content in main + conclusion + refs + sorted(appendix)
    )


def font_name():
    name = "ResearchSong"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    path = Path(os.environ.get("LITRESEARCH_PDF_FONT", "C:/Windows/Fonts/simsun.ttc"))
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
    body = ParagraphStyle(
        "Body",
        fontName=font,
        fontSize=10.5,
        leading=18,
        spaceAfter=9,
        wordWrap="CJK",
        firstLineIndent=21,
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
        alignment=1,
        fontName="Times-Roman" if task["topic"].isascii() else font,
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
        canvas.drawString(54, A4[1] - 30, "文献调研报告 / 可追溯研究初稿")
        canvas.drawRightString(A4[0] - 54, 28, str(doc.page))
        canvas.setStrokeColor(colors.HexColor("#dce2ea"))
        canvas.line(54, A4[1] - 36, A4[0] - 54, A4[1] - 36)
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

    def p(text, style=body):
        escaped = html.escape(html.unescape(text))
        if style is body:
            escaped = re.sub(
                r"\[(\d+(?:, \d+)*)\]",
                lambda m: (
                    '<super><font color="#46617d">['
                    + ", ".join(
                        f'<link href="#ref-{n}">{n}</link>'
                        if 1 <= int(n) <= len(state.get("papers", []))
                        else n
                        for n in m[1].split(", ")
                    )
                    + "]</font></super>"
                ),
                escaped,
            )
        return Paragraph(escaped, style)

    state = task["state"]
    story = [
        p(task["topic"], title),
        p("专题文献综述 · " + task.get("created", "")[:10], small),
        p(
            "合成演示：不代表真实文献或模型质量。"
            if task.get("request", {}).get("mode") == "demo"
            else "基于实际获取材料生成的研究初稿；引用与综合判断需人工核验。",
            small,
        ),
        Spacer(1, 6),
    ]
    papers = state.get("papers", [])
    coverage = []
    if papers:
        coverage.append(p("附录 E  文献与证据覆盖", heading))
        coverage[-1].anchor = "coverage"
        chart = Drawing(470, 38 + len(papers) * 25)
        counts = [
            sum(e["paper_id"] == paper["id"] for e in state.get("evidence", [])) for paper in papers
        ]
        maximum = max(counts + [1])
        for index, count in enumerate(counts):
            y = chart.height - 30 - index * 25
            chart.add(String(0, y, f"P{index + 1}", fontName=font, fontSize=10))
            chart.add(
                Rect(
                    36,
                    y - 2,
                    350 * count / maximum,
                    13,
                    fillColor=colors.HexColor("#49647f"),
                    strokeColor=None,
                )
            )
            chart.add(String(395, y, str(count), fontName=font, fontSize=10))
        coverage += [chart, p("图 1  各候选文献保留的证据条数（不是质量评分或实验性能）。", small)]
        for i, paper in enumerate(papers):
            level = state.get("readings", {}).get(paper["id"], {}).get("level", "unavailable")
            label = {
                "fulltext": "取得全文",
                "abstract": "仅摘要",
                "unavailable": "未纳入或不可读",
            }.get(level, level)
            coverage.append(p(f"P{i + 1} · {paper['title']} · {label}", small))
    tokens = (
        MarkdownIt("commonmark", {"html": False}).enable("table").parse(publication_markdown(state))
    )
    index, section = 0, 0
    current_section = ""
    in_table, cells, headers, in_head = False, [], [], False
    table_rows = []
    numbered_section = 0
    while index < len(tokens):
        token = tokens[index]
        if token.type == "table_open":
            in_table, headers = True, []
            table_rows = []
        elif token.type == "table_close":
            in_table = False
            if table_rows:
                table = LongTable(
                    table_rows, colWidths=[280, 45, 72, 90], repeatRows=1, hAlign="LEFT"
                )
                table.setStyle(
                    TableStyle(
                        [
                            ("LINEABOVE", (0, 0), (-1, 0), 1, colors.HexColor("#32465e")),
                            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#32465e")),
                            ("LINEBELOW", (0, -1), (-1, -1), 1, colors.HexColor("#32465e")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 7),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                        ]
                    )
                )
                story += [p("表 1  候选文献及阅读覆盖", small), table, Spacer(1, 12)]
        elif token.type == "thead_open":
            in_head = True
        elif token.type == "thead_close":
            in_head = False
        elif token.type == "tr_open":
            cells = []
        elif token.type == "inline" and in_table:
            cells.append(token.content)
        elif token.type == "tr_close":
            if in_head:
                headers = cells
                if len(headers) == 4:
                    table_rows.append([p(cell, small) for cell in cells])
            elif len(headers) == 4:
                labels = {"fulltext": "全文", "abstract": "摘要", "unavailable": "不可读"}
                table_rows.append([p(labels.get(cell, cell), small) for cell in cells])
            else:
                # 长比较表转为按文献分组的字段列表，完整保留文字，避免宽表裁切。
                for n, cell in enumerate(cells):
                    story.append(
                        p(
                            (headers[n] + "：" if n < len(headers) else "") + cell,
                            subheading if n == 0 else body,
                        )
                    )
                story.append(Spacer(1, 8))
        elif token.type == "heading_open":
            text = tokens[index + 1].content
            if token.tag == "h2":
                current_section = text
                if text not in {"摘要", "参考文献"} and not text.startswith("附录"):
                    numbered_section += 1
                    text = f"{numbered_section}  {text}"
                if text.startswith("附录") or text == "参考文献":
                    story.append(PageBreak())
            if token.tag != "h1":
                style = heading if token.tag == "h2" else subheading
                item = p(text, style)
                if token.tag == "h2":
                    section += 1
                    item.anchor = f"section-{section}"
                story.append(item)
            index += 2
        elif token.type == "inline" and not in_table:
            text = "".join(
                child.content if child.type not in {"softbreak", "hardbreak"} else " "
                for child in (token.children or [])
                if child.type
                not in {
                    "strong_open",
                    "strong_close",
                    "em_open",
                    "em_close",
                    "link_open",
                    "link_close",
                    "image",
                }
            )
            if text.strip():
                reference = re.match(r"\[(\d+)\]", text) if current_section == "参考文献" else None
                if reference:
                    story.append(
                        Paragraph(
                            f'<a name="ref-{reference[1]}"/>' + html.escape(html.unescape(text)),
                            small,
                        )
                    )
                else:
                    style = small if current_section.startswith("附录") else body
                    if current_section == "结论与展望" and text.startswith("以下归纳"):
                        style = ParagraphStyle("ConclusionNote", parent=small, keepWithNext=True)
                    story.append(p(text, style))
        index += 1
    if coverage:
        story += [PageBreak(), *coverage]
    document.multiBuild(story)
    return buffer.getvalue()
