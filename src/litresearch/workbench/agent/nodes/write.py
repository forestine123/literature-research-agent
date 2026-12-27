"""依据每章的证据白名单写作、审查和修订，合格章节逐节保存。"""

import asyncio
from collections import Counter

from ... import prompts
from ...schemas import FrontMatter, Plan, Review, Section
from ..context import AgentContext
from ..evidence import validate_claims, validate_review
from ..report import render_report
from ..state import GraphState, begin_supplement, can_supplement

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


async def reviewed_section(state: GraphState, ctx: AgentContext, data: dict) -> Section | None:
    """返回通过审查的段落。仅在已安排补检索时返回 None。"""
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
            return section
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
        return Section(paragraphs=kept)
    if not can_supplement(state, ctx.request):
        raise ValueError("本节全部段落未通过证据审查，已保留此前章节")
    ctx.check()
    search_plan = await ctx.model.json(
        "search",
        prompts.SUPPLEMENT,
        {"topic": ctx.request.topic, "section": plan["title"], "issues": review.issues},
        Plan,
    )
    begin_supplement(state, search_plan.queries[:2])
    return None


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
    state["warnings"].append("首尾内容未通过模型证据审查，采用已有分析的抽取式摘要与结论")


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
        section = await reviewed_section(state, ctx, data)
        if section is None:
            return
        validate_claims(section.paragraphs, plan["evidence_ids"])
        state["sections"].append(
            {
                "title": plan["title"],
                **section.model_dump(),
                "model_reviewed": True,
            }
        )
        ctx.save("write", f"第 {index + 1} 节写作完成", state)

    if not state.get("frontmatter"):
        await write_frontmatter(state, ctx)
    state["report"] = render_report(ctx.request, state)
