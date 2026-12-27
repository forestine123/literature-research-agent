"""工作台实际编译图、恢复边界、工具及服务集成的回归测试。"""

import asyncio
import json
from copy import deepcopy

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from langgraph.graph import END, START

from litresearch.workbench.agent.graph import NODES, build_graph, validate_stage
from litresearch.workbench.agent.nodes.read import batches, select_blocks
from litresearch.workbench.agent.state import can_supplement, restore_state
from litresearch.workbench.api import create_app
from litresearch.workbench.engine import Engine
from litresearch.workbench.schemas import STAGES, Block, Request, Settings
from litresearch.workbench.store import Store


def test_compiled_topology_matches_workbench_stages():
    graph = build_graph().get_graph()
    assert tuple(NODES) == STAGES
    assert set(graph.nodes) == {START, END, *STAGES}
    assert {(e.source, e.target, e.conditional) for e in graph.edges} == {
        (START, "search", False),
        ("search", "read", False),
        ("read", "analyse", False),
        ("analyse", "outline", False),
        ("outline", "write", False),
        ("write", END, False),
    }


def test_legacy_pending_supplement_is_resumable():
    state = restore_state({"done": ["search", "read", "analyse"], "next_queries": ["old"]})
    assert state["next_queries"] == []
    old = {
        "done": list(STAGES),
        "supplement": True,
        "next_queries": ["new"],
        "sections": [{"title": "旧章"}],
        "frontmatter": {"abstract": "旧摘要"},
        "papers": [{"id": "a"}],
        "audited_papers": ["a"],
        "round": 1,
    }
    state = restore_state(old)
    before = deepcopy(state)
    assert state["next_queries"] == ["new"]
    assert state == before == restore_state(state)
    assert state["done"] == [] and state["audited_papers"] == ["a"]
    assert state["previous_drafts"] == [old["sections"]]
    assert not state["sections"] and not state["frontmatter"]
    assert "supplement" not in state


@pytest.mark.parametrize(
    "options,expected",
    [
        ({}, True),
        ({"uploads": ["a"]}, False),
        ({"max_rounds": 1}, False),
        ({"max_papers": 1}, False),
    ],
)
def test_shared_supplement_budget(options, expected):
    state = restore_state({"round": 1, "papers": [{"id": "p"}]})
    request = Request.model_validate({"topic": "补检索条件", "mode": "live", **options})
    assert can_supplement(state, request) is expected


@pytest.mark.parametrize("stage", STAGES)
def test_missing_outputs_block_next_stage(stage):
    state = restore_state({"papers": [{"id": "paper"}], "outline": {"sections": []}})
    with pytest.raises(ValueError):
        validate_stage(stage, state)


def test_out_of_order_checkpoint_cannot_launch_next_stage(tmp_path, research_services):
    store = Store(tmp_path)
    tid = store.create(Request(topic="跳过阅读"))
    store.checkpoint(tid, {"done": ["search", "analyse"]}, "analyse")
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "failed" and "顺序异常" in task["error"]
    assert not any(e["kind"] == "stage" for e in store.events(tid))


def test_long_paper_uses_hit_order_and_skips_reference_tail():
    blocks = [Block(id=f"p{i}", text="x" * 10) for i in range(14)]
    blocks[5].text = "x" * 15
    blocks[6].text = "x" * 5
    selected = select_blocks(blocks, ["p9", "missing", "p9", "p5", "p4", "p6"], limit=95)
    assert [b.id for b in selected] == [f"p{i}" for i in (0, 1, 2, 3, 4, 5, 6, 7, 9)]
    assert sum(len(b.text) for b in selected) == 90
    blocks = [Block(id=str(i), text="x" * 5000) for i in range(5)]
    assert [len(batch) for batch in batches(blocks)] == [2, 2, 1]


def test_live_pipeline_with_mock_services_and_local_index(tmp_path, research_services):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        store = app.state.store
        response = client.post("/api/tasks", json={"topic": "证据定位"})
        tid = response.json()["id"]
        events = client.get(f"/api/tasks/{tid}/events")
        assert "event: done" in events.text
        task = client.get(f"/api/tasks/{tid}").json()
        assert task["status"] == "completed", task["error"]
        state = task["state"]
        assert state["usage"]["search"]["calls"] == 1 and state["vector_mode"] == "lexical_hash"
        assert store.settings().embedding_provider == ""
        results = client.get(f"/api/tasks/{tid}/evidence/search", params={"q": "证据定位"})
        assert results.status_code == 200 and results.json()[0]["block_id"] == "p1-b1"
        assert [e["stage"] for e in store.events(tid) if e["kind"] == "stage"] == list(STAGES)
        folder = tmp_path / "tasks" / tid
        assert json.loads((folder / "report.json").read_text(encoding="utf-8")) == state
        assert (folder / "report.md").read_text(encoding="utf-8") == state["report"]
        for fmt in ("md", "json", "html", "pdf"):
            export = client.get(f"/api/tasks/{tid}/export/{fmt}")
            assert export.status_code == 200 and export.content


def test_cancel_mid_read_and_resume_only_unfinished_papers(tmp_path, research_services):
    class StopAfterOne(Engine):
        def save(self, stage, message, state):
            super().save(stage, message, state)
            if stage == "read" and len(state["readings"]) == 1:
                self.cancel.set()

    store = Store(tmp_path)
    tid = store.create(Request(topic="按篇恢复"))
    assert store.claim(tid)
    asyncio.run(StopAfterOne(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "cancelled"
    assert len(task["state"]["evidence"]) == 1
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "completed", task["error"]
    calls = [
        e["detail"]["input"]["paper_id"]
        for e in store.events(tid)
        if e["kind"] == "tool"
        and e["detail"]["status"] == "completed"
        and e["detail"]["tool"] == "文献片段索引"
    ]
    assert len(set(calls)) == len(calls) == len(task["state"]["evidence"]) == 3


def test_latest_usage_survives_crash_before_checkpoint(tmp_path):
    store = Store(tmp_path)
    tid = store.create(Request(topic="用量恢复", mode="live"))
    store.checkpoint(tid, {"usage": {"read": {"calls": 1}}}, "read")
    for n in (2, 3):
        store.event(tid, "usage", "read", "已计费", {"read": {"calls": n}})
    store.event(tid, "retry", "read", "继续")
    engine = Engine(store, tid)
    assert engine.model.usage == {"read": {"calls": 3}}
    engine.save("read", "恢复", engine.state)
    assert store.get(tid)["state"]["usage"] == engine.model.usage


def test_supplement_query_survives_failed_search(tmp_path):
    class Search:
        async def search(self, queries, request):
            assert queries == ["gap"]
            raise ValueError("检索源暂不可用")

    store = Store(tmp_path)
    tid = store.create(Request(topic="补检索失败", mode="live"))
    state = restore_state({"round": 1, "plan": {"queries": ["original"]}})
    state["next_queries"] = ["gap"]
    store.checkpoint(tid, state, "search")
    assert store.claim(tid)
    asyncio.run(Engine(store, tid, search=Search()).run())
    task = store.get(tid)
    assert task["status"] == "failed" and task["error"] == "检索源暂不可用"
    assert task["state"]["next_queries"] == ["gap"] and task["state"]["round"] == 1


def test_uploaded_pdf_uses_real_parser_and_metered_mock_model(tmp_path):
    """仅替换模型 HTTP 响应。真实解析合成 PDF，测试审查、重试、用量和禁止外搜。"""
    upload_id = "a" * 32
    material = "Our method retains the original passage for each citation."
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), material)
        doc.save(uploads / f"{upload_id}.pdf")
    (uploads / f"{upload_id}.json").write_text('{"name":"示例论文.pdf"}', encoding="utf-8")
    calls = []
    eid = f"E-{upload_id}-1"
    claim = {"text": "实验材料保留了每条引用的原文。", "evidence_ids": [eid]}

    def provider(req):
        payload = json.loads(json.loads(req.content)["messages"][-1]["content"])
        schema = payload["schema"]["title"]
        calls.append(schema)
        data = payload["data"]
        if schema == "Plan":
            result = {"queries": ["citation tracing"], "subtopics": ["证据"]}
        elif schema == "Extraction":
            assert data["level"] == "fulltext" and data["blocks"][0]["page"] == 1
            result = {
                "findings": [
                    {
                        "dimension": "方法",
                        "claim": claim["text"],
                        "quote": material,
                        "block_id": data["blocks"][0]["id"],
                    }
                ]
            }
        elif schema == "EvidenceAudit":
            result = {"corrections": [{"id": eid, "claim": claim["text"], "quote": material}]}
        elif schema == "Analysis":
            result = {"claims": [claim], "gaps": ["无对照组"], "followup_queries": ["control"]}
        elif schema == "Outline":
            retry = calls.count("Outline") > 1
            if retry:
                assert "不存在的证据" in payload["correction"]
            result = {
                "sections": [{"title": "方法", "evidence_ids": [eid if retry else "unknown"]}]
            }
        elif schema == "Section":
            result = {"paragraphs": [claim]}
        elif schema == "Review":
            result = {"approved": True}
        elif schema == "FrontMatter":
            result = {
                "abstract": claim,
                "keywords": ["原文", "定位", "证据"],
                "introduction": [claim],
                "conclusion": [claim],
            }
        else:
            raise AssertionError(schema)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(result)}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    store = Store(tmp_path)
    config = Settings()
    config.providers["default"].model = "mock"
    store.save_settings(config)
    tid = store.create(
        Request(topic="文献证据定位", uploads=[upload_id], mode="live", fulltext_required=True)
    )
    assert store.claim(tid)
    engine = Engine(store, tid)
    engine.model.transport = httpx.MockTransport(provider)
    asyncio.run(engine.run())
    task = store.get(tid)
    assert task["status"] == "completed", task["error"]
    state = task["state"]
    assert state["round"] == 1 and not state["next_queries"]
    assert state["evidence"][0]["page"] == 1 and state["evidence"][0]["quote"] == material
    assert state["sections"][0]["model_reviewed"] and eid in state["report"]
    assert calls.count("Outline") == 2 and calls.count("Plan") == 1
    assert state["usage"]["outline"]["calls"] == 2
    assert sum(
        item["input_tokens"] + item["output_tokens"] for item in state["usage"].values()
    ) == 7 * len(calls)
    assert [
        e["detail"]["tool"]
        for e in store.events(tid)
        if e["kind"] == "tool" and e["detail"]["status"] == "completed"
    ] == ["论文获取与 PDF 解析", "文献片段索引"]


def test_shared_compiled_graph_does_not_mix_tasks(tmp_path, research_services):
    store = Store(tmp_path)
    ids = [store.create(Request(topic=f"并行任务{i}", max_papers=i)) for i in (1, 2)]
    for tid in ids:
        assert store.claim(tid)

    async def run_both():
        await asyncio.gather(*(Engine(store, tid).run() for tid in ids))

    asyncio.run(run_both())
    for i, tid in enumerate(ids, 1):
        task = store.get(tid)
        assert task["status"] == "completed", task["error"]
        assert len(task["state"]["evidence"]) == i
        assert task["state"]["report"].startswith(f"# 并行任务{i}")


def test_fixed_uploads_keep_same_named_papers_despite_online_filters(tmp_path):
    from litresearch.workbench.agent.nodes.search import search

    ids = ["a" * 32, "b" * 32]
    store = Store(tmp_path)
    directory = tmp_path / "uploads"
    directory.mkdir(exist_ok=True)
    for file_id in ids:
        (directory / f"{file_id}.json").write_text('{"name":"论文.pdf"}', encoding="utf-8")
    task_id = store.create(Request(topic="指定材料", uploads=ids, exclude=["论文"], max_papers=1))
    engine = Engine(store, task_id)
    state = restore_state({"plan": {"queries": ["检索"]}})
    asyncio.run(search(state, engine))
    assert [p["id"] for p in state["papers"]] == ids
    assert not state["diagnostics"]
