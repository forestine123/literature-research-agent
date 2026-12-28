"""从 arXiv 官方 API 或论文页解析题录。外部检索链接只用于提取编号。"""

import hashlib
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .schemas import Paper

ARXIV_API = "https://export.arxiv.org/api/query"
HEADERS = {"User-Agent": "LiteratureResearchCourse/0.2"}


def arxiv_id(url: str) -> str:
    """只取官方论文链接的编号，不请求搜索引擎给出的 URL。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("https", "http") or parts.netloc.lower() not in {
        "arxiv.org",
        "www.arxiv.org",
        "export.arxiv.org",
        "browse-export.arxiv.org",
        "ar5iv.labs.arxiv.org",
    }:
        return ""
    match = re.fullmatch(
        r"/(?:abs|pdf|html)/([0-9]{4}\.[0-9]{4,5}|[a-zA-Z][a-zA-Z.-]*/[0-9]{7})(?:v[0-9]+)?(?:\.pdf)?/?",
        parts.path,
    )
    return match[1] if match else ""


def arxiv_entries(xml: str) -> list[Paper]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    result = []
    for entry in ET.fromstring(xml).findall("a:entry", ns):
        link = entry.findtext("a:id", "", ns).replace("http://", "https://")
        title = " ".join(entry.findtext("a:title", "", ns).split())
        if not link.startswith("https://arxiv.org/abs/") or not title:
            continue
        result.append(
            Paper(
                id=identity(link),
                title=title,
                source="arxiv",
                authors=[e.findtext("a:name", "", ns) for e in entry.findall("a:author", ns)],
                year=publication_year(entry.findtext("a:published", "", ns)[:4]),
                url=link,
                pdf_url=link.replace("/abs/", "/pdf/"),
                abstract=entry.findtext("a:summary", "", ns),
            )
        )
    return result


def identity(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def publication_year(value):
    text = str(value or "")
    return int(text) if re.fullmatch(r"[0-9]{4}", text) else None


class CitationTags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.authors = []

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        fields = dict(attrs)
        name = fields.get("name") or ""
        content = (fields.get("content") or "").strip()
        if name == "citation_author" and content:
            self.authors.append(content)
        elif name.startswith("citation_"):
            self.values[name] = content


def website_paper(identifier: str, html: str) -> Paper | None:
    parser = CitationTags()
    parser.feed(html)
    meta = parser.values
    title = meta.get("citation_title")
    abstract = meta.get("citation_abstract")
    year = publication_year(meta.get("citation_date", "")[:4])
    if (
        not title
        or not abstract
        or not year
        or meta.get("citation_arxiv_id") != identifier
        or arxiv_id(meta.get("citation_pdf_url", "")) != identifier
    ):
        return None
    link = "https://arxiv.org/abs/" + identifier
    return Paper(
        id=identity(link),
        title=" ".join(title.split()),
        authors=parser.authors,
        year=year,
        source="arxiv",
        url=link,
        pdf_url="https://arxiv.org/pdf/" + identifier,
        abstract=abstract,
    )
