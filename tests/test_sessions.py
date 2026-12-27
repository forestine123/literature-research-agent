import asyncio

import pymupdf
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.conversation import conversation_context, reply
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import ChatAnswer, Request
from litresearch.workbench.store import Store


def test_migration_versions_and_recovery(tmp_path):
    store = Store(tmp_path)
    first = store.create(Request(topic="旧调研"))
    with store.connect() as db:
        db.execute("DELETE FROM task_sessions")
        db.execute("DELETE FROM sessions")
    store = Store(tmp_path)
    assert store.get(first)["session_id"] == first
    second = store.create(Request(topic="追加调研", session_id=first))
    store.rename_session(first, "持续研究")
    store = Store(tmp_path)
    assert len(store.sessions()) == 1
    assert len(store.session(first)["tasks"]) == 2
    message = store.begin_chat(first, second, "解释结论")
    with pytest.raises(ValueError):
        store.begin_chat(first, second, "重复提交")
    assert len(store.session(first)["messages"]) == 2
    store.reconcile()
    assert store.session(first)["messages"][-1]["status"] == "failed"
    store.finish_chat(message, "已恢复", ["e1"])
    assert Store(tmp_path).session(first)["messages"][-1]["evidence_ids"] == ["e1"]


def test_chat_context_and_citation_validation(tmp_path, monkeypatch):
    store = Store(tmp_path)
    tid = store.create(Request(topic="真实材料", mode="live"))
    store.checkpoint(tid, {"evidence": [{"id": "e1", "quote": "原文"}]}, "analyse")
    previous = store.begin_chat(tid, tid, "之前的问题")
    store.finish_chat(previous, "之前的回答", ["e1"])
    current = store.begin_chat(tid, tid, "继续解释")

    async def fake_json(self, stage, prompt, context, schema, validator=None):
        assert context["history"][-1]["content"] == "之前的回答"
        assert context["question"] == "继续解释"
        with pytest.raises(ValueError):
            validator(ChatAnswer(answer="虚构", uses_paper_facts=True, evidence_ids=["missing"]))
        with pytest.raises(ValueError):
            validator(ChatAnswer(answer="论文得出了结果", uses_paper_facts=True, evidence_ids=[]))
        result = ChatAnswer(answer="基于原文解释", uses_paper_facts=True, evidence_ids=["e1"])
        validator(result)
        return result

    monkeypatch.setattr(ModelClient, "json", fake_json)
    asyncio.run(reply(store, tid, tid, current, "继续解释"))
    assert store.session(tid)["messages"][-1]["content"] == "基于原文解释"
    messages = [{"status": "completed", "role": "user", "content": "问题", "task_id": tid}] * 20
    assert len(conversation_context(store.get(tid), messages, "追问")["history"]) == 12


def test_session_api_isolation_and_pdf(tmp_path):
    store = Store(tmp_path)
    first = store.create(Request(topic="第一会话"))
    second = store.create(Request(topic="第二会话"))
    paper = "a" * 16
    store.checkpoint(
        first, {"papers": [{"id": paper}], "readings": {paper: {"level": "fulltext"}}}, "read"
    )
    folder = tmp_path / "tasks" / first / "papers"
    folder.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Evidence source in the first session.")
        doc.save(folder / f"{paper}.pdf")
    with TestClient(create_app(tmp_path)) as client:
        assert len(client.get("/api/sessions").json()) == 2
        assert client.put(f"/api/sessions/{first}", json={"title": "新名称"}).status_code == 200
        assert (
            client.post(
                f"/api/sessions/{first}/messages", json={"task_id": second, "content": "跨会话"}
            ).status_code
            == 400
        )
        assert client.get(f"/api/tasks/{first}/papers/{paper}/pdf").content.startswith(b"%PDF")
        assert client.get(f"/api/tasks/{second}/papers/{paper}/pdf").status_code == 404


def test_chat_context_includes_report_and_prioritizes_relevant_evidence():
    task = {
        "id": "t",
        "topic": "研究",
        "status": "completed",
        "request": {"focus": "比较"},
        "state": {
            "papers": [{"id": "p", "title": "Face4RAG"}],
            "report": "## 摘要\n\n报告摘要\n\n## 逻辑谬误\n\n解释评估逻辑\n\n## 证据索引\n\n不应重复塞入对话",
            "evidence": [
                {"id": "huge", "quote": "x" * 51000},
                {"id": "e1", "paper_id": "p", "claim": "逻辑谬误", "quote": "真实原文"},
            ],
        },
    }
    ctx = conversation_context(task, [], "Face4RAG 的逻辑谬误是什么意思？")
    assert ctx["evidence"][0]["id"] == "e1"
    assert ctx["report_available"] is True
    assert ctx["report_sections"][0]["title"] == "逻辑谬误"
    assert ctx["coverage"]["total_evidence"] == 2
    assert "证据索引" not in ctx["report_outline"]
    assert sum(len(s["text"]) for s in ctx["report_sections"]) <= 18000


def test_chat_uses_separate_voice_with_existing_model_config():
    import json

    import httpx

    from litresearch.workbench.conversation import CHAT_SYSTEM
    from litresearch.workbench.schemas import Settings

    def handler(request):
        body = json.loads(request.content)
        assert body["messages"][0]["content"] == CHAT_SYSTEM
        payload = json.loads(body["messages"][1]["content"])
        assert "统一比较多篇论文" not in payload["task"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"answer":"我们可以先聊聊你最困惑的地方。","uses_paper_facts":false,"evidence_ids":[]}'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    settings = Settings()
    settings.providers["default"].model = "test-model"
    model = ModelClient(
        settings,
        Request(topic="聊天验证"),
        lambda *a: None,
        transport=httpx.MockTransport(handler),
        system=CHAT_SYSTEM,
    )
    assert asyncio.run(model.json("chat", "自然聊研究", {}, ChatAnswer)).answer


def test_stop_chat_releases_session(tmp_path, monkeypatch):
    async def slow_reply(*args, **kwargs):
        await asyncio.sleep(60)

    monkeypatch.setattr("litresearch.workbench.api.reply", slow_reply)
    store = Store(tmp_path)
    tid = store.create(Request(topic="停止对话", mode="live"))
    with TestClient(create_app(tmp_path)) as client:
        payload = {"task_id": tid, "content": "你好"}
        assert client.post(f"/api/sessions/{tid}/messages", json=payload).status_code == 202
        assert client.post(f"/api/sessions/{tid}/messages/cancel").status_code == 200
        assert store.session(tid)["messages"][-1]["status"] == "cancelled"
        assert client.post(f"/api/sessions/{tid}/messages", json=payload).status_code == 202
        client.post(f"/api/sessions/{tid}/messages/cancel")
