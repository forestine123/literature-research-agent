"""设置草稿与服务发现回归。所有请求由本地替身处理。"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.model import ModelClient, ModelError, list_models
from litresearch.workbench.schemas import Probe, Provider, Request, Settings


@pytest.mark.parametrize("backend", ["openai", "openai_compat", "anthropic", "anthropic_compat"])
def test_protocol_and_paging(backend):
    provider = Provider(backend=backend, api_key="test-secret")

    def handler(req):
        assert req.url.path == "/v1/models" and req.method == "GET"
        if backend.startswith("anthropic"):
            assert req.headers["x-api-key"] == "test-secret"
            assert req.headers["anthropic-version"] == "2023-06-01"
            if not req.url.query:
                return httpx.Response(
                    200, json={"data": [{"id": "z"}], "has_more": True, "last_id": "z"}
                )
            assert req.url.params["after_id"] == "z"
        else:
            assert req.headers["Authorization"] == "Bearer test-secret"
        return httpx.Response(
            200, json={"data": [{"id": "z"}, {"id": "a"}, {}, {"id": "test-secret"}]}
        )

    assert asyncio.run(list_models(provider, httpx.MockTransport(handler))) == ["a", "z"]


@pytest.mark.parametrize("status", [302, 401, 404, 429, 200])
def test_bad_catalog_never_leaks(status):
    def handler(req):
        assert req.url.host == "api.openai.com"
        return httpx.Response(
            status, text="bad-secret", headers={"Location": "https://example.org/"}
        )

    with pytest.raises(ModelError) as error:
        asyncio.run(list_models(Provider(), httpx.MockTransport(handler)))
    assert "bad-secret" not in str(error.value)


def test_drafts_and_masked_keys(tmp_path, monkeypatch):
    async def discover(provider):
        assert provider.api_key == "test-key"
        return ["chosen"]

    async def post(self, provider, payload):
        assert provider.api_key == "test-key" and provider.model == "chosen"
        return '{"ok":true}', (10, 5)

    monkeypatch.setattr("litresearch.workbench.api.list_models", discover)
    monkeypatch.setattr(ModelClient, "_post", post)
    with TestClient(create_app(tmp_path)) as client:
        saved = Settings(providers={"default": Provider(api_key="test-key", model="before")})
        public = client.put("/api/settings", json=saved.model_dump()).json()
        draft = public["providers"]["default"].copy()
        draft["model"] = ""
        assert client.post("/api/settings/models/default", json=draft).json() == {
            "models": ["chosen"]
        }
        draft["model"] = "chosen"
        assert client.post("/api/settings/test/default", json=draft).json()["ok"]
        for action in ("models", "test"):
            path = "/api/settings/" + action + "/"
            for changes in ({"backend": "anthropic"}, {"base_url": "https://example.net"}):
                assert client.post(path + "default", json=draft | changes).status_code == 400
            assert client.post(path + "unknown", json=draft).status_code == 400
            assert client.post(path + "new", json=draft | {"api_key": "test-key"}).is_success
            invalid = client.post(path + "new", json=draft | {"api_key": "test-key", "timeout": 1})
            assert invalid.status_code == 422 and "test-key" not in invalid.text
        assert client.get("/api/settings").json() == public


def test_chat_routing_independent():
    settings = Settings(
        providers={"default": Provider(model="base"), "chat": Provider(model="right")}
    )
    settings.agents["chat"] = "chat"

    def handler(req):
        assert json.loads(req.content)["model"] == "right"
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    client = ModelClient(
        settings, Request(topic="单独配置"), lambda *a: None, transport=httpx.MockTransport(handler)
    )
    assert asyncio.run(client.json("chat", "测试", {}, Probe)).ok
