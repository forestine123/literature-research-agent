"""项目对话的生命周期。回复任务与浏览器连接分离，草稿确认落盘后才清除待接收的结果。"""

import asyncio
import json
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse

from .chat.memory import completed_pairs, draft_pairs, load_memory, pair_text, prepare_memory
from .chat.topic_form import Candidate, TopicInput, Turn
from .chat.topics import discuss
from .model import ModelError
from .projects import detail
from .runtime_log import log
from .store import encode, now
from .streaming import LiveAnswer, event


def stream_response(events):
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def discussion_router(store, jobs):
    router = APIRouter(prefix="/api")
    running = {}
    compressing = set()

    def read_pairs(tid):
        try:
            task = store.get(tid)
        except KeyError:
            with store.connect() as db:
                project = detail(db, tid)
            if project["status"] != "draft":
                raise HTTPException(404, "项目不存在")
            return draft_pairs(project["state"].get("turns", []))
        if task["request"].get("mode") != "live" or store.deleted(task["session_id"]):
            raise HTTPException(404, "调研不存在")
        return completed_pairs(store.session(task["session_id"], tid)["messages"])

    @router.get("/context/{tid}")
    def context(tid: str):
        pairs = read_pairs(tid)
        return {**load_memory(store, tid), "total": len(pairs)}

    @router.post("/context/{tid}/compress")
    async def compress(tid: str):
        if tid in compressing or tid in running:
            raise HTTPException(409, "当前回复或压缩仍在进行中")
        pairs = read_pairs(tid)
        if not pairs:
            raise HTTPException(400, "还没有可压缩的对话")
        compressing.add(tid)
        job = asyncio.create_task(prepare_memory(store, tid, pairs, manual=True))
        jobs.add(job)
        try:
            return {**await job, "total": len(pairs)}
        except ModelError as exc:
            raise HTTPException(400, str(exc)) from None
        finally:
            jobs.discard(job)
            compressing.discard(tid)

    def discard(pid, token):
        with store.connect() as db:
            db.execute("DELETE FROM draft_replies WHERE id=? AND token=?", (pid, token))

    async def generate(pid, token, created, value, pairs, live):
        try:
            memory = await prepare_memory(store, pid, pairs, live=live)
            value.conversation_summary = memory["summary"]
            start = max(0, min(memory["covered"], len(pairs) - 1), len(pairs) - 4)
            value.history = []
            for pair in pairs[start:]:
                turn = pair_text(pair)
                value.history.extend(
                    [
                        Turn(role="user", content=turn["question"][:4000]),
                        Turn(role="assistant", content=turn["answer"][:4000]),
                    ]
                )
            # 选第几个始终以上一次已保存的候选为准，刷新、压缩和只讨论都不丢失。
            previous = next(
                (
                    answer["context"]["suggestions"]
                    for _, answer in reversed(pairs)
                    if answer.get("context", {}).get("suggestions")
                ),
                [],
            )
            value.candidates = [Candidate(title=s["title"], focus=s["focus"]) for s in previous[:3]]
            result = await discuss(store.settings(), value, live)
            result.update(
                original=value.current_values(),
                token=token,
                created=created,
                question=value.content,
                elapsed_ms=live.elapsed_ms,
            )
            with store.connect() as db:
                db.execute(
                    "UPDATE draft_replies SET result=? WHERE id=? AND token=?",
                    (encode(result), pid, token),
                )
                db.execute("UPDATE sessions SET updated=? WHERE id=?", (now(), pid))
            log.info("草稿 %s 回复完成，耗时 %.1f 秒", pid[:8], live.elapsed_ms / 1000)
            return ("done", result)
        except asyncio.CancelledError:
            discard(pid, token)
            raise
        except Exception as exc:
            discard(pid, token)
            log.warning("草稿 %s 回复失败 %s", pid[:8], type(exc).__name__)
            return ("failed", str(exc) if isinstance(exc, ModelError) else "对话未完成，请重试。")

    async def subscribe(live, job):
        async for chunk in live.events(job):
            yield chunk
        if job.cancelled():
            yield event("failed", "本轮回复已停止")
        else:
            yield event(*job.result())

    @router.post("/projects/{pid}/discussion")
    async def send(pid: str, value: TopicInput):
        if pid in running or pid in compressing:
            raise HTTPException(409, "本项目正在回复或压缩上下文")
        token, created = uuid4().hex, now()
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            project = detail(db, pid)
            state = project["state"]
            submitted = state.get("pendingQuestion") or state.get("chatDraft", "")
            if project["status"] != "draft" or value.content != submitted.strip():
                raise HTTPException(409, "草稿内容已变更，请重新打开项目")
            if db.execute("SELECT 1 FROM draft_replies WHERE id=?", (pid,)).fetchone():
                raise HTTPException(409, "已有一条回复等待接收，请重新打开项目")
            db.execute(
                "INSERT INTO draft_replies(id,token,request,created) VALUES(?,?,?,?)",
                (pid, token, encode(value.current_values()), created),
            )
        live = LiveAnswer()
        job = asyncio.create_task(
            generate(pid, token, created, value, draft_pairs(state.get("turns", [])), live)
        )
        running[pid] = (live, job)
        jobs.add(job)

        def finished(completed):
            jobs.discard(completed)
            if running.get(pid) == (live, completed):
                running.pop(pid)

        job.add_done_callback(finished)
        return stream_response(subscribe(live, job))

    @router.get("/projects/{pid}/discussion")
    async def resume(pid: str):
        with store.connect() as db:
            project = detail(db, pid)
            row = db.execute("SELECT * FROM draft_replies WHERE id=?", (pid,)).fetchone()
        if not row or project["status"] != "draft":
            return Response(status_code=204)
        if pid in running:
            response = stream_response(subscribe(*running[pid]))
        elif row["result"]:
            response = Response(
                content=event("done", json.loads(row["result"])), media_type="text/event-stream"
            )
        else:
            return Response(status_code=204)
        response.headers["X-Reply-Start"] = row["created"]
        return response

    @router.post("/projects/{pid}/discussion/cancel")
    async def cancel(pid: str):
        with store.connect() as db:
            detail(db, pid)
            pending = db.execute("SELECT token FROM draft_replies WHERE id=?", (pid,)).fetchone()
        if pid in running:
            _, job = running[pid]
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        if pending:
            discard(pid, pending["token"])
        return Response(status_code=204)

    return router
