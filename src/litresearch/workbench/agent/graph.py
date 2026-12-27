"""LangGraph 只负责编排。节点处理调研业务，条件边只读状态。"""

from collections.abc import Awaitable, Callable
from functools import cache

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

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


def after_analyse(state: GraphState) -> str:
    return "search" if state["next_queries"] else "outline"


def after_write(state: GraphState) -> str:
    return "search" if state["next_queries"] else END


def stage_node(name: str, handler: Node):
    """统一处理恢复、停止和阶段事件。串行图中每个节点独占本步工作副本。"""

    async def run(state: GraphState, runtime: Runtime[AgentContext]) -> dict:
        ctx = runtime.context
        ctx.check()
        if name in state["done"]:
            return {}

        # 仅复制可变容器的外层。论文、原文块和已生成段落由节点整体替换。
        work = {
            key: value.copy() if isinstance(value, (list, dict)) else value
            for key, value in state.items()
        }
        ctx.emit("stage", name, f"开始 {name} 阶段")
        ctx.save(name, "阶段开始", work)
        await handler(work, ctx)
        if work["next_queries"]:
            # 重置 done 和登记补检索词在同一检查点完成，路由无需写库。
            ctx.emit(
                "supplement", name, "证据不足，在指定轮次和篇数内补检索", {"queries": work["next_queries"]}
            )
            ctx.save("search", "证据缺口触发下一轮检索", work)
        else:
            work["done"].append(name)
            ctx.save(name, "阶段完成", work)
        ctx.check()
        return work

    return run


@cache
def build_graph():
    """一次编译，多任务共用拓扑。运行时上下文、图状态按任务隔离。"""
    graph = StateGraph(GraphState, context_schema=AgentContext)
    for name, handler in NODES.items():
        graph.add_node(name, stage_node(name, handler))

    graph.add_edge(START, "search")
    graph.add_edge("search", "read")
    graph.add_edge("read", "analyse")
    graph.add_conditional_edges("analyse", after_analyse, ["search", "outline"])
    graph.add_edge("outline", "write")
    graph.add_conditional_edges("write", after_write, ["search", END])
    return graph.compile()
