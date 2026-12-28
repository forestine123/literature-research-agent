"""项目持久回复、摘要增量压缩、版本隔离与故障恢复。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat.memory import (
    completed_pairs,
    draft_pairs,
    load_memory,
    prepare_memory,
)
from litresearch.workbench.model import ModelClient, ModelError
from litresearch.workbench.schemas import Request
from litresearch.workbench.store import Store


def save(client, pid, state, rev=0):
    return (
        client.put(
            "/api/projects/" + pid + "/draft", json={"dirty": True, "revision": rev, "state": state}
        )
        .raise_for_status()
        .json()
    )


def done(response):
    assert response.status_code == 200
    data = response.text.split("event: done\ndata: ")[-1]
    return json.loads(data)


def test_completed_reply_survives_restart_until_ack_and_summary_follows_task(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    store = app.state.store
    calls = []

    async def post(self, stage, instruction, data, schema, validator=None, **kwargs):
        calls.append((schema.__name__, data))
        if schema.__name__ == "Digest":
            assert data["turns"][0]["question"] == "闲聊，记住代号白鹭"
            return schema(summary="代号白鹭")
        if schema.__name__ == "FreeReply":
            if len(calls) > 1:
                assert data["conversation_summary"] == "代号白鹭"
                assert data["history"][0]["content"] == "闲聊，记住代号白鹭"
            self.live.update("收到")
            return schema(answer="收到，白鹭。")
        assert schema.__name__ == "ChatAnswer"
        assert data["conversation_summary"] == "代号白鹭"
        return schema(answer="这个项目叫白鹭。", evidence_ids=[], uses_paper_facts=False)

    monkeypatch.setattr(ModelClient, "json", post)
    with TestClient(app) as client:
        pid = client.post("/api/projects").json()["id"]
        base = "/api/projects/" + pid
        chat = base + "/discussion"
        memory = "/api/context/" + pid
        state = {"chatDraft": "闲聊，记住代号白鹭"}
        save(client, pid, state)
        response = client.post(
            chat,
            json={
                "content": state["chatDraft"],
                "year_from": None,
                "year_to": 2099,
                "form": {"max_papers": 18},
            },
        )
        first = done(response)
        assert "event: delta" in response.text and first["answer"] == "收到，白鹭。"
        assert client.post(chat, json={"content": state["chatDraft"]}).status_code == 409
        with pytest.raises(ValueError, match="当前对话"):
            store.create(Request(topic="证据研究"), draft_id=pid, draft_revision=1)
    with TestClient(create_app(tmp_path)) as client:
        assert done(client.get(chat)) == first
        assert len(calls) == 1
        state = {"turns": [first], "chatDraft": "闲聊，还记得吗"}
        save(client, pid, state, 1)
        assert client.get(chat).status_code == 204
        result = client.post(memory + "/compress").raise_for_status().json()
        assert result["covered"] == 1
        assert client.post(memory + "/compress").json() == result and len(calls) == 2
        second = done(client.post(chat, json={"content": state["chatDraft"]}))
        d = save(client, pid, {"turns": [first, second]}, 2)
        tid = store.create(Request(topic="证据研究"), draft_id=pid, draft_revision=d["revision"])
        store.status(tid, "completed")
        assert tid == pid and client.get(memory).json()["summary"] == "代号白鹭"
        assert len(store.session(pid)["messages"]) == 4
        url = "/api/sessions/" + pid + "/messages"
        mid = (
            client.post(url + "?stream=true", json={"task_id": tid, "content": "代号是什么？"})
            .raise_for_status()
            .json()["id"]
        )
        client.get(f"{url}/{mid}/stream?task_id={tid}")
        assert store.session(pid)["messages"][-1]["content"] == "这个项目叫白鹭。"
        client.delete(base).raise_for_status()
        assert client.get(memory).status_code == 404
        client.post(base + "/restore").raise_for_status()
        assert client.get(memory).json()["total"] == 3


def test_pending_question_and_next_input_are_independent(tmp_path, monkeypatch):
    async def answer(settings, value, live):
        return {"answer": "已收到", "changes": {}, "sources": [], "suggestions": [], "query": ""}

    monkeypatch.setattr("litresearch.workbench.discussions.discuss", answer)
    with TestClient(create_app(tmp_path)) as client:
        pid = client.post("/api/projects").json()["id"]
        base = "/api/projects/" + pid
        message = "再去找找"
        state = {"pendingQuestion": message, "chatDraft": ""}
        save(client, pid, state)
        result = done(client.post(base + "/discussion", json={"content": message}))
        assert result["question"] == message
        recovered = client.get(base).json()["state"]
        assert recovered["chatDraft"] == "" and recovered["pendingQuestion"] == message
        # 即使下一条逐字重复上一条，也不能在接收答案时被清掉。
        state["chatDraft"] = message
        save(client, pid, state, 1)
        assert client.get(base).json()["state"]["chatDraft"] == message
        bad = {**state, "pendingQuestion": "换掉已经发出的内容"}
        assert (
            client.put(
                base + "/draft", json={"revision": 2, "dirty": True, "state": bad}
            ).status_code
            == 409
        )
        assert done(client.get(base + "/discussion")) == result
        state.update(turns=[result], pendingQuestion="")
        saved = save(client, pid, state, 2)
        assert len(saved["state"]["turns"]) == 1
        assert saved["state"]["chatDraft"] == message and not saved["state"]["pendingQuestion"]
        assert client.get(base + "/discussion").status_code == 204


def test_append_version_draft_is_private_to_project_and_recoverable(tmp_path):
    app = create_app(tmp_path)
    store = app.state.store
    pid = store.create(Request(topic="项目A"))
    store.status(pid, "completed")
    with TestClient(app) as client:
        parent = "/api/projects/" + pid
        new = parent + "/versions/draft"
        body = {"research": {"topic": "项目A的第二版"}}
        draft = client.post(new, json=body).raise_for_status().json()
        child = draft["id"]
        assert draft["parent_id"] == pid and child != pid
        assert client.post(new, json=body).json() == draft
        assert len(client.get("/api/projects").json()) == 1
        save(client, child, {**body, "turns": [{"question": "第二版代号", "answer": "答复"}]})
        client.delete(parent).raise_for_status()
        assert client.get("/api/projects/" + child).status_code == 404
        assert client.get("/api/context/" + child).status_code == 404
        assert len(client.get("/api/projects?trash=true").json()) == 1
        client.post(parent + "/restore").raise_for_status()
        assert client.post(new, json=body).json()["state"]["turns"][0]["answer"] == "答复"
        with pytest.raises(ValueError):
            store.create(Request(topic="错误的项目"), draft_id=child, draft_revision=1)
        tid = store.create(
            Request(topic="第二版", session_id=pid), draft_id=child, draft_revision=1
        )
        assert tid == child and store.get(tid)["session_id"] == pid
        assert not store.session(pid, pid)["messages"]
        assert len(store.session(pid, tid)["messages"]) == 2
        assert client.get(parent).json()["task_count"] == 2
        assert len(client.get("/api/projects").json()) == 1
        assert client.post(new, json=body).json()["id"] != tid


def test_auto_summary_preserves_latest_turns_and_failure_preserves_last_good_summary(
    tmp_path, monkeypatch
):
    store = Store(tmp_path)
    pairs = draft_pairs([{"question": str(i), "answer": "记住" + str(i)} for i in range(9)])
    calls = []

    async def summarize(self, stage, instruction, data, schema):
        calls.append(data)
        if len(calls) == 1:
            return schema(summary="已讨论前三轮")
        raise ModelError("服务不可用")

    monkeypatch.setattr(ModelClient, "json", summarize)
    first = asyncio.run(prepare_memory(store, "test", pairs[:5]))
    assert first["covered"] == 3 and [t["question"] for t in calls[0]["turns"]] == ["0", "1", "2"]
    assert asyncio.run(prepare_memory(store, "test", pairs)) == first
    assert calls[-1]["previous_summary"] == first["summary"]
    assert calls[-1]["turns"][0]["question"] == "3"
    with pytest.raises(ModelError):
        asyncio.run(prepare_memory(store, "test", pairs, manual=True))
    assert load_memory(store, "test") == first


def test_failed_or_cancelled_turns_never_enter_memory():
    q = {"task_id": "a", "role": "user", "status": "completed"}
    a = {**q, "role": "assistant"}
    for status in ("failed", "cancelled", "running"):
        assert completed_pairs([q, dict(a, status=status), q, a]) == [(q, a)]
