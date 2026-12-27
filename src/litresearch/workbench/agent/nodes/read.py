"""按篇筛选和阅读，按批抽取证据。只有完整处理一篇后才登记其阅读结果。"""

from collections.abc import Iterator

from ... import prompts
from ...model import OutputLimitError
from ...schemas import Block, Extraction, Paper, Reading, Relevance
from ...sources import paper_keys
from ..context import AgentContext
from ..evidence import verified_findings
from ..state import GraphState
from .search import collect_candidates, fill_candidates

PAPER_CHARS = 14_000
BATCH_CHARS = PAPER_CHARS


def select_blocks(
    blocks: list[Block], ranked_ids: list[str], limit: int = PAPER_CHARS
) -> list[Block]:
    """保留题名和摘要，优先方法、结果与局限，避免参考文献占据末尾名额。"""
    by_id = {b.id: b for b in blocks}
    priority = [b.id for b in blocks[:2]]
    for terms in (("results", "实验结果"), ("conclusion", "结论"), ("method", "方法")):
        match = next(
            (b for b in blocks[2:] if any(t in b.text[:140].casefold() for t in terms)), None
        )
        if match:
            priority.append(match.id)
    chosen = set()
    for block_id in dict.fromkeys(priority + ranked_ids + list(by_id)):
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


async def obtain_reading(paper: Paper, ctx: AgentContext, state: GraphState) -> Reading:
    request = ctx.request
    if not paper.local_file:
        cached = state["screenings"].get(paper.id)
        if cached is not None:
            result = Relevance.model_validate(cached)
        else:
            result = await ctx.model.json(
                "read",
                prompts.RELEVANCE,
                {
                    "topic": request.topic,
                    "focus": request.focus,
                    "exclude": request.exclude,
                    "paper": paper.model_dump(),
                },
                Relevance,
            )
            ctx.emit(
                "relevance",
                "read",
                result.reason,
                {"paper_id": paper.id, "relevant": result.relevant},
            )
            state["screenings"][paper.id] = result.model_dump()
            ctx.save("read", "相关性筛选已保存", state)
        if not result.relevant:
            return Reading(
                paper_id=paper.id,
                level="excluded",
                blocks=[],
                warnings=[result.reason],
            )
    ctx.check()
    return await ctx.tools.read(paper)


async def extract_batch(paper: Paper, blocks: list[Block], ctx: AgentContext, start: int):
    """回答反复截断时仅拆分未完成的批次，每次仍按本批原文逐条定位。"""
    ctx.check()
    try:
        result = await ctx.model.json(
            "read",
            prompts.EXTRACT,
            {
                "paper": paper.title,
                "level": "fulltext",
                "blocks": [b.model_dump() for b in blocks],
            },
            Extraction,
        )
    except OutputLimitError:
        if len(blocks) <= 1:
            raise
        middle = len(blocks) // 2
        ctx.emit("retry", "read", "证据抽取回答被截断，已拆分当前批次")
        first, left_notes = await extract_batch(paper, blocks[:middle], ctx, start)
        second, right_notes = await extract_batch(paper, blocks[middle:], ctx, start + len(first))
        return first + second, left_notes + right_notes
    return verified_findings(paper.id, blocks, result.findings, start)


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
        accepted, rejected = await extract_batch(paper, batch, ctx, len(evidence))
        evidence.extend(e.model_dump() for e in accepted)
        warnings.extend(rejected)
        reading.analysed_blocks.extend(b.id for b in batch)
    return evidence, warnings


async def read(state: GraphState, ctx: AgentContext) -> None:
    state["vector_mode"] = ctx.tools.vector_mode
    request = ctx.request
    if (
        not state["papers"]
        and not state["reserve_papers"]
        and any(p["kind"] == "unavailable" for p in state["skipped_papers"])
        and request.include_online
    ):
        # 仅用户明确恢复已耗尽候选的任务时，刷新下载地址，沿用筛选决定。
        queries = state["plan"]["queries"]
        found = await collect_candidates(state, ctx, queries, "read")
        if found:
            previous = state["skipped_papers"]
            state["skipped_papers"] = [p for p in previous if p["kind"] != "unavailable"]
            if not fill_candidates(state, ctx, queries, found, "read"):
                state["skipped_papers"] = previous
            else:
                ctx.save("read", "已刷新全文候选地址", state)
    while True:
        for item in list(state["papers"]):
            ctx.check()
            paper = Paper.model_validate(item)
            saved = state["readings"].get(paper.id)
            if saved and saved.get("level") == "fulltext" and saved.get("pdf_sha256"):
                continue
            if saved and any(e["paper_id"] == paper.id for e in state["evidence"]):
                raise ValueError("旧检查点含未经全文核验的证据，请追加调研以重新获取 PDF")
            reading = await obtain_reading(paper, ctx, state)
            if reading.level != "fulltext" or not reading.blocks:
                excluded = reading.level == "excluded"
                reason = reading.warnings[-1] if reading.warnings else "未取得可读 PDF"
                state["skipped_papers"].append(
                    {
                        "id": paper.id,
                        "title": paper.title,
                        "url": paper.url,
                        "kind": "excluded" if excluded else "unavailable",
                        "reason": reason,
                        "keys": sorted(paper_keys(paper)),
                        "round": state["round"],
                    }
                )
                state["papers"].remove(item)
                state["readings"].pop(paper.id, None)
                status = "主题筛除" if excluded else "未取得全文"
                ctx.save("read", f"{status}《{paper.title}》：{reason}", state)
                continue
            ctx.check()
            evidence, rejected = await extract(paper, reading, ctx)
            state["evidence"].extend(evidence)
            state["warnings"].extend(rejected + reading.warnings)
            state["readings"][paper.id] = reading.model_dump()
            ctx.save("read", f"已保存《{paper.title}》：{len(evidence)} 条证据", state)

        online = sum(p["id"] not in request.uploads for p in state["papers"])
        if not request.include_online or online >= request.max_papers:
            break
        count = fill_candidates(state, ctx, state["plan"]["queries"], [], "read")
        if not count:
            break
        ctx.save("read", f"补入 {count} 篇候选文献，继续核验全文", state)

    if not state["papers"]:
        if any(p["kind"] == "unavailable" for p in state["skipped_papers"]):
            raise ValueError("未取得可核验的 PDF，已停止写作。可在网络恢复后继续检索，或上传全文。")
        raise ValueError("候选文献均已被筛除。请查看筛选记录，调整检索范围或上传全文。")
    state["reserve_papers"] = []
    if request.include_online and online < request.max_papers:
        state["warnings"].append(
            f"核验通过 {online} 篇在线全文，少于设定上限 {request.max_papers} 篇，未使用摘要补足。"
        )
    if not state["evidence"]:
        raise ValueError("未取得通过原文匹配检查的证据，已停止生成报告")
