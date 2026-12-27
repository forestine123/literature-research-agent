"""文本 PDF 按物理页分块；保留可恢复中间文件。"""

import asyncio
import hashlib
import ipaddress
import re
import socket
import unicodedata
from urllib.parse import urljoin, urlsplit

import httpx
import pymupdf

from .arxiv import arxiv_id
from .schemas import Block, Reading
from .sources import normal_doi

MAX_UPLOAD_BYTES = 30 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 128 * 1024


class FulltextPause(ValueError):
    """指定附件或严格全文模式下等待用户处理，保留可恢复进度。"""


async def public_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise ValueError("全文地址无效")
    addresses = await asyncio.to_thread(
        socket.getaddrinfo, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    )
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        # 本机代理为官方 arXiv 域名分配 RFC 2544 Fake-IP；仅精确白名单允许此映射。
        proxy_ranges = [ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("2001:2::/48")]
        trusted_proxy_mapping = parts.hostname in {"arxiv.org", "export.arxiv.org"} and any(
            ip in network for network in proxy_ranges
        )
        if not ip.is_global and not trusted_proxy_mapping:
            raise ValueError("全文地址必须指向公共网络")


async def stream_pdf(response: httpx.Response, destination):
    """在线原文分块落盘。只有完整下载才替换目标，取消和异常都清理临时文件。"""
    limit_error = f"在线 PDF 超过 {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB"
    length = response.headers.get("content-length", "")
    if length.isdecimal() and int(length) > MAX_DOWNLOAD_BYTES:
        raise ValueError(limit_error)
    if response.status_code == 206:
        raise ValueError("来源仅返回了部分 PDF")
    tmp = destination.with_suffix(".part")
    size = 0
    try:
        with tmp.open("wb") as output:
            async for chunk in response.aiter_bytes(chunk_size=DOWNLOAD_CHUNK_BYTES):
                if not size and not chunk.startswith(b"%PDF-"):
                    raise ValueError("下载内容不是 PDF，可能为访问限制页面")
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise ValueError(limit_error)
                output.write(chunk)
        if not size or (
            length.isdecimal()
            and not response.headers.get("content-encoding")
            and size != int(length)
        ):
            raise ValueError("PDF 下载不完整")
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)


async def download(url, destination):
    # 每次重定向重新校验，不接受文献返回的本地/内网地址。
    async with httpx.AsyncClient(timeout=45, follow_redirects=False) as client:
        for _ in range(5):
            await public_url(url)
            async with client.stream(
                "GET", url, headers={"User-Agent": "LiteratureResearchCourse/0.2"}
            ) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["location"])
                    continue
                response.raise_for_status()
                await stream_pdf(response, destination)
                return
    raise ValueError("全文地址重定向次数过多")


def split_passage(text, limit=1800):
    """优先在句末切分，避免将指标名称与数值硬切成两半；不删改原文。"""
    while len(text) > limit:
        window = text[:limit]
        ends = [m.end() for m in re.finditer(r"[.!?。！？](?:\s+|$)", window)]
        boundary = ends[-1] if ends and ends[-1] >= limit // 3 else 0
        if not boundary:
            spaces = [m.end() for m in re.finditer(r"\s+", window)]
            boundary = spaces[-1] if spaces and spaces[-1] >= limit // 3 else limit
        yield text[:boundary]
        text = text[boundary:]
    if text:
        yield text


def parse_pdf(path, paper_id):
    blocks, markdown, warnings = [], [], []
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("PDF 已加密")
        if len(pdf) > 150:
            raise ValueError("单篇 PDF 超过 150 页，需拆分后上传")
        pages = len(pdf)
        for number, page in enumerate(pdf, 1):
            markdown.append(f"## 第 {number} 页\n")
            page_chunks, pending = [], ""
            # 保留块边界及页码；sort 并不保证复杂双栏阅读顺序，需抽样核验。
            for raw in page.get_text("blocks", sort=True):
                if raw[6] != 0:
                    continue
                text = raw[4].strip()
                for part in split_passage(text):
                    if not part.strip():
                        continue
                    if pending and len(pending) + len(part) > 1800:
                        page_chunks.append(pending)
                        pending = ""
                    pending += ("\n\n" if pending else "") + part
            if pending:
                page_chunks.append(pending)
            for text in page_chunks:
                block = Block(id=f"p{number}-b{len(blocks) + 1}", text=text, page=number)
                blocks.append(block)
                markdown.append(f"<!-- {block.id} -->\n{text}\n")
        if not blocks:
            raise ValueError("PDF 无可提取文本；第一版不含 OCR")
    reading = Reading(
        paper_id=paper_id, level="fulltext", blocks=blocks, pages=pages, warnings=warnings
    )
    return reading, "\n".join(markdown)


def matches_title(title, reading):
    """要求题录标题出现在 PDF 前两页，容忍换行、连字符、连字与大小写差异。"""

    def normalized(text):
        return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())

    expected = normalized(title)
    pages = " ".join(b.text for b in reading.blocks if b.page and b.page <= 2)
    return bool(expected and expected in normalized(pages))


def pdf_urls(paper):
    """优先使用题录中的开放 PDF，另可由可信的 arXiv 链接或 DOI 找回原文。"""
    if paper.pdf_url:
        yield paper.pdf_url
    identifier = arxiv_id(paper.url) or arxiv_id(paper.pdf_url)
    doi = normal_doi(paper.doi)
    if not identifier and doi.startswith("10.48550/arxiv."):
        identifier = arxiv_id("https://arxiv.org/abs/" + doi.removeprefix("10.48550/arxiv."))
    if identifier:
        canonical = "https://arxiv.org/pdf/" + identifier
        if canonical != paper.pdf_url:
            yield canonical


def pdf_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_verified_pdf(path, paper):
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError("文件不是 PDF")
    result, markdown = parse_pdf(path, paper.id)
    if not paper.local_file:
        if not matches_title(paper.title, result):
            raise ValueError("PDF 前两页与题录标题不匹配")
        if result.pages == 1:

            def compact(text):
                return "".join(text.casefold().split())

            content = compact("".join(b.text for b in result.blocks))
            if content in {compact(paper.title), compact(paper.title + paper.abstract)}:
                raise ValueError("PDF 仅含题录或摘要")
    result.pdf_sha256 = pdf_digest(path)
    return result, markdown


async def read_paper(paper, folder, uploads, required=False):
    """只保留可打开且身份通过校验的 PDF。摘要仅供相关性筛选。"""
    folder.mkdir(parents=True, exist_ok=True)
    cached = folder / f"{paper.id}.json"
    pdf_path = uploads / paper.local_file if paper.local_file else folder / f"{paper.id}.pdf"
    # 重新解析已落盘的 PDF，不把旧摘要缓存或缺少原件的 JSON 当作全文。
    attempts = [None] if paper.local_file or pdf_path.exists() else []
    if not paper.local_file:
        attempts.extend(pdf_urls(paper))
    reasons = []
    for url in attempts:
        candidate = pdf_path.with_suffix(".candidate") if url else pdf_path
        try:
            if url:
                await download(url, candidate)
            result, markdown = await asyncio.to_thread(read_verified_pdf, candidate, paper)
            if url:
                candidate.replace(pdf_path)
            (folder / f"{paper.id}.md").write_text(markdown, encoding="utf-8")
            break
        except (httpx.HTTPError, ValueError, OSError, RuntimeError) as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                reason = f"HTTP {exc.response.status_code}"
            else:
                reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            reasons.append(reason)
        finally:
            if url:
                candidate.unlink(missing_ok=True)
    else:
        reason = "、".join(dict.fromkeys(reasons)) or "来源未提供可下载全文"
        if required or paper.local_file:
            action = "请核对上传文件后继续" if paper.local_file else "可点击「继续」重新获取原文"
            raise FulltextPause(f"全文处理暂停：《{paper.title}》{reason}。{action}。")
        result = Reading(
            paper_id=paper.id,
            level="unavailable",
            blocks=[],
            warnings=[f"全文不可用：{reason}"],
        )
    cached.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result
