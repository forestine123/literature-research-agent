"""单用户本地 FastAPI 工作台。以单 worker 运行。"""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi import Request as HTTPRequest
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .chat.topic_form import TopicInput
from .chat.topics import discuss
from .chat.web_search import is_official
from .conversation import reply, resolve_scope
from .discussions import discussion_router, stream_response
from .engine import Engine
from .exporting import download_headers, pdf_filename, report_fragment, report_html, source_archive
from .manuscript import publication_state
from .model import ModelClient, ModelError, endpoint, list_models
from .pdf_export import report_pdf
from .projects import TaskCreation, projects_router
from .reading import MAX_UPLOAD_BYTES, pdf_digest
from .runtime_log import log
from .schemas import (
    MIN_YEAR,
    PAPER_LIMIT,
    STAGES,
    ChatInput,
    ConversationName,
    Probe,
    Provider,
    Request,
    Settings,
    current_year,
)
from .store import Store
from .streaming import LiveAnswer
from .streaming import event as stream_event
from .vectors import VectorIndex


def create_app(root=None):
    root = Path(root or os.environ.get("LITRESEARCH_DATA", "data"))
    store = Store(root)
    running = {}
    stopping: dict[str, str] = {}
    chats = {}
    live_chats = {}
    topic_requests = set()

    @asynccontextmanager
    async def lifespan(app):
        store.reconcile()
        yield
        # 关闭主窗口沿用暂停流程，保留最近完整的检查点和用户已发出的取消指令。
        for task_id, job in running.items():
            if not job.done() and task_id not in stopping:
                stopping[task_id] = "paused"
                job.cancel()
        tasks = list(running.values()) + list(chats.values()) + list(topic_requests)
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=5)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    app = FastAPI(title="文献调研工作台", lifespan=lifespan)
    app.state.store = store
    app.include_router(projects_router(store))
    app.include_router(discussion_router(store, topic_requests))
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"]
    )

    @app.middleware("http")
    async def local_origin(request: HTTPRequest, call_next):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "仅允许本地同源工作台请求"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def task(task_id):
        if not re.fullmatch(r"[a-f0-9]{32}", task_id):
            raise HTTPException(404, "任务不存在")
        try:
            current = store.get(task_id)
            if current["request"].get("mode") != "live" or store.deleted(current["session_id"]):
                raise KeyError(task_id)
            return current
        except KeyError:
            raise HTTPException(404, "任务不存在") from None

    def launch(task_id):
        if task_id in running or not store.claim(task_id):
            raise HTTPException(409, "任务正在运行或已经完成")
        try:
            engine = Engine(store, task_id)
        except Exception as exc:
            reason = (
                "历史调研配置已不符合当前限制，请使用追加调研调整参数。"
                if isinstance(exc, ValueError)
                else "无法初始化调研，请检查运行环境。"
            )
            store.status(task_id, "failed", reason)
            log.warning("任务 %s 初始化失败 %s", task_id[:8], type(exc).__name__)
            raise HTTPException(409, reason) from None
        background = asyncio.create_task(engine.run())
        running[task_id] = background

        def finished(job):
            target = stopping.pop(task_id, None)
            if target and job.cancelled():
                finish_control(task_id, target)
            running.pop(task_id, None)

        background.add_done_callback(finished)

    @app.get("/api/health")
    def health():
        return {
            "ok": True,
            "service": "litresearch",
            "version": "0.2.0",
            "stages": STAGES,
            "running_tasks": len(running),
            "running_chats": len(chats) + len(topic_requests),
        }

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: HTTPRequest, error: RequestValidationError):
        # Pydantic 的默认校验错误可能包含整份配置及未脱敏凭据。
        if request.url.path == "/api/tasks":
            for issue in error.errors():
                if issue["loc"][-1] == "max_papers":
                    return JSONResponse(
                        {"detail": f"在线篇数必须是 1 至 {PAPER_LIMIT} 之间的整数"}, 422
                    )
                if issue["loc"][-1] == "uploads":
                    return JSONResponse({"detail": f"最多选择 {PAPER_LIMIT} 份 PDF"}, 422)
                if issue["loc"][-1] in ("year_from", "year_to"):
                    return JSONResponse(
                        {"detail": f"检索年份必须是 {MIN_YEAR} 至 {current_year()} 之间的整数"}, 422
                    )
                if issue["type"] == "value_error" and issue.get("ctx", {}).get("error"):
                    return JSONResponse({"detail": str(issue["ctx"]["error"])}, 422)
        if request.url.path.startswith("/api/projects/") and not request.url.path.endswith(
            "/discussion"
        ):
            return JSONResponse({"detail": "项目内容格式不正确，请检查名称或草稿内容"}, 422)
        if request.url.path == "/api/topics/discuss" or request.url.path.endswith("/discussion"):
            return JSONResponse({"detail": "请检查选题内容、资料设置及消息长度。"}, 422)
        if request.url.path.startswith("/api/settings"):
            return JSONResponse({"detail": "配置无效，请检查服务名称、参数范围与模型分配"}, 422)
        return await request_validation_exception_handler(request, error)

    def resolve_provider(name: str, draft: Provider | None, saved: Settings) -> Provider:
        previous = saved.providers.get(name)
        if draft is None:
            if previous is None:
                raise HTTPException(404, "模型服务不存在")
            return previous
        if draft.api_key == "********":
            if (
                not previous
                or previous.base_url != draft.base_url
                or previous.backend != draft.backend
            ):
                raise HTTPException(400, "更改服务地址或协议后请重新输入密钥")
            draft.api_key = previous.api_key
        try:
            endpoint(draft, "/models")
        except ModelError as exc:
            raise HTTPException(400, str(exc)) from None
        return draft

    @app.get("/api/settings")
    def settings():
        return store.public_settings()

    @app.put("/api/settings")
    def update_settings(value: Settings):
        old = store.settings()
        for name, provider in value.providers.items():
            resolve_provider(name, provider, old)
        for key in ("openalex_key", "semantic_scholar_key"):
            if getattr(value, key) == "********":
                setattr(value, key, getattr(old, key))
        if value.web_search_provider and not is_official(
            value.providers[value.web_search_provider]
        ):
            raise HTTPException(400, "联网搜索只接受 DeepSeek 官方 API 地址。")
        store.save_settings(value)
        return store.public_settings()

    @app.post("/api/settings/models/{provider_id}")
    async def models(provider_id: str, draft: Provider | None = None):
        provider = resolve_provider(provider_id, draft, store.settings())
        try:
            items = await list_models(provider)
            log.info("模型列表  获取成功  %d 个", len(items))
            return {"models": items}
        except ModelError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.post("/api/settings/test/{provider_id}")
    async def test_provider(provider_id: str, draft: Provider | None = None):
        config = store.settings()
        config.providers[provider_id] = resolve_provider(provider_id, draft, config)
        config.agents["search"] = provider_id
        config.fallbacks = {}
        model = ModelClient(config, Request(topic="连通性测试"), lambda *args: None)
        try:
            result = await model.json("search", '仅返回 {"ok": true}。', {}, Probe)
            log.info("模型测试  %s", "通过" if result.ok else "未通过")
            return {"ok": result.ok, "usage": model.usage}
        except ModelError as exc:
            raise HTTPException(400, str(exc)) from None

    async def topic_events(value):
        live = LiveAnswer()
        job = asyncio.create_task(discuss(store.settings(), value, live))
        topic_requests.add(job)
        log.info("草稿对话开始")
        try:
            async for chunk in live.events(job):
                yield chunk
            result = job.result()
            result["elapsed_ms"] = live.elapsed_ms
            log.info(
                "草稿对话完成  %d 项更改  %.1f 秒", len(result["changes"]), live.elapsed_ms / 1000
            )
            yield stream_event("done", result)
        except ModelError as exc:
            yield stream_event("failed", str(exc))
        except Exception:
            log.warning("草稿对话未能完成")
            yield stream_event("failed", "对话未完成，请检查配置后重试。")
        finally:
            topic_requests.discard(job)
            if not job.done():
                job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    @app.post("/api/topics/discuss")
    async def topic_discussion(value: TopicInput, request: HTTPRequest):
        if "text/event-stream" in request.headers.get("accept", ""):
            return stream_response(topic_events(value))
        job = asyncio.create_task(discuss(store.settings(), value))
        topic_requests.add(job)
        log.info("选题对话开始")
        try:
            while not job.done():
                await asyncio.wait({job}, timeout=0.4)
                if await request.is_disconnected():
                    raise HTTPException(499, "选题请求已取消")
            result = job.result()
            log.info(
                "选题对话完成  %d 个候选  %d 项表单更改",
                len(result["suggestions"]),
                len(result["changes"]),
            )
            return result
        except ModelError as exc:
            log.warning("选题对话未完成，请检查模型或搜索服务")
            raise HTTPException(400, str(exc)) from None
        finally:
            topic_requests.discard(job)
            if not job.done():
                job.cancel()
            await asyncio.gather(job, return_exceptions=True)

    @app.get("/api/tasks")
    def tasks():
        return store.list()

    def session(session_id, task_id=None, include_messages=False):
        if not re.fullmatch(r"[a-f0-9]{32}", session_id):
            raise HTTPException(404, "会话不存在")
        try:
            return store.session(session_id, task_id, include_messages)
        except KeyError:
            raise HTTPException(404, "会话不存在") from None

    @app.get("/api/sessions")
    def sessions():
        return store.sessions()

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str, task_id: str | None = None, include_messages: bool = True):
        return session(session_id, task_id, include_messages)

    @app.put("/api/sessions/{session_id}")
    def rename_session(session_id: str, value: ConversationName):
        session(session_id)
        store.rename_session(session_id, value.title)
        return session(session_id, include_messages=True)

    @app.post("/api/sessions/{session_id}/messages", status_code=202)
    async def send_message(session_id: str, value: ChatInput, stream: bool = False):
        session(session_id)
        current = task(value.task_id)
        if current["session_id"] != session_id:
            raise HTTPException(400, "此调研不属于当前会话")
        try:
            scope = resolve_scope(current, value.scope)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        try:
            message_id = store.begin_chat(session_id, value.task_id, value.content, scope)
        except KeyError:
            raise HTTPException(404, "项目不存在或已移入回收站") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        live = LiveAnswer() if stream else None
        background = asyncio.create_task(
            reply(
                store,
                session_id,
                value.task_id,
                message_id,
                value.content,
                value.lookup_only,
                live=live,
            )
        )
        chats[session_id] = background
        if live:
            live_chats[message_id] = (session_id, value.task_id, live, background)

        def finished(completed):
            live_chats.pop(message_id, None)
            if chats.get(session_id) is completed:
                chats.pop(session_id, None)

        background.add_done_callback(finished)
        return {"id": message_id}

    @app.get("/api/sessions/{session_id}/messages/{message_id}/stream")
    async def stream_message(session_id: str, message_id: int, task_id: str):
        record = live_chats.get(message_id)
        if not record or record[:2] != (session_id, task_id):
            # 已结束或兼容接口的消息由已持久化的会话快照恢复。
            return Response(status_code=204)
        _, _, live, job = record

        async def generate():
            async for chunk in live.events(job):
                yield chunk
            yield stream_event("done", {"id": message_id})

        return stream_response(generate())

    @app.post("/api/sessions/{session_id}/messages/cancel")
    async def cancel_message(session_id: str):
        session(session_id)
        background = chats.get(session_id)
        if background and not background.done():
            background.cancel()
            await asyncio.gather(background, return_exceptions=True)
            for message in store.session(session_id)["messages"]:
                if message["role"] == "assistant" and message["status"] == "running":
                    store.finish_chat(
                        message["id"],
                        "回复已停止。可以调整问题后重新发送。",
                        usage=message.get("usage", {}),
                        status="cancelled",
                    )
        return {"ok": True}

    @app.post("/api/tasks", status_code=201)
    async def create(request: TaskCreation):
        if request.session_id:
            session(request.session_id)
        for upload in request.uploads:
            if (
                not re.fullmatch(r"[a-f0-9]{32}", upload)
                or not (root / "uploads" / f"{upload}.pdf").exists()
            ):
                raise HTTPException(400, "上传文件不存在")
        config = store.settings()
        missing = [s for s in STAGES if not config.providers[config.agents[s]].model]
        if missing:
            raise HTTPException(400, "请先在模型设置中填写各阶段模型并测试连通性")
        clean = Request.model_validate(request.model_dump(exclude={"draft_id", "draft_revision"}))
        try:
            task_id = store.create(
                clean, draft_id=request.draft_id, draft_revision=request.draft_revision
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        launch(task_id)
        return {"id": task_id}

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str):
        current = task(task_id)
        attached = []
        for uid in current["request"].get("uploads", []):
            if not re.fullmatch(r"[a-f0-9]{32}", uid):
                continue
            pdf = root / "uploads" / f"{uid}.pdf"
            try:
                meta = json.loads(pdf.with_suffix(".json").read_text(encoding="utf-8"))
                attached.append({"id": uid, "name": meta["name"], "size": pdf.stat().st_size})
            except (OSError, ValueError, KeyError, TypeError):
                continue
        state = publication_state(current["state"], current["topic"])
        body, _ = report_fragment(state["report"], state) if state.get("report") else ("", [])
        return {**current, "state": state, "report_html": body, "upload_files": attached}

    def finish_control(task_id: str, target: str):
        # 未完成的网络请求可能被丢弃，只沿用最近一次完整检查点。
        current = store.get(task_id)
        if current["status"] in {"completed", "failed"}:
            return
        message = (
            "已暂停，进度已保存" if target == "paused" else "调研已取消，已完成的材料保留在本项目"
        )
        store.status(task_id, target)
        store.event(task_id, target, current["stage"], message)

    async def control(task_id: str, target: str):
        current = task(task_id)
        status = current["status"]
        if status == target:
            return {"status": target}
        if target == "cancelled" and status == "paused":
            finish_control(task_id, target)
            return {"status": target}
        job = running.get(task_id)
        if not job or job.done() or task_id in stopping or status != "running":
            raise HTTPException(409, "任务当前无法执行该操作")
        stopping[task_id] = target
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        return {"status": store.get(task_id)["status"]}

    @app.post("/api/tasks/{task_id}/pause")
    async def pause(task_id: str):
        return await control(task_id, "paused")

    @app.post("/api/tasks/{task_id}/resume")
    async def resume(task_id: str):
        current = task(task_id)
        if current["status"] == "cancelled" and not current.get("error"):
            raise HTTPException(409, "调研已取消，可通过追加调研开始新版本")
        launch(task_id)
        return {"ok": True}

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel(task_id: str):
        return await control(task_id, "cancelled")

    def source_path(current, paper_id):
        task_id = current["id"]
        paper = next((p for p in current["state"].get("papers", []) if p["id"] == paper_id), None)
        if not paper or not re.fullmatch(r"[a-f0-9]{16,32}", paper_id):
            raise HTTPException(404, "论文不存在")
        if paper.get("local_file"):
            filename = paper["local_file"]
            if not re.fullmatch(r"[a-f0-9]{32}\.pdf", filename):
                raise HTTPException(404, "论文文件无效")
            path = root / "uploads" / filename
        else:
            path = root / "tasks" / task_id / "papers" / f"{paper_id}.pdf"
        if not path.is_file():
            raise HTTPException(404, "没有本地全文，请打开原始来源")
        reading = current["state"].get("readings", {}).get(paper_id, {})
        if reading.get("level") != "fulltext":
            raise HTTPException(404, "该文献未取得可读全文")
        if reading.get("pdf_sha256") and pdf_digest(path) != reading["pdf_sha256"]:
            raise HTTPException(409, "PDF 文件与调研时不一致，请恢复原文件")
        return path, paper

    @app.get("/api/tasks/{task_id}/papers/{paper_id}/pdf")
    def paper_pdf(task_id: str, paper_id: str, download: bool = False):
        path, paper = source_path(task(task_id), paper_id)
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=pdf_filename(paper),
            content_disposition_type="attachment" if download else "inline",
        )

    @app.get("/api/tasks/{task_id}/events")
    async def events(task_id: str, request: HTTPRequest, after: int = 0):
        task(task_id)
        try:
            cursor = max(after, int(request.headers.get("last-event-id", "0")))
        except ValueError:
            raise HTTPException(400, "无效事件游标") from None

        async def stream():
            nonlocal cursor
            while not await request.is_disconnected():
                status = store.task_status(task_id)
                rows = store.events(task_id, cursor)
                for event in rows:
                    cursor = event["id"]
                    yield f"id: {cursor}\nevent: progress\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if (
                    status in ("completed", "failed", "interrupted", "paused", "cancelled")
                    and len(rows) < 300
                ):
                    yield f"event: done\ndata: {json.dumps({'status': status})}\n\n"
                    break
                if len(rows) == 300:
                    continue
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )

    @app.get("/api/tasks/{task_id}/export/{format}")
    def export(task_id: str, format: str):
        current = task(task_id)
        if current["status"] != "completed":
            raise HTTPException(409, "报告尚未完成")
        if format == "sources":
            state = current["state"]
            sources = [
                (number, *source_path(current, p["id"]))
                for number, p in enumerate(state.get("papers", []), 1)
                if state.get("readings", {}).get(p["id"], {}).get("level") == "fulltext"
            ]
            if not sources:
                raise HTTPException(404, "没有已核验的全文 PDF")
            return StreamingResponse(
                source_archive(sources),
                media_type="application/zip",
                headers=download_headers(current["topic"], "zip"),
            )
        current["state"] = publication_state(current["state"], current["topic"])
        if format == "md":
            return Response(
                current["state"]["report"],
                media_type="text/markdown; charset=utf-8",
                headers=download_headers(current["topic"], "md"),
            )
        if format == "pdf":
            return Response(
                report_pdf(current),
                media_type="application/pdf",
                headers=download_headers(current["topic"], "pdf"),
            )
        if format == "json":
            return Response(
                json.dumps(current, ensure_ascii=False, indent=2),
                media_type="application/json",
                headers=download_headers(current["topic"], "json"),
            )
        if format == "html":
            return Response(
                report_html(current["topic"], current["state"]["report"], current["state"]),
                media_type="text/html; charset=utf-8",
                headers=download_headers(current["topic"], "html"),
            )
        raise HTTPException(404, "不支持的格式")

    @app.get("/api/tasks/{task_id}/evidence/search")
    async def evidence_search(task_id: str, q: str):
        task(task_id)
        if not 1 <= len(q) <= 1000:
            raise HTTPException(400, "查询长度应为 1—1000 字符")
        config = store.settings()
        index = await asyncio.to_thread(VectorIndex, root, task_id, config)
        try:
            return await index.query(q)
        except Exception:
            raise HTTPException(400, "向量查询失败，请检查 Embedding 配置") from None

    @app.post("/api/uploads")
    async def upload(file: UploadFile):
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES or not data.startswith(b"%PDF-"):
            raise HTTPException(400, "请上传不超过 30 MB 的 PDF")
        upload_id = uuid4().hex
        folder = root / "uploads"
        folder.mkdir(exist_ok=True)
        (folder / f"{upload_id}.pdf").write_bytes(data)
        name = Path(file.filename or "论文.pdf").name
        (folder / f"{upload_id}.json").write_text(
            json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8"
        )
        return {"id": upload_id, "name": name, "size": len(data)}

    @app.get("/api/uploads/{upload_id}/pdf")
    def preview_upload(upload_id: str):
        if not re.fullmatch(r"[a-f0-9]{32}", upload_id):
            raise HTTPException(404, "附件不存在")
        path = root / "uploads" / f"{upload_id}.pdf"
        if not path.is_file():
            raise HTTPException(404, "附件不存在")
        try:
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            name = meta["name"]
        except (OSError, ValueError, TypeError, KeyError):
            name = ""
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=pdf_filename({"title": name}),
            content_disposition_type="inline",
        )

    frontend = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if (frontend / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        path = frontend / "favicon.svg"
        if path.exists():
            return FileResponse(path, media_type="image/svg+xml")
        raise HTTPException(404, "图标尚未构建")

    @app.get("/")
    def home():
        if (frontend / "index.html").exists():
            return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-store"})
        return JSONResponse({"message": "请先在 frontend 运行 npm ci 和 npm run build"})

    return app


def main():
    import argparse
    from threading import Thread

    import uvicorn

    from .runtime_log import announce_ready, configure_log

    parser = argparse.ArgumentParser(description="知序文献调研工作台")
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--console-owner", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(os.environ.get("LITRESEARCH_DATA", "data"))
    port = int(os.environ.get("LITRESEARCH_PORT", "8765"))
    configure_log(root)
    app = create_app(root)
    url = f"http://127.0.0.1:{port}"
    ready = Thread(
        target=announce_ready,
        args=(url, args.open_browser, args.console_owner is not None),
        daemon=True,
    )
    options = dict(host="127.0.0.1", port=port, workers=1, access_log=False)
    if args.console_owner is None:
        ready.start()
        try:
            uvicorn.run(app, **options)
        finally:
            log.info("工作台已停止")
        return

    if os.name != "nt" or args.console_owner <= 0:
        parser.error("工作台需要有效的 Windows 启动窗口")
    from .windows_console import console_owner

    server = uvicorn.Server(uvicorn.Config(app, timeout_graceful_shutdown=2, **options))
    with console_owner(server, args.console_owner):
        ready.start()
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            log.info("工作台已停止")
        if not server.started:
            raise SystemExit(1)
