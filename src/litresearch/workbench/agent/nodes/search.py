"""检索、合并与补位。候选缓存在图状态，只有入选论文计入篇数。"""

from ... import prompts
from ...schemas import Paper, Plan
from ...sources import in_period, select
from ..context import AgentContext
from ..state import GraphState, can_supplement


def record_sources(state, ctx, notes, stage):
    state["diagnostics"].extend(notes)
    for note in notes:
        message = f"{note['source']}：{note['status']}，{note['count']} 篇"
        if note.get("verification"):
            message += f"，经 {note['verification']} 核验"
        if note.get("excluded_by_year"):
            message += f"，已排除 {note['excluded_by_year']} 篇年份不明或超出范围的文献"
        ctx.emit("source", stage, message, note)


def fill_candidates(state: GraphState, ctx: AgentContext, queries, found, stage):
    """按轮次限制补位次数，使用已去重的候补论文填充空缺。"""
    request = ctx.request
    existing = [Paper.model_validate(p) for p in state["papers"]]
    local = [p for p in existing if p.id in request.uploads]
    online = [p for p in existing if p.id not in request.uploads and in_period(p, request)]
    pool = [Paper.model_validate(p) for p in state["reserve_papers"]] + found
    ignored = {key for item in state["skipped_papers"] for key in item["keys"]}
    extra = min(10, 2 * request.max_papers)
    current_round = state["round"] + (stage == "search")
    remaining = (
        request.max_papers
        + extra
        - sum(p["round"] == current_round for p in state["skipped_papers"])
    )
    if remaining <= len(online):
        state["reserve_papers"] = []
        return 0

    ranked = select(online + pool, request, queries, limit=remaining, ignored=ignored)
    seen = {p.id for p in online}
    available = [p for p in ranked if p.id not in seen]
    slots = min(request.max_papers, remaining) - len(online)
    added = available[:slots]
    state["papers"] = [p.model_dump() for p in local + online + added]
    state["reserve_papers"] = [p.model_dump() for p in available[slots:][:extra]]
    return len(added)


async def collect_candidates(
    state: GraphState, ctx: AgentContext, queries, stage: str
) -> list[Paper]:
    found, notes = await ctx.tools.search(queries, stage=stage)
    ctx.check()
    record_sources(state, ctx, notes, stage)
    # 联网搜索与学术检索共同提供首批候选，用户关闭或未选 arXiv 时不发网页请求。
    denied = any(n["source"] == "arxiv" and n["status"] in ("http_401", "http_403") for n in notes)
    if not denied:
        discovered, web_notes = await ctx.tools.discover(queries, stage=stage)
        ctx.check()
        record_sources(state, ctx, web_notes, stage)
        found.extend(discovered)
    return found


async def search(state: GraphState, ctx: AgentContext) -> None:
    request = ctx.request
    if "plan" not in state:
        plan = await ctx.model.json("search", prompts.PLAN, request.model_dump(), Plan)
        state["plan"] = plan.model_dump()
        ctx.save("search", "检索计划已保存", state)

    ctx.check()
    queries = state["next_queries"] or state["plan"]["queries"]
    if request.uploads and not any(p["id"] in request.uploads for p in state["papers"]):
        local = {p.id: p for p in ctx.tools.uploads()}
        state["papers"].extend(p.model_dump() for p in local.values())
    if request.include_online:
        plan = state["plan"]
        reserve = list(
            dict.fromkeys(
                q for q in plan.get("reserve_queries", []) if q and q not in plan["queries"]
            )
        )
        while True:
            ctx.check()
            found = await collect_candidates(state, ctx, queries, "search")
            fill_candidates(state, ctx, queries, found, "search")
            state["round"] += 1
            state["next_queries"] = []
            if not can_supplement(state, request) or state["round"] > len(reserve):
                break
            queries = [reserve[state["round"] - 1]]
            state["next_queries"] = queries
            ctx.emit("search_batch", "search", "候选不足，使用备用检索词", {"queries": queries})
            ctx.save("search", "已保存本批候选及下一条查询", state)
        if request.uploads and all(p["id"] in request.uploads for p in state["papers"]):
            state["warnings"].append("在线检索未获得可用文献，本次分析只使用所选 PDF。")
    if not state["papers"]:
        raise ValueError("没有可用论文。请查看来源状态、调整检索词或上传 PDF 后创建任务。")
    if not request.include_online:
        state["round"] = 1
    state["next_queries"] = []
