"""五个阶段依次运行。检查点记录连续完成的阶段，恢复时只处理未完成的工作。"""

from collections.abc import Awaitable, Callable
from functools import cache

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..schemas import STAGES
from .context import AgentContext
from .nodes.analyse import analyse
from .nodes.outline import outline
from .nodes.read import read
from .nodes.search import search
from .nodes.write import write
from .state import GraphState

Node = Callable[[GraphState, AgentContext], Awaitable[None]]
NODES: dict[str, Node] = {
    "search": search,
    "read": read,
    "analyse": analyse,
    "outline": outline,
    "write": write,
}


def validate_stage(name: str, state: GraphState) -> None:
    """节点的退出条件也用于检查恢复的产物，避免只凭 done 越过缺失步骤。"""
    papers = {p["id"] for p in state["papers"]}
    evidence = {item["id"] for item in state["evidence"]}
    if name == "search":
        # 阅读中途暂停时，当前批次可能刚被筛完，后续由阅读节点处理候补。
        consumed = state["done"] == ["search"] and state["skipped_papers"]
        if (
            not state.get("plan", {}).get("queries")
            or state["next_queries"]
            or not (papers or consumed)
        ):
            raise ValueError("检索计划或候选文献不完整")
    elif name == "read":
        for pid in papers:
            reading = state["readings"].get(pid, {})
            if not (
                reading.get("level") == "fulltext"
                and reading.get("pdf_sha256")
                and reading.get("blocks")
                and reading.get("analysed_blocks")
            ):
                raise ValueError("尚有文献未完成全文核验与提取")
        if not evidence or any(e["paper_id"] not in papers for e in state["evidence"]):
            raise ValueError("没有可用于分析的完整原文证据")
    elif name == "analyse":
        if not {e["paper_id"] for e in state["evidence"]} <= set(state["audited_papers"]):
            raise ValueError("尚有文献的证据未复核")
        claims = state.get("analysis", {}).get("claims", [])
        if not claims or any(
            not c["evidence_ids"] or not set(c["evidence_ids"]) <= evidence for c in claims
        ):
            raise ValueError("综合分析缺少有证据支持的结论")
    elif name == "outline":
        plans = state.get("outline", {}).get("sections", [])
        if not plans or any(
            not p["evidence_ids"] or not set(p["evidence_ids"]) <= evidence for p in plans
        ):
            raise ValueError("大纲缺少章节或引用了无效证据")
    elif name == "write":
        plans = state["outline"]["sections"]
        if len(plans) != len(state["sections"]) or not state.get("report", "").strip():
            raise ValueError("尚未完成全部章节与报告")
        for plan, section in zip(plans, state["sections"], strict=True):
            if (
                section["title"] != plan["title"]
                or not section.get("paragraphs")
                or any(
                    not p["evidence_ids"] or not set(p["evidence_ids"]) <= set(plan["evidence_ids"])
                    for p in section["paragraphs"]
                )
            ):
                raise ValueError("正文章节或引用与大纲不一致")


def stage_node(name: str, handler: Node):
    async def run(state: GraphState, runtime: Runtime[AgentContext]) -> dict:
        ctx = runtime.context
        ctx.check()
        done = state["done"]
        if done != list(STAGES[: len(done)]):
            raise ValueError("检查点中的阶段顺序异常，已停止执行")
        if name in done:
            validate_stage(name, state)
            return {}
        if done != list(STAGES[: STAGES.index(name)]):
            raise ValueError("前置阶段尚未完成")

        # 仅复制可变容器的外层。论文、原文块和已生成段落由节点整体替换。
        work = {
            key: value.copy() if isinstance(value, (list, dict)) else value
            for key, value in state.items()
        }
        ctx.emit("stage", name, f"开始 {name} 阶段")
        ctx.save(name, "阶段开始", work)
        await handler(work, ctx)
        ctx.check()
        validate_stage(name, work)
        work["done"].append(name)
        ctx.save(name, "阶段完成", work)
        return work

    return run


@cache
def build_graph():
    """一次编译，多任务共用拓扑。节点内的补位与修订不会重新调度前序阶段。"""
    graph = StateGraph(GraphState, context_schema=AgentContext)
    previous = START
    for name in STAGES:
        graph.add_node(name, stage_node(name, NODES[name]))
        graph.add_edge(previous, name)
        previous = name
    graph.add_edge(previous, END)
    return graph.compile()
