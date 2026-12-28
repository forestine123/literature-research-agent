"""增量解码、断流重试与两个对话入口的协议约束。"""

import asyncio
import json
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat.graph import validate_answer
from litresearch.workbench.chat.topic_form import SearchIntent
from litresearch.workbench.model import ModelClient, ReplyInterrupted
from litresearch.workbench.schemas import ChatAnswer, ChatCitations, Request, Settings
from litresearch.workbench.streaming import LiveAnswer, answer_prefix, event, read_completion


def frame(data):
    return "data: " + json.dumps(data, ensure_ascii=False) + "\r\n\r\n"


def delta(text):
    return frame({"choices": [{"delta": {"content": text}}]})


def test_only_visible_root_answer_streams_during_planning():
    assert answer_prefix('{"action":"recommend","answer":"内部规划"}', True) == ""
    assert answer_prefix('{"changes":{"answer":"内部修改"}}', False) == ""
    assert answer_prefix('{"answer":"还未选择动作"', True) == ""
    assert answer_prefix('{"action":"edit","answer":"改好', True) == ""
    assert (
        answer_prefix("""```json\n{"answer":"换行\\n引号\\"和\\ud83c\\udf31""", False)
        == '换行\n引号"和🌱'
    )


def test_openai_stream_handles_split_utf8_hidden_reasoning_and_usage():
    class Fragments(httpx.AsyncByteStream):
        async def __aiter__(self):
            text = (
                ": keep-alive\r\n"
                + frame({"choices": [{"delta": {"reasoning_content": "隐藏内容"}}]})
                + delta('{"action":"chat","answer":"**答')
                + delta('案**\\n下一行","query":"其他字段"}')
                + frame({"choices": [], "usage": {"prompt_tokens": 21, "completion_tokens": 7}})
                + "data: [DONE]\r\n\r\n"
            )
            for byte in text.encode():
                yield bytes([byte])

    live = LiveAnswer()
    response = httpx.Response(200, stream=Fragments())
    raw, usage = asyncio.run(read_completion(response, False, live, True))
    assert usage == (21, 7)
    assert live.text == json.loads(raw)["answer"] == "**答案**\n下一行"
    assert "隐藏内容" not in raw


def test_anthropic_stream_ignores_thinking_and_counts_cache():
    frames = [
        {
            "type": "message_start",
            "message": {
                "usage": {
                    "input_tokens": 1,
                    "cache_read_input_tokens": 2,
                    "cache_creation_input_tokens": 3,
                }
            },
        },
        {
            "type": "content_block_delta",
            "delta": {"type": "thinking_delta", "thinking": "内部过程"},
        },
        {
            "type": "content_block_start",
            "content_block": {"type": "text", "text": '{"answer":"回答'},
        },
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '完毕"}'}},
        {"type": "message_delta", "usage": {"output_tokens": 4}},
        {"type": "message_stop"},
    ]
    live = LiveAnswer()
    raw, usage = asyncio.run(
        read_completion(httpx.Response(200, text="".join(map(frame, frames))), True, live, False)
    )
    assert json.loads(raw) == {"answer": "回答完毕"}
    assert live.text == "回答完毕" and usage == (6, 4)


@pytest.mark.parametrize(
    "ending", ["", "data: not-json\n\n", frame({"error": {"message": "secret"}})]
)
def test_incomplete_or_failed_stream_is_not_success(ending):
    response = httpx.Response(200, text=delta('{"answer":"未完成"}') + ending)
    with pytest.raises(ValueError) as error:
        asyncio.run(read_completion(response, False, LiveAnswer(), False))
    assert "secret" not in str(error.value)


def test_visible_answer_cannot_be_cleared_or_rewritten():
    async def run():
        live = LiveAnswer()
        finish = asyncio.Event()
        task = asyncio.create_task(finish.wait())
        stream = live.events(task)
        assert await anext(stream) == event("phase", "正在回复")
        live.update("前")
        assert await anext(stream) == event("delta", "前")
        live.update("前文")
        assert await anext(stream) == event("delta", "文")
        live.update("", "正在重试")
        live.update("新答案")
        assert live.text == "前文" and live.phase == "正在回复"
        live.update("前文继续")
        finish.set()
        await task
        assert [line async for line in stream] == [
            event("delta", "继续"),
        ]

    asyncio.run(asyncio.wait_for(run(), timeout=3))


@pytest.mark.parametrize("unsupported", [True, False])
def test_model_retries_within_budget_for_stream_rejection_or_invalid_result(unsupported):
    calls = []
    live = LiveAnswer()
    answer = {"answer": "修正后", "action": "chat"}

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            if unsupported:
                return httpx.Response(422)
            return httpx.Response(
                200,
                text=delta('{"action":"edit","answer":"未验证","unexpected":true}')
                + "data: [DONE]\n\n",
            )
        assert live.phase == "正在准备回复" and not live.text
        if unsupported:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(answer)}}]}
            )
        return httpx.Response(200, text=delta(json.dumps(answer)) + "data: [DONE]\n\n")

    settings = Settings()
    settings.providers["default"].model = "test-model"
    settings.providers["default"].base_url = "https://api.deepseek.com/v1"
    model = ModelClient(
        settings,
        Request(topic="重试验证"),
        lambda *args: None,
        transport=httpx.MockTransport(handler),
        live=live,
    )
    result = asyncio.run(model.json("chat", "回答", {}, SearchIntent))
    assert result.answer == "修正后"
    assert calls[0]["stream"] and calls[0]["stream_options"] == {"include_usage": True}
    assert bool(calls[1].get("stream")) is not unsupported
    assert len(calls) == model.usage["chat"]["calls"] == 2


def test_topic_sse_returns_only_text_then_validated_result(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    settings = Settings()
    settings.providers["default"].model = "test-model"
    app.state.store.save_settings(settings)

    async def post(self, provider, payload):
        assert self.live is not None and not self._planning
        response = httpx.Response(200, text=delta('{"answer":"**你好**"}') + "data: [DONE]\n\n")
        return await read_completion(response, False, self.live, self._planning)

    monkeypatch.setattr(ModelClient, "_post", post)
    with TestClient(app) as client:
        response = client.post(
            "/api/topics/discuss",
            json={"content": "闲聊一下，你好"},
            headers={"Accept": "text/event-stream"},
        )
        assert response.headers["content-type"].startswith("text/event-stream")
        assert event("delta", "**你好**") in response.text
        assert "action" not in response.text
        done = json.loads(response.text.split("event: done\ndata: ")[1])
        assert done["answer"] == "**你好**" and not done["changes"]
        assert done["elapsed_ms"] >= 0
        assert client.get("/api/health").json()["running_chats"] == 0


def test_live_task_stream_is_bound_to_both_session_and_version(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    store = app.state.store
    ready = Event()
    release = Event()
    original_events = LiveAnswer.events

    async def signal_subscriber(live, job):
        # TestClient 缓冲流式响应。确保正确的订阅建立后才让回复任务结束。
        release.set()
        async for chunk in original_events(live, job):
            yield chunk

    async def reply(store, session, task, message_id, *args, live, **kwargs):
        live.update("本项目回复")
        ready.set()
        await asyncio.to_thread(release.wait, 5)
        store.finish_chat(message_id, "本项目回复")

    monkeypatch.setattr("litresearch.workbench.api.reply", reply)
    monkeypatch.setattr(LiveAnswer, "events", signal_subscriber)
    with TestClient(app) as client:
        pid = store.create(Request(topic="项目一"))
        version = store.create(Request(topic="项目一第二版", session_id=pid))
        other = store.create(Request(topic="项目二"))
        url = f"/api/sessions/{pid}/messages"
        sent = client.post(url + "?stream=true", json={"task_id": version, "content": "请解释"})
        assert sent.status_code == 202
        path = f"/messages/{sent.json()['id']}/stream"
        assert ready.wait(3)
        try:
            for session_id, task_id in [(other, version), (pid, pid), (other, other)]:
                response = client.get(f"/api/sessions/{session_id}{path}?task_id={task_id}")
                assert response.status_code == 204 and not response.content
            correct = f"/api/sessions/{pid}{path}?task_id={version}"
            stream = client.get(correct)
            assert stream.status_code == 200
            assert event("delta", "本项目回复") in stream.text and "event: done" in stream.text
            assert client.get(correct).status_code == 204
        finally:
            release.set()


class ObservedReply(LiveAnswer):
    def __init__(self):
        super().__init__()
        self.frames = []

    def update(self, text, phase="正在回复"):
        self.frames.append((text, phase))
        super().update(text, phase)


def chat_model(handler, live):
    settings = Settings()
    settings.providers["default"].model = "test-model"
    settings.providers["default"].base_url = "https://example.test/v1"
    return ModelClient(
        settings,
        Request(topic="流式测试"),
        lambda *_: None,
        transport=httpx.MockTransport(handler),
        live=live,
    )


def test_bad_sources_never_display_and_checks_do_not_repeat_per_token(monkeypatch):
    live = ObservedReply()
    data = {"evidence": [{"id": "E-1"}], "passages": []}
    checks = []
    original = ChatCitations.check_sources

    def count(self, allowed):
        checks.append(type(self).__name__)
        original(self, allowed)

    monkeypatch.setattr(ChatCitations, "check_sources", count)

    def handler(request):
        if not checks:
            raw = '{"uses_paper_facts":true,"evidence_ids":["foreign"],"answer":"不属于这篇论文"}'
        else:
            assert not live.text and not any(text for text, _ in live.frames)
            raw = (
                '{"uses_paper_facts":true,"evidence_ids":["E-1"],"answer":"这一篇的依据在第一页。"}'
            )
        return httpx.Response(200, text="".join(map(delta, raw)) + "data: [DONE]\n\n")

    client = chat_model(handler, live)
    result = asyncio.run(
        client.json("chat", "解读", data, ChatAnswer, lambda a: validate_answer(a, data))
    )
    assert checks == ["ChatCitations", "ChatAnswer"] * 2
    assert client.usage["chat"]["calls"] == 2
    assert result.answer == live.text == "这一篇的依据在第一页。"
    texts = [s for s, _ in live.frames if s]
    assert len(texts) > 5 and all(b.startswith(a) for a, b in zip(texts, texts[1:], strict=False))


@pytest.mark.parametrize(
    "schema,head",
    [
        (ChatAnswer, '{"uses_paper_facts":true,"evidence_ids":["E-1"],"answer":"'),
        (SearchIntent, '{"action":"chat","answer":"'),
    ],
)
@pytest.mark.parametrize("ending", ["", "data: [DONE]\n\n", 'data: {"error":"断开"}\n\n'])
def test_visible_reply_survives_disconnect_and_malformed_json(schema, head, ending):
    live = ObservedReply()

    def handler(request):
        return httpx.Response(200, text=delta(head + "已经收到的正文") + ending)

    client = chat_model(handler, live)
    with pytest.raises(ReplyInterrupted):
        asyncio.run(
            client.json("chat", "解读", {"evidence": [{"id": "E-1"}], "passages": []}, schema)
        )
    assert client.usage["chat"]["calls"] == 1
    assert live.text == "已经收到的正文"
    assert live.frames == [(live.text, "正在回复")]


def test_body_first_and_minor_format_differences_complete_in_one_request():
    live = ObservedReply()
    data = {"evidence": [{"id": "E-1"}], "passages": []}

    def handler(request):
        raw = '{"answer":" \\n第一段\n第二段","evidence_ids":" E-1 ","extra_field":true}'
        return httpx.Response(200, text="".join(map(delta, raw)) + "data: [DONE]\n\n")

    client = chat_model(handler, live)
    result = asyncio.run(
        client.json("chat", "解读", data, ChatAnswer, lambda a: validate_answer(a, data))
    )
    assert live.frames == [("第一段\n第二段", "正在回复")]
    assert result.uses_paper_facts and result.evidence_ids == ["E-1"]
    assert client.usage["chat"]["calls"] == 1
    assert ChatAnswer(answer="内容", evidence_ids=["E-1", " E-1 "]).evidence_ids == ["E-1"]
    with pytest.raises(ValueError):
        ChatAnswer(answer="内容", uses_paper_facts=True, evidence_ids=[]).check_sources({"E-1"})


def test_fallback_shares_two_attempts_and_does_not_start_after_text():
    from litresearch.workbench.model import ChatFormatError

    calls = []

    def handler(request):
        calls.append(json.loads(request.content)["model"])
        return httpx.Response(
            200,
            text=delta('{"uses_paper_facts":true,"evidence_ids":["wrong"],"answer":"错误来源"}')
            + "data: [DONE]\n\n",
        )

    live = ObservedReply()
    client = chat_model(handler, live)
    cfg = client.settings
    cfg.providers["second"] = cfg.providers["default"].model_copy(update={"model": "backup"})
    cfg.fallbacks["analyse"] = "second"
    data = {"evidence": [{"id": "E-1"}], "passages": []}
    with pytest.raises(ChatFormatError):
        asyncio.run(
            client.json("chat", "解读", data, ChatAnswer, lambda a: validate_answer(a, data))
        )
    assert not live.text and calls == ["test-model", "backup"]

    async def disconnect(provider, payload):
        live.update("已显示")
        calls.append(provider.model)
        raise httpx.ReadError("paused")

    client._post = disconnect
    calls.clear()
    with pytest.raises(ReplyInterrupted):
        asyncio.run(
            client.json("chat", "解读", data, ChatAnswer, lambda a: validate_answer(a, data))
        )
    assert calls == ["test-model"] and live.text == "已显示"
