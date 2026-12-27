"""将结构化调研产物渲染为 Markdown，供工作台、导出及本地存档使用。"""

import html
import re


def safe(value):
    return html.escape(str(value)).replace("|", "&#124;").replace("\n", " ")


def study_scope(state):
    """仅描述纳入比较的研究，不把表单、抓取状态或分析进度写成研究方法。"""
    cited = {item["paper_id"] for item in state.get("evidence", [])}
    papers = [p for p in state.get("papers", []) if p["id"] in cited]
    if not papers:
        return ""
    years = sorted(p["year"] for p in papers if p.get("year"))
    span = ""
    if len(years) == len(papers):
        period = str(years[0]) if years[0] == years[-1] else f"{years[0]}—{years[-1]}"
        span = f"发表于 {period} 年的 "
    return (
        f"本文选取{span}{len(papers)} 篇文献，围绕研究方法、实验设置和评估结果开展叙述性比较。"
        "实验数据引自各研究的原始报告。不同数据集、指标或实验设置下的结果不作直接排名。"
    )


def display_report(state):
    """兼容历史模板。只清理已知的系统段落，保留手写章节、学术局限和引用。"""
    report = state["report"]
    if not re.search(
        r"^##[ \t]+(?:局限与运行说明|调研范围与来源)\s*$|^\| 文献 \| 年份 \| 阅读层级 \| 已分析块/全部块 \|",
        report,
        re.M,
    ):
        return report
    report = report.replace("\r\n", "\n")
    report = re.sub(
        r"^##[ \t]+局限与运行说明[ \t]*$(?s:.*?)(?=^#{1,2}[ \t]+|\Z)",
        "",
        report,
        flags=re.M,
    )
    for note in (
        "调研初稿，引用与综合判断仍需人工核验。",
        "基于实际获取材料的调研初稿；证据语义支持性尚待人工核验。",
        "以下归纳限于本次获取的材料，不代表对整个领域的穷尽检索。",
    ):
        report = report.replace(f"\n\n{note}\n\n", "\n\n")
    report = re.sub(
        r"^本次围绕“.{1,500}”开展文献调研，检索得到 .+?条可追溯证据。下文按.+?\n\n",
        "",
        report,
        flags=re.M,
    )

    def scope(match):
        lines = match[1].strip().splitlines()
        boilerplate = (
            "- 调研要求：",
            "- 年份范围：",
            "- 在线检索范围为",
            "- 资料范围为用户指定的",
            "- 文中实验数据来自论文原文",
            "- 分析方法：按研究主题筛选候选文献",
            "- 检索来源 ",
            "- 筛除文献（不参与方法比较）",
            "- 按主题筛除 ",
        )
        kept = [line for line in lines if not line.startswith(boilerplate)]
        if len(kept) == len(lines):
            return match[0]
        content = "\n".join(kept).strip() or study_scope(state)
        return f"## 文献范围与比较方法\n\n{content}\n\n" if content else ""

    report = re.sub(
        r"^## 调研范围与来源[ \t]*$(?s:(.*?))(?=^#{1,2}[ \t]+|\Z)",
        scope,
        report,
        flags=re.M,
    )
    report = re.sub(
        r"^## 文献比较\n\n\| 文献 \| 年份 \| 阅读层级 \| 已分析块/全部块 \|\n"
        r"\|---\|---\|---\|---\|\n(?:\|[^\n]*\|(?:\n|$))+\n?",
        "## 文献比较\n\n",
        report,
        flags=re.M,
    )
    # 旧模板把原文索引插在正文与结论之间，保留引文，移到文末。
    before, marker, tail = report.partition("\n## 证据索引\n")
    if marker:
        before = before.rstrip().removesuffix("不同数据集、指标与设置下的数字不作直接排名。")
        before = re.sub(r"(?<=\| )当前证据未提取(?= \|)", "—", before)
        index, section, rest = tail.partition("\n## ")
        report = before.rstrip() + "\n" + section + rest.rstrip() + "\n" + marker + index
    return report.rstrip()


def render_report(request, state):
    frontmatter = state.get("frontmatter", {})
    analysis = state.get("analysis", {})
    parts = state.get("reviewed_parts", {})
    lines = [f"# {safe(request.topic)}", "", "## 摘要", ""]
    if frontmatter:
        lines += [safe(frontmatter["abstract"]["text"]), ""]
    else:
        for claim in parts.get("abstract") or analysis.get("claims", [])[:2]:
            lines += [
                safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
                "",
            ]
    lines += [
        "关键词："
        + "；".join(
            safe(t)
            for t in frontmatter.get("keywords", state.get("plan", {}).get("subtopics", [])[:5])
        ),
        "",
    ]
    introduction = frontmatter.get("introduction") or parts.get("introduction")
    if introduction:
        lines += ["## 引言", ""]
        for claim in introduction:
            lines += [
                safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
                "",
            ]
    elif state.get("sections"):
        structure = "、".join(safe(section["title"]) for section in state["sections"])
        lines += ["## 引言", "", f"围绕“{safe(request.topic)}”，本文依次讨论{structure}。", ""]
    scope = study_scope(state)
    if scope:
        lines += ["## 文献范围与比较方法", "", scope, ""]
    for section in state["sections"]:
        lines += ["## " + safe(section["title"]), ""]
        for claim in section["paragraphs"]:
            lines += [
                safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
                "",
            ]
    lines += [
        "## 文献比较",
        "",
        "### 研究方法与实验条件",
        "",
        "| 文献 | 方法 | 数据集 | 实验结果 | 局限 |",
        "|---|---|---|---|---|",
    ]
    for paper in state["papers"]:
        items = [e for e in state["evidence"] if e["paper_id"] == paper["id"]]
        if not items:
            continue
        cells = []
        for dimension in ("方法", "数据集", "结果", "局限"):
            findings = [e for e in items if dimension in e["dimension"]][:2]
            cells.append("；".join(safe(e["claim"]) + f" [{e['id']}]" for e in findings) or "—")
        lines.append("| " + safe(paper["title"]) + " | " + " | ".join(cells) + " |")
    lines += ["", "## 结论与展望", ""]
    for claim in (
        frontmatter.get("conclusion") or parts.get("conclusion") or analysis.get("claims", [])[-3:]
    ):
        lines += [
            safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
            "",
        ]
    for gap in [] if frontmatter else analysis.get("gaps", [])[:4]:
        lines += ["- " + safe(gap)]
    lines += ["", "## 参考文献", ""]
    cited = {e["paper_id"] for e in state["evidence"]}
    for paper in state["papers"]:
        if paper["id"] not in cited:
            continue
        lines.append(
            f"- {safe(paper['title'])} ({paper['year'] or '年份未知'}). {safe(paper['url'])} DOI: {safe(paper['doi']) or '未提供'}"
        )
    if state["evidence"]:
        lines += ["", "## 证据索引", ""]
        titles = {p["id"]: safe(p["title"]) for p in state["papers"]}
        for e in state["evidence"]:
            location = f"第 {e['page']} 页" if e.get("page") else "摘要"
            lines.append(
                f"- **[{e['id']}]** {titles.get(e['paper_id'], '来源未标明')} · {location} · {safe(e['dimension'])}：{safe(e['quote'])}"
            )
    return "\n".join(lines)
