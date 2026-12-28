"""本地检索抽取证据与原文块。只读本次快照，不发起下载或外部嵌入请求。"""

import json
import re

from .context import ordinal_number, terms


def bounded(rows, char_limit, count_limit):
    chosen = []
    for row in rows:
        size = len(json.dumps(row, ensure_ascii=False))
        if size > char_limit:
            continue
        chosen.append(row)
        char_limit -= size
        if len(chosen) == count_limit:
            break
    return chosen


def ordinals(question: str, unit: str) -> set[int]:
    """识别“第一篇和第二篇”“第 3 页”“第十二页”等明确指定的位置。"""
    matches = re.findall(
        r"第\s*(\d{1,3}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])\s*"
        + unit,
        question,
    )
    return {ordinal_number(raw) for raw in matches}


def retrieve(state: dict, context: dict) -> dict:
    scope = context["scope"]
    question = context["question"]
    keywords = terms(question)
    history = context["history"][-2:]
    previous = terms(" ".join(m["content"][:600] for m in history))
    last_ids = {eid for m in history for eid in m["evidence_ids"]}
    titles = {p["id"]: p["title"] for p in context["papers"]}
    order, pages = ordinals(question, "篇"), ordinals(question, "页")
    pid = scope.get("paper_id")
    requested = {p["id"] for p in context["papers"] if p["position"] in order}
    linked = set()
    if context.get("reviewing_report"):
        for section in context["report_sections"][:3]:
            linked.update(re.findall(r"\[(E-[\w-]+)\]", section["text"]))
        linked.update(state.get("frontmatter", {}).get("abstract", {}).get("evidence_ids", []))
    if scope.get("kind") == "section":
        linked.update(re.findall(r"\[(E-[\w-]+)\]", context["report_sections"][0]["text"]))
        for section in state.get("sections", []):
            if section["title"] == scope["id"]:
                linked.update(eid for p in section["paragraphs"] for eid in p["evidence_ids"])

    title_scores = {k: len(terms(t) & keywords) for k, t in titles.items()}

    def score(item):
        text = terms(item.get("claim", "") + " " + item.get("quote", ""))
        return (
            item["id"] == scope.get("id"),
            item["id"] in linked,
            item.get("page") in pages,
            4 * len(text & keywords)
            + 6 * title_scores.get(item.get("paper_id"), 0)
            + min(4, len(text & previous))
            + 3 * (item["id"] in last_ids),
        )

    def in_scope(item):
        if order and not pid and item.get("paper_id") not in requested:
            return False
        if pid and item.get("paper_id") != pid:
            return False
        return not scope.get("block_id") or item.get("block_id") == scope["block_id"]

    records = state.get("evidence", [])
    numbers = scope.get("evidence_numbers")
    if numbers:
        # 全局展示序号与内部 ID 没有算术关系。先按序号定位，再限制材料量。
        ranked = [dict(records[n - 1], display_number=n) for n in numbers if 1 <= n <= len(records)]
    else:
        ranked = sorted(
            (dict(e, display_number=n) for n, e in enumerate(records, 1) if in_scope(e)),
            key=score,
            reverse=True,
        )
    if context.get("reviewing_report"):
        # 整体评阅优先实际写入报告的证据，避免不同文献的原文淹没正文。
        evidence = bounded((e for e in ranked if e["id"] in linked), 7500, 12)
    else:
        evidence = bounded(ranked, 18000, 24)
    parent_blocks = {(e.get("paper_id"), e.get("block_id")) for e in evidence[:5]}
    passages = []
    readings = {} if context.get("reviewing_report") else state.get("readings", {})
    for paper_id, reading in readings.items():
        if reading.get("level") == "unavailable" or (pid and pid != paper_id):
            continue
        for b in reading.get("blocks", []):
            if numbers and (paper_id, b["id"]) not in parent_blocks:
                continue
            item = {
                "id": f"B-{paper_id}-{b['id']}",
                "paper_id": paper_id,
                "block_id": b["id"],
                "page": b.get("page"),
                "level": reading.get("level"),
                "quote": b["text"],
            }
            if not numbers and not in_scope(item):
                continue
            relevance = score(item)
            # 只带回命中、明确指定或与候选证据对应的原文，避免上传整本 PDF。
            if any(relevance) or pid or order or (paper_id, b["id"]) in parent_blocks:
                passages.append((relevance, item))
    passages.sort(key=lambda pair: pair[0], reverse=True)
    selected = bounded((row for _, row in passages), 11000, 8)
    coverage = {
        **context["coverage"],
        "total_evidence": len(state.get("evidence", [])),
        "provided_evidence": len(evidence),
        "provided_passages": len(selected),
    }
    # 稿件可能含百余个编号。仅暴露这次确实提供了原文的编号，避免引用失效。
    valid = {e["id"] for e in evidence}
    sections = []
    for section in context["report_sections"]:
        ids = re.findall(r"\[(E-[\w-]+)\]", section["text"])
        sections.append(
            {
                **section,
                "text": re.sub(r"\[(E-[\w-]+)\]", "", section["text"]),
                "available_evidence": list(dict.fromkeys(key for key in ids if key in valid)),
            }
        )
    return {
        **context,
        "report_sections": sections,
        "evidence": evidence,
        "passages": selected,
        "coverage": coverage,
    }
