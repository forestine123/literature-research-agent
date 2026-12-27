"""三源检索，服务故障与空结果分别记录。"""

import asyncio
import re
import time
import xml.etree.ElementTree as ET

import httpx

from .arxiv import (
    ARXIV_API,
    HEADERS,
    arxiv_entries,
    arxiv_id,
    identity,
    publication_year,
    website_paper,
)
from .chat.web_search import search_provider, search_web
from .model import ModelError
from .schemas import Paper, validate_period


def normal_doi(value):
    return re.sub(r"^(https?://(dx\.)?doi.org/|doi:\s*)", "", value.lower().strip())


def title_key(value):
    return re.sub(r"[^\w]", "", value.casefold())


def terms(text):
    stop = {"and", "or", "for", "of", "in", "the", "a", "an", "with", "to", "on"}
    # 中英文相邻时，Transformer核心组件 应当仍能匹配英文论文标题。
    return set(re.findall(r"[a-z0-9]+|[^\W_a-z0-9]+", text.casefold())) - stop


def relevance_score(paper, request, queries):
    title, abstract = terms(paper.title), terms(paper.abstract)
    core = terms(request.topic)
    variants = [terms(query) for query in queries if terms(query)]

    # 标题的直接主题匹配权重较高；查询扩展以最佳匹配计分，避免同义词越多越受罚。
    def coverage(wanted):
        return (2 * len(wanted & title) + len(wanted & abstract)) / (3 * max(1, len(wanted)))

    primary = coverage(variants[0]) if variants else 0
    best = max((coverage(v) for v in variants), default=0)
    return round(0.5 * coverage(core) + 0.3 * primary + 0.2 * best, 4)


def in_period(paper, request):
    return paper.year is not None and request.year_from <= paper.year <= request.year_to


def paper_keys(paper):
    """同一论文的版本、DOI 和标题都可用作跨轮去重依据。"""
    keys = {"id:" + paper.id, "title:" + title_key(paper.title)}
    if paper.doi:
        keys.add("doi:" + normal_doi(paper.doi))
    identifier = arxiv_id(paper.url) or arxiv_id(paper.pdf_url)
    if identifier:
        keys.add("arxiv:" + identifier)
    return keys


def select(papers, request, queries, *, limit=None, ignored=()):
    selected, by_key = [], {}
    ignored = set(ignored)
    for paper in papers:
        if not in_period(paper, request):
            continue
        text = (paper.title + " " + paper.abstract).casefold()
        if any(word.strip() and word.strip().casefold() in text for word in request.exclude):
            continue
        keys = paper_keys(paper)
        if keys & ignored:
            continue
        existing = next((by_key[k] for k in sorted(keys) if k in by_key), None)
        if existing:
            existing.sources = sorted(set(existing.sources + (paper.sources or [paper.source])))
            existing.web_discovered |= paper.web_discovered
            if not existing.pdf_url or (arxiv_id(paper.pdf_url) and not arxiv_id(existing.pdf_url)):
                existing.pdf_url = paper.pdf_url
            existing.abstract = max((existing.abstract, paper.abstract), key=len)
            existing.doi = existing.doi or paper.doi
        else:
            paper.sources = paper.sources or [paper.source]
            selected.append(paper)
        for key in keys:
            by_key[key] = existing or paper
    for paper in selected:
        paper.score = relevance_score(paper, request, queries)
    return sorted(selected, key=lambda p: p.score, reverse=True)[
        : request.max_papers if limit is None else limit
    ]


class ScholarSearch:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport
        self.last_arxiv = None
        self.arxiv_blocked = False

    async def pace_arxiv(self):
        if self.last_arxiv is not None:
            delay = 3 - (time.monotonic() - self.last_arxiv)
            if delay > 0:
                await asyncio.sleep(delay)
        self.last_arxiv = time.monotonic()

    async def verify_ids(self, client, ids, note):
        """先批量查编号。API 限流、故障或题录缺失时，按编号读取官网的 citation 标签。"""
        if not self.arxiv_blocked:
            await self.pace_arxiv()
            try:
                response = await client.get(
                    ARXIV_API,
                    params={"id_list": ",".join(ids), "max_results": len(ids)},
                    headers=HEADERS,
                )
                response.raise_for_status()
                verified = [
                    p
                    for p in arxiv_entries(response.text)
                    if arxiv_id(p.url) in ids and p.abstract.strip() and p.year
                ]
                if verified:
                    note["verification"] = "arXiv API"
                    return verified
                note["api_status"] = "无有效题录"
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                note["api_status"] = f"http_{code}"
                if code in (401, 403):
                    return []
                if code == 429:
                    self.arxiv_blocked = True
            except (httpx.HTTPError, ValueError, ET.ParseError) as exc:
                note["api_status"] = type(exc).__name__
        else:
            note["api_status"] = "http_429"

        verified = []
        note["verification"] = "arXiv 官网"
        for identifier in ids[:6]:
            await self.pace_arxiv()
            try:
                response = await client.get("https://arxiv.org/abs/" + identifier, headers=HEADERS)
                response.raise_for_status()
                paper = website_paper(identifier, response.text)
                if paper:
                    verified.append(paper)
            except httpx.HTTPStatusError as exc:
                note["page_status"] = f"http_{exc.response.status_code}"
                if exc.response.status_code in (401, 403, 429):
                    break
            except (httpx.HTTPError, ValueError) as exc:
                note["page_status"] = type(exc).__name__
                break
        return verified

    async def discover(self, query, request):
        """DeepSeek 仅提供论文编号，题录和摘要必须通过 arXiv 核验。"""
        provider = search_provider(self.settings)
        if not provider or not request.include_online or "arxiv" not in request.sources:
            return [], []
        validate_period(request.year_from, request.year_to)
        note = {"source": "DeepSeek → arXiv", "query": query, "count": 0}
        try:
            hits = await search_web(provider, query, transport=self.transport, limit=20)
            ids = list(dict.fromkeys(i for hit in hits if (i := arxiv_id(hit["url"]))))
            if not ids:
                return [], [{**note, "status": "未发现可核验的论文编号"}]
            async with httpx.AsyncClient(timeout=20, transport=self.transport) as client:
                verified = await self.verify_ids(client, ids, note)
            found = [p for p in verified if in_period(p, request)]
            for paper in found:
                paper.web_discovered = True
            note.update(
                status="ok" if verified else "未核验到题录",
                count=len(found),
                excluded_by_year=len(verified) - len(found),
                identifiers=len(ids),
            )
            return found, [note]
        except ModelError as exc:
            note["status"] = str(exc)
        except (httpx.HTTPError, ValueError, ET.ParseError) as exc:
            note["status"] = type(exc).__name__
        return [], [note]

    async def search(self, queries, request):
        validate_period(request.year_from, request.year_to)
        papers, diagnostics = [], []

        # 同一来源串行，来源之间并行，避免向 arXiv 突发请求。
        async def source_run(source):
            if source == "arxiv" and self.arxiv_blocked:
                return [], [{"source": source, "query": "", "status": "http_429", "count": 0}]
            found, notes = [], []

            async def collect(query, status):
                raw = await self.one(source, query, request.max_papers * 2, request)
                result = [p for p in raw if in_period(p, request)]
                found.extend(result)
                notes.append(
                    {
                        "source": source,
                        "query": query,
                        "status": status,
                        "count": len(result),
                        "excluded_by_year": len(raw) - len(result),
                    }
                )
                return len(result)

            for query in queries:
                try:
                    count = await collect(query, "ok")
                    if count < request.max_papers and source == "arxiv":
                        words = [
                            w
                            for w in re.findall(r"[a-zA-Z0-9-]+", query)
                            if w.lower() not in {"and", "or", "for", "of", "in", "the"}
                        ]
                        broad = " ".join(words[:3])
                        if broad and broad != query:
                            await collect(broad, "broadened")
                except (httpx.HTTPError, ValueError, ET.ParseError, KeyError, TypeError) as exc:
                    status = (
                        f"http_{exc.response.status_code}"
                        if isinstance(exc, httpx.HTTPStatusError)
                        else type(exc).__name__
                    )
                    notes.append({"source": source, "query": query, "status": status, "count": 0})
                    if source == "arxiv" and status == "http_429":
                        self.arxiv_blocked = True
                    if status in {"http_401", "http_403", "http_429"}:
                        notes.append(
                            {
                                "source": source,
                                "query": "",
                                "status": "remaining_queries_skipped",
                                "count": 0,
                            }
                        )
                        break
            return found, notes

        for result, notes in await asyncio.gather(
            *(source_run(s) for s in dict.fromkeys(request.sources))
        ):
            papers.extend(result)
            diagnostics.extend(notes)
        return papers, diagnostics

    async def one(self, source, query, limit, request):
        headers = HEADERS.copy()
        if source == "arxiv":
            url = ARXIV_API
            words = [
                w
                for w in re.findall(r"[\w-]+", query)
                if w.lower() not in {"and", "or", "for", "of", "in", "the"}
            ]
            expression = " AND ".join(f'all:"{word}"' for word in words[:10])
            params = {
                "search_query": f"({expression}) AND submittedDate:[{request.year_from}01010000 TO {request.year_to}12312359]",
                "start": 0,
                "max_results": limit,
                "sortBy": "relevance",
            }
        elif source == "openalex":
            url = "https://api.openalex.org/works"
            params = {
                "search": query,
                "per-page": limit,
                "filter": f"publication_year:{request.year_from}-{request.year_to}",
            }
            if self.settings.openalex_key:
                headers["Authorization"] = "Bearer " + self.settings.openalex_key
        else:
            url = "https://api.semanticscholar.org/graph/v1/paper/search"
            params = {
                "query": query,
                "limit": limit,
                "year": f"{request.year_from}-{request.year_to}",
                "fields": "title,abstract,year,authors,url,externalIds,openAccessPdf",
            }
            if self.settings.semantic_scholar_key:
                headers["x-api-key"] = self.settings.semantic_scholar_key
        async with httpx.AsyncClient(timeout=25, transport=self.transport) as client:
            for attempt in range(3):
                if source == "arxiv":
                    await self.pace_arxiv()
                response = await client.get(url, params=params, headers=headers)
                if response.status_code not in (500, 502, 503, 504) or attempt == 2:
                    break
                await asyncio.sleep(2 + attempt)
            response.raise_for_status()
        if source == "arxiv":
            return arxiv_entries(response.text)
        result = []
        for item in response.json().get("results" if source == "openalex" else "data", []):
            if source == "openalex":
                inverted = item.get("abstract_inverted_index") or {}
                positions = {pos: word for word, inds in inverted.items() for pos in inds}
                abstract = " ".join(positions[p] for p in sorted(positions))
                locations = [item.get("best_oa_location"), *(item.get("locations") or [])]
                pdf_url = next(
                    (loc["pdf_url"] for loc in locations if loc and loc.get("pdf_url")), ""
                )
                result.append(
                    Paper(
                        id=identity(item["id"]),
                        title=item.get("title") or "无标题",
                        source=source,
                        authors=[
                            a.get("author", {}).get("display_name", "")
                            for a in item.get("authorships", [])
                        ],
                        year=publication_year(item.get("publication_year")),
                        doi=item.get("doi") or "",
                        url=item["id"],
                        pdf_url=pdf_url,
                        abstract=abstract,
                    )
                )
            else:
                result.append(
                    Paper(
                        id=identity(item["paperId"]),
                        title=item["title"],
                        source=source,
                        authors=[a.get("name", "") for a in item.get("authors", [])],
                        year=publication_year(item.get("year")),
                        doi=(item.get("externalIds") or {}).get("DOI", ""),
                        url=item.get("url") or "",
                        pdf_url=(item.get("openAccessPdf") or {}).get("url") or "",
                        abstract=item.get("abstract") or "",
                    )
                )
        return result
