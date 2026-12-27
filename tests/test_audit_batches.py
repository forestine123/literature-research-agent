"""真实服务在推理耗尽上限时可能只返回空串或残缺的 JSON。"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from litresearch.workbench.agent.nodes.analyse import audit_papers
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Request, Settings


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
    assert [len(rows) for rows in calls] == [5, 2, 3, 1, 2, 3, 1, 2]
    assert model.usage["analyse"]["calls"] == len(calls)
    assert sum(t[0] == "audit_batch" for t in traces) == 2
    assert sum(t[0] == "retry" for t in traces) == 3
