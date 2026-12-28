"""选题阶段的真实图边界。只替换外部模型和网络响应。"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat import topic_sources, topics
from litresearch.workbench.chat.topic_form import TopicInput
from litresearch.workbench.chat.topic_goal import direct_choice, free_chat, write_permissions
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Paper, Settings
from litresearch.workbench.streaming import LiveAnswer

DIRECTION = "我想去了解一下现在的模型的注意力设置，从最开始的小模型到现在的超级大模型，都是如何做的，优化了什么"
OPTIONS = [
    {
        "title": "不同规模语言模型注意力机制的演进",
        "focus": "比较不同规模下注意力计算和访存开销",
        "source_ids": [1],
        "rationale": "有连续的综述材料",
    },
    {
        "title": "注意力推理中的缓存压缩",
        "focus": "对比推理缓存显存与精度的变化",
        "source_ids": [1],
        "rationale": "适合从推理开销切入",
    },
]


def configured():
    settings = Settings()
    settings.providers["default"].model = "test-model"
    return settings


@pytest.mark.parametrize(
    "text",
    [
        DIRECTION,
        "我要的是论文选题",
        "我想研究闲聊机器人",
        "我更关注第二个，先别填",
        "第二个感觉不错，再具体些",
        "你觉得用第一个合适吗？",
        "不要闲聊，给我选题",
        "近五年视觉模型如何演进",
        "换一个",
        "再选两个",
        "换1个",
        "再选2个",
        "第二个，再具体些",
        "如果采用第二个，能找到资料吗",
        "我的选题是注意力机制，给我几个方向",
        "等我确定了再填入",
    ],
)
def test_interest_never_authorizes_form_changes(text):
    assert not free_chat(text)
    assert not any(write_permissions(text).values())
    assert (
        direct_choice(TopicInput(content=text, candidates=[{"title": "旧题", "focus": "旧关注点"}]))
        is None
    )


@pytest.mark.parametrize(
    "text",
    [
        "用第二个",
        "就按这个填",
        "就按你推荐的来",
        "就这个",
        "选择首选，直接填入左侧",
        "换第二个，篇数改成6",
    ],
)
def test_authorized_selection(text):
    assert write_permissions(text)["topic"]


@pytest.mark.parametrize(
    "text,index", [("第一个", 1), ("选2", 2), ("就用第二个题目", 2), ("首选", 1)]
)
def test_explicit_ordinal_copies_exact_candidate(text, index):
    draft = TopicInput(
        content=text, candidates=[{k: item[k] for k in ("title", "focus")} for item in OPTIONS]
    )
    assert direct_choice(draft) == index


@pytest.mark.parametrize("action", ["chat", "discuss", "edit", "recommend"])
def test_two_turns_focus_on_original_question_despite_bad_plan(monkeypatch, action):
    calls = []

    async def post(self, provider, payload):
        value = json.loads(payload)
        data = value["data"]
        name = value["schema"]["title"]
        calls.append(name)
        assert data["current_direction"] == DIRECTION
        if name == "SearchIntent":
            assert not self._streaming
            result = {
                "action": action,
                "answer": "讲一段百科",
                "query": "attention evolution",
                "changes": {"topic": "不该写入", "max_papers": 12},
            }
        else:
            assert name == "Recommendations" and data["results"][0]["source"] == "arxiv"
            result = {"answer": "更看重历史演进还是推理显存？", "suggestions": OPTIONS}
        return json.dumps(result), (10, 1)

    async def catalog(self, queries, request):
        assert queries == ["attention evolution"] and request.sources == ["arxiv"]
        return [
            Paper(
                title="Attention",
                id="a",
                source="arxiv",
                year=2024,
                abstract="Theory",
                url="https://arxiv.org/abs/2401.00123",
            )
        ], []

    monkeypatch.setattr(ModelClient, "_post", post)
    monkeypatch.setattr(topic_sources.ScholarSearch, "search", catalog)
    for text, history in [
        (DIRECTION, []),
        (
            "我要的是论文选题",
            [{"role": "user", "content": DIRECTION}, {"role": "assistant", "content": "只关注GQA"}],
        ),
    ]:
        live = LiveAnswer()
        result = asyncio.run(
            topics.discuss(
                configured(),
                TopicInput(content=text, history=history, form={"sources": ["arxiv"]}),
                live,
            )
        )
        assert live.text == result["answer"] == "更看重历史演进还是推理显存？"
        assert result["suggestions"] == OPTIONS and result["changes"] == {}
    assert calls == ["SearchIntent", "Recommendations"] * 2


def test_reload_uses_saved_candidates_without_model_or_overwriting_other_fields(
    tmp_path, monkeypatch
):
    def forbidden(*a, **kw):
        raise AssertionError("直接采用现成方案不应再请求模型或检索")

    monkeypatch.setattr(ModelClient, "json", forbidden)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        pid = client.post("/api/projects").json()["id"]
        base = f"/api/projects/{pid}"
        state = {
            "research": {"topic": "旧题目"},
            "turns": [
                {"question": DIRECTION, "answer": "比较这两题", "suggestions": OPTIONS},
                {"question": "我喜欢历史演进", "answer": "先看可行性。"},
            ],
            "pendingQuestion": "用第二个",
        }
        client.put(
            base + "/draft", json={"revision": 0, "dirty": True, "state": state}
        ).raise_for_status()
        response = client.post(
            base + "/discussion", json={"content": "用第二个", "topic": "旧题目", "candidates": []}
        )
        result = json.loads(response.text.split("event: done\ndata: ")[-1])
        assert result["changes"] == {"topic": OPTIONS[1]["title"], "focus": OPTIONS[1]["focus"]}
        assert not result["usage"] and not result["sources"]
        assert not client.get("/api/tasks").json()


def test_sources_are_real_deduplicated_and_year_limited(monkeypatch):
    settings = configured()
    settings.providers["default"].base_url = "https://api.deepseek.com/v1"
    settings.providers["default"].api_key = "test-key"

    async def academic(self, queries, scope):
        assert scope.sources == ["arxiv"]
        return [
            Paper(
                title="Attention",
                id="a",
                source="arxiv",
                year=2024,
                url="https://arxiv.org/abs/2401.11111",
                abstract="KV cache",
            )
        ], []

    async def web(provider, query, limit):
        return [
            {"url": url, "date": year, "summary": "Attention caches", "title": title}
            for url, year, title in [
                ("https://doi.org/10.48550/arxiv.2401.11111", "", "Same paper"),
                ("https://huggingface.co/papers/2401.11111", "", "Paper page - Attention"),
                ("https://x.test/a", "2009-12-31", "Old"),
                ("javascript:bad", "2024", "Unsafe"),
                ("https://x.test/b", "2024", "New - New"),
                ("https://x.test/c", "2024", "[PDF] New Semantic Scholar"),
            ]
        ]

    monkeypatch.setattr(topic_sources.ScholarSearch, "search", academic)
    monkeypatch.setattr(topic_sources, "search_web", web)
    draft = TopicInput(content=DIRECTION, year_from=2020, year_to=2025, form={"sources": ["arxiv"]})
    rows, notice = asyncio.run(
        topic_sources.collect_sources(settings, draft, {}, "attention inference")
    )
    assert not notice and [(r["id"], r["title"], r["source"]) for r in rows] == [
        (1, "Attention", "arxiv"),
        (2, "New", "web"),
    ]
    assert asyncio.run(
        topic_sources.collect_sources(settings, draft, {"sources": []}, "query")
    ) == ([], "")
