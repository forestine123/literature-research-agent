"""从浏览器实际使用的响应头解析下载名。"""

from email.message import Message
from io import BytesIO
from zipfile import ZipFile

import pymupdf
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.exporting import download_headers, pdf_filename
from litresearch.workbench.schemas import Request
from litresearch.workbench.store import Store


def filename(headers):
    message = Message()
    message["Content-Disposition"] = headers["Content-Disposition"]
    assert message.get_content_disposition() == "attachment"
    return message.get_filename()


def test_download_names_follow_the_paper_title(tmp_path):
    store = Store(tmp_path)
    topic = "Transformer 压缩: 质量/速度的权衡?"
    tid = store.create(Request(topic=topic))
    store.checkpoint(
        tid, {"report": f"# {topic}\n\n## 摘要\n\n摘要内容", "papers": [], "evidence": []}, "write"
    )
    store.status(tid, "completed")
    with TestClient(create_app(tmp_path)) as client:
        for fmt in ("pdf", "md", "html", "json"):
            response = client.get(f"/api/tasks/{tid}/export/{fmt}").raise_for_status()
            assert filename(response.headers) == f"Transformer 压缩： 质量／速度的权衡？.{fmt}"
    assert store.get(tid)["topic"] == topic


def test_file_names_are_portable_and_keep_suffixes():
    assert filename(download_headers("CON", "md")) == "_CON.md"
    assert filename(download_headers("... ", "html")) == "文献综述.html"
    assert filename(download_headers("比较.PDF", "pdf")) == "比较.pdf"
    assert filename(download_headers("BERT + RAG 25%", "pdf")) == "BERT + RAG 25%.pdf"
    assert pdf_filename({"title": "研究资料.pdf.pdf"}) == "研究资料.pdf"
    assert pdf_filename({"title": "LPT1.结果"}) == "_LPT1.结果.pdf"
    unsafe = "../深度学习" + chr(0) + '\r\n"\\<>:|?*' + "研究" * 200
    for name in (
        filename(download_headers(unsafe, "zip")),
        f"15 - {pdf_filename({'title': unsafe})}",
    ):
        assert len(name.encode("utf-8")) <= 255
        assert not set(name).intersection('<>:"/\\|?*\r\n\x00')
        assert name.endswith(("-参考文献.zip", ".pdf")) and "研究" in name


def test_source_download_matches_library_order_and_individual_pdfs(tmp_path):
    store = Store(tmp_path)
    tid = store.create(Request(topic="文献编号验证"))
    ids = [ch * 16 for ch in "abc"]
    folder = tmp_path / "tasks" / tid / "papers"
    folder.mkdir(parents=True, exist_ok=True)
    for number in (1, 3):
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), f"paper {number}")
            pdf.save(folder / f"{ids[number - 1]}.pdf")
    state = {
        "report": "# 文献编号验证\n\n## 结论\n\n比较两篇研究。",
        "papers": [{"id": pid, "title": "文献"} for pid in ids],
        "readings": {pid: {"level": "excluded" if pid == ids[1] else "fulltext"} for pid in ids},
    }
    store.checkpoint(tid, state, "write")
    store.status(tid, "completed")
    with TestClient(create_app(tmp_path)) as client:
        path = f"/api/tasks/{tid}"
        response = client.get(path + "/export/sources").raise_for_status()
        assert filename(response.headers) == "文献编号验证-参考文献.zip"
        with ZipFile(BytesIO(response.content)) as archive:
            assert archive.namelist() == ["01 - 文献.pdf", "03 - 文献.pdf"]
            for number in (1, 3):
                original = client.get(
                    f"{path}/papers/{ids[number - 1]}/pdf?download=true"
                ).raise_for_status()
                assert filename(original.headers) == "文献.pdf"
                assert archive.read(f"{number:02d} - 文献.pdf") == original.content
