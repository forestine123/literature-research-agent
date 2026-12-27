"""可离线阅读和打印的成品报告，不加载外部脚本或样式。"""

import html
import re
from tempfile import TemporaryFile
from urllib.parse import quote
from zipfile import ZipFile

from markdown_it import MarkdownIt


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
            for number, (path, paper) in enumerate(sources, 1):
                archive.write(path, f"{number:02d} - {pdf_filename(paper)}")
        stream.seek(0)
        while chunk := stream.read(1024 * 256):
            yield chunk


def report_html(title, markdown):
    parser = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
    tokens = parser.parse(markdown)
    toc = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            anchor = f"section-{len(toc) + 1}"
            token.attrSet("id", anchor)
            toc.append((anchor, tokens[index + 1].content, token.tag))
    body = parser.renderer.render(tokens, parser.options, {})
    links = "".join(
        f'<li><a href="#{anchor}">{html.escape(text)}</a></li>'
        for anchor, text, tag in toc
        if tag == "h2"
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
body{{margin:0;background:#f2f5fa;color:#24334b;font:16px/1.9 "Microsoft YaHei",sans-serif}}
main{{max-width:1000px;margin:32px auto;background:white;padding:48px;box-sizing:border-box}}
h1{{font-size:28px}}h2{{font-size:22px;border-bottom:1px solid #dce3ee;padding-bottom:8px;margin-top:36px}}h3{{font-size:18px}}
nav{{background:#f5f8fd;padding:18px 24px}}a{{color:#3658b5;overflow-wrap:anywhere}}p,li{{overflow-wrap:anywhere}}
table{{border-collapse:collapse;width:100%;font-size:12px;table-layout:fixed}}th,td{{border:1px solid #ccd6e4;padding:9px;vertical-align:top;overflow-wrap:anywhere}}th{{background:#edf2fa}}
blockquote{{border-left:3px solid #9aafd4;margin:16px 0;padding-left:16px}}pre{{white-space:pre-wrap}}
@media(max-width:700px){{main{{margin:0;padding:20px}}table{{font-size:10px}}}}
@media print{{@page{{size:A4;margin:18mm}}body{{background:white;font-size:11pt}}main{{margin:0;padding:0;max-width:none}}h1,h2,h3{{break-after:avoid}}tr{{break-inside:avoid}}thead{{display:table-header-group}}nav{{break-after:page}}}}
</style></head><body><main><nav aria-label="目录"><b>目录</b><ol>{links}</ol></nav>{body}</main></body></html>"""
