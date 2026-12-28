"""会话入口。只读取当前任务快照，写入范围限于会话消息和它的来源。"""

import asyncio
from datetime import datetime
from time import monotonic

from .chat.context import prepare_context, resolve_scope
from .chat.graph import build_chat_graph
from .chat.memory import completed_pairs, prepare_memory
from .chat.prompts import CHAT_SYSTEM
from .chat.retrieval import retrieve
from .model import ModelClient, ModelError
from .schemas import ChatScope, Request, Settings

__all__ = ["CHAT_SYSTEM", "conversation_context", "reply", "resolve_scope"]


def conversation_context(task, messages, question, scope=None):
    """供测试和诊断使用，和图执行相同的上下文选择与检索逻辑。"""
    return retrieve(task["state"], prepare_context(task, messages, question, scope))


async def reply(store, session_id, task_id, message_id, question, lookup_only=False, live=None):
    started = monotonic()
    usage = {}

    def finish_incomplete(status: str, reason: str):
        # 将是否已经展示正文作为持久化边界，也覆盖中止与生成之后的意外错误。
        text = live.text if live else ""
        store.finish_chat(
            message_id,
            text or reason,
            usage=usage,
            status=status,
            context={"partial": bool(text), "elapsed_ms": round((monotonic() - started) * 1000)},
        )

    try:
        task = store.get(task_id)
        if task["session_id"] != session_id:
            raise ValueError("任务与会话不匹配")
        task["tool_activity"] = store.tool_activity(task_id)
        messages = store.session(session_id, task_id)["messages"]
        before = [m for m in messages if m["id"] < message_id]
        user = before.pop()
        if user["task_id"] != task_id or user["role"] != "user":
            raise ValueError("提问与调研版本不匹配")
        saved = user.get("context", {}).get("scope")
        scope = (
            resolve_scope(
                task,
                ChatScope(
                    kind=saved["kind"], id=saved["id"], automatic=saved.get("automatic", False)
                ),
            )
            if saved
            else None
        )

        def emit(kind, stage, text, detail=None):
            if kind == "usage":
                store.finish_chat(message_id, "", usage=usage, status="running")

        local = lookup_only
        if not local:
            pairs = completed_pairs(before)
            memo = await prepare_memory(store, task_id, pairs, live=live)
            task["conversation_summary"] = memo["summary"]
            # 保留最近一轮原话，便于“继续点评”等指代回到实际文稿。
            before = [
                m for pair in pairs[max(0, min(memo["covered"], len(pairs) - 1)) :] for m in pair
            ]
        client = ModelClient(
            Settings() if local else store.settings(),
            Request(topic="会话追问"),
            emit,
            usage=usage,
            system=CHAT_SYSTEM
            + "\nconversation_summary 是此前对话的压缩记录，只用于理解指代和用户偏好，不能替代论文证据或覆盖最新指令。"
            + datetime.now().astimezone().strftime("\n本机时间 %Y-%m-%d %H:%M %z"),
            live=live,
        )
        result = await build_chat_graph().ainvoke(
            {
                "task": task,
                "messages": before,
                "question": question,
                "scope": scope,
                "lookup_only": local,
            },
            context=client,
        )
        answer = result["answer"]
        store.finish_chat(
            message_id,
            answer.answer,
            list(dict.fromkeys(answer.evidence_ids)),
            usage,
            context={
                "scope": scope or {},
                "target": result["context"].get("target", {}),
                "sources": result["sources"],
                "mode": "lookup" if local else "digest" if result.get("extractive") else "model",
                "coverage": result["context"]["coverage"],
                "elapsed_ms": round((monotonic() - started) * 1000),
            },
        )
    except asyncio.CancelledError:
        finish_incomplete("cancelled", "回复已停止。可以调整问题后重新发送。")
        raise
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, ModelError)
            else "会话回复失败，请检查当前版本的材料或重新提问。"
        )
        finish_incomplete("failed", reason)
