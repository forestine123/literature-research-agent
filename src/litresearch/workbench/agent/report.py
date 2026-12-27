"""将结构化调研产物渲染为 Markdown，供工作台、导出及本地存档使用。"""

import html


def safe(value):
    return html.escape(str(value)).replace("|", "&#124;").replace("\n", " ")


def reading_label(reading):
    if reading.get("level") == "excluded" or "摘要筛选不相关" in reading.get("warnings", []):
        return "已筛除（主题不符）"
    return {"fulltext": "全文", "abstract": "仅摘要", "unavailable": "未取得全文"}.get(
        reading.get("level"), "等待读取"
    )


def comparison_row(paper, reading):
    total = len(reading.get("blocks", []))
    coverage = f"{len(reading.get('analysed_blocks', []))}/{total}" if total else "—"
    return f"| {safe(paper['title'])} | {paper['year'] or '未知'} | {reading_label(reading)} | {coverage} |"


def display_report(state):
    """兼容旧版固定表格，仅替换精确匹配的行，不重写历史报告与引用。"""
    report = state["report"]
    header = "## 文献比较\n\n| 文献 | 年份 | 阅读层级 | 已分析块/全部块 |\n|---|---|---|---|\n"
    before, separator, tail = report.partition(header)
    if not separator:
        return report
    table, end, rest = tail.partition("\n\n")
    rows = {}
    for p in state.get("papers", []):
        r = state.get("readings", {}).get(p["id"], {})
        old = f"| {safe(p['title'])} | {p['year'] or '未知'} | {r.get('level', 'unavailable')} | {len(r.get('analysed_blocks', []))}/{len(r.get('blocks', []))} |"
        rows[old] = comparison_row(p, r)
    return (
        before + separator + "\n".join(rows.get(row, row) for row in table.split("\n")) + end + rest
    )


def render_report(request, state):
    lines = [
        f"# {safe(request.topic)}",
        "",
        "调研初稿，引用与综合判断仍需人工核验。",
        "",
    ]
    lines += [
        "## 摘要",
        "",
        f"本次围绕“{safe(request.topic)}”开展文献调研，检索得到 {len(state['papers'])} 篇候选文献，形成 {len(state['evidence'])} 条可追溯证据。下文按方法、实验条件和局限组织样本分析；阅读覆盖与来源状态另行列明。",
        "",
    ]
    frontmatter = state.get("frontmatter", {})
    if frontmatter:
        lines = lines[: lines.index("## 摘要") + 1] + [
            "",
            safe(frontmatter["abstract"]["text"]),
            "",
        ]
    for claim in [] if frontmatter else state.get("analysis", {}).get("claims", [])[:2]:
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
    if frontmatter:
        lines += ["## 引言", ""]
        for claim in frontmatter["introduction"]:
            lines += [
                safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
                "",
            ]
    lines += [
        "## 调研范围与来源",
        "",
        f"- 调研要求：{safe(request.focus) or '按主题开展调研'}",
        (
            f"- 资料范围为用户指定的 {len(state['papers'])} 篇 PDF，未执行在线检索。"
            if not request.include_online
            else f"- 在线检索范围为 {request.year_from}—{request.year_to} 年，最多 {request.max_papers} 篇。"
            + (f"另选用 {len(request.uploads)} 篇本地 PDF。" if request.uploads else "")
        ),
        "- 文中实验数据来自论文原文，不代表本系统复现实验或下载了原始数据集。",
        "- 分析方法：按研究主题筛选候选文献，核对 PDF 全文，从选中内容块提取带原文页码的证据，按研究问题、方法与实验条件进行叙述性比较。来源限制及完整检索记录见附录；本报告未实施穷尽检索或正式偏倚风险评估。",
    ]
    for note in state.get("diagnostics", []):
        lines.append(
            f"- 检索来源 {safe(note.get('source', '未知'))}：{safe(note.get('status', '未知'))}，返回 {note.get('count', 0)} 条；查询：{safe(note.get('query', '未记录'))}。"
        )
    excluded = [
        p
        for p in state["papers"]
        if "摘要筛选不相关" in state["readings"].get(p["id"], {}).get("warnings", [])
    ]
    if excluded:
        lines += ["- 筛除文献（不参与方法比较）：" + "；".join(safe(p["title"]) for p in excluded)]
    skipped = state.get("skipped_papers", [])
    if skipped:
        count = sum(item["kind"] == "excluded" for item in skipped)
        lines.append(
            f"- 按主题筛除 {count} 篇，另有 {len(skipped) - count} 篇未能核验全文，均未纳入分析和参考文献。"
        )
    lines.append("")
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
        "| 文献 | 年份 | 阅读层级 | 已分析块/全部块 |",
        "|---|---|---|---|",
    ]
    for paper in state["papers"]:
        reading = state["readings"].get(paper["id"], {})
        lines.append(comparison_row(paper, reading))
    lines += [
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
            cells.append(
                "；".join(safe(e["claim"]) + f" [{e['id']}]" for e in findings) or "当前证据未提取"
            )
        lines.append("| " + safe(paper["title"]) + " | " + " | ".join(cells) + " |")
    lines += ["", "不同数据集、指标与设置下的数字不作直接排名。", "", "## 证据索引", ""]
    for e in state["evidence"]:
        location = f"第 {e['page']} 页" if e.get("page") else "摘要"
        lines += [
            f"- **[{e['id']}]** {e['paper_id']} · {location} · {safe(e['dimension'])}：{safe(e['quote'])}"
        ]
    lines += [
        "",
        "## 结论与展望",
        "",
        "以下归纳限于本次获取的材料，不代表对整个领域的穷尽检索。",
        "",
    ]
    for claim in frontmatter.get("conclusion", state.get("analysis", {}).get("claims", [])[-3:]):
        lines += [
            safe(claim["text"]) + " " + " ".join(f"[{eid}]" for eid in claim["evidence_ids"]),
            "",
        ]
    for gap in [] if frontmatter else state.get("analysis", {}).get("gaps", [])[:4]:
        lines += ["- 后续需核验或补充：" + safe(gap)]
    lines += ["", "## 参考文献", ""]
    cited = {e["paper_id"] for e in state["evidence"]}
    for paper in state["papers"]:
        if paper["id"] not in cited:
            continue
        lines.append(
            f"- {safe(paper['title'])} ({paper['year'] or '年份未知'}). {safe(paper['url'])} DOI: {safe(paper['doi']) or '未提供'}"
        )
    lines += [
        "",
        "## 局限与运行说明",
        "",
        "- 原文匹配通过不等于语义正确；模型审查不替代人工评测。",
        "- 全文为文本提取结果，未解析图表或扫描件；跨论文实验条件须人工复核。",
    ]
    lines += ["- " + safe(w) for w in dict.fromkeys(state["warnings"])]
    return "\n".join(lines)
