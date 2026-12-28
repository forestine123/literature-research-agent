"""启动校验、编辑期对话与学术来源返回结果的年份边界。"""

import asyncio
import json
from datetime import date

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.agent.state import can_supplement, restore_state
from litresearch.workbench.api import create_app
from litresearch.workbench.chat.topic_form import SearchIntent, TopicInput, resolve_changes
from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Paper, Request, Settings
from litresearch.workbench.sources import ScholarSearch, select

YEAR = date.today().year


def test_start_requires_integer_range_but_same_year_and_boundaries_are_valid(tmp_path):
    assert Request(topic="年份默认").year_to == YEAR
    for year in (1900, YEAR):
        assert Request(topic="单年调研", year_from=year, year_to=year).year_to == year
    with TestClient(create_app(tmp_path)) as client:
        for start, end in [
            (1899, YEAR),
            (YEAR, YEAR - 1),
            (YEAR, YEAR + 1),
            (None, YEAR),
            (1900, None),
            ("2020", YEAR),
            (True, YEAR),
            (1900, YEAR - 0.5),
        ]:
            response = client.post(
                "/api/tasks", json={"topic": "无效范围", "year_from": start, "year_to": end}
            )
            assert response.status_code == 422
            assert "年份" in response.json()["detail"]
        assert not client.get("/api/tasks").json() and not client.get("/api/projects").json()


@pytest.mark.parametrize(
    "start,end", [(YEAR + 1, 1900), (None, None), (1999.5, ""), (1899, YEAR + 1)]
)
def test_unfinished_years_do_not_block_chat_or_assistant_repair(tmp_path, monkeypatch, start, end):
    app = create_app(tmp_path)
    settings = Settings()
    settings.providers["default"].model = "test-model"
    app.state.store.save_settings(settings)
    fixed = {"year_from": YEAR - 2, "year_to": YEAR}
    replies = [
        {"action": "clarify", "answer": "想研究哪个领域？"},
        {"action": "edit", "changes": {"topic": "新题目"}},
        {"action": "edit", "changes": fixed},
    ]

    async def post(self, provider, payload):
        assert json.loads(payload)["data"]["current_year"] == YEAR
        return json.dumps(replies.pop(0)), (2, 1)

    monkeypatch.setattr(ModelClient, "_post", post)
    with TestClient(app) as client:
        for question, expected in [
            ("你好", {}),
            ("只改题目", {"topic": "新题目"}),
            ("改成近三年", fixed),
        ]:
            response = client.post(
                "/api/topics/discuss",
                json={"content": question, "topic": "原有题目", "year_from": start, "year_to": end},
            )
            assert response.status_code == 200, response.text
            assert response.json()["changes"] == expected
        assert not replies


def test_one_sided_agent_edits_check_the_result_against_the_other_endpoint():
    draft = TopicInput(content="改年份", year_from=2021, year_to=2023)
    for changes in (
        {"year_to": 2020},
        {"year_from": 2024},
        {"year_from": 1899},
        {"year_to": YEAR + 1},
        {"year_to": 2021.5},
    ):
        with pytest.raises(ValueError):
            resolve_changes(SearchIntent(action="edit", changes=changes), draft)
    assert resolve_changes(SearchIntent(action="edit", changes={"year_to": 2021}), draft) == {
        "year_to": 2021
    }


def test_three_search_sources_send_range_and_filter_bad_dates_before_selection():
    years = [2021, 2022, 2023, 2024, None, "unknown"]

    def handle(req):
        if "arxiv" in req.url.host:
            assert "submittedDate:[202201010000 TO 202312312359]" in req.url.params["search_query"]
            rows = []
            for i, year in enumerate(years):
                published = f"<published>{year}-01-02T03:04:05Z</published>" if year else ""
                rows.append(
                    f"<entry><id>https://arxiv.org/abs/{i}</id><title>Study {i}</title>{published}</entry>"
                )
            return httpx.Response(
                200, text='<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(rows) + "</feed>"
            )
        if "openalex" in req.url.host:
            assert req.url.params["filter"] == "publication_year:2022-2023"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": f"https://openalex.org/W{i}",
                            "title": f"Study {i}",
                            "publication_year": year,
                        }
                        for i, year in enumerate(years)
                    ]
                },
            )
        assert req.url.params["year"] == "2022-2023"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"paperId": f"s{i}", "title": f"Study {i}", "year": year}
                    for i, year in enumerate(years)
                ]
            },
        )

    client = ScholarSearch(Settings(), transport=httpx.MockTransport(handle))
    request = Request(topic="验证年份", year_from=2022, year_to=2023, max_papers=3)
    papers, notes = asyncio.run(client.search(["study"], request))
    assert len(notes) == 3
    assert all(
        note["status"] == "ok" and note["count"] == 2 and note["excluded_by_year"] == 4
        for note in notes
    )
    assert sorted(p.year for p in papers) == [2022] * 3 + [2023] * 3
    # 检索适配器以外的候选也必须再次过滤，去重时不能把过期论文合进合法记录。
    extra = [
        Paper(id=str(i), source="openalex", title=f"Study {i}", year=year)
        for i, year in enumerate([None, 2020, 2024, 2025])
    ]
    selected = select(papers + extra, request, ["study"])
    assert sorted(item.year for item in selected) == [2022, 2023]
    assert all(sorted(item.sources) == sorted(request.sources) for item in selected)


def test_mixed_research_respects_selected_pdf_and_separate_online_limit(
    tmp_path, research_services
):
    with TestClient(create_app(tmp_path)) as client:
        with pymupdf.open() as doc:
            doc.new_page().insert_text(
                (72, 72), "We kept each citation linked to an original passage."
            )
            data = doc.tobytes()
        files = [
            client.post("/api/uploads", files={"file": ("manual.pdf", data)})
            .raise_for_status()
            .json()
            for _ in range(3)
        ]
        ids = [files[2]["id"], files[0]["id"]]
        body = {
            "topic": "证据定位",
            "sources": ["arxiv"],
            "uploads": ids,
            "include_online": True,
            "exclude": ["manual"],
            "year_from": 2024,
            "year_to": 2024,
            "max_papers": 1,
        }
        tid = client.post("/api/tasks", json=body).raise_for_status().json()["id"]
        assert "event: done" in client.get(f"/api/tasks/{tid}/events").text
        task = client.get(f"/api/tasks/{tid}").json()
        assert task["status"] == "completed", task["error"]
        state = task["state"]
        papers = state["papers"]
        assert [p["source"] for p in papers] == ["upload", "upload", "arxiv"]
        assert [p["id"] for p in papers[:2]] == ids and papers[2]["year"] == 2024
        assert task["upload_files"] == [files[2], files[0]]
        assert set(state["readings"]) == {p["id"] for p in papers}
        assert all(state["readings"][i]["level"] == "fulltext" for i in ids)
        assert files[1]["id"] not in state["readings"]
        assert not can_supplement(state, Request(**body))
        remaining = restore_state({"round": 1, "papers": papers[:2]})
        assert can_supplement(remaining, Request(**body))
        # 旧版只传附件的任务，应始终使用本地资料。
        assert not Request(topic="旧版资料", uploads=ids).include_online
