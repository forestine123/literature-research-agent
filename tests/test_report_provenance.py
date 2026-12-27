from litresearch.workbench.engine import render_report
from litresearch.workbench.schemas import Request


def test_report_separates_diagnostics_from_research_and_excludes_unread_papers():
    papers = [dict(id="p", title="已筛除论文", year=2024, url="https://example.org/p", doi="")]
    state = dict(
        papers=papers,
        readings={"p": {"warnings": ["摘要筛选不相关"]}},
        sections=[],
        evidence=[],
        warnings=["提示：服务限流"],
        diagnostics=[dict(source="semantic_scholar", status="http_429", count=0, query="test")],
    )
    report = render_report(Request(topic="真实文献测试"), state)
    assert "http_429" not in report and "提示：服务限流" not in report
    assert state["diagnostics"][0]["status"] == "http_429" and state["warnings"] == [
        "提示：服务限流"
    ]
    assert "## 摘要" in report
    assert "关键词：" in report
    assert "## 结论与展望" in report
    assert "本系统" not in report
    assert "已筛除论文" not in report
    assert "局限与运行说明" not in report and "已分析块" not in report


def test_report_keeps_scholarly_limits_without_system_notes():
    state = {
        "papers": [
            {"id": "p", "title": "对照研究", "year": 2024, "url": "https://example.org", "doi": ""}
        ],
        "sections": [
            {"title": "研究局限", "paragraphs": [{"text": "样本量有限。", "evidence_ids": ["E-1"]}]}
        ],
        "evidence": [
            {
                "id": "E-1",
                "paper_id": "p",
                "quote": "样本量有限。",
                "dimension": "局限",
                "claim": "仅含两组",
                "page": 2,
            }
        ],
        "warnings": ["首尾内容未通过模型证据审查", "全文共 20 块"],
        "diagnostics": [{"status": "http_429"}],
    }
    report = render_report(Request(topic="统计方法研究", focus="给我加快速度"), state)
    assert "## 研究局限" in report and "样本量有限。 [E-1]" in report and "仅含两组" in report
    assert "2024" in report and "第 2 页" in report
    assert report.index("## 结论") < report.index("## 参考文献") < report.index("## 证据索引")
    for system_text in (
        "模型证据审查",
        "全文共 20 块",
        "http_429",
        "给我加快速度",
        "人工核验",
        "局限与运行说明",
    ):
        assert system_text not in report


def test_reviewed_frontmatter_replaces_repeated_analysis():
    claim = {"text": "审查后的研究结论", "evidence_ids": ["E-test-1"]}
    state = dict(
        papers=[],
        readings={},
        sections=[],
        evidence=[],
        warnings=[],
        diagnostics=[],
        analysis={"claims": [{"text": "不应重复的旧摘要", "evidence_ids": ["E-test-1"]}]},
        frontmatter={
            "abstract": {**claim, "text": "简洁的研究摘要"},
            "keywords": ["研究", "比较", "证据"],
            "introduction": [claim],
            "conclusion": [claim],
        },
    )
    report = render_report(Request(topic="首尾组织验证", mode="live"), state)
    assert "## 引言" in report
    assert "不应重复的旧摘要" not in report
    abstract = report.split("## 摘要")[1].split("## 引言")[0]
    assert "简洁的研究摘要" in abstract and "E-test" not in abstract
    assert "[E-test-1]" in report.split("## 引言")[1]
