"""将分析结果组织为章节，先验证每章可引用的证据集合。"""

from ... import prompts
from ...schemas import Outline
from ..context import AgentContext
from ..state import GraphState
from .material import evidence_window


def validate_outline(outline: Outline, ids: set[str]) -> None:
    for section in outline.sections:
        if not set(section.evidence_ids) <= ids:
            raise ValueError("大纲引用了不存在的证据，已停止写作")


async def outline(state: GraphState, ctx: AgentContext) -> None:
    bound = {eid for claim in state["analysis"].get("claims", []) for eid in claim["evidence_ids"]}
    evidence = evidence_window(state, bound)
    ids = {e["id"] for e in evidence}
    section_limit = min(4, max(2, len(state["papers"]) + 1))
    result = await ctx.model.json(
        "outline",
        prompts.OUTLINE.format(section_limit=section_limit),
        {
            "topic": ctx.request.topic,
            "analysis": state["analysis"],
            "evidence": evidence,
        },
        Outline,
        validator=lambda result: validate_outline(result, ids),
    )
    validate_outline(result, ids)
    state["outline"] = result.model_dump()
