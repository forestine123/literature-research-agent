"""检索与附件共用 15 篇上限。外部检索和模型用专用测试响应，真实执行整个调研图。"""

import asyncio
import json
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from litresearch.workbench.agent.nodes.analyse import synthesize
from litresearch.workbench.agent.nodes.material import EVIDENCE_CHARS, evidence_window
from litresearch.workbench.agent.nodes.outline import outline
from litresearch.workbench.agent.nodes.write import write
from litresearch.workbench.agent.state import restore_state
from litresearch.workbench.api import create_app
from litresearch.workbench.chat.topic_form import SearchIntent, TopicInput, resolve_changes
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import (
    STAGES,
    Analysis,
    FrontMatter,
    Outline,
    Paper,
    Request,
    Review,
    Section,
    current_year,
)
from litresearch.workbench.sources import ScholarSearch


def uploads(count):
    return [{"id": f"{index:032x}", "name": f"资料{index}.pdf"} for index in range(count)]


@pytest.mark.parametrize("value", [0, -1, 1.5, 16, True, "15", None])
def test_partial_count_does_not_block_conversation_or_unrelated_edits(value):
    draft = TopicInput(content="对话", topic="证据定位", form={"max_papers": value})
    assert resolve_changes(SearchIntent(action="chat", answer="可以继续讨论。"), draft) == {}
    for correction in (
        {"year_from": 2020},
        {"focus": "比较方法"},
        {"sources": ["openalex"]},
        {"max_papers": 15},
    ):
        assert resolve_changes(SearchIntent(action="edit", changes=correction), draft) == correction
    with pytest.raises(ValidationError):
        Request(topic=draft.topic, max_papers=value)
    if value is not None:
        with pytest.raises(ValidationError):
            SearchIntent(action="edit", changes={"max_papers": value})


def test_agent_repairs_invalid_count_via_chat(tmp_path, monkeypatch, research_services):
    async def reply(self, provider, payload):
        data = json.loads(payload)["data"]
        assert data["form"]["max_papers"] is None
        assert data["current_year"] == current_year()
        return json.dumps(
            {"action": "edit", "answer": "已填好。", "changes": {"max_papers": 13}}
        ), (10, 12)

    monkeypatch.setattr(ModelClient, "_post", reply)
    files = uploads(15)
    with TestClient(create_app(tmp_path)) as client:
        result = client.post(
            "/api/topics/discuss",
            json={
                "content": "保留当前两份文件，帮我配满15篇",
                "topic": "证据定位",
                "year_from": None,
                "form": {
                    "max_papers": None,
                    "sources": ["arxiv"],
                    "uploads": files,
                    "selected_upload_ids": [row["id"] for row in files[:2]],
                },
            },
        )
        assert result.status_code == 200, result.text
        assert result.json()["changes"] == {"max_papers": 13}


def test_agent_checks_new_combination_without_discarding_selected_files():
    files = uploads(15)
    ids = [row["id"] for row in files]
    draft = TopicInput(
        content="调整篇数",
        topic="证据定位",
        form={
            "sources": ["arxiv"],
            "uploads": files,
            "selected_upload_ids": ids[:2],
            "max_papers": 13,
        },
    )
    for changes in ({"max_papers": 14}, {"upload_ids": ids[:3]}):
        with pytest.raises(ValueError, match="15"):
            resolve_changes(SearchIntent(action="edit", changes=changes), draft)
    for changes in ({"max_papers": 15, "upload_ids": []}, {"upload_ids": ids, "sources": []}):
        assert resolve_changes(SearchIntent(action="edit", changes=changes), draft) == changes
    with pytest.raises(ValidationError):
        TopicInput(content="上传", form={"uploads": uploads(16)})


@pytest.mark.parametrize(
    "body",
    [
        {"max_papers": 16},
        {"max_papers": 15, "include_online": True, "uploads": ["a" * 32]},
        {"sources": [], "uploads": [row["id"] for row in uploads(16)]},
    ],
)
def test_excess_rejected_before_creating_task(tmp_path, body):
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/tasks", json={"topic": "证据定位", **body})
        assert response.status_code == 422, response.text
        assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("local_count", [0, 2, 15])
def test_fifteen_papers_complete_real_graph(tmp_path, monkeypatch, research_services, local_count):
    searches = []

    async def search(self, queries, request):
        searches.append(request.max_papers)
        papers = [
            Paper(
                id=f"{i:016x}",
                title=f"Study of evidence {i}",
                pdf_url=f"https://example.org/Study of evidence {i}",
                source="arxiv",
                year=2024,
                abstract=f"材料{i}通过保留论文原文来研究证据定位。",
            )
            for i in range(1, 22)
        ]
        return papers, [
            {"source": "arxiv", "query": queries[0], "status": "ok", "count": len(papers)}
        ]

    monkeypatch.setattr(ScholarSearch, "search", search)
    with TestClient(create_app(tmp_path)) as client:
        ids = []
        for i in range(local_count):
            with pymupdf.open() as doc:
                doc.new_page().insert_text(
                    (30, 45), f"Material {i} verifies the origin of research evidence."
                )
                upload = client.post(
                    "/api/uploads", files={"file": (f"Evidence-{i}.pdf", doc.tobytes())}
                )
            assert upload.status_code == 200, upload.text
            ids.append(upload.json()["id"])
        online = 15 - local_count
        params = {
            "topic": "证据定位",
            "uploads": ids,
            "include_online": bool(online),
            "sources": ["arxiv"] if online else [],
        }
        if online:
            params["max_papers"] = online
        response = client.post("/api/tasks", json=params)
        assert response.status_code == 201, response.text
        path = "/api/tasks/" + response.json()["id"]
        assert "event: done" in client.get(path + "/events").text
        task = client.get(path).json()
        assert task["status"] == "completed", task["error"]
        state = task["state"]
        assert state["done"] == list(STAGES)
        assert len(state["papers"]) == 15
        assert [p["id"] for p in state["papers"][:local_count]] == ids
        assert len(state["readings"]) == len(state["audited_papers"]) == 15
        assert len({e["paper_id"] for e in state["evidence"]}) == 15
        assert all(state["readings"][pid]["level"] == "fulltext" for pid in ids)
        assert searches == ([online] if online else [])
        assert state["report"] and client.get(path + "/export/md").status_code == 200


def large_state():
    papers = [
        Paper(
            id=str(i), title=f"论文{i}", source="arxiv", year=2024, abstract="长摘要" * 1000
        ).model_dump()
        for i in range(15)
    ]
    evidence = [
        {
            "id": f"E-{p['id']}-{i}",
            "paper_id": p["id"],
            "block_id": f"b{i}",
            "dimension": str(i // 4),
            "quote": f"条件{i}" + "原文" * 650,
            "claim": "未经截断的完整结论",
        }
        for p in papers
        for i in range(20)
    ]
    return restore_state({"papers": papers, "evidence": evidence, "plan": {"subtopics": ["方法"]}})


def test_large_evidence_window_is_balanced_and_preserves_legacy_bindings():
    state = large_state()
    all_records = state["evidence"]
    selected = evidence_window(state)
    assert 15 <= len(selected) < 300
    assert len(json.dumps(selected, ensure_ascii=False)) <= EVIDENCE_CHARS
    assert {e["paper_id"] for e in selected} == {p["id"] for p in state["papers"]}
    assert {e["dimension"] for e in selected} >= {"0", "1"}
    assert selected == evidence_window(state)
    assert len(state["warnings"]) == 1
    assert all(e in all_records for e in selected)
    # 旧大纲已经绑定的证据超过新窗口时，不能丢掉任意一条或截取引文。
    bound = {e["id"] for e in all_records[-60:]}
    assert {e["id"] for e in evidence_window(state, bound)} == bound
    assert len(state["evidence"]) == 300


def test_large_corpus_validates_visible_ids_and_resumes_old_sections():
    state = large_state()
    # 在未压缩的旧检查点中，末篇的最后一条证据已被分析引用。
    old = state["evidence"][-1]
    old_id = old["id"]
    old_claim = {"text": "旧版引用", "evidence_ids": [old_id]}
    hidden = state["evidence"][-2]["id"]
    calls = []

    class RecordingModel:
        async def json(self, stage, instruction, data, schema, validator=None):
            calls.append(schema)
            visible = data["evidence"]
            assert len(json.dumps(visible, ensure_ascii=False)) <= EVIDENCE_CHARS
            assert hidden not in {e["id"] for e in visible}
            if schema is Analysis:
                assert old not in visible
                assert all("abstract" not in p for p in data.get("papers", []))
                with pytest.raises(ValueError, match="未知证据"):
                    validator(Analysis(claims=[old_claim]))
                return Analysis(claims=[{"text": "新结论", "evidence_ids": [visible[0]["id"]]}])
            assert old in visible
            if schema is Outline:
                with pytest.raises(ValueError, match="不存在的证据"):
                    validator(Outline(sections=[{"title": "越界", "evidence_ids": [hidden]}]))
                return Outline(sections=[{"title": "方法", "evidence_ids": [old_id]}])
            if schema is Section:
                assert visible == [old]
                return Section(paragraphs=[old_claim])
            if schema is FrontMatter:
                return FrontMatter(
                    abstract=old_claim,
                    keywords=["原文", "引用", "兼容"],
                    introduction=[old_claim],
                    conclusion=[old_claim],
                )
            assert schema is Review
            return Review(approved=True)

    context = SimpleNamespace(
        model=RecordingModel(),
        tools=SimpleNamespace(verify_fulltexts=lambda _: None),
        request=Request(topic="证据定位", max_papers=15),
        check=lambda: None,
        save=lambda *args: None,
        emit=lambda *args: None,
    )
    asyncio.run(synthesize(state, context))
    state["analysis"] = {"claims": [old_claim]}
    asyncio.run(outline(state, context))
    asyncio.run(write(state, context))
    assert calls == [Analysis, Outline, Section, Review, FrontMatter, Review]
    assert state["sections"][0]["paragraphs"] == [old_claim]
    assert f"[{old_id}]" in state["report"] and f"[{hidden}]" in state["report"]
    assert len(state["evidence"]) == 300
