"""SQLite 事务保存检查点与事件；任务领取使用条件更新避免重复启动。"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .agent.report import display_report
from .runtime_log import label, log
from .schemas import Settings


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False)


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "workbench.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS project_drafts (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT '{}',
                    dirty INTEGER NOT NULL DEFAULT 0, named INTEGER NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS draft_parents (
                    draft_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL UNIQUE);
                CREATE TABLE IF NOT EXISTS draft_replies (
                    id TEXT PRIMARY KEY, token TEXT NOT NULL, request TEXT NOT NULL,
                    created TEXT NOT NULL, result TEXT);
                CREATE TABLE IF NOT EXISTS chat_summaries (
                    task_id TEXT PRIMARY KEY, covered INTEGER NOT NULL, summary TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS project_trash (
                    id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, topic TEXT, request TEXT, state TEXT,
                    status TEXT, stage TEXT, error TEXT, created TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, at TEXT,
                    kind TEXT, stage TEXT, message TEXT, detail TEXT);
                CREATE INDEX IF NOT EXISTS events_task ON events(task_id,id);
                CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, created TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS task_sessions (
                    task_id TEXT PRIMARY KEY, session_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS task_session_idx ON task_sessions(session_id);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    task_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
                    evidence_ids TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL,
                    usage TEXT NOT NULL DEFAULT '{}', created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS message_context (
                    message_id INTEGER PRIMARY KEY, value TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS active_chat ON messages(session_id)
                    WHERE role='assistant' AND status='running';
                INSERT OR IGNORE INTO sessions
                    SELECT id,topic,created,updated FROM tasks
                    WHERE id NOT IN (SELECT task_id FROM task_sessions);
                INSERT OR IGNORE INTO task_sessions SELECT id,id FROM tasks;
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def latest_usage(self, task_id):
        """用量事件可能晚于最近的阶段检查点，只取最后一条。"""
        with self.connect() as db:
            row = db.execute(
                "SELECT detail FROM events WHERE task_id=? AND kind='usage' ORDER BY id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def previous_screenings(self, task_id):
        """旧任务只在事件里保存过相关性判断，恢复时沿用同一篇的最后一次决定。"""
        with self.connect() as db:
            rows = db.execute(
                "SELECT message,detail FROM events WHERE task_id=? AND kind='relevance' ORDER BY id",
                (task_id,),
            ).fetchall()
        results = {}
        for message, detail in rows:
            item = json.loads(detail)
            if item.get("paper_id") and isinstance(item.get("relevant"), bool):
                results[item["paper_id"]] = {"relevant": item["relevant"], "reason": message}
        return results

    def last_frontmatter_issues(self, task_id):
        """恢复首尾修订时保留最近一次未通过的意见，不把章节意见混入。"""
        with self.connect() as db:
            row = db.execute(
                "SELECT detail FROM events WHERE task_id=? AND kind='review' AND stage='write' ORDER BY id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        review = json.loads(row[0]) if row else {}
        if "section" in review or review.get("approved"):
            return []
        return review.get("issues", [])

    def settings(self):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE id=1").fetchone()
        return Settings.model_validate_json(row[0]) if row else Settings()

    def save_settings(self, settings):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (settings.model_dump_json(),))

    def public_settings(self):
        data = self.settings().model_dump()
        for provider in data["providers"].values():
            provider["api_key"] = "********" if provider["api_key"] else ""
        for key in ("openalex_key", "semantic_scholar_key"):
            data[key] = "********" if data[key] else ""
        return data

    def create(self, request, *, draft_id="", draft_revision=None):
        task_id = draft_id or uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session_id = request.session_id or task_id
            if db.execute("SELECT 1 FROM project_trash WHERE id=?", (session_id,)).fetchone():
                raise ValueError("该项目已移入回收站")
            if draft_id:
                if db.execute("SELECT 1 FROM draft_replies WHERE id=?", (draft_id,)).fetchone():
                    raise ValueError("请等待当前对话完成并保存，或先停止本轮回复")
                draft = db.execute(
                    """SELECT d.state,d.named,coalesce(p.parent_id,'') AS parent
                       FROM project_drafts d LEFT JOIN draft_parents p ON d.id=p.draft_id
                       WHERE d.id=? AND d.revision=?""",
                    (draft_id, draft_revision),
                ).fetchone()
                if not draft or draft["parent"] != request.session_id:
                    raise ValueError("草稿已修改或已开始调研，请刷新项目")
                if draft["parent"]:
                    db.execute("DELETE FROM draft_parents WHERE draft_id=?", (draft_id,))
                    db.execute("DELETE FROM sessions WHERE id=?", (draft_id,))
                elif not draft["named"]:
                    db.execute(
                        "UPDATE sessions SET title=? WHERE id=?", (request.topic[:160], draft_id)
                    )
                db.execute("DELETE FROM project_drafts WHERE id=?", (draft_id,))
            elif request.session_id:
                if not db.execute(
                    "SELECT 1 FROM task_sessions WHERE session_id=?", (session_id,)
                ).fetchone():
                    raise KeyError(session_id)
            else:
                db.execute(
                    "INSERT INTO sessions VALUES(?,?,?,?)",
                    (session_id, request.topic[:160], now(), now()),
                )
            db.execute(
                "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    request.topic,
                    request.model_dump_json(),
                    "{}",
                    "queued",
                    "search",
                    "",
                    now(),
                    now(),
                ),
            )
            db.execute("INSERT INTO task_sessions VALUES(?,?)", (task_id, session_id))
            if draft_id:
                self._import_discussion(
                    db, session_id, task_id, json.loads(draft["state"]).get("turns", [])
                )
            db.execute("UPDATE sessions SET updated=? WHERE id=?", (now(), session_id))
        self.event(task_id, "created", "search", "调研任务已创建")
        return task_id

    @staticmethod
    def _import_discussion(db, session_id, task_id, turns):
        # 保留立项对话和时间，选题网页不能作为论文证据。
        for turn in turns:
            created = turn.get("created") or now()
            for role, key in (("user", "question"), ("assistant", "answer")):
                mid = db.execute(
                    """INSERT INTO messages(session_id,task_id,role,content,status,created)
                     VALUES(?,?,?,?,'completed',?)""",
                    (session_id, task_id, role, turn[key], created),
                ).lastrowid
                if role == "assistant":
                    context = {
                        "mode": "planning",
                        "elapsed_ms": turn.get("elapsed_ms"),
                        "suggestions": turn.get("suggestions", []),
                        "web_sources": turn.get("sources", []),
                    }
                    db.execute("INSERT INTO message_context VALUES(?,?)", (mid, encode(context)))

    def deleted(self, project_id):
        with self.connect() as db:
            return (
                db.execute("SELECT 1 FROM project_trash WHERE id=?", (project_id,)).fetchone()
                is not None
            )

    def get(self, task_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise KeyError(task_id)
        data = dict(row)
        data["request"] = json.loads(data["request"])
        data["state"] = json.loads(data["state"])
        if data["status"] == "completed" and data["state"].get("report"):
            data["state"]["report"] = display_report(data["state"])
        with self.connect() as db:
            data["session_id"] = db.execute(
                "SELECT session_id FROM task_sessions WHERE task_id=?", (task_id,)
            ).fetchone()[0]
        return data

    def sessions(self):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute("""
                WITH visible AS (
                    SELECT x.session_id, t.id,
                        row_number() OVER (PARTITION BY x.session_id ORDER BY t.created DESC) AS rn,
                        count(*) OVER (PARTITION BY x.session_id) AS task_count
                    FROM task_sessions x JOIN tasks t ON t.id=x.task_id
                    WHERE json_extract(t.request,'$.mode')='live'
                )
                SELECT s.*, v.task_count, v.id AS latest_task_id
                FROM sessions s JOIN visible v ON v.session_id=s.id AND v.rn=1
                WHERE s.id NOT IN (SELECT id FROM project_trash)
                ORDER BY s.updated DESC
            """)
            ]

    def session(self, session_id, task_id=None, include_messages=True):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM sessions WHERE id=? AND id NOT IN (SELECT id FROM project_trash)",
                (session_id,),
            ).fetchone()
            if not row:
                raise KeyError(session_id)
            result = dict(row)
            result["tasks"] = [
                dict(r)
                for r in db.execute(
                    """
                SELECT t.id,t.topic,t.status,t.stage,t.created FROM tasks t JOIN task_sessions x
                ON t.id=x.task_id WHERE x.session_id=? AND json_extract(t.request,'$.mode')='live'
                ORDER BY t.created DESC
            """,
                    (session_id,),
                )
            ]
            result["messages"] = []
            if not result["tasks"] or (
                task_id and not any(t["id"] == task_id for t in result["tasks"])
            ):
                raise KeyError(task_id or session_id)
            if not include_messages:
                return result
            active = db.execute(
                "SELECT task_id FROM messages WHERE session_id=? AND status='running'",
                (session_id,),
            ).fetchone()
            result["active_task_id"] = active[0] if active else None
            for row in db.execute(
                """SELECT m.*, c.value AS context FROM messages m
                   JOIN tasks t ON t.id=m.task_id AND json_extract(t.request,'$.mode')='live'
                   LEFT JOIN message_context c ON m.id=c.message_id
                   WHERE m.session_id=? AND (? IS NULL OR m.task_id=?) ORDER BY m.id""",
                (session_id, task_id, task_id),
            ):
                item = dict(row)
                item["evidence_ids"] = json.loads(item["evidence_ids"])
                item["usage"] = json.loads(item["usage"])
                item["context"] = json.loads(item["context"] or "{}")
                result["messages"].append(item)
            return result

    def rename_session(self, session_id, title):
        with self.connect() as db:
            db.execute(
                "UPDATE sessions SET title=?,updated=? WHERE id=?", (title, now(), session_id)
            )

    def begin_chat(self, session_id, task_id, content, scope=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM task_sessions WHERE task_id=? AND session_id=? AND session_id NOT IN (SELECT id FROM project_trash)",
                (task_id, session_id),
            ).fetchone():
                raise KeyError(task_id)
            if db.execute(
                "SELECT 1 FROM messages WHERE session_id=? AND status='running'", (session_id,)
            ).fetchone():
                raise ValueError("当前会话正在回复，请等待完成")
            question = db.execute(
                "INSERT INTO messages(session_id,task_id,role,content,status,created) VALUES(?,?,'user',?,'completed',?)",
                (session_id, task_id, content, now()),
            )
            if scope:
                db.execute(
                    "INSERT INTO message_context VALUES(?,?)",
                    (question.lastrowid, encode({"scope": scope})),
                )
            message_id = db.execute(
                "INSERT INTO messages(session_id,task_id,role,content,status,created) VALUES(?,?,'assistant','','running',?)",
                (session_id, task_id, now()),
            ).lastrowid
            db.execute("UPDATE sessions SET updated=? WHERE id=?", (now(), session_id))
            log.info("会话 %s  回复 #%d 开始", task_id[:8], message_id)
        return message_id

    def finish_chat(
        self, message_id, content, evidence_ids=None, usage=None, status="completed", context=None
    ):
        with self.connect() as db:
            db.execute(
                "UPDATE messages SET content=?,evidence_ids=?,usage=?,status=? WHERE id=?",
                (content, encode(evidence_ids or []), encode(usage or {}), status, message_id),
            )
            if context:
                db.execute(
                    "INSERT OR REPLACE INTO message_context VALUES(?,?)",
                    (message_id, encode(context)),
                )
            db.execute(
                "UPDATE sessions SET updated=? WHERE id=(SELECT session_id FROM messages WHERE id=?)",
                (now(), message_id),
            )

        if status != "running":
            tokens = (usage or {}).get("chat", {})
            log.info(
                "回复 #%d  %s  调用 %d 次  输入 %d / 输出 %d tokens",
                message_id,
                label(status),
                tokens.get("calls", 0),
                tokens.get("input_tokens", 0),
                tokens.get("output_tokens", 0),
            )

    def list(self):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT id,topic,status,stage,error,created,updated FROM tasks WHERE json_extract(request,'$.mode')='live'
                    AND id NOT IN (SELECT task_id FROM task_sessions WHERE session_id IN (SELECT id FROM project_trash))
                    ORDER BY created DESC LIMIT 100"""
                )
            ]

    def claim(self, task_id):
        with self.connect() as db:
            return (
                db.execute(
                    "UPDATE tasks SET status='running',error='',updated=? WHERE id=? AND status IN ('queued','failed','interrupted','paused','cancelled') AND id NOT IN (SELECT task_id FROM task_sessions WHERE session_id IN (SELECT id FROM project_trash))",
                    (now(), task_id),
                ).rowcount
                == 1
            )

    def checkpoint(self, task_id, state, stage, message="阶段产物已保存"):
        with self.connect() as db:
            db.execute(
                "UPDATE tasks SET state=?,stage=?,updated=? WHERE id=?",
                (encode(state), stage, now(), task_id),
            )
            db.execute(
                "INSERT INTO events(task_id,at,kind,stage,message,detail) VALUES(?,?,?,?,?,?)",
                (task_id, now(), "checkpoint", stage, message, "{}"),
            )

        log.info(
            "任务 %s  %s  已保存  文献 %d 篇  证据 %d 条  正文 %d 节",
            task_id[:8],
            label(stage),
            len(state.get("papers", [])),
            len(state.get("evidence", [])),
            len(state.get("sections", [])),
        )

    def status(self, task_id, status, error=""):
        with self.connect() as db:
            db.execute(
                "UPDATE tasks SET status=?,error=?,updated=? WHERE id=?",
                (status, error, now(), task_id),
            )

        log.info("任务 %s  %s", task_id[:8], label(status))

    def event(self, task_id, kind, stage, message, detail=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO events(task_id,at,kind,stage,message,detail) VALUES(?,?,?,?,?,?)",
                (task_id, now(), kind, stage, message, encode(detail or {})),
            )

        if kind == "tool" and detail:
            log.info(
                "任务 %s  %s  %s  %s",
                task_id[:8],
                label(stage),
                detail.get("tool"),
                label(detail.get("status", "")),
            )
        elif kind in {"stage", "retry", "fallback"}:
            log.info("任务 %s  %s  %s", task_id[:8], label(stage), label(kind))

    def tool_activity(self, task_id):
        """每次调用只算最后的状态，避免把启动和完成当作两次工具调用。"""
        with self.connect() as db:
            rows = db.execute(
                """
                WITH latest AS (
                    SELECT max(id) AS id FROM events
                    WHERE task_id=? AND kind='tool'
                    GROUP BY json_extract(detail,'$.call_id')
                )
                SELECT stage, json_extract(detail,'$.tool') AS tool,
                    json_extract(detail,'$.status') AS status, count(*) AS calls
                FROM events JOIN latest USING(id)
                GROUP BY stage,tool,status ORDER BY min(events.id)
                """,
                (task_id,),
            )
            return [dict(row) for row in rows]

    def task_status(self, task_id):
        """事件流只需要状态，避免每次心跳都解析包括所有全文块的任务快照。"""
        with self.connect() as db:
            row = db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise KeyError(task_id)
        return row["status"]

    def events(self, task_id, after=0):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE task_id=? AND id>? ORDER BY id LIMIT 300",
                (task_id, after),
            ).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]

    def reconcile(self):
        with self.connect() as db:
            # 服务重启后未返回的提问仍保存在草稿输入框中，不自动重发。
            db.execute("DELETE FROM draft_replies WHERE result IS NULL")
            db.execute(
                "UPDATE messages SET status='failed',content='服务中断，未完成此次回复；可以重新提问。' WHERE status='running'"
            )
            rows = db.execute(
                "SELECT id,stage FROM tasks WHERE status IN ('running','queued','cancelling')"
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE tasks SET status='interrupted',error=?,updated=? WHERE id=?",
                    ("服务中断；可从最近检查点恢复", now(), row["id"]),
                )
                db.execute(
                    "INSERT INTO events(task_id,at,kind,stage,message,detail) VALUES(?,?,?,?,?,?)",
                    (
                        row["id"],
                        now(),
                        "interrupted",
                        row["stage"],
                        "启动对账：已解除孤儿任务运行锁",
                        "{}",
                    ),
                )
        return len(rows)
