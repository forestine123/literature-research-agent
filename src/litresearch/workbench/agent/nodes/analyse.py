"""逐篇复核引用，再把同一批证据用于子主题分析和全局综合。"""

from ... import prompts
from ...model import OutputLimitError
from ...schemas import Analysis, EvidenceAudit
from ..context import AgentContext
from ..evidence import audit_material, balanced_evidence, original_quote, validate_claims
from ..state import GraphState, begin_supplement, can_supplement
from .material import evidence_window


def apply_corrections(
    selected: list[dict], blocks: dict[str, str], response: EvidenceAudit
) -> list[dict]:
    """只允许改写已选证据的结论与引文，页码和原文块归属不变。"""
    originals = {e["id"]: e for e in selected}
    revised, seen = [], set()
    for correction in response.corrections:
        if correction.id not in originals or correction.id in seen:
            raise ValueError("证据复核返回未知或重复 ID")
        seen.add(correction.id)
        original = originals[correction.id]
        quote = original_quote(blocks[original["block_id"]], correction.quote)
        if quote:
            revised.append({**original, "claim": correction.claim, "quote": quote})
    return revised


async def audit_batch(ctx, title, items, blocks):
    """同一证据及其原文一同复核。模型耗尽输出额度时只拆分尚未成功的这批。"""
    ctx.check()
    try:
        response = await ctx.model.json(
            "analyse",
            prompts.AUDIT,
            audit_material(title, items, blocks),
            EvidenceAudit,
        )
    except OutputLimitError:
        if len(items) < 2:
            raise
        middle = len(items) // 2
        ctx.emit("retry", "analyse", "复核回答超过输出上限，已拆分本批证据")
        return await audit_batch(ctx, title, items[:middle], blocks) + await audit_batch(
            ctx, title, items[middle:], blocks
        )
    return apply_corrections(items, blocks, response)


async def audit_papers(state: GraphState, ctx: AgentContext) -> None:
    for paper in state["papers"]:
        ctx.check()
        pid = paper["id"]
        if pid in state["audited_papers"]:
            continue
        selected = balanced_evidence(e for e in state["evidence"] if e["paper_id"] == pid)
        if not selected:
            continue
        blocks = {b["id"]: b["text"] for b in state["readings"][pid]["blocks"]}
        revised = []
        batch_size = 5
        for pos in range(0, len(selected), batch_size):
            chunk = selected[pos : pos + batch_size]
            revised.extend(await audit_batch(ctx, paper["title"], chunk, blocks))
            if len(selected) > batch_size:
                ctx.emit(
                    "audit_batch",
                    "analyse",
                    f"本篇已复核 {pos + len(chunk)}/{len(selected)} 条证据",
                    {"paper_id": pid},
                )
        state["evidence"] = [e for e in state["evidence"] if e["paper_id"] != pid] + revised
        state["audited_papers"].append(pid)
        ctx.emit(
            "evidence_audit",
            "analyse",
            f"证据复核：保留 {len(revised)}/{len(selected)} 条",
            {"paper_id": pid},
        )
        ctx.save("analyse", "逐篇证据复核已保存", state)
    if not state["evidence"]:
        raise ValueError("复核后没有足够原文支持的证据，已停止写作")


async def synthesize(state: GraphState, ctx: AgentContext) -> Analysis:
    evidence = evidence_window(state)
    ids = {e["id"] for e in evidence}

    async def ask(instruction: str, data: dict) -> Analysis:
        ctx.check()
        result = await ctx.model.json(
            "analyse",
            instruction,
            {**data, "evidence": evidence},
            Analysis,
            validator=lambda result: validate_claims(result.claims, ids),
        )
        validate_claims(result.claims, ids)
        return result

    subanalyses = []
    for topic in state["plan"]["subtopics"]:
        result = await ask(prompts.SUBTOPIC, {"subtopic": topic})
        subanalyses.append({"subtopic": topic, **result.model_dump()})
    state["subanalyses"] = subanalyses
    # 已有逐篇复核过的原文，此处只补充书目信息，避免重复传入全部长摘要。
    papers = [
        {key: p.get(key) for key in ("id", "title", "source", "year")} for p in state["papers"]
    ]
    return await ask(prompts.SYNTHESIZE, {"papers": papers, "analyses": subanalyses})


async def analyse(state: GraphState, ctx: AgentContext) -> None:
    await audit_papers(state, ctx)
    analysis = await synthesize(state, ctx)

    state["analysis"] = analysis.model_dump()
    if analysis.followup_queries and can_supplement(state, ctx.request):
        begin_supplement(state, analysis.followup_queries)
    else:
        state["warnings"].extend("证据局限：" + gap for gap in analysis.gaps)
