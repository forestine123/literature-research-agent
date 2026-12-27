"""同一任务的论文视图。网页和下载共用正文，证据原文及运行记录保留在结构化数据中。"""

import re

from markdown_it import MarkdownIt

from .agent.report import display_report, safe

CITATION = re.compile(r"\[证据 ([1-9][0-9]{0,8})\]")


def publication_markdown(state: dict, topic: str = "") -> str:
    """不重写摘要、章节、表格或书目，保留所有引文的次序和重复引用。"""
    report = display_report(state).replace("\r\n", "\n")
    report = re.sub(r"^## 摘要/示例段落[ \t]*$", "## 摘要", report, flags=re.M)
    # 只移除单独展示的证据索引。旧报告的索引有时在结论之前。
    report = re.sub(
        r"^##[ \t]+证据索引[ \t]*(?:\n|\Z).*?(?=^#{1,2}[ \t]+|\Z)", "", report, flags=re.M | re.S
    )
    if topic:
        report = re.sub(r"\A#[ \t]+[^\n]*(?:\n+|\Z)", "", report)
        report = f"# {safe(topic)}\n\n{report}"
    numbers = {e["id"]: n for n, e in enumerate(state.get("evidence", []), 1)}

    def citation(match):
        number = numbers.get(match[1])
        return f"[证据 {number}]" if number else f"[证据 {match[1]}]"

    return re.sub(r"\[(E-[a-zA-Z0-9-]+)\]", citation, report).rstrip()


def publication_state(state: dict, topic: str) -> dict:
    """只转换对外提供的报告，Agent 和数据库仍使用原始证据编号。"""
    if not state.get("report"):
        return state
    return {**state, "report": publication_markdown(state, topic)}


def inline_text(token) -> str:
    """按网页实际显示的文字排版，包括转义字符、行内代码和表格内容。"""
    return "".join(
        " " if child.type in {"softbreak", "hardbreak"} else child.content
        for child in token.children or []
        if child.type in {"text", "code_inline", "softbreak", "hardbreak"}
    )


def manuscript_tokens(markdown: str, state: dict):
    """解析一次并定位书目锚点。只链接已有条目，不增补或重新编号参考文献。"""
    parser = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
    tokens = parser.parse(markdown)
    papers = state.get("papers", [])
    anchors = {}
    in_refs = False
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag in {"h1", "h2"}:
            in_refs = inline_text(tokens[i + 1]).strip() == "参考文献"
        if not in_refs or token.type != "inline" or tokens[i - 1].type != "paragraph_open":
            continue
        text = inline_text(token)
        for n, paper in enumerate(papers, 1):
            name = paper.get("title", "")
            url = paper.get("url", "")
            if paper["id"] in anchors or not (
                (name and (text.startswith(name + " (") or text == name))
                or (url and url in text.split())
            ):
                continue
            anchor = f"ref-{n}"
            anchors[paper["id"]] = anchor
            token.meta["anchor"] = anchor
            target = tokens[i - 2] if tokens[i - 1].hidden else tokens[i - 1]
            target.attrSet("id", anchor)
            break
    targets = {
        n: anchors[e["paper_id"]]
        for n, e in enumerate(state.get("evidence", []), 1)
        if e.get("paper_id") in anchors
    }
    return parser, tokens, targets
