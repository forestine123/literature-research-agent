"""工作台领域契约。模型返回必须经过同样的校验。"""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

STAGES = ("search", "read", "analyse", "outline", "write")
Source = Literal["arxiv", "openalex", "semantic_scholar"]


PAPER_LIMIT = 15
PaperCount = Annotated[int, Field(strict=True, ge=1, le=PAPER_LIMIT)]


def validate_paper_limit(online: int, uploads: int) -> None:
    if online + uploads > PAPER_LIMIT:
        raise ValueError(f"所选 PDF 和在线检索篇数合计最多 {PAPER_LIMIT} 篇")


MIN_YEAR = 1900


def current_year() -> int:
    return date.today().year


def default_start_year() -> int:
    return current_year() - 9


def validate_period(start, end) -> None:
    last = current_year()
    if not all(type(year) is int and MIN_YEAR <= year <= last for year in (start, end)):
        raise ValueError(f"检索年份必须是 {MIN_YEAR} 至 {last} 之间的整数")
    if start > end:
        raise ValueError("起始年份不得晚于结束年份")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResearchOptions(Record):
    @model_validator(mode="before")
    @classmethod
    def ignore_legacy_limits(cls, data):
        """旧客户端、草稿及检查点可能携带已移除的任务总量限制。"""
        if isinstance(data, dict):
            return {
                key: value
                for key, value in data.items()
                if key not in {"token_budget", "max_calls"}
            }
        return data


class Request(ResearchOptions):
    session_id: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    topic: str = Field(min_length=2, max_length=500)
    focus: str = Field(default="", max_length=2000)
    mode: Literal["live"] = "live"
    sources: list[Source] = Field(
        default_factory=lambda: ["arxiv", "openalex", "semantic_scholar"], max_length=3
    )
    # 旧版本会随附件提交默认来源，恢复旧任务时保持仅使用已上传资料。
    include_online: bool | None = None
    year_from: int = Field(default_factory=default_start_year, strict=True)
    year_to: int = Field(default_factory=current_year, strict=True)
    max_papers: PaperCount = 5
    exclude: list[str] = Field(default_factory=list, max_length=20)
    max_rounds: int = Field(default=2, ge=1, le=3)
    fulltext_required: bool = False
    uploads: list[str] = Field(default_factory=list, max_length=PAPER_LIMIT)

    @model_validator(mode="after")
    def validate_research(self):
        if self.include_online is None:
            self.include_online = not self.uploads
        self.uploads = list(dict.fromkeys(self.uploads))
        if self.include_online:
            if not self.sources:
                raise ValueError("请选择至少一个在线来源")
            validate_paper_limit(self.max_papers, len(self.uploads))
        elif not self.uploads:
            raise ValueError("请至少选择一个调研来源")
        else:
            self.sources = []
            self.exclude = []
        validate_period(self.year_from, self.year_to)
        return self


class Provider(Record):
    name: str = Field(default="默认服务", min_length=1, max_length=80)
    backend: Literal["openai", "openai_compat", "anthropic", "anthropic_compat"] = "openai_compat"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = ""
    json_mode: bool = True
    max_output_tokens: int = Field(default=8192, ge=256, le=65536)
    timeout: int = Field(default=90, ge=5, le=180)
    thinking: Literal["auto", "enabled", "disabled"] = "auto"


class Settings(Record):
    providers: dict[str, Provider] = Field(default_factory=lambda: {"default": Provider()})
    agents: dict[str, str] = Field(default_factory=lambda: dict.fromkeys(STAGES, "default"))
    fallbacks: dict[str, str] = Field(default_factory=dict)
    openalex_key: str = ""
    semantic_scholar_key: str = ""
    embedding_provider: str = ""
    embedding_model: str = ""
    web_search_enabled: bool = True
    web_search_provider: str = ""

    @model_validator(mode="after")
    def references(self):
        for stage in STAGES:
            if self.agents.get(stage) not in self.providers:
                raise ValueError(f"{stage} 的 Provider 不存在")
        if "chat" in self.agents and self.agents["chat"] not in self.providers:
            raise ValueError("对话服务不存在")
        for stage, provider in self.fallbacks.items():
            if stage not in (*STAGES, "chat") or provider not in self.providers:
                raise ValueError("回退配置无效")
        if self.web_search_provider and self.web_search_provider not in self.providers:
            raise ValueError("联网搜索服务不存在")
        if self.embedding_provider and self.embedding_provider not in self.providers:
            raise ValueError("Embedding Provider 不存在")
        return self


class Plan(Record):
    queries: list[str] = Field(min_length=1, max_length=3)
    reserve_queries: list[str] = Field(default_factory=list, max_length=2)
    subtopics: list[str] = Field(min_length=1, max_length=5)
    dimensions: list[str] = Field(
        default_factory=lambda: ["研究问题", "方法", "数据集", "实验结果", "局限"]
    )


class Paper(Record):
    id: str
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    doi: str = ""
    source: str
    sources: list[str] = Field(default_factory=list)
    url: str = ""
    pdf_url: str = ""
    web_discovered: bool = False
    abstract: str = ""
    score: float = 0
    local_file: str = ""


class Block(Record):
    id: str
    text: str
    page: int | None = None


class Reading(Record):
    paper_id: str
    level: Literal["abstract", "fulltext", "unavailable", "excluded"]
    blocks: list[Block]
    pages: int = 0
    pdf_sha256: str = ""
    warnings: list[str] = Field(default_factory=list)
    analysed_blocks: list[str] = Field(default_factory=list)


class Finding(Record):
    dimension: str = Field(min_length=1)
    claim: str = Field(min_length=1)
    block_id: str
    quote: str = Field(min_length=8, max_length=1500)


class Extraction(Record):
    findings: list[Finding] = Field(max_length=20)


class Relevance(Record):
    relevant: bool
    reason: str


class Evidence(Finding):
    id: str
    paper_id: str
    page: int | None = None


class Claim(Record):
    text: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class FrontMatter(Record):
    abstract: Claim
    keywords: list[str] = Field(min_length=3, max_length=5)
    introduction: list[Claim] = Field(min_length=1, max_length=2)
    conclusion: list[Claim] = Field(min_length=1, max_length=2)


class Analysis(Record):
    claims: list[Claim] = Field(min_length=1, max_length=30)
    gaps: list[str] = Field(default_factory=list, max_length=10)
    followup_queries: list[str] = Field(default_factory=list, max_length=2)


class SectionPlan(Record):
    title: str = Field(min_length=1, max_length=100)
    evidence_ids: list[str] = Field(min_length=1, max_length=30)


class Outline(Record):
    sections: list[SectionPlan] = Field(min_length=1, max_length=6)


class Section(Record):
    paragraphs: list[Claim] = Field(min_length=1, max_length=5)


class Review(Record):
    approved: bool
    issues: list[str] = Field(default_factory=list)
    rejected_paragraphs: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def coherent_verdict(self):
        if self.approved and (self.issues or self.rejected_paragraphs):
            raise ValueError("审查通过时 issues 和 rejected_paragraphs 必须为空")
        if not self.approved and (not self.issues or not self.rejected_paragraphs):
            raise ValueError(
                "审查不通过必须提供实质问题及对应段落下标；若无不受支持段落，应返回 approved=true 且清空 issues"
            )
        if any(i < 0 for i in self.rejected_paragraphs):
            raise ValueError("段落下标从 0 开始，不得为负数")
        return self


class EvidenceCorrection(Record):
    id: str
    claim: str = Field(min_length=1)
    quote: str = Field(min_length=8, max_length=2000)


class EvidenceAudit(Record):
    corrections: list[EvidenceCorrection]


class Probe(Record):
    ok: bool


class ConversationName(Record):
    title: str = Field(min_length=1, max_length=160)


class ChatScope(Record):
    kind: Literal["section", "paper", "evidence", "block", "report", "process", "library", "index"]
    automatic: bool = False
    id: str = Field(min_length=1, max_length=300)


class ChatInput(Record):
    scope: ChatScope | None = None
    lookup_only: bool = False
    content: str = Field(min_length=1, max_length=4000)
    task_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ChatCitations(Record):
    """只读取来源声明，额外字段不能触发操作。"""

    model_config = ConfigDict(extra="ignore")

    uses_paper_facts: bool = Field(
        description="回答是否包含具体论文事实、数字、实验方法或原文主张；纯问候、一般建议为false"
    )
    evidence_ids: list[str] = Field(
        max_length=20,
        description="使用论文事实时列出本次 evidence 或 passages 中的 id，纯聊天可为空",
    )

    @model_validator(mode="before")
    @classmethod
    def normalize_citations(cls, data):
        """兼容服务返回的单个编号和重复编号。是否属于本轮仍由对话图严格验证。"""
        if not isinstance(data, dict):
            return data
        value = data.copy()
        ids = value.get("evidence_ids")
        if isinstance(ids, str):
            ids = [ids] if ids.strip() else []
        if isinstance(ids, list) and all(isinstance(i, str) for i in ids):
            value["evidence_ids"] = list(dict.fromkeys(i.strip() for i in ids))
            if ids:
                value.setdefault("uses_paper_facts", True)
        if value.get("uses_paper_facts") is False and ids is None:
            value["evidence_ids"] = []
        return value

    def check_sources(self, allowed: set[str]) -> None:
        if not set(self.evidence_ids) <= allowed:
            raise ValueError(
                "回复只能引用本轮提供的 evidence 或 passages 编号，不能使用其他版本的引用"
            )
        if self.uses_paper_facts and not self.evidence_ids:
            raise ValueError("回答包含论文事实，必须提供相应的 evidence_ids")


class ChatAnswer(ChatCitations):
    """将来源和可显示的正文分开处理。"""

    answer: str = Field(min_length=1, max_length=12000)
