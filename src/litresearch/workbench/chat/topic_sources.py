"""选题资料只提供公开题录和摘要，不写入主流程的论文库或证据索引。"""

import asyncio
import re
from urllib.parse import urlsplit

import httpx

from ..arxiv import HEADERS, arxiv_id, website_paper
from ..model import ModelError
from ..runtime_log import log
from ..schemas import MIN_YEAR, PAPER_LIMIT, Request, Settings, current_year
from ..sources import ScholarSearch, select, title_key
from .topic_form import TopicInput
from .web_search import search_provider, search_web


def topic_arxiv_id(url: str) -> str:
    if match := re.fullmatch(
        r"https?://doi.org/10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?", url, re.I
    ):
        return match[1]
    if match := re.fullmatch(r"https://huggingface\.co/papers/(\d{4}\.\d{4,5})/?(?:#.*)?", url):
        return match[1]
    return arxiv_id(url)


def clean_title(title: str) -> str:
    title = re.sub(
        r"^(?:\[PDF\]\s*|Paper page - )|\s*(?:[|-]\s*)?Semantic Scholar$", "", title, flags=re.I
    ).strip()
    title = title.replace(r"$\unicode{x2013}$", "–")
    title = re.split(
        r" - (?:Info:|Figure \d|Table \d|因此，|Abstract:|摘要[：:])", title, maxsplit=1
    )[0].strip()
    left, sep, right = title.partition(" - ")
    return left if sep and title_key(left) == title_key(right) else title


def online_enabled(settings: Settings, draft: TopicInput, changes: dict) -> bool:
    return bool(
        settings.web_search_enabled
        and draft.web_search
        and changes.get("sources", draft.form.sources)
    )


def public_link(url: str) -> bool:
    try:
        address = urlsplit(url)
        return bool(
            address.scheme in ("https", "http")
            and address.hostname
            and not address.username
            and not address.password
        )
    except ValueError:
        return False


async def collect_sources(
    settings: Settings, draft: TopicInput, changes: dict, query: str
) -> tuple[list[dict], str]:
    """各来源独立限时，单个来源超时不丢弃其他已取回的材料。"""
    if not query or not online_enabled(settings, draft, changes):
        return [], ""
    values = draft.current_values() | changes
    start, end = values["year_from"], values["year_to"]
    # 年份仍在编辑时先不限定年份，不将草稿当作正式启动请求。
    if not (
        isinstance(start, int)
        and isinstance(end, int)
        and MIN_YEAR <= start <= end <= current_year()
    ):
        start, end = MIN_YEAR, current_year()
    count = values["max_papers"]
    limit = min(count, 8) if type(count) is int and 1 <= count <= PAPER_LIMIT else 6
    request = Request(
        topic=query if len(query) >= 2 else "选题检索",
        sources=values["sources"],
        year_from=start,
        year_to=end,
        max_papers=limit,
        exclude=values["exclude"],
    )
    search = ScholarSearch(settings)
    provider = search_provider(settings)

    denied = set()

    async def academic(source):
        scope = request.model_copy(update={"sources": [source]})
        try:
            async with asyncio.timeout(6):
                papers, notes = await search.search([query], scope)
                if any(n.get("status") in ("http_401", "http_403") for n in notes):
                    denied.add(source)
            return papers
        except (TimeoutError, ValueError, ModelError):
            return []

    async def web():
        if not provider:
            return [], ""
        try:
            async with asyncio.timeout(7):
                keywords = query + (
                    " arxiv paper"
                    if "arxiv" in request.sources and "arxiv" not in query.lower()
                    else " research paper"
                )
                return await search_web(provider, keywords, limit=10), ""
        except (TimeoutError, ModelError) as exc:
            return [], str(exc) if isinstance(exc, ModelError) else "网页搜索超时。"

    (pages, notice), *groups = await asyncio.gather(
        web(), *(academic(source) for source in dict.fromkeys(request.sources))
    )
    # 搜索接口未提供可用题录时，最多补查一篇的官方网页，绝不抓取任意搜索链接。
    if "arxiv" in request.sources and "arxiv" not in denied and not any(groups):
        ids = [
            topic_arxiv_id(page["url"])
            for page in pages
            if not page["title"].lower().startswith("arxiv:")
        ]
        identifier = next((key for key in ids if key), None)
        if identifier:
            try:
                async with asyncio.timeout(5):
                    await search.pace_arxiv()
                    async with httpx.AsyncClient(timeout=3) as client:
                        res = await client.get(
                            "https://arxiv.org/abs/" + identifier, headers=HEADERS
                        )
                        res.raise_for_status()
                        if verified := website_paper(identifier, res.text):
                            groups.append([verified])
            except (TimeoutError, httpx.HTTPError, ValueError):
                pass
    papers = select(
        [p for group in groups for p in group if p.abstract.strip() and public_link(p.url)],
        request,
        [query],
        limit=limit,
    )
    rows = []
    seen = set()

    def add(title, url, summary, date, source):
        title = clean_title(title)
        if title.casefold().startswith("arxiv:") or title.endswith(("…", "...")):
            return
        key = title_key(title)
        identity = topic_arxiv_id(url) or url
        if not key or key in seen or identity in seen or not public_link(url):
            return
        if any(
            term.strip() and term.strip().casefold() in (title + " " + summary).casefold()
            for term in request.exclude
        ):
            return
        seen.update([key, identity])
        rows.append(
            {
                "id": len(rows) + 1,
                "title": title,
                "url": url,
                "summary": summary[:800],
                "date": date,
                "source": source,
            }
        )

    for paper in papers:
        add(paper.title, paper.url, paper.abstract, str(paper.year), paper.source)
    for page in pages:
        identifier = topic_arxiv_id(page["url"])
        if identifier and "arxiv" not in request.sources:
            continue
        if (
            identifier
            and re.match(r"\d{4}\.", identifier)
            and not start <= 2000 + int(identifier[:2]) <= end
        ):
            continue
        year = re.search(r"\b(?:19|20)\d{2}\b", page.get("date", ""))
        if year and not start <= int(year[0]) <= end:
            continue
        if len(rows) >= 10:
            break
        add(
            page["title"],
            "https://arxiv.org/abs/" + identifier if identifier else page["url"],
            page["summary"],
            page.get("date", ""),
            "web",
        )
    log.info(
        "选题检索  论文题录 %d 条  合计 %d 条",
        sum(row["source"] != "web" for row in rows),
        len(rows),
    )
    if not rows:
        return [], (notice + " " if notice else "") + "没有检索到可用资料，以下为待核实的选题建议。"
    return rows, ""
