"""右栏工作流的材料边界、回复校验、历史隔离和离线查阅。"""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat.context import resolve_scope
from litresearch.workbench.chat.graph import build_chat_graph, validate_answer
from litresearch.workbench.conversation import conversation_context, reply
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import ChatAnswer, ChatScope, Request, Settings
from litresearch.workbench.store import Store


@pytest.fixture
def study(tmp_path):
    store = Store(tmp_path)
    config = Settings()
    config.providers["default"].model = "mock"
    store.save_settings(config)
    tid = store.create(Request(topic="当前研究", mode="live"))
    state = {
        "papers": [{"id": "p1", "title": "论文甲"}, {"id": "p2", "title": "论文乙"}],
        "plan": {"queries": ["sample query"]},
        "analysis": {"gaps": ["缺少时间维度"]},
        "readings": {
            "p1": {"level": "abstract", "blocks": [{"id": "b1", "text": "第一篇的原文摘要。"}]},
            "p2": {
                "level": "fulltext",
                "analysed_blocks": ["b1"],
                "blocks": [
                    {"id": "b1", "page": 1, "text": "论文乙的第一页原文。"},
                    {"id": "b2", "page": 3, "text": "第三页的隐藏指标是 Aurora。"},
                ],
            },
        },
        "evidence": [
            {"id": "E-1", "paper_id": "p1", "block_id": "b1", "quote": "第一篇的原文摘要。"},
            {"id": "E-2", "paper_id": "p2", "block_id": "b1", "quote": "论文乙的第一页原文。"},
        ],
        "report": "## 方法\n\n方法一 [E-1]\n\n## 局限\n\n材料覆盖有限 [E-2]",
    }
    store.checkpoint(tid, state, "write")
    store.status(tid, "completed")
    return store, tid


def test_chat_graph_modes_and_history(study):
    store, tid = study
    edges = {(edge.source, edge.target) for edge in build_chat_graph().get_graph().edges}
    assert {
        ("find_material", "respond"),
        ("find_material", "lookup"),
        ("lookup", "ground"),
        ("respond", "ground"),
    } <= edges
    messages = [
        {"task_id": k, "status": "completed", "content": k, "role": "user"} for k in (tid, "old")
    ]
    ctx = conversation_context(store.get(tid), messages, "第二篇第三页 Aurora")
    assert [m["content"] for m in ctx["history"]] == [tid]
    assert ctx["passages"][0]["id"] == "B-p2-b2"
    second = conversation_context(store.get(tid), [], "第二篇第三页")
    assert second["passages"][0]["id"] == "B-p2-b2"
    compare = conversation_context(store.get(tid), [], "比较第一篇和第二篇的结果")
    assert {e["paper_id"] for e in compare["evidence"]} == {"p1", "p2"}
    assert [e["id"] for e in ctx["evidence"]] == ["E-2"]
    assert ctx["progress"]["gaps"] == ["缺少时间维度"]
    assert ctx["papers"][1]["analysed_blocks"] == 1 and ctx["papers"][1]["total_blocks"] == 2


@pytest.mark.parametrize(
    "kind,key",
    [
        ("section", "局限"),
        ("paper", "p2"),
        ("block", "B-p2-b1"),
        ("evidence", "E-2"),
    ],
)
def test_pinned_context_and_invalid_scope(study, kind, key):
    store, tid = study
    task = store.get(tid)
    scope = resolve_scope(task, ChatScope(kind=kind, id=key))
    ctx = conversation_context(task, [], "方法一", scope)
    assert ctx["evidence"][0]["id"] == "E-2"
    if kind == "section":
        assert ctx["report_sections"][0]["title"] == "局限"
    else:
        assert all(e["paper_id"] == "p2" for e in ctx["evidence"] + ctx["passages"])
    with pytest.raises(ValueError):
        resolve_scope(task, ChatScope(kind=kind, id="not-this-task"))


def test_chat_retry_and_source_snapshot_do_not_change_report(study, monkeypatch):
    store, tid = study
    task = store.get(tid)
    calls = []

    async def fake_post(self, provider, payload):
        parsed = json.loads(payload)
        calls.append(parsed)
        if len(calls) == 2:
            assert "本轮" in parsed["correction"]
        return json.dumps(
            {
                "answer": "该文有一项补充指标。",
                "uses_paper_facts": True,
                "evidence_ids": ["B-p2-b2" if len(calls) > 1 else "B-other-b2"],
            }
        ), (15, 4)

    monkeypatch.setattr(ModelClient, "_post", fake_post)
    mid = store.begin_chat(tid, tid, "第三页的 Aurora 呢？")
    asyncio.run(reply(store, tid, tid, mid, "第三页的 Aurora 呢？"))
    msg = Store(store.root).session(tid)["messages"][-1]
    assert msg["status"] == "completed" and msg["usage"]["chat"]["calls"] == 2
    source = msg["context"]["sources"][0]
    assert source["page"] == 3 and source["title"] == "论文乙" and "Aurora" in source["quote"]
    assert store.get(tid) == task


def test_greeting_does_not_send_documents(study, monkeypatch):
    store, tid = study

    async def greeting(self, stage, instruction, data, schema, validator):
        assert "论文乙" not in str(data) and not data["passages"] and not data["evidence"]
        return ChatAnswer(answer="你好，想聊什么？", uses_paper_facts=False, evidence_ids=[])

    monkeypatch.setattr(ModelClient, "json", greeting)
    mid = store.begin_chat(tid, tid, "你好！")
    asyncio.run(reply(store, tid, tid, mid, "你好！"))
    assert store.session(tid)["messages"][-1]["content"] == "你好，想聊什么？"


def test_version_filter_and_local_lookup_without_provider(study, monkeypatch):
    store, tid = study
    other = store.create(Request(session_id=tid, topic="下一版"))
    store.finish_chat(store.begin_chat(tid, other, "另一版问题"), "另一版回答")

    def never(*args, **kwargs):
        raise AssertionError("本地查阅不应调用模型")

    monkeypatch.setattr(ModelClient, "json", never)
    with TestClient(create_app(store.root)) as client:
        url = f"/api/sessions/{tid}"
        assert not client.get(url, params={"include_messages": False}).json()["messages"]
        assert not client.get(url, params={"task_id": tid}).json()["messages"]
        assert client.get(url, params={"task_id": "missing"}).status_code == 404
        payload = {"content": "第二篇第 3 页", "task_id": tid, "lookup_only": True}
        invalid = {**payload, "scope": {"kind": "block", "id": "B-other-1"}}
        assert client.post(url + "/messages", json=invalid).status_code == 400
        assert client.post(url + "/messages", json=payload).status_code == 202
        for _ in range(100):
            result = client.get(url, params={"task_id": tid}).json()
            if result["messages"][-1]["status"] != "running":
                break
            time.sleep(0.03)
        assert len(result["messages"]) == 2 and "另一版" not in str(result["messages"])
        answer = result["messages"][-1]
        assert answer["status"] == "completed" and not answer["usage"]
        assert "Aurora" in answer["content"] and answer["context"]["mode"] == "lookup"
        assert len(client.get(url).json()["messages"]) == 4


def test_scope_and_validation_work_on_partial_task(study):
    store, tid = study
    task = store.get(tid)
    task["state"].pop("report")
    task["state"]["sections"] = [
        {"title": "草稿", "paragraphs": [{"text": "部分结果", "evidence_ids": ["E-2"]}]}
    ]
    ctx = conversation_context(
        task, [], "解释草稿", resolve_scope(task, ChatScope(kind="section", id="草稿"))
    )
    assert not ctx["report_available"] and ctx["report_sections"][0]["text"] == "部分结果"
    with pytest.raises(ValueError):
        validate_answer(
            ChatAnswer(answer="参考 B-p2-b2", uses_paper_facts=True, evidence_ids=["B-p2-b2"]), ctx
        )


@pytest.mark.parametrize("question", ["看看这篇论文", "你写的这篇", "点评这篇报告"])
def test_report_references_overrule_mistaken_history(study, question):
    store, tid = study
    task = store.get(tid)
    history = [
        {"role": "assistant", "status": "completed", "task_id": tid, "content": "你指哪一篇？"}
    ]
    auto = resolve_scope(task, ChatScope(kind="section", id="方法", automatic=True))
    for view in [None, auto]:
        ctx = conversation_context(task, history, question, view)
        assert ctx["target"]["kind"] == "report" and ctx["reviewing_report"]
        assert "方法一" in str(ctx["report_sections"])
        assert not ctx["passages"] and len(ctx["evidence"]) == 2
        with pytest.raises(ValueError, match="已确定"):
            validate_answer(
                ChatAnswer(answer="你说的是哪一篇？", uses_paper_facts=False, evidence_ids=[]), ctx
            )


def test_view_and_pin_do_not_leak_across_versions(study):
    store, tid = study
    task = store.get(tid)
    with pytest.raises(ValueError):
        resolve_scope(task, ChatScope(kind="report", id="other"))
    auto = resolve_scope(task, ChatScope(kind="paper", id="p2", automatic=True))
    ctx = conversation_context(task, [], "看看这篇论文", auto)
    assert ctx["target"]["kind"] == "paper" and ctx["evidence"][0]["id"] == "E-2"
    ctx = conversation_context(task, [], "你写的这篇", auto)
    assert ctx["target"]["kind"] == "report"
    ctx = conversation_context(task, [], "第一篇呢", auto)
    assert ctx["target"]["kind"] == "library" and ctx["evidence"][0]["id"] == "E-1"
    pinned = resolve_scope(task, ChatScope(kind="section", id="局限"))
    ctx = conversation_context(task, [], "解释这节", pinned)
    assert ctx["report_sections"][0]["title"] == "局限"


def test_activity_uses_last_tool_event_without_resending_report(study, monkeypatch):
    store, tid = study
    for status in ("running", "completed"):
        store.event(
            tid,
            "tool",
            "search",
            "学术检索",
            {"tool": "学术检索", "call_id": "a", "status": status, "input": {"other": "保密输入"}},
        )
    q = "你做了什么？工具调用了几次？"

    async def inspect(self, stage, instruction, data, schema, validator):
        assert data["target"]["kind"] == "process"
        assert not data["report_sections"] and not data["passages"]
        assert "保密输入" not in str(data)
        assert data["progress"]["tool_activity"] == [
            {"stage": "search", "tool": "学术检索", "status": "completed", "calls": 1}
        ]
        assert data["progress"]["artifacts"]["evidence"] == 2
        return ChatAnswer(answer="学术检索一次。", uses_paper_facts=False, evidence_ids=[])

    monkeypatch.setattr(ModelClient, "json", inspect)
    mid = store.begin_chat(tid, tid, q)
    asyncio.run(reply(store, tid, tid, mid, q))
    assert store.session(tid)["messages"][-1]["content"] == "学术检索一次。"


def test_named_source_and_plain_markdown_report(study):
    store, tid = study
    task = store.get(tid)
    task["state"]["papers"][1]["title"] = "Face4RAG: Evaluation"
    task["state"]["report"] = "# 当前研究\n\n旧版没有二级标题"
    view = resolve_scope(task, ChatScope(kind="report", id=tid, automatic=True))
    named = conversation_context(task, [], "看看 Face4RAG 这篇论文", view)
    assert named["target"]["id"] == "p2" and named["evidence"][0]["id"] == "E-2"
    review = conversation_context(task, [], "你写的这篇", view)
    assert review["target"]["kind"] == "report"
    assert "旧版没有二级标题" in review["report_sections"][0]["text"]


def test_confirmation_continues_previous_review(study):
    store, tid = study
    previous = "上一轮已经解释了这份报告的主线，并针对证据索引与正文的关联做了详细点评，指出比较的样本范围和方法应提前交代，否则读者难以判断结论适用于哪些研究场景。"
    history = [
        {
            "task_id": tid,
            "role": "assistant",
            "status": "completed",
            "content": previous,
            "context": {"target": {"kind": "report"}},
        }
    ]
    task = store.get(tid)
    ctx = conversation_context(task, history, "你写的这篇")
    assert ctx["continuing_review"]
    with pytest.raises(ValueError, match="相同点评"):
        validate_answer(ChatAnswer(answer=previous, uses_paper_facts=False, evidence_ids=[]), ctx)
    assert not conversation_context(task, history, "重复你刚才对这篇的点评")["continuing_review"]
    assert not conversation_context(task, history, "你写的这篇到底讲了什么？")["continuing_review"]


def test_authorship_and_references_ignore_appendix_and_candidate_only(study):
    store, tid = study
    task = store.get(tid)
    state = task["state"]
    state["report"] = "## 研究设计\n综合比较 [E-1]\n## 证据索引\n[E-2]\n## 参考文献\n论文甲、论文乙"
    auto = resolve_scope(task, ChatScope(kind="paper", id="p2", automatic=True))
    ctx = conversation_context(task, [], "你写的这篇和论文乙有什么区别", auto)
    assert ctx["target"]["kind"] == "report" and ctx["workspace"]["manuscript_author"] == "知序"
    assert ctx["workspace"]["manuscript_title"] == task["topic"]
    assert ctx["workspace"]["cited_source_count"] == 1
    assert all(p["role"] == "external_source" for p in ctx["papers"])
    assert ctx["papers"][0]["cited_in"] == ["研究设计"]
    assert ctx["papers"][1]["cited_in"] == []
    state["frontmatter"] = {"abstract": {"text": "无编号摘要", "evidence_ids": ["E-2"]}}
    ctx = conversation_context(task, [], "左侧这篇论文写了什么", auto)
    assert ctx["target"]["kind"] == "paper" and ctx["papers"][1]["cited_in"] == ["摘要"]


def test_paper_overview_uses_only_verified_original_on_invalid_reply(study, monkeypatch):
    from litresearch.workbench.streaming import LiveAnswer

    store, tid = study
    state = store.get(tid)["state"]
    state["readings"]["p2"]["pdf_sha256"] = "abc"
    state["audited_papers"] = ["p2"]
    state["evidence"][1].update(page=1, dimension="方法", claim="论文乙的研究方法。")
    store.checkpoint(tid, state, "write")

    async def wrong(self, provider, payload):
        context = json.loads(payload)["data"]
        assert not context["report_sections"] and [p["id"] for p in context["papers"]] == ["p2"]
        return json.dumps(
            {"answer": "不应显示错引", "uses_paper_facts": True, "evidence_ids": ["E-1"]}
        ), (10, 5)

    monkeypatch.setattr(ModelClient, "_post", wrong)
    scope = resolve_scope(store.get(tid), ChatScope(kind="paper", id="p2"))
    mid = store.begin_chat(tid, tid, "看看这篇论文", scope)
    asyncio.run(reply(store, tid, tid, mid, "看看这篇论文", live=LiveAnswer()))
    msg = store.session(tid)["messages"][-1]
    assert msg["status"] == "completed" and msg["context"]["mode"] == "digest"
    assert msg["evidence_ids"] == ["E-2"] and "论文乙的研究方法" in msg["content"]
    assert msg["context"]["sources"][0]["quote"] == "论文乙的第一页原文。"
    assert "错引" not in msg["content"]


def test_partial_reply_saved_without_citations_or_memory(study, monkeypatch):
    import httpx

    from litresearch.workbench.chat.memory import completed_pairs
    from litresearch.workbench.streaming import LiveAnswer

    store, tid = study

    async def disconnected(self, provider, payload):
        self.live.update("已展示的前文")
        raise httpx.ReadError("test")

    monkeypatch.setattr(ModelClient, "_post", disconnected)
    mid = store.begin_chat(tid, tid, "看看这篇论文")
    asyncio.run(reply(store, tid, tid, mid, "看看这篇论文", live=LiveAnswer()))
    messages = Store(store.root).session(tid)["messages"]
    msg = messages[-1]
    assert msg["status"] == "failed" and msg["context"]["partial"]
    assert msg["content"] == "已展示的前文" and msg["usage"]["chat"]["calls"] == 1
    assert not msg["evidence_ids"] and not completed_pairs(messages)


@pytest.mark.parametrize("status", ["cancelled", "failed"])
def test_partial_text_persists_on_stop_or_unexpected_error(study, monkeypatch, status):
    from litresearch.workbench.streaming import LiveAnswer

    store, tid = study

    started = asyncio.Event()

    async def stop(self, provider, payload):
        self.live.update("有用的前半段")
        started.set()
        if status == "cancelled":
            await asyncio.Event().wait()
        raise RuntimeError()

    monkeypatch.setattr(ModelClient, "_post", stop)
    mid = store.begin_chat(tid, tid, "解释这一节")

    async def exercise():
        job = asyncio.create_task(reply(store, tid, tid, mid, "解释这一节", live=LiveAnswer()))
        await asyncio.wait_for(started.wait(), 5)
        if status == "cancelled":
            # 和 /messages/cancel 一样中止外层会话任务。
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        else:
            await job

    asyncio.run(exercise())
    stored = store.session(tid)["messages"][-1]
    assert stored["content"] == "有用的前半段"
    assert stored["status"] == status and stored["context"]["partial"]
    assert not stored["evidence_ids"]
