"""按任务隔离历史，选择报告章节，整理已保存的调研进度。"""

import re

from ..schemas import ChatScope

_NUMBER = r"(?:\d{1,9}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])"
_SEPARATOR = r"\s*[、，,和与及]\s*"
_VISIBLE_EVIDENCE = re.compile(
    rf"证据(?:编号)?\s*[#＃]?\s*(\d{{1,9}}(?:{_SEPARATOR}\d{{1,9}})*)(?!\d|[.．]\d|\s*[年篇页条%％])"
    rf"|第\s*({_NUMBER}(?:\s*条?{_SEPARATOR}第?\s*{_NUMBER})*)\s*条\s*证据"
)


def ordinal_number(raw: str) -> int:
    if raw.isdigit():
        return int(raw)
    digits = "零一二三四五六七八九"
    if "十" in raw:
        tens, ones = raw.split("十")
        return 10 * digits.index(tens or "一") + digits.index(ones or "零")
    return digits.index(raw)


def numbered_evidence(task: dict, question: str) -> dict:
    """按页面和下载稿的顺序解释「证据 35」「第 3、5 条证据」，保留提问次序。"""
    numbers = list(
        dict.fromkeys(
            ordinal_number(raw)
            for match in _VISIBLE_EVIDENCE.finditer(question)
            for raw in re.findall(_NUMBER, match[1] or match[2])
        )
    )
    if not numbers:
        return {}
    evidence = task["state"].get("evidence", [])
    missing = [n for n in numbers if not 1 <= n <= len(evidence)]
    target = {
        "kind": "index",
        "id": task["id"],
        "label": "证据索引",
        "automatic": True,
        "evidence_numbers": numbers,
        "missing_evidence_numbers": missing,
    }
    if missing:
        target["notice"] = "本版本没有这些缺失编号，请说明缺失，不能用其他证据替代。"
    elif len(numbers) == 1:
        item = evidence[numbers[0] - 1]
        target.update(
            kind="evidence",
            id=item["id"],
            label=f"证据 {numbers[0]}",
            paper_id=item.get("paper_id"),
            block_id=item.get("block_id"),
        )
    return target


def terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text.lower())
    return {
        part
        for word in words
        for part in (
            [word] if word.isascii() else [word[i : i + 2] for i in range(max(1, len(word) - 1))]
        )
    }


def report_parts(state: dict) -> list[dict]:
    """保留报告原顺序。报告还没生成时，可以讨论已保存的正文。"""
    if not state.get("report"):
        return [
            {"title": s["title"], "text": "\n".join(p["text"] for p in s["paragraphs"])}
            for s in state.get("sections", [])
        ]
    parts = re.split(r"^##[ \t]+(.+)$", state["report"], flags=re.M)
    if len(parts) == 1 and parts[0].strip():
        return [{"title": "正文", "text": parts[0].strip()}]
    return [
        {"title": parts[i].strip(), "text": parts[i + 1].strip()}
        for i in range(1, len(parts), 2)
        if parts[i].strip() not in {"证据索引", "参考文献"}
    ]


def manuscript_references(state: dict, parts: list[dict]) -> dict[str, list[str]]:
    """按正文实际用到的证据追溯外部文献。参考文献表和证据索引不算正文引用。"""
    by_evidence = {item["id"]: item.get("paper_id") for item in state.get("evidence", [])}
    references: dict[str, list[str]] = {}

    def record(title, ids):
        for eid in ids:
            paper = by_evidence.get(eid)
            if paper and title not in references.setdefault(paper, []):
                references[paper].append(title)

    front = state.get("frontmatter", {})
    for key, title in (
        ("abstract", "摘要"),
        ("introduction", "引言"),
        ("conclusion", "结论与展望"),
    ):
        claims = front.get(key, [])
        if isinstance(claims, dict):
            claims = [claims]
        if isinstance(claims, list):
            for claim in claims:
                record(title, claim.get("evidence_ids", []))
    for section in state.get("sections", []):
        for claim in section.get("paragraphs", []):
            record(section["title"], claim.get("evidence_ids", []))
    for part in parts:
        record(part["title"], re.findall(r"\[(E-[^\]\s]+)\]", part["text"]))
    return references


def resolve_scope(task: dict, scope: ChatScope | None) -> dict | None:
    """前端只能选择当前任务已有的对象。标题、文本和定位均由服务端决定。"""
    if not scope:
        return None
    state = task["state"]
    titles = {p["id"]: p["title"] for p in state.get("papers", [])}
    ref = scope.model_dump()
    views = {"process": "执行过程", "library": "文献库", "index": "证据索引"}
    if report_parts(state):
        views["report"] = "调研报告"
    if scope.id == task["id"] and scope.kind in views:
        return {**ref, "label": views[scope.kind]}
    if scope.kind == "section":
        if any(s["title"] == scope.id for s in report_parts(state)):
            return {**ref, "label": scope.id}
    if scope.kind == "paper" and scope.id in titles:
        return {**ref, "label": titles[scope.id], "paper_id": scope.id}
    if scope.kind == "evidence":
        for e in state.get("evidence", []):
            if e["id"] == scope.id:
                return {
                    **ref,
                    "paper_id": e["paper_id"],
                    "block_id": e["block_id"],
                    "label": e.get("claim", scope.id)[:80],
                }
    if scope.kind == "block":
        for pid, reading in state.get("readings", {}).items():
            for b in reading["blocks"]:
                if scope.id == f"B-{pid}-{b['id']}":
                    return {
                        **ref,
                        "paper_id": pid,
                        "block_id": b["id"],
                        "label": f"{titles.get(pid, pid)} · {b['id']}",
                    }
    raise ValueError("所选材料不在当前调研版本中，请刷新后重新选择")


def recent_history(task_id: str, messages: list[dict]) -> list[dict]:
    history, size = [], 0
    for m in reversed(messages):
        if m["task_id"] != task_id or m["status"] != "completed":
            continue
        if len(history) >= 12 or size >= 12000:
            break
        content = m["content"]
        suggestions = m.get("context", {}).get("suggestions")
        if suggestions:
            content += "\n选题候选（不是论文证据）\n" + "\n".join(
                f"{i}. {s['title']}：{s['focus']}" for i, s in enumerate(suggestions, 1)
            )
        content = content[: 12000 - size]
        history.append(
            {
                "role": m["role"],
                "content": content,
                "task_id": task_id,
                "scope": m.get("context", {}).get("scope", {}).get("label"),
                "target_kind": m.get("context", {}).get("target", {}).get("kind"),
                "evidence_ids": m.get("evidence_ids", []),
            }
        )
        size += len(content)
    return list(reversed(history))


def discussion_target(task: dict, parts: list[dict], question: str, scope: dict) -> dict:
    """显式固定优先。自动跟随时，区分系统生成的成稿与文献库里的原论文。"""
    if scope and not scope.get("automatic"):
        return scope
    if target := numbered_evidence(task, question):
        return target
    kind = scope.get("kind")
    report = {"kind": "report", "id": task["id"], "label": "调研报告", "automatic": True}
    if re.search(
        r"你.{0,4}(干|做|执行|调用)了什么|运行(情况|进度)|检索(计划|词)|到哪一?步|执行过程|工具调用|模型用量|花了多少|多少\s*(个\s*)?tokens?",
        question,
        re.I,
    ):
        return {"kind": "process", "id": task["id"], "label": "执行过程", "automatic": True}
    if parts and re.search(
        r"(?:你们?|系统|我们|自己).{0,5}(?:写|生成|撰写)(?:出|好|成|出来)?的|你写了什么|你写的这篇|你这篇综述",
        question,
    ):
        return report
    # 问题中点名的论文优先于被动滚动到的章节，多个匹配则保留对比空间。
    mentions = []
    for paper in task["state"].get("papers", []):
        title = paper["title"].strip()
        short = re.split(r"[:：]", title, 1)[0]
        if (title and title.casefold() in question.casefold()) or (
            re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{3,}", short)
            and re.search(rf"(?<![A-Za-z0-9]){re.escape(short)}(?![A-Za-z0-9])", question, re.I)
        ):
            mentions.append(paper)
    if (
        len(mentions) == 1
        and "报告" not in question
        and not re.search("比较|对比|第.+篇", question)
    ):
        paper = mentions[0]
        return {
            "kind": "paper",
            "id": paper["id"],
            "paper_id": paper["id"],
            "label": paper["title"],
            "automatic": True,
        }
    if len(mentions) > 1:
        return {"kind": "library", "id": task["id"], "label": "文献库", "automatic": True}
    if parts:
        named = next((s["title"] for s in parts if s["title"] in question), None)
        if named and (kind in {None, "report", "section"} or "报告" in question):
            return {"kind": "section", "id": named, "label": named, "automatic": True}
        if re.search(
            r"(你|系统|刚才|刚刚|我们).{0,6}(写|生成|撰写|做)(出|好|成)?的|这(篇|份)(报告|综述)|整(篇|份)(文章|论文|报告|综述)",
            question,
        ):
            return report
        if kind in {None, "report", "section"} and re.search(
            r"(这|当前|眼前|左边|左侧|上面)(一?篇|一?份|的?(文章|论文|报告|综述))|全文|整篇|点评|你写的|你生成的",
            question,
        ):
            return report
    if re.search(r"第\s*[一二三四五六七八九十0-9]+\s*篇|哪几篇|几篇论文|所有文献", question):
        return {"kind": "library", "id": task["id"], "label": "文献库", "automatic": True}
    if kind in {"paper", "block", "evidence"} and not re.search(
        r"这|本篇|它|这里|上面|刚才|这一|该文|此文|继续|原文|第.{1,3}页", question
    ):
        return {}
    return scope


def prepare_context(task: dict, messages: list[dict], question: str, scope=None) -> dict:
    state = task["state"]
    request = task.get("request", {})
    history = recent_history(task["id"], messages)
    parts = report_parts(state)
    target = discussion_target(task, parts, question, scope or {})
    # 页面提供指代，提及明确论文或跨文献对比时仍允许跨章节检索。
    focus = (
        target
        if target.get("kind") in {"section", "paper", "block", "evidence"}
        or target.get("evidence_numbers")
        else {}
    )
    reviewing = target.get("kind") == "report" and bool(
        re.search(
            "这篇|这份|整篇|整份|全文|看看|点评|评[价析]|写的|生成的|概括|总结|审阅", question
        )
    )
    # 对象确认与首次评阅不同。只在同一版、上轮确实已读稿、没有新的具体要求时续接。
    continuing = bool(
        reviewing
        and history
        and history[-1]["role"] == "assistant"
        and history[-1]["target_kind"] == "report"
        and re.fullmatch(
            r"(?:我说的?是|我指的?是|就是|对[，, ]*)?(?:(?:你|你们|系统|刚才|刚刚|我们).{0,5}(?:写|生成|撰写|做)(?:出|好|成)?的)?(?:这|那)(?:一)?(?:篇|份)(?:论文|报告|文章|综述)?[啊呀呢！!。，,\s]*",
            question,
        )
    )
    keywords = terms(question)

    def score(section):
        title = section["title"]
        return (
            focus.get("kind") == "section" and title == focus["id"],
            reviewing and title.startswith(("摘要", "引言", "结论", "总结")),
            4 * len(keywords & terms(title)) + len(keywords & terms(section["text"])),
        )

    selected, remaining = [], 18000 if reviewing else 12000
    for section in sorted(parts, key=score, reverse=True):
        if not remaining:
            break
        limit = 1500 if reviewing and section["title"] == "文献比较" else 4000
        text = section["text"][: min(remaining, limit)]
        selected.append(
            {"title": section["title"], "text": text, "truncated": len(text) < len(section["text"])}
        )
        remaining -= len(text)
    references = manuscript_references(state, parts)
    papers = []
    for position, p in enumerate(state.get("papers", []), 1):
        reading = state.get("readings", {}).get(p["id"], {})
        papers.append(
            {
                "position": position,
                "role": "external_source",
                "cited_in": references.get(p["id"], []),
                **{
                    k: p.get(k)
                    for k in ("id", "title", "year", "doi", "source", "sources", "web_discovered")
                },
                "authors": p.get("authors", [])[:12],
                "reading_level": "excluded"
                if "摘要筛选不相关" in reading.get("warnings", [])
                else reading.get("level"),
                "reading_notes": reading.get("warnings", [])[:4],
                "analysed_blocks": len(reading.get("analysed_blocks", [])),
                "total_blocks": len(reading.get("blocks", [])),
            }
        )
    progress = {
        "stage": task.get("stage"),
        "tool_activity": task.get("tool_activity", []),
        "artifacts": {
            "papers": len(papers),
            "readable": sum(bool(p["total_blocks"]) for p in papers),
            "evidence": len(state.get("evidence", [])),
            "body_sections": len(state.get("sections", [])),
            "report_ready": bool(state.get("report")),
            "reused_material": bool(state.get("source_task_id") or state.get("reused_from")),
        },
        "skipped_papers": [
            {k: p.get(k) for k in ("title", "kind", "reason")}
            for p in state.get("skipped_papers", [])[:15]
        ],
        "done": state.get("done", []),
        "round": state.get("round", 0),
        "plan": state.get("plan", {}),
        "outline": state.get("outline", {}),
        "limits": {
            k: request.get(k)
            for k in (
                "year_from",
                "year_to",
                "sources",
                "exclude",
                "max_papers",
                "max_rounds",
                "fulltext_required",
            )
        },
        "diagnostics": state.get("diagnostics", [])[-12:],
        "warnings": state.get("warnings", [])[-8:],
        "usage": state.get("usage", {}),
        "gaps": state.get("analysis", {}).get("gaps", [])[:8],
        "analysis_claims": state.get("analysis", {}).get("claims", [])[:8],
        "subtopics": state.get("plan", {}).get("subtopics", []),
    }
    if reviewing:
        progress = {k: progress[k] for k in ("stage", "done", "limits", "gaps", "artifacts")}
        history = history[-4:]
    return {
        "question": question,
        "target": target,
        "reviewing_report": reviewing,
        "continuing_review": continuing,
        "workspace": {
            "view": (scope or {}).get("kind"),
            "document": "本系统为当前任务撰写的调研报告" if parts else "暂无报告正文",
            "manuscript_title": task["topic"] if parts else None,
            "manuscript_author": "知序" if parts else None,
            "source_count": len(papers),
            "cited_source_count": sum(bool(p["cited_in"]) for p in papers),
        },
        "history": history,
        "conversation_summary": task.get("conversation_summary", ""),
        "scope": focus,
        "topic": task["topic"],
        "task_id": task["id"],
        "task_status": task.get("status", "unknown"),
        "focus": request.get("focus", ""),
        "progress": progress,
        "papers": papers,
        "report_available": bool(state.get("report")),
        "report_outline": [s["title"] for s in parts],
        "report_sections": selected,
        "coverage": {
            "total_report_sections": len(parts),
            "provided_report_sections": len(selected),
        },
    }
