"""检查右侧对话使用的证据编号与文稿、证据索引一致。"""

import asyncio
from copy import deepcopy

import pytest

from litresearch.workbench.chat.context import numbered_evidence, resolve_scope
from litresearch.workbench.chat.graph import build_chat_graph, lookup, validate_answer
from litresearch.workbench.conversation import conversation_context
from litresearch.workbench.manuscript import publication_markdown
from litresearch.workbench.schemas import ChatAnswer, ChatScope


@pytest.fixture
def task():
    # 编号跨越多篇论文，内部尾号在各篇重新计数。第 35 条落在默认的 24 条检索窗口外。
    papers = [{"id": pid, "title": f"文献{pid}"} for pid in ("a", "b")]
    readings = {p["id"]: {"level": "fulltext", "blocks": []} for p in papers}
    evidence = []
    for number in range(1, 41):
        pid, page = ("a", number) if number <= 20 else ("b", number - 20)
        block = {"id": f"p{page}-b1", "page": page, "text": f"文献{pid}第{page}页的原文"}
        readings[pid]["blocks"].append(block)
        evidence.append(
            {
                "id": f"E-{pid}-{page}",
                "paper_id": pid,
                "page": page,
                "claim": "同样的关键词",
                "block_id": block["id"],
                "quote": block["text"],
            }
        )
    state = {
        "papers": papers,
        "readings": readings,
        "evidence": evidence,
        "report": "## 方法\n\n对比 [E-b-15] [E-a-2]",
    }
    return {"id": "v1", "topic": "证据编号", "state": state}


@pytest.mark.parametrize(
    "question",
    [
        "解释证据 35 的原文依据",
        "第35条证据来自哪篇？",
        "第三十五条证据",
        "你写的报告里 [证据 35] 在哪页？",
    ],
)
def test_visible_number_overrides_passive_paper_scope(task, question):
    original = deepcopy(task)
    assert "[证据 35]" in publication_markdown(task["state"])
    scope = resolve_scope(task, ChatScope(kind="paper", id="a", automatic=True))
    ctx = conversation_context(task, [], question, scope)
    assert ctx["target"]["kind"] == "evidence" and ctx["target"]["id"] == "E-b-15"
    assert [(e["display_number"], e["id"]) for e in ctx["evidence"]] == [(35, "E-b-15")]
    assert [b["id"] for b in ctx["passages"]] == ["B-b-p15-b1"]
    assert ctx["report_sections"][0]["available_evidence"] == ["E-b-15"]
    assert task == original


@pytest.mark.parametrize(
    "question",
    ["证据 35、2、35", "第 35 条和第 2 条证据", "证据35与证据2", "第三十五条证据与第2条证据"],
)
def test_numbers_across_papers_preserve_request_order(task, question):
    ctx = conversation_context(task, [], question)
    assert ctx["target"]["kind"] == "index"
    assert ctx["target"]["evidence_numbers"] == [35, 2]
    assert [e["id"] for e in ctx["evidence"]] == ["E-b-15", "E-a-2"]
    assert {b["id"] for b in ctx["passages"]} == {"B-b-p15-b1", "B-a-p2-b1"}


def test_manual_pin_has_priority(task):
    pinned = resolve_scope(task, ChatScope(kind="evidence", id="E-a-2"))
    ctx = conversation_context(task, [], "证据 35", pinned)
    assert ctx["target"] == pinned
    assert [e["display_number"] for e in ctx["evidence"]] == [2]


def test_out_of_bounds_does_not_fall_back_to_other_material(task):
    ctx = conversation_context(task, [], "报告中的证据 0 和 41 呢？")
    assert ctx["target"]["missing_evidence_numbers"] == [0, 41]
    assert not ctx["evidence"] and not ctx["passages"]
    assert not ctx["report_sections"][0]["available_evidence"]
    assert not lookup({"context": ctx})["answer"].evidence_ids
    with pytest.raises(ValueError, match="本轮"):
        validate_answer(
            ChatAnswer(answer="引用无效", uses_paper_facts=True, evidence_ids=["E-a-1"]), ctx
        )
    mixed = conversation_context(task, [], "证据 41 和第 35 条证据")
    assert mixed["target"]["missing_evidence_numbers"] == [41]
    assert [e["id"] for e in mixed["evidence"]] == ["E-b-15"]


def test_graph_locates_original_page_without_model(task):
    result = asyncio.run(
        build_chat_graph().ainvoke(
            {
                "task": task,
                "messages": [],
                "question": "证据 35",
                "scope": None,
                "lookup_only": True,
            }
        )
    )
    assert result["answer"].evidence_ids == ["E-b-15"]
    source = result["sources"][0]
    assert source["title"] == "文献b" and source["page"] == 15


@pytest.mark.parametrize(
    "question", ["有证据 20 条", "证据 35% 可信", "第二篇第 3 页", "证据一共多少条"]
)
def test_counts_and_page_numbers_are_not_references(task, question):
    assert not numbered_evidence(task, question)
