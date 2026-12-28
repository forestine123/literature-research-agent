"""只读对话图。每次提问独立运行，模型和 SQLite 连接不进入图状态。"""

import re
from functools import cache
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..model import ChatFormatError, ModelClient
from ..schemas import ChatAnswer
from .context import prepare_context, terms
from .prompts import chat_instruction
from .retrieval import ordinals, retrieve


class ChatState(TypedDict, total=False):
    task: dict
    lookup_only: bool
    messages: list[dict]
    question: str
    scope: dict | None
    context: dict
    answer: ChatAnswer
    sources: list[dict]
    extractive: bool


def prepare(state: ChatState) -> dict:
    context = prepare_context(state["task"], state["messages"], state["question"], state["scope"])
    return {"context": context}


def find_material(state: ChatState) -> dict:
    context = state["context"]
    # 纯问候走轻量路径，不把论文内容随问候发给服务。
    if (
        response_mode(state) == "respond"
        and (not state.get("scope") or state["scope"].get("automatic"))
        and re.fullmatch(
            r"(你好呀?|您好|嗨|哈[啰喽]|早上好|晚上好|谢谢你?|hi|hello)[！!。，,？?\s]*",
            state["question"],
            re.I,
        )
    ):
        return {
            "context": {
                "question": state["question"],
                "history": [],
                "scope": {},
                "papers": [],
                "evidence": [],
                "passages": [],
                "coverage": {},
            }
        }
    if (
        response_mode(state) == "respond"
        and context["target"].get("kind") == "process"
        and re.search(
            "进度|用量|工具|检索词|到哪|做了什么|干了什么|执行过程|运行情况|tokens?",
            state["question"],
            re.I,
        )
    ):
        # 进度和调用统计直接来自状态与事件，不为这种问题上传论文正文。
        return {
            "context": {
                **context,
                "report_sections": [],
                "evidence": [],
                "passages": [],
                "coverage": {
                    **context["coverage"],
                    "provided_report_sections": 0,
                    "provided_evidence": 0,
                    "provided_passages": 0,
                },
            }
        }
    context = retrieve(state["task"]["state"], context)
    target = context["target"]
    if target.get("kind") == "paper" and not re.search(
        r"稿件|报告|综述里|我们的|你写|对比|比较|引用|进度|检索|用量|执行|其他文献",
        state["question"],
    ):
        # 单篇问题只带对应文献的材料。保留工作区身份和历史，避免把整份综述当作原文。
        context["papers"] = [p for p in context["papers"] if p["id"] == target["paper_id"]]
        context["report_sections"] = []
        context["progress"] = {"stage": context["progress"]["stage"]}
        context["coverage"]["provided_report_sections"] = 0
    return {"context": context}


def response_mode(state: ChatState) -> str:
    return "lookup" if state.get("lookup_only") else "respond"


def validate_answer(result: ChatAnswer, context: dict) -> None:
    if (
        context.get("reviewing_report")
        and re.search(
            r"哪一?篇|选一篇|告诉我.{0,6}(篇名|标题|序号)|没(有)?(收到|看到).{0,6}(论文|报告)",
            result.answer,
        )
        and re.search(r"[?？]|请|告诉我|没收到|没看到", result.answer)
    ):
        raise ValueError("对象已确定为你撰写的当前调研稿，直接按 report_sections 评阅正文。")
    if context.get("continuing_review"):
        previous = terms(context["history"][-1]["content"])
        current = terms(result.answer)
        if len(current) >= 45 and len(current & previous) > 0.75 * len(current):
            raise ValueError("上轮已有相同点评，直接给出替换段落，省略重复的概述与诊断。")
    result.check_sources({e["id"] for e in context["evidence"] + context["passages"]})
    if re.search(
        r"(?<![A-Za-z0-9])(?:E-[a-zA-Z0-9-]+|B-[a-zA-Z0-9]+-[a-zA-Z0-9-]+)", result.answer
    ):
        raise ValueError("正文不得显示内部编号，请使用论文名称并将引用单独填入 evidence_ids")


def paper_digest(state: ChatState) -> ChatAnswer | None:
    """概览类问题遇到格式故障时，直接呈现指定论文已经复核过的要点。"""
    context = state["context"]
    target = context.get("target", {})
    if target.get("kind") != "paper" or not re.search(
        r"看看|看一下|讲讲|讲一下|介绍|概述|总结|读一下|主要讲|读读", state["question"]
    ):
        return None
    pid = target["paper_id"]
    task_state = state["task"]["state"]
    if pid not in task_state.get("audited_papers", []):
        return None
    reading = task_state["readings"].get(pid, {})
    if reading.get("level") != "fulltext" or not reading.get("pdf_sha256"):
        return None
    blocks = {b["id"]: b for b in reading.get("blocks", [])}
    selected = {}
    for e in context["evidence"]:
        block = blocks.get(e.get("block_id"))
        if (
            e.get("paper_id") != pid
            or not block
            or not e.get("page")
            or block.get("page") != e["page"]
            or not e.get("quote", "").strip()
            or e["quote"] not in block["text"]
            or not e.get("dimension")
            or not e.get("claim", "").strip()
        ):
            continue
        selected.setdefault(e["dimension"], e)
    if not selected:
        return None
    order = ["研究问题", "方法", "数据集", "实验结果", "局限"]
    items = [selected[key] for key in dict.fromkeys(order + list(selected)) if key in selected][:5]
    lines = [f"《{target['label']}》的已核验要点"]
    lines.extend(f"- **{e['dimension']}**　{e['claim']}（第 {e['page']} 页）" for e in items)
    return ChatAnswer(
        answer=lines[0] + "\n\n" + "\n".join(lines[1:]),
        uses_paper_facts=True,
        evidence_ids=[e["id"] for e in items],
    )


async def respond(state: ChatState, runtime: Runtime[ModelClient]) -> dict:
    context = state["context"]
    try:
        result = await runtime.context.json(
            "chat",
            chat_instruction(context),
            context,
            ChatAnswer,
            validator=lambda result: validate_answer(result, context),
        )
    except ChatFormatError:
        result = paper_digest(state)
        if result is None:
            raise
        validate_answer(result, context)
        return {"answer": result, "extractive": True}
    return {"answer": result}


def lookup_match(context: dict) -> dict | None:
    """无选中对象时要求存在词项或页码命中，不把排序第一条冒充检索结果。"""
    scope = context["scope"]
    query = context["question"]
    if scope.get("kind") == "evidence":
        return next((e for e in context["evidence"] if e["id"] == scope["id"]), None)
    if scope.get("kind") == "block":
        return next((e for e in context["passages"] if e["id"] == scope["id"]), None)
    title_by_id = {p["id"]: p["title"] for p in context["papers"]}
    keywords = terms(query)
    pages, by_order = ordinals(query, "页"), ordinals(query, "篇")
    for item in context["passages"] + context["evidence"]:
        if pages:
            if item.get("page") in pages:
                return item
            continue
        title = title_by_id.get(item.get("paper_id"), "")
        if by_order or keywords & terms(title + " " + item["quote"] + " " + item.get("claim", "")):
            return item
    if scope.get("kind") == "paper" and context["passages"] and not pages:
        return context["passages"][0]
    return None


def lookup(state: ChatState) -> dict:
    """纯本地查阅仅摘录已有材料，不模拟自由生成。"""
    context = state["context"]
    scope = context["scope"]
    if context["report_sections"] and (
        scope.get("kind") == "section"
        or context.get("reviewing_report")
        or (not scope and re.search("报告|摘要|章节|结论|综述", context["question"]))
    ):
        section = context["report_sections"][0]
        text = re.sub(r"\[[EB]-[\w-]+\]", "", section["text"])[:650]
        answer = ChatAnswer(
            answer=f"《{section['title']}》节选\n\n{text}", uses_paper_facts=False, evidence_ids=[]
        )
    elif item := lookup_match(context):
        label = "本地原文摘录"
        answer = ChatAnswer(
            answer=label + "\n\n" + item["quote"][:650],
            uses_paper_facts=True,
            evidence_ids=[item["id"]],
        )
    else:
        answer = ChatAnswer(
            answer="没有找到匹配的原文。可以换用原文关键词，或选择一篇论文再查。",
            uses_paper_facts=False,
            evidence_ids=[],
        )
    return {"answer": answer}


def ground(state: ChatState) -> dict:
    """从本轮材料生成题名、原文和定位快照，供历史回复回查。"""
    result, context = state["answer"], state["context"]
    index = {e["id"]: e for e in context["evidence"] + context["passages"]}
    titles = {p["id"]: p["title"] for p in context["papers"]}
    sources = []
    for key in dict.fromkeys(result.evidence_ids):
        item = index[key]
        pid = item.get("paper_id")
        sources.append(
            {
                "id": key,
                "kind": "block" if key.startswith("B-") else "evidence",
                "title": titles.get(pid, "论文原文"),
                "paper_id": pid,
                "page": item.get("page"),
                "block_id": item.get("block_id"),
                "quote": item["quote"],
                "level": state["task"]["state"].get("readings", {}).get(pid, {}).get("level"),
            }
        )
    return {"sources": sources}


@cache
def build_chat_graph():
    graph = StateGraph(ChatState, context_schema=ModelClient)
    for node in (prepare, find_material, respond, lookup, ground):
        graph.add_node(node)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "find_material")
    graph.add_conditional_edges("find_material", response_mode, ["respond", "lookup"])
    graph.add_edge("respond", "ground")
    graph.add_edge("lookup", "ground")
    graph.add_edge("ground", END)
    return graph.compile()
