"""演示页应与实际编译图、用户可见稿件及存档一致。"""

import asyncio
import json
import runpy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.engine import Engine
from litresearch.workbench.manuscript import publication_state
from litresearch.workbench.schemas import Request
from litresearch.workbench.store import Store, now

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agent_walkthrough.py"


def test_demo_page_exposes_actual_compiled_nodes_and_public_manuscript(
    tmp_path, research_services, monkeypatch
):
    store = Store(tmp_path)
    tid = store.create(Request(topic="原文定位测试"))
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "completed", task["error"]
    mid = store.begin_chat(tid, tid, "不应复制到演示页的聊天问题")
    store.finish_chat(mid, "隐私回答", [])
    other = store.create(Request(topic="回收站项目"))
    version = store.create(Request(topic="回收站追加版本", session_id=other))
    for hidden in (other, version):
        store.status(hidden, "completed")
    with store.connect() as db:
        db.execute("INSERT INTO project_trash VALUES(?,?)", (other, now()))
    # 停止注入外部服务响应，讲解页需要反射真实检索类的方法与源码路径。
    monkeypatch.undo()
    monkeypatch.setenv("LITRESEARCH_DATA", str(tmp_path))
    api = runpy.run_path(str(SCRIPT))
    for hidden in (other, version):
        with pytest.raises(SystemExit, match="未找到"):
            api["load_run"](hidden)
    output = tmp_path / "walkthrough"
    monkeypatch.setitem(api["walkthrough"].__globals__, "OUTPUT", output)
    api["walkthrough"](None)
    page = (output / "index.html").read_text(encoding="utf-8")
    assert "不应复制到演示页的聊天问题" not in page and "隐私回答" not in page
    content = page.split("const run = ", 1)[1]
    data, _ = json.JSONDecoder().raw_decode(content)
    assert data["state"]["report"] == publication_state(task["state"], task["topic"])["report"]
    assert "[证据 1]" in data["state"]["report"]
    assert data["proof"]["evidence"]["page"] == data["proof"]["block"]["page"]
    for graph, nodes in data["routes"].items():
        keys = {edge["to"] for edge in nodes} - {"__end__"}
        for name in keys:
            assert name in data["sources"][name if graph == "graph" else graph]


def test_event_replay_paginates_without_reloading_fulltext(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        store = app.state.store
        tid = store.create(Request(topic="长事件记录"))
        cursor = store.events(tid)[-1]["id"]
        with store.connect() as db:
            db.executemany(
                "INSERT INTO events(task_id,at,kind,stage,message,detail) VALUES(?,?,?,?,?,?)",
                [(tid, now(), "checkpoint", "read", f"记录 {i}", "{}") for i in range(620)],
            )
        store.status(tid, "completed")
        get_task = store.get
        snapshots = []

        def track_snapshot(task_id):
            snapshots.append(task_id)
            return get_task(task_id)

        monkeypatch.setattr(store, "get", track_snapshot)
        url = f"/api/tasks/{tid}/events?after={cursor}"
        text = client.get(url).raise_for_status().text
        assert text.count("event: progress") == 620 and text.count("event: done") == 1
        assert snapshots == [tid]
        ids = [line[4:] for line in text.splitlines() if line.startswith("id: ")]
        resumed = client.get(url, headers={"Last-Event-ID": ids[600]}).raise_for_status().text
        assert resumed.count("event: progress") == 19
        assert snapshots == [tid, tid]
