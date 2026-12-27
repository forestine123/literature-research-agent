import pytest
from pydantic import ValidationError

from litresearch.models import (
    Document,
    Finding,
    PaperRecord,
    ResearchRequest,
    SearchPlan,
    TextBlock,
)
from litresearch.reporting import render_markdown
from litresearch.workflow import run_research


class StubLiterature:
    def __init__(self) -> None:
        samples = [
            ("逐篇记录示例", "逐篇记录研究问题，再进行主题归类。", "本例未测试自动检索。"),
            ("证据定位示例", "为分析内容保留原文片段和段落编号。", "片段存在不能证明结论正确。"),
            ("条件比较示例", "先检查实验条件，再判断结果是否可以比较。", "本例没有真实实验数据。"),
        ]
        self.papers: list[PaperRecord] = []
        self.documents: dict[str, Document] = {}
        for index, (title, method, limitation) in enumerate(samples, 1):
            paper_id = f"stub-{index}"
            self.papers.append(
                PaperRecord(
                    paper_id=paper_id,
                    title=f"合成材料：{title}",
                    source="local-synthetic",
                    content_level="abstract",
                )
            )
            self.documents[paper_id] = Document(
                paper_id=paper_id,
                blocks=[
                    TextBlock(block_id="method", text=method),
                    TextBlock(block_id="limitation", text=limitation),
                ],
            )

    def search(self, query: str, limit: int) -> list[PaperRecord]:
        # 固定返回用于验证编排，不能用于评价检索相关性。
        return self.papers[:limit]

    def read(self, paper: PaperRecord) -> Document:
        return self.documents[paper.paper_id]


class StubModel:
    def plan(self, request: ResearchRequest) -> SearchPlan:
        return SearchPlan(queries=[request.topic, f"{request.topic} 方法", f"{request.topic} 局限"])

    def extract(self, paper: PaperRecord, document: Document) -> list[Finding]:
        names = {"method": "方法", "limitation": "局限"}
        return [
            Finding(
                paper_id=paper.paper_id,
                dimension=names.get(block.block_id, "内容"),
                claim=block.text,
                block_id=block.block_id,
                quote=block.text,
            )
            for block in document.blocks
        ]


def run(tools=None, model=None, **kwargs):
    return run_research(
        ResearchRequest(topic="测试", **kwargs),
        model or StubModel(),
        tools or StubLiterature(),
    )


def test_pipeline_keeps_source_and_verification_boundary():
    report = run()
    assert len(report.papers) == 3
    assert len(report.findings) == 6
    assert report.search_rounds == 1
    assert report.events[-1] == "verify:completed"
    assert report.semantic_verification == "not_performed"
    assert "未进行语义支持性核验" in render_markdown(report)


def test_empty_search_stops_at_budget():
    class Empty(StubLiterature):
        def search(self, query, limit):
            return []

    report = run(Empty(), max_search_rounds=2)
    assert report.search_rounds == 2
    assert report.papers == []
    assert any("结果不足" in warning for warning in report.warnings)


def test_timeout_uses_next_query_without_infinite_retry():
    class Flaky(StubLiterature):
        calls = 0

        def search(self, query, limit):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError()
            return super().search(query, limit)

    report = run(Flaky())
    assert report.search_rounds == 2
    assert len(report.papers) == 3
    assert any("TimeoutError" in warning for warning in report.warnings)


def test_doi_variants_do_not_fill_multiple_slots():
    class Duplicated(StubLiterature):
        def search(self, query, limit):
            original = self.papers[0].model_copy(update={"doi": "10.1234/demo"})
            duplicate = original.model_copy(
                update={"paper_id": "copy", "doi": "https://doi.org/10.1234/DEMO"}
            )
            return [original, duplicate]

    report = run(Duplicated(), max_papers=2)
    assert len(report.papers) == 1
    assert report.search_rounds == 3


def test_fabricated_quotes_are_excluded():
    class Fabricating(StubModel):
        def extract(self, paper, document):
            findings = super().extract(paper, document)
            return [finding.model_copy(update={"quote": "原文没有这句话"}) for finding in findings]

    report = run(model=Fabricating())
    assert report.findings == []
    assert len(report.warnings) == 6


def test_wrong_paper_attribution_is_excluded_even_when_document_exists():
    class WrongPaper(StubModel):
        def extract(self, paper, document):
            findings = super().extract(paper, document)
            return [finding.model_copy(update={"paper_id": "stub-2"}) for finding in findings]

    report = run(model=WrongPaper())
    assert len(report.findings) == 2
    assert all(finding.paper_id == "stub-2" for finding in report.findings)


def test_read_failure_is_reported_and_other_papers_continue():
    class Broken(StubLiterature):
        def read(self, paper):
            if paper.paper_id == "stub-1":
                raise OSError()
            return super().read(paper)

    report = run(Broken())
    assert len(report.findings) == 4
    assert any("阅读失败" in warning for warning in report.warnings)


def test_wrong_document_identity_does_not_enter_extraction():
    class WrongDocument(StubLiterature):
        def read(self, paper):
            return Document(paper_id="other", blocks=[])

    assert run(WrongDocument()).findings == []


@pytest.mark.parametrize("topic", ["", "   "])
def test_blank_topic_rejected(topic):
    with pytest.raises(ValidationError):
        ResearchRequest(topic=topic)


def test_paper_budget_and_markdown_escaping():
    report = run(max_papers=1)
    assert len(report.papers) == 1
    report.topic = "<script>|危险\n标题"
    text = render_markdown(report)
    assert "<script>" not in text
    assert "&#124;" in text
