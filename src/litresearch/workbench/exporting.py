"""可离线阅读和打印的成品报告，不加载外部脚本或样式。"""

import html
import re
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import quote
from zipfile import ZipFile

from .manuscript import CITATION, inline_text, manuscript_tokens


def filename_stem(title: str, fallback: str) -> str:
    """保留标题，在浏览器和 ZIP 中统一处理 Windows 禁用字符、设备名和长度。"""
    title = " ".join(title.split())
    title = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", title)
    title = title.translate(str.maketrans('<>:"/\\|?*', "＜＞：＂／＼｜？＊")).strip(" .")
    title = re.sub(r"(?:\.(?:pdf|md|html?|json|zip))+$", "", title, flags=re.I).strip(" .")
    # 为编号、后缀和多字节字符留出空间。
    title = title[:150].encode("utf-8")[:220].decode("utf-8", "ignore").rstrip(" .")
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", title.partition(".")[0].rstrip(), re.I):
        title = "_" + title
    return title or fallback


def download_headers(topic: str, extension: str) -> dict[str, str]:
    stem = filename_stem(topic, "文献综述")
    suffix = "-参考文献.zip" if extension == "zip" else f".{extension}"
    encoded = quote(stem + suffix, safe="")
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"}


def pdf_filename(paper):
    return filename_stem(paper.get("title") or "", "文献原文") + ".pdf"


def source_archive(sources):
    """按文献库顺序编号。同名不覆盖，避免在内存中拼接多篇 PDF。"""
    with TemporaryFile() as stream:
        with ZipFile(stream, "w") as archive:
            for number, path, paper in sources:
                archive.write(path, f"{number:02d} - {pdf_filename(paper)}")
        stream.seek(0)
        while chunk := stream.read(1024 * 256):
            yield chunk


def report_fragment(markdown, state):
    """网页与独立 HTML 直接复用同一份正文。工作台可额外拦截引文并打开证据。"""
    parser, tokens, targets = manuscript_tokens(markdown, state)
    evidence = state.get("evidence", [])

    def link(match):
        number = int(match[1])
        if number > len(evidence):
            return match[0]
        key = html.escape(evidence[number - 1]["id"], quote=True)
        href = "#" + targets.get(number, key)
        return f'<a href="{href}" data-evidence="{key}">{match[0]}</a>'

    def render_text(renderer, items, index, options, env):
        return CITATION.sub(link, html.escape(items[index].content, quote=False))

    parser.add_render_rule("text", render_text)
    toc = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            anchor = f"section-{len(toc) + 1}"
            token.attrSet("id", anchor)
            toc.append((anchor, inline_text(tokens[index + 1]), token.tag))
    body = parser.renderer.render(tokens, parser.options, {})
    return body, toc


def report_html(title, markdown, state=None):
    body, toc = report_fragment(markdown, state or {})
    links = "".join(
        f'<li><a href="#{anchor}">{html.escape(text)}</a></li>'
        for anchor, text, tag in toc
        if tag == "h2"
    )
    styles = Path(__file__).with_name("manuscript.css").read_text(encoding="utf-8")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
*{{box-sizing:border-box}}
body{{margin:0;color:#1b1c20;font:14px "Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:920px;margin:auto;padding:36px clamp(22px,3.1vw,62px) 96px}}
h1,h2,h3,h4,p,blockquote{{margin:0}}
nav{{color:#64666f;line-height:1.8;margin-bottom:20px}}
summary{{width:fit-content;cursor:pointer}}
nav a{{color:#4056a1;text-decoration:none;overflow-wrap:anywhere}}
{styles}
@media(max-width:740px){{main{{padding:24px 17px 72px}}}}
@media print{{
  @page{{size:A4;margin:18mm}}
  main{{margin:0;padding:0;max-width:none}}
  nav{{display:none}}
  h1,h2,h3{{break-after:avoid}}
  tr{{break-inside:avoid}}
  thead{{display:table-header-group}}
  .report table{{display:table;width:100%;table-layout:fixed;font-size:9pt}}
  .report th,.report td,.report table td:first-child{{min-width:0;padding:5px}}
  .report pre{{max-height:none;overflow:visible}}
}}
</style></head><body><main><nav aria-label="目录"><details><summary>章节目录</summary><ol>{links}</ol></details></nav><article class="report">{body}</article></main></body></html>"""
