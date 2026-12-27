"""依据每章的证据白名单写作、审查和修订，合格章节逐节保存。"""

import asyncio
from collections import Counter

from ... import prompts
from ...schemas import Claim, FrontMatter, Review, Section
from ..context import AgentContext
from ..evidence import validate_claims, validate_review
from ..report import render_report
from ..state import GraphState

MAX_REVISIONS = 2


def corpus_context(state: GraphState) -> dict:
    """区分本节材料与全局覆盖情况，避免把本节未引用误判为全文缺失。"""
    counts = Counter(e["paper_id"] for e in state["evidence"])
    coverage = []
    for paper in state["papers"]:
        reading = state["readings"].get(paper["id"], {})
        coverage.append(
            {
                "paper_id": paper["id"],
                "title": paper["title"],
                "reading_level": reading.get("level"),
                "reading_notes": reading.get("warnings", []),
                "total_evidence": counts[paper["id"]],
            }
        )
    return {
        "papers": [{key: p[key] for key in ("id", "title", "year")} for p in state["papers"]],
        "corpus_coverage": coverage,
    }


async def reviewed_section(
    state: GraphState, ctx: AgentContext, data: dict
) -> tuple[Section, bool]:
    """返回本节正文及是否通过段落审查。修订只涉及当前章节。"""
    plan = data["section"]
    allowed = plan["evidence_ids"]
    instruction, feedback = prompts.DRAFT, {}
    for revision in range(MAX_REVISIONS + 1):
        ctx.check()
        section = await ctx.model.json(
            "write",
            instruction,
            {**data, **feedback},
            Section,
            validator=lambda result: validate_claims(result.paragraphs, allowed),
        )
        validate_claims(section.paragraphs, allowed)
        ctx.check()
        review = await ctx.model.json(
            "write",
            prompts.REVIEW,
            {
                "section": section.model_dump(),
                "evidence": data["evidence"],
                "corpus_coverage": data["corpus_coverage"],
                "scope_rule": prompts.SCOPE_RULE,
            },
            Review,
            validator=lambda result: validate_review(result, len(section.paragraphs)),
        )
        validate_review(review, len(section.paragraphs))
        ctx.emit(
            "review",
            "write",
            "章节审查通过" if review.approved else "章节需修改",
            {
                "section": len(state["sections"]) + 1,
                "issues": review.issues,
                "revision": revision,
                "rejected_paragraphs": review.rejected_paragraphs,
            },
        )
        if review.approved:
            return section, True
        instruction = prompts.REVISE
        feedback = {"previous": section.model_dump(), "issues": review.issues}

    rejected = set(review.rejected_paragraphs)
    if not rejected:
        raise ValueError("章节审查未通过且无法定位问题段落，已保留此前章节")
    kept = [p for i, p in enumerate(section.paragraphs) if i not in rejected]
    if kept:
        state["warnings"].append(
            f"《{plan['title']}》两轮修订后移除 {len(rejected)} 个未通过支持性审查的段落"
        )
        return Section(paragraphs=kept), True

    # 不发布被驳回的推断。仅摘录本章已逐条复核、可在原页上定位的材料。
    titles = {p["id"]: p["title"] for p in state["papers"]}
    excerpts = {}
    for item in data["evidence"]:
        pid = item["paper_id"]
        if pid in excerpts or pid not in state["audited_papers"] or not item.get("page"):
            continue
        if item["id"] not in allowed or not item["quote"].strip():
            continue
        excerpts[pid] = Claim(
            text=f"《{titles[pid]}》第{item['page']}页记载：“{item['quote']}”",
            evidence_ids=[item["id"]],
        )
        if len(excerpts) == 2:
            break
    if not excerpts:
        raise ValueError("本节未通过审查且没有可核对的原文，已保留此前章节")
    state["warnings"].append(f"《{plan['title']}》未通过章节审查，仅保留可定位的原文摘录")
    ctx.emit("fallback", "write", f"《{plan['title']}》已改用复核过的原文摘录")
    return Section(paragraphs=list(excerpts.values())), False


async def write_frontmatter(state: GraphState, ctx: AgentContext) -> None:
    """以完整正文为依据生成首尾，仍逐项绑定证据并接受语义审查。"""
    bound = {
        eid
        for section in state["sections"]
        for paragraph in section["paragraphs"]
        for eid in paragraph["evidence_ids"]
    }
    evidence = [e for e in state["evidence"] if not bound or e["id"] in bound]
    ids = {e["id"] for e in evidence}
    material = {
        "topic": ctx.request.topic,
        "focus": ctx.request.focus,
        "sections": state["sections"],
        "evidence": evidence,
    }
    feedback = state.get("frontmatter_issues", [])
    accepted = state.setdefault("reviewed_parts", {})
    rejected_texts = set(state.get("rejected_editorial_texts", []))
    for _ in range(2):
        ctx.check()
        result = await ctx.model.json(
            "write",
            prompts.FRONTMATTER,
            {**material, "revision_issues": feedback},
            FrontMatter,
            validator=lambda r: validate_claims([r.abstract, *r.introduction, *r.conclusion], ids),
        )
        claims = [result.abstract, *result.introduction, *result.conclusion]
        validate_claims(claims, ids)
        cited = {eid for claim in claims for eid in claim.evidence_ids}
        ctx.check()
        review = await ctx.model.json(
            "write",
            prompts.REVIEW_FRONTMATTER,
            {
                "paragraphs": [c.model_dump() for c in claims],
                "evidence": [e for e in evidence if e["id"] in cited],
            },
            Review,
            validator=lambda r: validate_review(r, len(claims)),
        )
        validate_review(review, len(claims))
        ctx.emit("review", "write", "摘要、引言与结论证据审查", review.model_dump())
        if review.approved:
            state["frontmatter_issues"] = []
            state["frontmatter"] = result.model_dump()
            ctx.save("write", "摘要、引言与结论已生成并通过模型证据审查", state)
            return
        feedback = review.issues
        state["frontmatter_issues"] = feedback
        # 审查下标依次对应摘要、引言和结论。按完整部分保存，避免丢掉前一稿已通过的引言。
        rejected_texts.update(claims[i].text for i in review.rejected_paragraphs)
        state["rejected_editorial_texts"] = sorted(rejected_texts)
        for key, paragraphs in (
            ("abstract", [result.abstract]),
            ("introduction", result.introduction),
            ("conclusion", result.conclusion),
        ):
            if all(p.text not in rejected_texts for p in paragraphs):
                accepted[key] = [p.model_dump() for p in paragraphs]
            elif any(p["text"] in rejected_texts for p in accepted.get(key, [])):
                accepted.pop(key, None)
        if all(accepted.get(k) for k in ("abstract", "introduction", "conclusion")):
            combined = FrontMatter(
                abstract=accepted["abstract"][0],
                keywords=result.keywords,
                introduction=accepted["introduction"],
                conclusion=accepted["conclusion"],
            )
            validate_claims([combined.abstract, *combined.introduction, *combined.conclusion], ids)
            state["frontmatter"] = combined.model_dump()
            state["frontmatter_issues"] = []
            ctx.save("write", "已合并各轮通过审查的摘要、引言与结论", state)
            return
        ctx.save("write", "已保存首尾审查结果", state)
    state["warnings"].append("首尾内容部分未通过审查，缺失部分改用已核验材料")


async def write(state: GraphState, ctx: AgentContext) -> None:
    await asyncio.to_thread(ctx.tools.verify_fulltexts, state)
    evidence = {e["id"]: e for e in state["evidence"]}
    corpus = corpus_context(state)
    for index, plan in enumerate(state["outline"]["sections"]):
        ctx.check()
        if index < len(state["sections"]):
            continue
        material = [evidence[eid] for eid in plan["evidence_ids"]]
        data = {"topic": ctx.request.topic, "section": plan, "evidence": material, **corpus}
        section, reviewed = await reviewed_section(state, ctx, data)
        validate_claims(section.paragraphs, plan["evidence_ids"])
        state["sections"].append(
            {
                "title": plan["title"],
                **section.model_dump(),
                "model_reviewed": reviewed,
            }
        )
        ctx.save("write", f"第 {index + 1} 节写作完成", state)

    if not state.get("frontmatter"):
        await write_frontmatter(state, ctx)
    state["report"] = render_report(ctx.request, state)
