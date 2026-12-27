"""真实服务在推理耗尽上限时可能只返回空串或残缺的 JSON。"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from litresearch.workbench.agent.nodes.analyse import audit_papers
from litresearch.workbench.agent.nodes.read import extract_batch
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Block, Paper, Request, Settings


@pytest.mark.parametrize("truncated", ["", '{"corre'])
def test_split_audit_only_retries_unfinished_records(monkeypatch, truncated):
    settings = Settings()
    settings.providers["default"].model = "test"
    traces = []
    calls = []

    def emit(*args):
        traces.append(args)

    async def post(self, provider, payload):
        data = json.loads(payload)["data"]
        rows = data["evidence"]
        calls.append([item["id"] for item in rows])
        assert set(data["source_blocks"]) == {row["block_id"] for row in rows}
        if len(rows) > 2:
            return truncated, (25, provider.max_output_tokens)
        return json.dumps(
            {"corrections": [{k: row[k] for k in ("id", "claim", "quote")} for row in rows]}
        ), (25, 30)

    monkeypatch.setattr(ModelClient, "_post", post)
    model = ModelClient(settings, Request(topic="证据复核"), emit)
    ctx = SimpleNamespace(check=lambda: None, emit=emit, model=model, save=lambda *_: None)
    evidence = [
        {
            "paper_id": "p",
            "dimension": "方法",
            "id": f"e{i}",
            "quote": f"引用原文第{i}条可验证的证据",
            "claim": "原文结论",
            "block_id": f"b{i}",
        }
        for i in range(8)
    ]
    for row in evidence[4:]:
        row["dimension"] = "局限"
    state = {
        "papers": [{"id": "p", "title": "复核"}],
        "readings": {
            "p": {"blocks": [{"id": e["block_id"], "text": e["quote"]} for e in evidence]}
        },
        "audited_papers": [],
        "evidence": evidence,
    }
    asyncio.run(audit_papers(state, ctx))
    assert state["evidence"] == evidence
    assert state["audited_papers"] == ["p"]
    assert [len(rows) for rows in calls] == [8, 4, 2, 2, 4, 2, 2]
    assert model.usage["analyse"]["calls"] == len(calls)
    assert sum(t[0] == "audit_batch" for t in traces) == 0
    assert sum(t[0] == "retry" for t in traces) == 3


def test_truncated_extraction_splits_and_verifies_each_half(monkeypatch):
    settings = Settings()
    settings.providers["default"].model = "test"
    calls = []
    paper = Paper(id="a", source="arxiv", title="文献题名")
    blocks = [Block(id=f"b{i}", text=f"该证据在原文第{i}页可以查到。", page=i) for i in range(1, 5)]

    async def post(self, provider, payload):
        rows = json.loads(payload)["data"]["blocks"]
        calls.append(len(rows))
        if len(rows) > 2:
            return '{"fin', (20, provider.max_output_tokens)
        return json.dumps(
            {
                "findings": [
                    {
                        "claim": "可复现",
                        "quote": row["text"],
                        "dimension": "方法",
                        "block_id": row["id"],
                    }
                    for row in rows
                ]
            }
        ), (20, 80)

    monkeypatch.setattr(ModelClient, "_post", post)

    def emit(*args):
        pass

    model = ModelClient(settings, Request(topic="论文抽取"), emit)
    ctx = SimpleNamespace(check=lambda: None, emit=emit, model=model)
    findings, warnings = asyncio.run(extract_batch(paper, blocks, ctx, 4))
    assert not warnings and calls == [4, 4, 2, 2]
    assert [e.id for e in findings] == ["E-a-5", "E-a-6", "E-a-7", "E-a-8"]
    assert [e.page for e in findings] == [1, 2, 3, 4]
