"""选题图、联网工具、历史数据可见性和真实服务边界。"""

import asyncio
import json
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat import topic_sources, topics
from litresearch.workbench.chat.topic_form import SearchIntent, TopicInput, resolve_changes
from litresearch.workbench.chat.web_search import clean_results, search_provider, search_web
from litresearch.workbench.model import ModelClient, ModelError
from litresearch.workbench.schemas import Provider, Request, Settings, current_year


@pytest.fixture(autouse=True)
def isolated_catalogs(monkeypatch):
    async def no_papers(*args):
        return [], []

    monkeypatch.setattr(topic_sources.ScholarSearch, "search", no_papers)


def official():
    return Provider(base_url="https://api.deepseek.com/v1", api_key="test-token", model="test")


def test_search_uses_official_endpoint_and_filters_bad_urls_and_duplicate_pages():
    settings = Settings()
    settings.providers["default"].api_key = "another-provider"
    assert search_provider(settings) is None
    settings.providers["search"] = official()
    assert search_provider(settings).api_key == "test-token"
    settings.web_search_provider = "default"
    assert search_provider(settings) is None

    def respond(request):
        assert str(request.url) == "https://api.deepseek.com/v1/tools/search"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert json.loads(request.content) == {
            "type": "text",
            "query": "原文定位",
            "count": 10,
            "need_content": False,
        }
        urls = [
            "javascript:x",
            "https://example.org/p.pdf#1",
            "https://example.org/p.pdf#2",
            "https://user:pass@evil.invalid",
            "https://[",
            "https://example.org/page",
        ]
        return httpx.Response(
            200,
            json={
                "results": [{"url": url, "title": "页面", "snippet": "检索摘要"} for url in urls]
            },
        )

    rows = asyncio.run(search_web(official(), "原文定位", httpx.MockTransport(respond)))
    assert [r["id"] for r in rows] == [1, 2]
    assert [r["url"] for r in rows] == ["https://example.org/p.pdf#1", "https://example.org/page"]


@pytest.mark.parametrize(
    "body",
    [{}, {"results": []}, {"results": [{"url": "https://example.org", "title": "没有摘要"}]}],
)
def test_empty_result_is_not_a_research_source(body):
    with pytest.raises(ModelError):
        clean_results(body)


def test_search_error_contains_no_key_or_upstream_body():
    transport = httpx.MockTransport(lambda _: httpx.Response(402, text="test-token"))
    with pytest.raises(ModelError, match="402") as error:
        asyncio.run(search_web(official(), "主题", transport))
    assert "test-token" not in str(error.value)


def test_topic_api_multiturn_and_reference_validation(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    config = Settings()
    config.providers["default"] = official()
    app.state.store.save_settings(config)
    calls = []
    searches = []

    async def search(provider, query, **kwargs):
        searches.append(query)
        return [
            {
                "id": 1,
                "title": "可用网页",
                "url": "https://example.org/a",
                "summary": "检索摘要",
                "date": "",
            }
        ]

    async def post(self, provider, payload):
        parsed = json.loads(payload)
        data = parsed["data"]
        assert data["topic"] == "中文问答" and data["history"][-1]["content"] == "2. 忠实度"
        schema = parsed["schema"]["title"]
        calls.append(schema)
        if schema == "SearchIntent":
            result = {"action": "recommend", "query": "中文问答忠实度"}
        else:
            if data["web_search"]:
                assert data["results"][0]["summary"] == "检索摘要"
                if len(calls) == 3:
                    assert "资料序号" in parsed["correction"]
                ids = [99] if len(calls) == 2 else [1]
            else:
                assert not data["results"]
                ids = []
            result = {
                "answer": "研究范围可进一步聚焦。",
                "suggestions": [
                    {"title": "中文问答忠实度评估", "focus": "比较评估指标", "source_ids": ids},
                    {
                        "title": "知识问答来源比较",
                        "focus": "比较引用策略",
                        "source_ids": [1] if ids else [],
                    },
                ],
            }
        return json.dumps(result, ensure_ascii=False), (21, 7)

    monkeypatch.setattr(topic_sources, "search_web", search)
    monkeypatch.setattr(ModelClient, "_post", post)
    body = {
        "topic": "中文问答",
        "content": "第二个再具体一些",
        "history": [{"role": "assistant", "content": "2. 忠实度"}],
    }
    with TestClient(app) as client:
        route = "/api/topics/discuss"
        response = client.post(route, json=body)
        assert response.status_code == 200, response.text
        reply = response.json()
        assert reply["suggestions"][0]["source_ids"] == [1]
        assert "summary" not in reply["sources"][0] and reply["usage"]["chat"]["calls"] == 3
        assert not reply["changes"] and len(reply["suggestions"]) == 2
        assert "test-token" not in response.text
        response = client.post(route, json={**body, "web_search": False})
        assert response.status_code == 200 and response.json()["sources"] == []
        assert calls == [
            "SearchIntent",
            "Recommendations",
            "Recommendations",
            "SearchIntent",
            "Recommendations",
        ]
        assert searches == ["中文问答忠实度 arxiv paper"]
        assert client.get("/api/tasks").json() == [] and client.get("/api/sessions").json() == []
        assert client.get("/api/health").json()["running_chats"] == 0
        for bad in [
            {"content": "  "},
            {"history": body["history"] * 9},
        ]:
            assert client.post(route, json={**body, **bad}).status_code == 422


def test_missing_chat_model_fails_instead_of_faking_data(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/topics/discuss", json={"content": "中文问答"})
        assert response.status_code == 400 and "模型" in response.json()["detail"]
        assert client.get("/api/tasks").json() == []


def test_old_samples_hidden_and_cannot_be_restarted_or_appended(tmp_path):
    app = create_app(tmp_path)
    store = app.state.store
    a = store.create(Request(topic="旧样本"))
    b = store.create(Request(topic="文献调研"))
    c = store.create(Request(topic="旧版本", session_id=b))
    store.finish_chat(store.begin_chat(b, c, "旧版提问"), "旧版回答")
    with store.connect() as db:
        db.execute(
            "UPDATE tasks SET request=json_set(request,'$.mode','demo') WHERE id IN (?,?)", (a, c)
        )
    with TestClient(app) as client:
        assert (
            client.post("/api/tasks", json={"topic": "旧方式", "mode": "demo"}).status_code == 422
        )
        assert (
            client.post("/api/tasks", json={"topic": "新主题", "session_id": a}).status_code == 404
        )
        assert [r["id"] for r in client.get("/api/tasks").json()] == [b]
        sessions = client.get("/api/sessions").json()
        assert (
            len(sessions) == 1
            and sessions[0]["latest_task_id"] == b
            and sessions[0]["task_count"] == 1
        )
        assert client.get(f"/api/sessions/{a}").status_code == 404
        assert client.get(f"/api/sessions/{b}?task_id={c}").status_code == 404
        assert client.get(f"/api/sessions/{b}").json()["messages"] == []
        for tid in (a, c):
            assert client.get(f"/api/tasks/{tid}").status_code == 404
            assert client.get(f"/api/tasks/{tid}/export/md").status_code == 404
            assert client.post(f"/api/tasks/{tid}/resume").status_code == 404
            assert store.get(tid)["request"]["mode"] == "demo"


def test_direct_apply_uses_selected_candidate_and_only_changed_fields(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    config = Settings()
    config.providers["default"] = official()
    app.state.store.save_settings(config)
    options = {
        "year_from": 2022,
        "year_to": current_year(),
        "max_papers": 8,
        "sources": ["arxiv"],
        "exclude": ["医疗"],
        "fulltext_required": True,
    }
    calls = []

    async def post(self, provider, payload):
        data = json.loads(payload)
        calls.append(data["schema"]["title"])
        assert data["data"]["form"]["max_papers"] == 4
        return json.dumps(
            {
                "action": "edit",
                "candidate": 2,
                "query": "跳过",
                "changes": options,
                "answer": "已调整。",
            }
        ), (50, 15)

    async def forbidden(*args):
        raise AssertionError("单独编辑草稿不应产生搜索请求")

    monkeypatch.setattr(topic_sources, "search_web", forbidden)
    monkeypatch.setattr(ModelClient, "_post", post)
    with TestClient(app) as client:
        response = client.post(
            "/api/topics/discuss",
            json={
                "content": "选第二个并调整参数",
                "form": {"max_papers": 4},
                "candidates": [
                    {"title": "第一题", "focus": "方向甲"},
                    {"title": "第二题", "focus": "方向乙"},
                ],
            },
        )
        assert response.status_code == 200, response.text
        reply = response.json()
        assert reply["changes"] == {
            **{k: v for k, v in options.items() if k != "year_to"},
            "topic": "第二题",
            "focus": "方向乙",
        }
        assert not reply["sources"] and not reply["suggestions"]
        assert calls == ["SearchIntent"] and client.get("/api/tasks").json() == []


@pytest.mark.parametrize("case", ["missing", "disabled", "rate_limited"])
def test_optional_search_never_fabricates_sources_or_blocks_edits(case, monkeypatch):
    settings = Settings()
    settings.providers["default"] = official()
    if case == "missing":
        settings.providers["default"].base_url = "https://example.org/v1"
    elif case == "disabled":
        settings.web_search_enabled = False
    searched = []

    async def search(*args, **kwargs):
        searched.append(True)
        raise ModelError("DeepSeek 搜索失败（HTTP 429）")

    async def post(self, provider, payload):
        data = json.loads(payload)
        if data["schema"]["title"] == "SearchIntent":
            assert data["data"]["web_search"] == (case != "disabled")
            result = {"action": "configure", "query": "论文资料", "changes": {"max_papers": 6}}
        else:
            assert not data["data"]["results"] and not data["data"]["web_search"]
            result = {
                "answer": "可以从问答开始。",
                "suggestions": [
                    {"title": "问答评测", "focus": "比较准确率", "source_ids": []},
                    {"title": "问答效率", "focus": "比较速度", "source_ids": []},
                ],
            }
        return json.dumps(result), (2, 1)

    monkeypatch.setattr(topic_sources, "search_web", search)
    monkeypatch.setattr(ModelClient, "_post", post)
    reply = asyncio.run(topics.discuss(settings, TopicInput(content="帮我填好")))
    assert bool(searched) == (case == "rate_limited")
    assert not reply["sources"] and ("429" in reply["search_notice"]) == (case == "rate_limited")
    assert reply["changes"] == {"topic": "问答评测", "focus": "比较准确率", "max_papers": 6}


def test_validate_draft_changes_and_attachment_boundary():
    first, second = "a" * 32, "b" * 32
    draft = TopicInput(
        content="只保留第二篇",
        form={"uploads": [{"name": "甲.pdf", "id": first}, {"name": "乙.pdf", "id": second}]},
    )
    assert resolve_changes(
        SearchIntent(action="edit", changes={"upload_ids": [second]}), draft
    ) == {"upload_ids": [second]}
    assert resolve_changes(
        SearchIntent(action="edit", changes={"upload_ids": [], "sources": ["arxiv"]}), draft
    ) == {"upload_ids": [], "sources": ["arxiv"]}
    assert resolve_changes(SearchIntent(action="discuss"), draft) == {}
    for invalid in [
        {"action": "edit", "changes": {"upload_ids": ["c" * 32]}},
        {"action": "edit", "changes": {"max_papers": 99}},
        {"action": "edit", "changes": {"year_from": current_year() + 1}},
        {"action": "edit", "changes": {"sources": ["openalex"], "max_papers": 14}},
        {"action": "edit", "changes": {"token_budget": -1}},
        {"action": "edit", "changes": {"start": True}},
        {"action": "edit", "candidate": 3},
        {"action": "discuss", "changes": {"focus": "擅自修改"}},
    ]:
        with pytest.raises(ValueError):
            resolve_changes(SearchIntent.model_validate(invalid), draft)


def test_free_chat_preserves_history_without_search_or_form_edits(monkeypatch):
    config = Settings()
    config.providers["default"] = official()
    calls = []

    async def post(self, provider, payload):
        body = json.loads(payload)
        assert body["data"]["history"][0]["content"] == "我家猫叫可乐"
        calls.append(body["schema"]["title"])
        return json.dumps({"answer": "可乐今天又去晒太阳了吗？"}), (25, 10)

    async def forbidden(*args):
        raise AssertionError("闲聊不应产生搜索请求")

    monkeypatch.setattr(topic_sources, "search_web", forbidden)
    monkeypatch.setattr(ModelClient, "_post", post)
    value = TopicInput(
        content="先闲聊一下，那你记得它的名字吗",
        topic="已有题目",
        history=[{"role": "user", "content": "我家猫叫可乐"}],
    )
    result = asyncio.run(topics.discuss(config, value))
    assert calls == ["FreeReply"]
    assert "可乐" in result["answer"]
    assert result["changes"] == {} and not result["sources"] and not result["suggestions"]
    with pytest.raises(ValueError):
        resolve_changes(
            SearchIntent(action="chat", answer="你好", changes={"topic": "修改题目"}), value
        )


def test_preview_only_existing_uploaded_pdf_and_preserve_size(tmp_path):
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "PDF preview check")
        content = pdf.tobytes()
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/uploads", files={"file": ("研究资料.pdf", content)})
        item = response.json()
        assert item["size"] == len(content) and item["name"] == "研究资料.pdf"
        url = f"/api/uploads/{item['id']}/pdf"
        preview = client.get(url)
        assert preview.content == content and preview.headers["Content-Type"] == "application/pdf"
        disposition = unquote(preview.headers["Content-Disposition"])
        assert disposition.startswith("inline;") and disposition.endswith("研究资料.pdf")
        assert client.get(url, headers={"Range": "bytes=0-4"}).content == b"%PDF-"
        assert client.get("/api/uploads/missing/pdf").status_code == 404
        assert client.get("/api/uploads/" + "a" * 32 + "/pdf").status_code == 404
        assert client.get("/api/tasks").json() == []
