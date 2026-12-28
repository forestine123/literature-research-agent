"""项目目录与草稿。空白复用、版本检查、移入回收站均在 SQLite 写事务内进行。"""

import json
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .schemas import ConversationName, Record, Request
from .store import Store, encode, now


class TaskCreation(Request):
    draft_id: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    draft_revision: int | None = Field(default=None, ge=0)


class DraftSuggestion(BaseModel):
    rationale: str | None = None
    title: str
    focus: str
    source_ids: list[int] = Field(default_factory=list)


class DraftSource(BaseModel):
    source: str | None = None
    id: int
    title: str
    url: str
    date: str = ""


class DraftTurn(BaseModel):
    question: str
    answer: str
    created: str = ""
    elapsed_ms: int | None = Field(default=None, ge=0)
    token: str = ""
    sources: list[DraftSource] = Field(default_factory=list)
    suggestions: list[DraftSuggestion] = Field(default_factory=list)
    query: str = ""
    preserved: list[str] | None = None
    search_notice: str | None = None


class DraftState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    research: dict = Field(default_factory=dict)
    turns: list[DraftTurn] = Field(default_factory=list)
    chatDraft: str = ""
    pendingQuestion: str = Field(default="", max_length=4000)


class VersionDraft(Record):
    research: dict


class DraftSave(Record):
    revision: int = Field(ge=0)
    dirty: bool
    state: DraftState


# 一次取回全部元数据，不加载各版本的全文和聊天记录。
CATALOG = """
WITH versions AS (
    SELECT x.session_id,t.id,t.status,t.updated,
           row_number() OVER (PARTITION BY x.session_id ORDER BY t.created DESC) AS rn,
           count(*) OVER (PARTITION BY x.session_id) AS task_count
    FROM task_sessions x JOIN tasks t ON t.id=x.task_id
    WHERE json_extract(t.request,'$.mode')='live'
)
SELECT s.id,s.title,s.created,max(s.updated,coalesce(v.updated,s.updated)) AS updated,
       coalesce(v.status,'draft') AS status, v.id AS latest_task_id, coalesce(v.task_count,0) AS task_count,
       coalesce(d.dirty,1) AS dirty,coalesce(d.revision,0) AS revision, p.parent_id, b.deleted_at
FROM sessions s
LEFT JOIN versions v ON v.session_id=s.id AND v.rn=1
LEFT JOIN project_drafts d ON d.id=s.id
LEFT JOIN draft_parents p ON p.draft_id=s.id
LEFT JOIN project_trash b ON b.id=coalesce(p.parent_id,s.id)
WHERE (v.id IS NOT NULL OR d.id IS NOT NULL)
"""


def summary(row):
    return {**dict(row), "dirty": bool(row["dirty"])}


def detail(db, pid, *, include_deleted=False):
    row = db.execute(CATALOG + " AND s.id=?", (pid,)).fetchone()
    if not row or row["deleted_at"] and not include_deleted:
        raise HTTPException(404, "项目不存在或已移入回收站")
    draft = db.execute("SELECT state FROM project_drafts WHERE id=?", (pid,)).fetchone()
    state = json.loads(draft["state"]) if draft else {}
    # 兼容旧页面提交、尚未接收回复的草稿。未发送的普通输入始终留在输入框。
    if (
        state.get("chatDraft")
        and not state.get("pendingQuestion")
        and db.execute("SELECT 1 FROM draft_replies WHERE id=?", (pid,)).fetchone()
    ):
        state["pendingQuestion"], state["chatDraft"] = state["chatDraft"].strip(), ""
    return {**summary(row), "state": state}


def projects_router(store: Store):
    router = APIRouter(prefix="/api/projects")

    @router.get("")
    def projects(trash: bool = False):
        condition = (
            "b.deleted_at IS NOT NULL ORDER BY b.deleted_at DESC"
            if trash
            else "b.deleted_at IS NULL ORDER BY updated DESC"
        )
        with store.connect() as db:
            return [
                summary(r)
                for r in db.execute(CATALOG + " AND p.parent_id IS NULL AND " + condition)
            ]

    @router.post("")
    def open_empty():
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT d.id FROM project_drafts d
                LEFT JOIN project_trash b ON b.id=d.id WHERE b.id IS NULL AND d.dirty=0 LIMIT 1""").fetchone()
            if row:
                return detail(db, row["id"])
            pid, at = uuid4().hex, now()
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (pid, "新建调研", at, at))
            db.execute("INSERT INTO project_drafts(id) VALUES(?)", (pid,))
            return detail(db, pid)

    @router.post("/{pid}/versions/draft")
    def edit_version(pid: str, value: VersionDraft):
        """每个项目最多保留一份待开始的追加调研，不单独占用左栏。"""
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            parent = detail(db, pid)
            if not parent["latest_task_id"]:
                raise HTTPException(409, "请先启动首次调研")
            existing = db.execute(
                "SELECT draft_id FROM draft_parents WHERE parent_id=?", (pid,)
            ).fetchone()
            if existing:
                return detail(db, existing[0])
            uid, at = uuid4().hex, now()
            state = DraftState(research=value.research)
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (uid, parent["title"], at, at))
            db.execute(
                "INSERT INTO project_drafts(id,state,dirty) VALUES(?,?,1)",
                (uid, state.model_dump_json()),
            )
            db.execute("INSERT INTO draft_parents VALUES(?,?)", (uid, pid))
            return detail(db, uid)

    @router.get("/{pid}")
    def project(pid: str):
        with store.connect() as db:
            return detail(db, pid)

    @router.put("/{pid}/draft")
    def save(pid: str, value: DraftSave):
        data = value.state.model_dump(exclude_none=True)
        research = data["research"]
        turns = data["turns"]
        topic = str(research.get("topic") or "").strip()
        first = turns[0]["question"] if turns else ""
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = detail(db, pid)
            if current["status"] != "draft" or current["revision"] != value.revision:
                raise HTTPException(409, "草稿已在其他页面修改或已开始调研")
            previous = current["state"].get("turns", [])
            if len(turns) < len(previous) or any(
                (old["question"], old["answer"]) != (new["question"], new["answer"])
                for old, new in zip(previous, turns, strict=False)
            ):
                raise HTTPException(409, "此页面缺少已保存的历史，请刷新后继续")
            pending = db.execute(
                "SELECT token,result IS NOT NULL AS ready FROM draft_replies WHERE id=?", (pid,)
            ).fetchone()
            if pending:
                if pending["ready"] and turns and turns[-1]["token"] == pending["token"]:
                    db.execute("DELETE FROM draft_replies WHERE id=?", (pid,))
                elif data["pendingQuestion"] != current["state"].get("pendingQuestion", "") or len(
                    turns
                ) != len(previous):
                    raise HTTPException(409, "本轮对话仍在进行，请重新打开项目接收回复")
            named = db.execute("SELECT named FROM project_drafts WHERE id=?", (pid,)).fetchone()[0]
            dirty = bool(
                current["parent_id"]
                or current["dirty"]
                or named
                or value.dirty
                or topic
                or turns
                or data.get("chatDraft")
                or data["pendingQuestion"]
                or research.get("focus")
                or research.get("uploads")
            )
            title = current["title"] if named else (topic or first.strip() or "新建调研")[:160]
            if current["state"] != data or dirty != current["dirty"]:
                db.execute(
                    "UPDATE project_drafts SET state=?,dirty=?,revision=revision+1 WHERE id=?",
                    (encode(data), dirty, pid),
                )
                db.execute("UPDATE sessions SET title=?,updated=? WHERE id=?", (title, now(), pid))
                if current["parent_id"]:
                    db.execute(
                        "UPDATE sessions SET updated=? WHERE id=?", (now(), current["parent_id"])
                    )
            return detail(db, pid)

    @router.put("/{pid}")
    def rename(pid: str, value: ConversationName):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            detail(db, pid)
            db.execute(
                "UPDATE sessions SET title=?,updated=? WHERE id=?", (value.title, now(), pid)
            )
            db.execute("UPDATE project_drafts SET named=1,dirty=1 WHERE id=?", (pid,))
            return detail(db, pid)

    @router.delete("/{pid}")
    def delete(pid: str):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = detail(db, pid, include_deleted=True)
            if current["parent_id"]:
                raise HTTPException(409, "请通过所属项目管理追加调研")
            if current["deleted_at"]:
                return current
            if db.execute(
                """SELECT 1 FROM task_sessions x JOIN tasks t ON t.id=x.task_id
                WHERE x.session_id=? AND t.status IN ('running','queued','cancelling')
                UNION ALL SELECT 1 FROM messages WHERE session_id=? AND status='running'
                UNION ALL SELECT 1 FROM draft_replies WHERE result IS NULL AND
                   (id=? OR id IN (SELECT draft_id FROM draft_parents WHERE parent_id=?)) LIMIT 1""",
                (pid, pid, pid, pid),
            ).fetchone():
                raise HTTPException(409, "项目仍在运行，请先停止调研或回复")
            db.execute("INSERT INTO project_trash VALUES(?,?)", (pid, now()))
            return detail(db, pid, include_deleted=True)

    @router.post("/{pid}/restore")
    def restore(pid: str):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = detail(db, pid, include_deleted=True)
            if current["deleted_at"]:
                db.execute("DELETE FROM project_trash WHERE id=?", (pid,))
                db.execute("UPDATE sessions SET updated=? WHERE id=?", (now(), pid))
                if (
                    not current["dirty"]
                    and db.execute(
                        """SELECT 1 FROM project_drafts
                        WHERE dirty=0 AND id<>? AND id NOT IN (SELECT id FROM project_trash)""",
                        (pid,),
                    ).fetchone()
                ):
                    db.execute("UPDATE project_drafts SET dirty=1,named=1 WHERE id=?", (pid,))
                    db.execute("UPDATE sessions SET title='已恢复的草稿' WHERE id=?", (pid,))
            return detail(db, pid)

    return router
