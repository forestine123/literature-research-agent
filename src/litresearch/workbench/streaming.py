"""解码模型输出，只把用户可见的 answer 传给浏览器。校验与写入仍由对话图负责。"""

import asyncio
import json
from time import monotonic

import httpx
from pydantic_core import from_json

from .schemas import ChatCitations


class LiveAnswer:
    """单条消息的临时视图。断线重连从最新内容开始，慢客户端不会积压消息。"""

    def __init__(self):
        self.text = ""
        self.phase = "正在回复"
        self.changed = asyncio.Event()
        self.started = monotonic()

    def notify(self, *_):
        self.changed.set()
        self.changed = asyncio.Event()

    def update(self, text: str, phase: str = "正在回复"):
        # 同一条回复的浏览器视图只能追加。新问题单独创建 LiveAnswer。
        if self.text and not text.startswith(self.text):
            return
        if self.text != text or self.phase != phase:
            self.text, self.phase = text, phase
            self.notify()

    @property
    def elapsed_ms(self):
        return round((monotonic() - self.started) * 1000)

    async def events(self, job: asyncio.Task):
        previous = phase = ""
        job.add_done_callback(self.notify)
        try:
            while True:
                changed = self.changed
                if phase != self.phase:
                    phase = self.phase
                    yield event("phase", phase)
                current = self.text
                if current != previous:
                    yield event("delta", current[len(previous) :])
                    previous = current
                # 消费者处理上一个分片期间，模型可能已经发出最后一帧并退出。
                if job.done() and phase == self.phase and previous == self.text:
                    break
                try:
                    await asyncio.wait_for(changed.wait(), timeout=12)
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            job.remove_done_callback(self.notify)


def event(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class SourcePreview:
    """每次响应只检查一次正文前的来源声明，不能用前一次尝试的状态。"""

    def __init__(self, allowed: set[str]):
        self.allowed = allowed
        self.accepted: bool | None = None

    def accepts(self, data: dict) -> bool:
        if self.accepted is None:
            self.accepted = False
            if (
                list(data)[-1:] == ["answer"]
                and "evidence_ids" in data
                and "uses_paper_facts" in data
            ):
                try:
                    ChatCitations.model_validate(data).check_sources(self.allowed)
                except ValueError:
                    return False
                self.accepted = True
        return self.accepted


def answer_prefix(raw: str, planning: bool, preview: SourcePreview | None = None) -> str:
    # 解析器会保留尚未闭合的字符串，正确处理分片的转义、UTF-8 与代理对。
    clean = raw.lstrip()
    if clean.startswith("```"):
        clean = clean.partition("\n")[2]
    if not clean.startswith("{"):
        return ""
    try:
        data = from_json(clean, allow_partial="trailing-strings", cache_strings=False)
    except ValueError:
        return ""
    if planning and data.get("action") != "chat":
        return ""
    answer = data.get("answer")
    if not isinstance(answer, str):
        return ""
    if preview is not None:
        # 正文先到的协议等完整消息通过后再显示，避免把错引内容推给用户。
        return answer.lstrip() if preview.accepts(data) else ""
    return answer.lstrip()


async def read_completion(
    response: httpx.Response,
    anthropic: bool,
    live: LiveAnswer,
    planning: bool,
    allowed_sources: set[str] | None = None,
):
    """处理两种 SSE 协议，忽略心跳、推理过程、工具载荷及错误原文。"""
    raw = ""
    tokens_in = tokens_out = None
    finished = False
    preview = SourcePreview(allowed_sources) if allowed_sources is not None else None
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload:
            continue
        if payload == "[DONE]":
            finished = True
            break
        try:
            frame = json.loads(payload)
        except ValueError:
            raise ValueError("模型返回的流数据格式无效") from None
        if not isinstance(frame, dict) or "error" in frame or frame.get("type") == "error":
            raise ValueError("模型流式响应中断")
        chunk = ""
        if anthropic:
            kind = frame.get("type")
            if kind == "message_start":
                usage = frame["message"].get("usage") or {}
                if "input_tokens" in usage:
                    tokens_in = sum(
                        usage.get(k, 0)
                        for k in (
                            "input_tokens",
                            "cache_creation_input_tokens",
                            "cache_read_input_tokens",
                        )
                    )
            elif kind == "content_block_start":
                block = frame["content_block"]
                if block["type"] == "text":
                    chunk = block.get("text", "")
            elif kind == "content_block_delta" and frame["delta"]["type"] == "text_delta":
                chunk = frame["delta"]["text"]
            elif kind == "message_delta":
                tokens_out = (frame.get("usage") or {}).get("output_tokens")
            elif kind == "message_stop":
                finished = True
                break
        else:
            usage = frame.get("usage")
            if usage:
                tokens_in = usage.get("prompt_tokens")
                tokens_out = usage.get("completion_tokens")
            choices = frame.get("choices") or []
            if choices:
                choice = choices[0]
                chunk = (choice.get("delta") or {}).get("content") or ""
                finished |= bool(choice.get("finish_reason"))
        if chunk:
            raw += chunk
            prefix = answer_prefix(raw, planning, preview)
            if prefix and prefix.startswith(live.text):
                live.update(prefix)
    if not finished or not raw.strip():
        raise ValueError("模型流未正常结束")
    counts = (tokens_in, tokens_out) if tokens_in is not None and tokens_out is not None else None
    return raw, counts
