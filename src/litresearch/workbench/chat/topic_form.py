"""选题对话只操作当前草稿。限定可写字段，核对既有文件与候选编号。"""

from typing import Literal

from pydantic import Field, field_validator, model_validator

from ..schemas import (
    PAPER_LIMIT,
    PaperCount,
    Record,
    Source,
    current_year,
    default_start_year,
    validate_paper_limit,
    validate_period,
)


class Turn(Record):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class Candidate(Record):
    title: str = Field(min_length=2, max_length=160)
    focus: str = Field(min_length=2, max_length=600)


class Upload(Record):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    name: str = Field(min_length=1, max_length=500)


class Form(Record):
    sources: list[Source] = Field(
        default_factory=lambda: ["arxiv", "openalex", "semantic_scholar"], max_length=3
    )
    # 讨论中的表单保留用户正在输入的数字，允许暂时留空或越界。
    max_papers: int | float | None = 5
    exclude: list[str] = Field(default_factory=list, max_length=20)
    fulltext_required: bool = False
    token_budget: int = Field(default=600000, ge=1000, le=1000000)
    max_calls: int = Field(default=120, ge=5, le=200)
    uploads: list[Upload] = Field(default_factory=list, max_length=PAPER_LIMIT)
    selected_upload_ids: list[str] | None = Field(default=None, max_length=PAPER_LIMIT)

    @field_validator("max_papers", mode="before")
    @classmethod
    def unfinished_count(cls, value):
        return value if type(value) in (int, float) else None

    @model_validator(mode="after")
    def check_selection(self):
        ids = [item.id for item in self.uploads]
        if self.selected_upload_ids is None:
            self.selected_upload_ids = ids
            if ids:
                self.sources = []
        self.selected_upload_ids = list(dict.fromkeys(self.selected_upload_ids))
        if not set(self.selected_upload_ids) <= set(ids):
            raise ValueError("选中的 PDF 不在当前资料中")
        return self


class TopicInput(Record):
    content: str = Field(min_length=1, max_length=4000)
    topic: str = Field(default="", max_length=500)
    focus: str = Field(default="", max_length=2000)
    # 编辑中的年份是对话上下文，允许留空、越界和倒序。
    year_from: int | None = Field(default_factory=default_start_year)
    year_to: int | None = Field(default_factory=current_year)
    web_search: bool = True
    conversation_summary: str = Field(default="", max_length=2400)
    history: list[Turn] = Field(default_factory=list, max_length=8)
    candidates: list[Candidate] = Field(default_factory=list, max_length=3)
    form: Form = Field(default_factory=Form)

    @field_validator("year_from", "year_to", mode="before")
    @classmethod
    def unfinished_year(cls, value):
        return value if type(value) is int else None

    def current_values(self) -> dict:
        return {
            "topic": self.topic,
            "focus": self.focus,
            "year_from": self.year_from,
            "year_to": self.year_to,
            **self.form.model_dump(exclude={"uploads", "selected_upload_ids"}),
            "upload_ids": self.form.selected_upload_ids,
        }


class Changes(Record):
    """未提及的值应省略，允许清空关注点、排除词和所选附件。"""

    topic: str | None = Field(default=None, min_length=2, max_length=500)
    focus: str | None = Field(default=None, max_length=2000)
    year_from: int | None = Field(default=None, strict=True)
    year_to: int | None = Field(default=None, strict=True)
    sources: list[Source] | None = Field(default=None, max_length=3)
    max_papers: PaperCount | None = None
    exclude: list[str] | None = Field(default=None, max_length=20)
    fulltext_required: bool | None = None
    token_budget: int | None = Field(default=None, ge=1000, le=1000000)
    max_calls: int | None = Field(default=None, ge=5, le=200)
    upload_ids: list[str] | None = Field(default=None, max_length=PAPER_LIMIT)


class SearchIntent(Record):
    action: Literal["chat", "discuss", "edit", "recommend", "configure"]
    query: str = Field(
        default="", max_length=200, description="需要网页资料时填写独立的学术检索词，其他情况留空"
    )
    candidate: int | None = Field(
        default=None, ge=1, le=3, description="要采用的上一轮候选序号，从1开始"
    )
    changes: Changes = Field(
        default_factory=Changes, description="只填本次要求修改的字段。没有修改返回空对象"
    )
    answer: str = Field(
        default="",
        max_length=4000,
        description="chat 时自然完整地回复对方；edit 时简要答复，无需确认",
    )


def resolve_changes(intent: SearchIntent, draft: TopicInput) -> dict:
    """先处理上一轮选择，再叠加本次指令。网页不会参与修改预算、来源或附件。"""
    changes = intent.changes.model_dump(exclude_none=True)
    if intent.action in {"chat", "discuss"}:
        if intent.action == "chat" and not intent.answer:
            raise ValueError("普通对话直接在 answer 给出自然的完整回答")
        if changes or intent.candidate:
            raise ValueError("只讨论时不可修改表单")
        return {}
    if intent.candidate:
        if intent.candidate > len(draft.candidates):
            raise ValueError("候选题编号不存在，请结合历史回答，不能编造序号")
        selected = draft.candidates[intent.candidate - 1]
        changes = {"topic": selected.title, "focus": selected.focus, **changes}
    if intent.action == "edit" and not changes:
        raise ValueError("edit 必须包含修改字段或有效的候选序号，无需更改请使用 discuss")
    current = draft.current_values()
    if not set(changes.get("upload_ids", [])) <= {item.id for item in draft.form.uploads}:
        raise ValueError("只能选择当前已添加的 PDF")
    for key in ("sources", "exclude", "upload_ids"):
        if key in changes:
            changes[key] = list(dict.fromkeys(v for v in changes[key] if v.strip()))
    merged = current | changes
    if {"year_from", "year_to"} & changes.keys():
        validate_period(merged["year_from"], merged["year_to"])
    # 只验证本轮变动的字段。未填完的篇数或年份不影响另一个字段的修正。
    if merged["sources"] and {"max_papers", "upload_ids", "sources"} & changes.keys():
        count = merged["max_papers"]
        if type(count) is int and 1 <= count <= PAPER_LIMIT:
            validate_paper_limit(count, len(merged["upload_ids"]))
    if (
        not merged["upload_ids"]
        and not merged["sources"]
        and ("upload_ids" in changes or "sources" in changes or intent.action == "configure")
    ):
        raise ValueError("在线检索需要选择至少一个来源")
    return {k: v for k, v in changes.items() if current[k] != v}
