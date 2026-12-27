"""项目目录、草稿到调研的原位转换与可恢复删除。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.schemas import Request


def test_concurrent_new_opens_one_untouched_draft(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        barrier = Barrier(8)

        def new(_):
            barrier.wait(timeout=10)
            return client.post("/api/projects").raise_for_status().json()

        with ThreadPoolExecutor(max_workers=8) as pool:
            drafts = list(pool.map(new, range(8)))
        first = drafts[0]
        assert all(other == first for other in drafts)
        assert first["status"] == "draft" and first["revision"] == 0 and not first["dirty"]
        assert first["created"] == first["updated"]
        assert datetime.fromisoformat(first["created"]).tzinfo is not None
        assert len(client.get("/api/projects").json()) == 1
        assert client.get("/api/sessions").json() == []
        assert client.get("/api/tasks").json() == []


def test_switch_rename_and_reject_stale_draft_writes(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        first = client.post("/api/projects").json()["id"]
        url = "/api/projects/" + first
        state = {"research": {"topic": "论文写作", "yearFrom": ""}, "chatDraft": " 未完成的提问 "}
        payload = {"state": state, "revision": 0, "dirty": True}
        saved = client.put(url + "/draft", json=payload).raise_for_status().json()
        assert saved["revision"] == 1 and saved["title"] == "论文写作"
        assert saved["updated"] >= saved["created"]
        second = client.post("/api/projects").json()
        assert second["id"] != first and client.post("/api/projects").json() == second
        assert client.get(url).json() == saved
        assert saved["state"]["chatDraft"] == state["chatDraft"]
        assert saved["state"]["research"] == state["research"]
        payload["state"] = {"research": {"topic": "另一页的旧内容"}}
        assert client.put(url + "/draft", json=payload).status_code == 409
        assert client.get(url).json() == saved
        assert client.put(url, json={"title": "  "}).status_code == 422
        client.put(url, json={"title": "我的项目"}).raise_for_status()
        payload["revision"] = saved["revision"]
        renamed = client.put(url + "/draft", json=payload).raise_for_status().json()
        assert renamed["title"] == "我的项目"
        assert renamed["revision"] == 2
        payload["revision"] = 2
        assert client.put(url + "/draft", json=payload).json() == renamed
        assert client.post("/api/projects").json() == second


def test_undo_delete_with_another_untouched_draft(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        original = client.post("/api/projects").json()["id"]
        url = f"/api/projects/{original}"
        deleted = client.delete(url).raise_for_status().json()
        assert deleted["deleted_at"]
        assert client.delete(url).json() == deleted
        assert client.get(url).status_code == 404
        assert client.get("/api/projects").json() == []
        replacement = client.post("/api/projects").json()
        assert replacement["id"] != original
        restored = client.post(url + "/restore").raise_for_status().json()
        assert restored["id"] == original and not restored["deleted_at"]
        assert client.post(url + "/restore").json() == restored
        assert client.post("/api/projects").json() == replacement
        assert len(client.get("/api/projects").json()) == 2
        assert client.get("/api/projects?trash=true").json() == []


def test_promote_once_with_topic_history_and_restore_all_versions(tmp_path, research_services):
    with TestClient(create_app(tmp_path)) as client:
        draft = client.post("/api/projects").json()
        pid = draft["id"]
        url = "/api/projects/" + pid
        turn = {
            "question": "围绕原文定位拟题",
            "answer": "可以比较两类定位方法。",
            "elapsed_ms": 530,
            "created": "2025-05-01T01:30:00+00:00",
            "sources": [
                {"id": 1, "title": "网页", "url": "https://example.org/source", "date": ""}
            ],
            "suggestions": [{"title": "证据定位", "focus": "原文核验", "source_ids": [1]}],
        }
        state = {"research": {"topic": "证据定位"}, "turns": [turn]}
        saved = (
            client.put(url + "/draft", json={"state": state, "dirty": True, "revision": 0})
            .raise_for_status()
            .json()
        )
        task = {"topic": "证据定位", "draft_id": pid, "draft_revision": 0}
        assert client.post("/api/tasks", json=task).status_code == 409
        assert not client.get("/api/tasks").json()
        task["draft_revision"] = saved["revision"]
        assert client.post("/api/tasks", json=task).raise_for_status().json() == {"id": pid}
        assert client.post("/api/tasks", json=task).status_code == 409
        assert client.post("/api/projects").json()["id"] != pid
        assert "event: done" in client.get(f"/api/tasks/{pid}/events").text
        current = client.get(f"/api/tasks/{pid}").json()
        assert current["status"] == "completed", current["error"]
        assert current["session_id"] == pid and "draft_id" not in current["request"]
        project = client.get(url).json()
        assert project["created"] == draft["created"] and project["task_count"] == 1
        messages = client.get("/api/sessions/" + pid).json()["messages"]
        assert [m["content"] for m in messages] == [turn["question"], turn["answer"]]
        assert all(m["created"] == turn["created"] for m in messages)
        assert not messages[1]["evidence_ids"]
        assert messages[1]["context"]["web_sources"] == turn["sources"]
        assert messages[1]["context"]["suggestions"] == turn["suggestions"]
        assert messages[1]["context"]["elapsed_ms"] == 530
        next_id = (
            client.post("/api/tasks", json={"topic": "后续版本", "session_id": pid})
            .raise_for_status()
            .json()["id"]
        )
        client.get(f"/api/tasks/{next_id}/events").raise_for_status()
        assert client.get(url).json()["latest_task_id"] == next_id
        assert client.get(url).json()["task_count"] == 2
        client.delete(url).raise_for_status()
        assert [r["id"] for r in client.get("/api/projects?trash=true").json()] == [pid]
        for item in ("/api/sessions/" + pid, "/api/tasks/" + pid, "/api/tasks/" + next_id):
            assert client.get(item).status_code == 404
        assert client.get("/api/tasks").json() == [] and client.get("/api/sessions").json() == []
        assert (
            client.post("/api/tasks", json={"topic": "不可追加", "session_id": pid}).status_code
            == 404
        )
    # 重启服务后仍可恢复全部版本、调研报告、对话及网页出处。
    with TestClient(create_app(tmp_path)) as client:
        assert client.post(url + "/restore").raise_for_status().json()["task_count"] == 2
        assert client.get("/api/sessions/" + pid).json()["messages"] == messages
        assert (
            client.get("/api/tasks/" + pid).json()["state"]["report"] == current["state"]["report"]
        )
        assert client.get("/api/tasks/" + next_id).json()["session_id"] == pid


@pytest.mark.parametrize("active", ["running", "queued", "cancelling", "chat"])
def test_delete_blocked_if_any_version_is_active(tmp_path, active):
    app = create_app(tmp_path)
    store = app.state.store
    with TestClient(app) as client:
        pid = store.create(Request(topic="早期版本"))
        newer = store.create(Request(topic="后续版本", session_id=pid))
        store.status(newer, "completed")
        if active == "chat":
            store.status(pid, "completed")
            message = store.begin_chat(pid, pid, "仍在回复")
        else:
            store.status(pid, active)
        assert client.delete("/api/projects/" + pid).status_code == 409
        assert client.get("/api/projects?trash=true").json() == []
        if active == "chat":
            store.finish_chat(message, "已结束")
        else:
            store.status(pid, "cancelled")
        client.delete("/api/projects/" + pid).raise_for_status()
