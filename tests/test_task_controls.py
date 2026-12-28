"""通过真实 API 和持久检查点验证暂停、继续与取消。"""

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.model import ModelClient


@pytest.mark.parametrize("command", ["pause", "cancel", "pause_cancel", "shutdown"])
def test_control_inflight_task(tmp_path, research_services, monkeypatch, command):
    started, interrupted = threading.Event(), threading.Event()
    original = ModelClient._post
    first = []

    async def delayed(self, provider, payload):
        data = json.loads(payload)
        if data["schema"]["title"] == "Relevance":
            first.append(data["data"]["paper"]["id"])
            if len(first) == 2:
                started.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    interrupted.set()
        return await original(self, provider, payload)

    monkeypatch.setattr(ModelClient, "_post", delayed)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        tid = (
            client.post(
                "/api/tasks", json={"topic": "用户控制", "token_budget": 1000, "max_calls": 5}
            )
            .raise_for_status()
            .json()["id"]
        )
        path = "/api/tasks/" + tid
        assert started.wait(10)
        task = client.get(path).json()
        assert task["status"] == "running"
        assert len(task["state"]["readings"]) == 1
        assert "max_calls" not in task["request"] and "token_budget" not in task["request"]
        op = "cancel" if command == "cancel" else "pause"
        expected = "cancelled" if command == "cancel" else "paused"
        if command != "shutdown":
            assert client.post(path + "/" + op).raise_for_status().json()["status"] == expected
            assert client.get(path).json()["status"] == expected
            assert client.post(path + "/" + op).status_code == 200
            assert "event: done" in client.get(path + "/events").text
            assert client.get("/api/health").json()["running_tasks"] == 0

    assert interrupted.wait(2)

    with TestClient(create_app(tmp_path)) as client:
        assert client.get(path).json()["status"] == expected
        if command in ("pause", "shutdown"):
            assert client.post(path + "/resume").status_code == 200
            assert "event: done" in client.get(path + "/events").text
            current = client.get(path).json()
            assert current["status"] == "completed", current["error"]
            assert first.count(first[0]) == 1 and first.count(first[1]) == 2
            assert len(current["state"]["evidence"]) == 3
            assert client.post(path + "/pause").status_code == 409
            assert client.post(path + "/cancel").status_code == 409
        else:
            if command == "pause_cancel":
                assert (
                    client.post(path + "/cancel").raise_for_status().json()["status"] == "cancelled"
                )
            assert client.post(path + "/resume").status_code == 409
            assert client.get(path).json()["status"] == "cancelled"
            assert len(client.get(path).json()["state"]["readings"]) == 1
            assert client.get(path + "/export/md").status_code == 409
