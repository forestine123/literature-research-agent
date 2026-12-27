"""按篇筛选和阅读，按批抽取证据。只有完整处理一篇后才登记其阅读结果。"""

from collections.abc import Iterator

from ... import prompts
from ...schemas import Block, Extraction, Paper, Reading, Relevance
from ..context import AgentContext
from ..evidence import verified_findings
from ..state import GraphState

PAPER_CHARS = 24_000
BATCH_CHARS = 10_000


def select_blocks(
    blocks: list[Block], ranked_ids: list[str], limit: int = PAPER_CHARS
) -> list[Block]:
    """先保留首尾各四块，再按检索排名填充，最后恢复原文顺序。"""
    by_id = {b.id: b for b in blocks}
    ends = [b.id for b in blocks[:4] + blocks[-4:]]
    chosen = set()
    for block_id in dict.fromkeys(ends + ranked_ids):
        block = by_id.get(block_id)
        if block and len(block.text) <= limit:
            chosen.add(block_id)
            limit -= len(block.text)
    return [block for block in blocks if block.id in chosen]


def batches(blocks: list[Block]) -> Iterator[list[Block]]:
    current, size = [], 0
    for block in blocks:
        if current and size + len(block.text) > BATCH_CHARS:
            yield current
            current, size = [], 0
        current.append(block)
        size += len(block.text)
    if current:
        yield current


async def obtain_reading(paper: Paper, ctx: AgentContext) -> Reading:
    request = ctx.request
    if paper.abstract:
        result = await ctx.model.json(
            "read",
            prompts.RELEVANCE,
            {"topic": request.topic, "focus": request.focus, "paper": paper.model_dump()},
            Relevance,
        )
        ctx.emit(
            "relevance", "read", result.reason, {"paper_id": paper.id, "relevant": result.relevant}
        )
        if not result.relevant:
            return Reading(
                paper_id=paper.id, level="unavailable", blocks=[], warnings=["摘要筛选不相关"]
            )
    ctx.check()
    return await ctx.tools.read(paper)


async def extract(
    paper: Paper, reading: Reading, ctx: AgentContext
) -> tuple[list[dict], list[str]]:
    await ctx.tools.index_blocks(reading)
    blocks = reading.blocks
    if sum(len(b.text) for b in blocks) > PAPER_CHARS:
        ctx.check()
        hits = await ctx.tools.related_blocks(paper.id)
        blocks = select_blocks(
            blocks, [hit["block_id"] for hit in hits if hit["paper_id"] == paper.id]
        )
        reading.warnings.append(
            f"全文共 {len(reading.blocks)} 块，本轮分析 {len(blocks)} 块；不代表逐段完整阅读"
        )

    evidence, warnings = [], []
    for batch in batches(blocks):
        ctx.check()
        result = await ctx.model.json(
            "read",
            prompts.EXTRACT,
            {
                "paper": paper.title,
                "level": reading.level,
                "blocks": [b.model_dump() for b in batch],
            },
            Extraction,
        )
        accepted, rejected = verified_findings(paper.id, batch, result.findings, len(evidence))
        evidence.extend(e.model_dump() for e in accepted)
        warnings.extend(rejected)
        reading.analysed_blocks.extend(b.id for b in batch)
    return evidence, warnings


async def read(state: GraphState, ctx: AgentContext) -> None:
    state["vector_mode"] = ctx.tools.vector_mode
    for item in state["papers"]:
        ctx.check()
        paper = Paper.model_validate(item)
        if paper.id in state["readings"]:
            continue
        reading = await obtain_reading(paper, ctx)
        excluded = "摘要筛选不相关" in reading.warnings
        if reading.blocks:
            ctx.check()
            evidence, rejected = await extract(paper, reading, ctx)
            state["evidence"].extend(evidence)
            state["warnings"].extend(rejected)
            message = f"已保存《{paper.title}》：{len(evidence)} 条证据"
        else:
            message = "摘要筛选结果已保存" if excluded else "材料不可读，已记录"
        if not excluded:
            state["warnings"].extend(reading.warnings)
        state["readings"][paper.id] = reading.model_dump()
        ctx.save("read", message, state)

    if not state["evidence"]:
        raise ValueError("未取得通过原文匹配检查的证据，已停止生成报告")
