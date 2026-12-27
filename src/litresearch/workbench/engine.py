"""工作台任务入口。每个 Engine 只管理一个任务，为共用的 LangGraph 提供上下文。"""

import asyncio
import json
from uuid import uuid4

from .agent.evidence import (
    audit_material,
    balanced_evidence,
    canonical,
    original_quote,
    validate_claims,
    validate_review,
    verified_findings,
)
from .agent.graph import build_graph
from .agent.nodes.write import write_frontmatter
from .agent.report import render_report, safe
from .agent.state import GraphState, restore_state
from .agent.tools import ResearchTools
from .manuscript import publication_state
from .model import ModelClient, ModelError
from .reading import FulltextPause
from .schemas import STAGES, Request
from .store import Store

# 兼容原有测试和脚本的导入路径。新代码直接从 agent 子模块导入。
__all__ = [
    "Engine",
    "GraphState",
    "Interrupted",
    "audit_material",
    "balanced_evidence",
    "canonical",
    "original_quote",
    "render_report",
    "safe",
    "validate_claims",
    "validate_review",
    "verified_findings",
]


class Interrupted(RuntimeError):
    pass


class Engine:
    def __init__(self, store: Store, task_id: str, cancel=None, model=None, search=None):
        self.store, self.task_id = store, task_id
        self.cancel = cancel or asyncio.Event()
        task = store.get(task_id)
        self.stage = task["stage"]
        self.request = Request.model_validate(task["request"])
        self.state = restore_state(task["state"])
        if "screenings" not in task["state"] and self.stage == "read":
            self.state["screenings"] = store.previous_screenings(task_id)
        if self.stage == "write" and self.state["sections"] and not self.state.get("frontmatter"):
            self.state["frontmatter_issues"] = store.last_frontmatter_issues(task_id)
        self.usage = store.latest_usage(task_id) or self.state["usage"]
        self.state["usage"] = self.usage
        self.settings = store.settings()
        self.folder = store.root / "tasks" / task_id
        self.folder.mkdir(parents=True, exist_ok=True)
        self.model = model or ModelClient(
            self.settings, self.request, self.emit, self.usage, audit=self.audit
        )
        self.tools = ResearchTools(
            store.root, task_id, self.request, self.settings, lambda *args: self.emit(*args), search
        )

    def audit(self, stage, value):
        folder = self.folder / "model_calls"
        folder.mkdir(exist_ok=True)
        (folder / f"{stage}-{uuid4().hex}.json").write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def emit(self, kind, stage, message, detail=None):
        self.store.event(self.task_id, kind, stage, message, detail)

    def check(self) -> None:
        if self.cancel.is_set():
            raise Interrupted("用户已停止；可以从最近检查点继续")

    def save(self, stage: str, message: str, state: GraphState) -> None:
        # 模型持有活动计量表，检查点只存当时的快照。
        state["usage"] = {name: meter.copy() for name, meter in self.usage.items()}
        self.stage, self.state = stage, state
        self.store.checkpoint(self.task_id, state, stage, message)

    async def run(self) -> None:
        try:
            if "read" in self.state["done"]:
                await asyncio.to_thread(self.tools.verify_fulltexts, self.state)
            self.state = await build_graph().ainvoke(
                self.state,
                config={"recursion_limit": len(STAGES) + 2},
                context=self,
            )
            self.check()
            if self.state["done"] != list(STAGES) or not self.state.get("report"):
                raise ValueError("调研阶段或报告不完整，已保留检查点")
            await asyncio.to_thread(self.tools.verify_fulltexts, self.state)
            self.check()
            # 将最终 done、用量和报告一起归档。写文件失败时恢复，无需重跑已完成的模型调用。
            archive = publication_state(self.state, self.request.topic)
            (self.folder / "report.md").write_text(archive["report"], encoding="utf-8")
            (self.folder / "report.json").write_text(
                json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self.store.status(self.task_id, "completed")
            self.emit("completed", "write", "报告已生成；语义支持仍需人工核验")
        except FulltextPause as exc:
            self._stop("paused", str(exc), "已保存阅读进度")
        except Interrupted as exc:
            self._stop("cancelled", str(exc), "已保存停止现场")
        except Exception as exc:
            # 不记录 HTTP 请求/响应及密钥。已知业务错误才呈现具体信息。
            error = (
                str(exc)
                if isinstance(exc, (ValueError, ModelError))
                else f"{type(exc).__name__}：阶段执行失败，现场已保留"
            )
            self._stop("failed", error, "已保存失败现场")

    def _stop(self, status: str, error: str, message: str) -> None:
        self.save(self.stage, message, self.state)
        self.store.status(self.task_id, status, error)
        self.emit(status, self.stage, error)

    # 保留外部脚本使用的两个独立调用入口。
    async def tool(self, name, stage, inputs, operation, summarize):
        return await self.tools.call(name, stage, inputs, operation, summarize)

    async def write_frontmatter(self):
        await write_frontmatter(self.state, self)
