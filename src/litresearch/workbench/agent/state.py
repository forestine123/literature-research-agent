"""可直接保存为 SQLite JSON 的调研状态。工具、模型、凭据不进图状态。"""

from typing import NotRequired, TypedDict

from ..schemas import Request


class GraphState(TypedDict):
    # 调度与恢复
    done: list[str]
    round: int
    next_queries: list[str]
    usage: dict[str, dict[str, int]]
    warnings: list[str]
    diagnostics: list[dict]
    # 节点产物以 schemas.py 中相应模型的 model_dump() 保存
    plan: NotRequired[dict]
    papers: list[dict]
    reserve_papers: list[dict]
    skipped_papers: list[dict]
    readings: dict[str, dict]
    vector_mode: NotRequired[str]
    evidence: list[dict]
    audited_papers: list[str]
    subanalyses: NotRequired[list[dict]]
    analysis: NotRequired[dict]
    outline: NotRequired[dict]
    sections: list[dict]
    previous_drafts: NotRequired[list[list[dict]]]
    frontmatter: NotRequired[dict]
    frontmatter_issues: NotRequired[list[str]]
    report: NotRequired[str]
    reused_from: NotRequired[str]


def restore_state(saved: dict) -> GraphState:
    """补齐旧检查点。旧版 next_queries 在检索成功后仍可能残留。"""
    saved = saved.copy()
    pending = saved.pop("supplement", False)
    state: GraphState = {
        "done": [],
        "round": 0,
        "next_queries": [],
        "usage": {},
        "warnings": [],
        "diagnostics": [],
        "papers": [],
        "reserve_papers": [],
        "skipped_papers": [],
        "readings": {},
        "evidence": [],
        "audited_papers": [],
        "sections": [],
        **saved,
    }
    if pending:
        # 旧版刚保存 analyse/write、尚未执行条件边时中断。
        begin_supplement(state, state["next_queries"])
    elif (
        state["done"] == ["search"]
        and not state["papers"]
        and not state["reserve_papers"]
        and any(item["kind"] == "unavailable" for item in state["skipped_papers"])
    ):
        # 所有可用候选都因全文失败而耗尽。用户恢复时重新查题录，保留主题筛除与累计用量。
        state["skipped_papers"] = [
            item for item in state["skipped_papers"] if item["kind"] == "excluded"
        ]
        state["done"] = []
        state["round"] = max(0, state["round"] - 1)
    elif "search" in state["done"]:
        state["next_queries"] = []
    return state


def can_supplement(state: GraphState, request: Request) -> bool:
    """两条回边共用轮次与篇数上限，本地资料不占用在线候选名额。"""
    return (
        request.include_online
        and state["round"] < request.max_rounds
        and sum(p["id"] not in request.uploads for p in state["papers"]) < request.max_papers
    )


def begin_supplement(state: GraphState, queries: list[str]) -> None:
    """保留已读论文和证据，下一轮须基于新材料重做分析、大纲及正文。"""
    if not queries:
        raise ValueError("补检索缺少查询词")
    state["done"] = []
    state["next_queries"] = queries
    if state["sections"]:
        state["previous_drafts"] = [*state.get("previous_drafts", []), state["sections"]]
        state["sections"] = []
    state["subanalyses"] = []
    state["analysis"] = {}
    state["outline"] = {}
    state["frontmatter"] = {}
    state["frontmatter_issues"] = []
    state["report"] = ""
