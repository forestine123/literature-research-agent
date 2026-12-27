"""规划查询、取得候选文献并按预算合并。"""

from ... import prompts
from ...schemas import Paper, Plan
from ...sources import in_period, select
from ..context import AgentContext
from ..state import GraphState


async def search(state: GraphState, ctx: AgentContext) -> None:
    request = ctx.request
    if "plan" not in state:
        plan = await ctx.model.json("search", prompts.PLAN, request.model_dump(), Plan)
        state["plan"] = plan.model_dump()
        ctx.save("search", "检索计划已保存", state)

    ctx.check()
    queries = state["next_queries"] or state["plan"]["queries"]
    existing = [Paper.model_validate(p) for p in state["papers"]]
    # 本地材料按上传 ID 保留，只有在线结果参加年份筛选、去重与补检索。
    local = [p for p in existing if p.id in request.uploads]
    if request.uploads and not local:
        local = list({p.id: p for p in ctx.tools.uploads()}.values())
    online = [p for p in existing if p.id not in request.uploads and in_period(p, request)]
    if request.include_online:
        found, notes = await ctx.tools.search(queries)
        ctx.check()
        state["diagnostics"].extend(notes)
        for note in notes:
            message = f"{note['source']}：{note['status']}，{note['count']} 篇"
            if note.get("excluded_by_year"):
                message += f"，已排除 {note['excluded_by_year']} 篇年份不明或超出范围的文献"
            ctx.emit("source", "search", message, note)

        seen = {p.id for p in online}
        added = [p for p in select(online + found, request, queries) if p.id not in seen]
        online = (online + added)[: request.max_papers]
        if not online and local:
            state["warnings"].append("在线检索未获得可用文献，本次分析只使用所选 PDF。")
    merged = local + online
    if not merged:
        raise ValueError("没有可用论文。请查看来源状态、调整检索词或上传 PDF 后创建任务。")
    state["papers"] = [p.model_dump() for p in merged]
    state["round"] += 1
    state["next_queries"] = []
