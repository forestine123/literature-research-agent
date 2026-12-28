"""从已完成的工作台任务只读生成源码讲解页，核对正文证据。"""

import argparse
import inspect
import json
import os
import sqlite3
from pathlib import Path

from litresearch.workbench.agent import evidence, graph, report, state, tools
from litresearch.workbench.agent.nodes.material import evidence_window
from litresearch.workbench.chat.context import discussion_target, numbered_evidence
from litresearch.workbench.chat.graph import (
    ChatState,
    build_chat_graph,
    find_material,
    ground,
    lookup,
    paper_digest,
    prepare,
    respond,
    response_mode,
    validate_answer,
)
from litresearch.workbench.chat.memory import prepare_memory
from litresearch.workbench.chat.retrieval import retrieve
from litresearch.workbench.chat.topic_form import resolve_changes
from litresearch.workbench.chat.topic_goal import (
    direct_choice,
    selection_context,
    write_permissions,
)
from litresearch.workbench.chat.topic_sources import collect_sources
from litresearch.workbench.chat.topics import (
    TopicState,
    apply_changes,
    build_topic_graph,
    find_web,
    next_step,
    plan_query,
    propose,
)
from litresearch.workbench.conversation import reply
from litresearch.workbench.discussions import discussion_router
from litresearch.workbench.engine import Engine
from litresearch.workbench.manuscript import publication_state
from litresearch.workbench.model import ModelClient
from litresearch.workbench.projects import projects_router
from litresearch.workbench.reading import parse_pdf, stream_pdf
from litresearch.workbench.schemas import STAGES
from litresearch.workbench.sources import ScholarSearch, select
from litresearch.workbench.store import Store
from litresearch.workbench.streaming import LiveAnswer, SourcePreview, read_completion

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs" / "agent-walkthrough"


def source(item) -> dict:
    """附上实际代码、相对路径与起始行，方便在编辑器里定位。"""
    item = inspect.unwrap(item)
    lines, number = inspect.getsourcelines(item)
    path = (
        Path(inspect.getfile(item))
        .resolve()
        .relative_to(ROOT / "src" / "litresearch" / "workbench")
    )
    return {"code": "".join(lines), "line": number, "path": path.as_posix()}


def examples() -> dict:
    nodes = graph.NODES
    groups = {
        "graph": [
            graph.build_graph,
            graph.stage_node,
            state.GraphState,
            Engine.run,
            graph.validate_stage,
            state.restore_state,
        ],
        "planning": [
            build_topic_graph,
            TopicState,
            next_step,
            plan_query,
            find_web,
            propose,
            apply_changes,
            resolve_changes,
            selection_context,
            write_permissions,
            direct_choice,
            collect_sources,
            projects_router,
            Store.create,
        ],
        "conversation": [
            build_chat_graph,
            ChatState,
            prepare,
            find_material,
            response_mode,
            respond,
            lookup,
            ground,
            validate_answer,
            paper_digest,
            SourcePreview,
            discussion_target,
            numbered_evidence,
            retrieve,
            reply,
            prepare_memory,
            discussion_router,
            LiveAnswer,
            read_completion,
        ],
        "search": [nodes["search"], state.can_supplement, ScholarSearch.search, select],
        "read": [
            nodes["read"],
            stream_pdf,
            parse_pdf,
            evidence.verified_findings,
            evidence.original_quote,
        ],
        "analyse": [
            nodes["analyse"],
            evidence.balanced_evidence,
            evidence.audit_material,
            evidence_window,
        ],
        "outline": [nodes["outline"]],
        "write": [nodes["write"], evidence.validate_claims, report.render_report],
        "tools": [tools.ResearchTools, ModelClient.json, Store.checkpoint],
    }
    for name, node in nodes.items():
        module = inspect.getmodule(node)
        groups[name].extend(
            f
            for f in vars(module).values()
            if inspect.isfunction(f) and f.__module__ == module.__name__ and f != node
        )
    return {
        key: {item.__qualname__: source(item) for item in items} for key, items in groups.items()
    }


def load_run(task_id: str | None) -> tuple:
    root = Path(os.environ.get("LITRESEARCH_DATA", ROOT / "data"))
    database = (root / "workbench.sqlite3").resolve()
    if not database.is_file():
        raise SystemExit("请先在工作台完成一次调研。")
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute(
            """
            SELECT id,state,topic FROM tasks t
            WHERE status='completed' AND json_extract(request,'$.mode')='live'
            AND NOT EXISTS (
              SELECT 1 FROM task_sessions ts
              JOIN project_trash pt ON pt.id=ts.session_id WHERE ts.task_id=t.id
            )
            AND (? IS NULL OR t.id=?)
            ORDER BY (SELECT count(DISTINCT stage) FROM events e
                      WHERE e.task_id=t.id AND e.kind='stage') DESC, created DESC LIMIT 1
        """,
            (task_id, task_id),
        ).fetchone()
        if not row:
            raise SystemExit("未找到已完成的调研，请检查任务编号或数据目录。")
        tid, raw, topic = row
        events = [
            dict(stage=stage, message=message, kind=kind, at=at)
            for stage, message, kind, at in db.execute(
                "SELECT stage,message,kind,at FROM events WHERE task_id=? ORDER BY id", (tid,)
            )
        ]
    return tid, publication_state(json.loads(raw), topic), events


def walkthrough(task_id: str | None) -> None:
    tid, result, events = load_run(task_id)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print("读取已完成的调研", tid)
    for name in STAGES:
        print(f"  {name:<8} {source(graph.NODES[name])['path']}")

    claim = result["sections"][0]["paragraphs"][0]
    item = next(e for e in result["evidence"] if e["id"] == claim["evidence_ids"][0])
    blocks = result["readings"][item["paper_id"]]["blocks"]
    block = next(b for b in blocks if b["id"] == item["block_id"])
    if (
        not item["quote"].strip()
        or item["quote"] not in block["text"]
        or item.get("page") != block.get("page")
    ):
        raise RuntimeError("首段证据无法回查")
    print(f"首段 → {item['id']} → {item['paper_id']} / {block['id']} → 原文核对通过")
    print(
        f"共 {len(result['papers'])} 篇文献，{len(result['evidence'])} 条证据，"
        f"{len(result['sections'])} 节正文，{sum(m['calls'] for m in result['usage'].values())} 次模型请求。"
    )

    compiled = graph.build_graph().get_graph()
    # 讲解页只展示需要的产物和首条证据的原文块，不打包全文、配置或调用载荷。
    snapshot = {
        k: result.get(k)
        for k in (
            "done",
            "round",
            "next_queries",
            "plan",
            "diagnostics",
            "vector_mode",
            "evidence",
            "analysis",
            "audited_papers",
            "outline",
            "sections",
            "usage",
            "report",
        )
    }
    snapshot["papers"] = [
        {k: p.get(k) for k in ("id", "title", "source", "year", "doi", "url")}
        for p in result["papers"]
    ]
    snapshot["readings"] = {
        pid: {
            "level": r.get("level"),
            "pages": r.get("pages"),
            "block_count": len(r.get("blocks", [])),
            "analysed_blocks": r.get("analysed_blocks", []),
        }
        for pid, r in result["readings"].items()
    }
    data = {
        "stages": STAGES,
        "sequence": [e["stage"] for e in events if e["kind"] == "stage"],
        "sources": examples(),
        "routes": {
            key: [
                {"from": e.source, "to": e.target, "conditional": e.conditional}
                for e in compiled_graph.edges
            ]
            for key, compiled_graph in (
                ("graph", compiled),
                ("planning", build_topic_graph().get_graph()),
                ("conversation", build_chat_graph().get_graph()),
            )
        },
        "state": snapshot,
        "events": events,
        "edges": [[e.source, e.target] for e in compiled.edges],
        "proof": {
            "number": result["evidence"].index(item) + 1,
            "claim": claim,
            "evidence": item,
            "block": block,
        },
    }
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    page = OUTPUT / "index.html"
    page.write_text(template.replace("RUN_DATA_PLACEHOLDER", payload), encoding="utf-8")
    (OUTPUT / "graph.mmd").write_text(compiled.draw_mermaid(), encoding="utf-8")
    print("讲解页", page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mermaid", action="store_true", help="仅输出实际编译图的 Mermaid 源码")
    parser.add_argument("--task", help="指定已完成的调研 ID，默认优先选择有完整阶段记录的最新任务")
    args = parser.parse_args()
    if args.mermaid:
        print(graph.build_graph().get_graph().draw_mermaid())
    else:
        walkthrough(args.task)
