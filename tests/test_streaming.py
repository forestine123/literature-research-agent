"""增量解码、断流重试与两个对话入口的协议约束。"""

import asyncio
import json
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.chat.topic_form import SearchIntent
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Request, Settings
from litresearch.workbench.streaming import LiveAnswer, answer_prefix, event, read_completion


def frame(data):
    return "data: " + json.dumps(data, ensure_ascii=False) + "\r\n\r\n"


def delta(text):
    return frame({"choices": [{"delta": {"content": text}}]})


def test_only_visible_root_answer_streams_during_planning():
    assert answer_prefix('{"action":"recommend","answer":"内部规划"}', True) == ""
    assert answer_prefix('{"changes":{"answer":"内部修改"}}', False) == ""
    assert answer_prefix('{"answer":"还未选择动作"', True) == ""
    assert answer_prefix('{"action":"edit","answer":"改好', True) == "改好"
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


def test_live_answer_delta_retry_reset_and_finish():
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
        assert await anext(stream) == event("phase", "正在重试")
        assert await anext(stream) == event("replace", "")
        live.update("新答案")
        finish.set()
        await task
        assert [line async for line in stream] == [
            event("phase", "正在回复"),
            event("delta", "新答案"),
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
                text=delta('{"action":"chat","answer":"未验证","unexpected":true}')
                + "data: [DONE]\n\n",
            )
        assert live.phase == "正在重试" and not live.text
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
        assert self.live is not None and self._planning
        response = httpx.Response(
            200, text=delta('{"action":"chat","answer":"**你好**"}') + "data: [DONE]\n\n"
        )
        return await read_completion(response, False, self.live, self._planning)

    monkeypatch.setattr(ModelClient, "_post", post)
    with TestClient(app) as client:
        response = client.post(
            "/api/topics/discuss", json={"content": "你好"}, headers={"Accept": "text/event-stream"}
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
