"""Synthetic, self-contained fixtures for all desktop import formats."""

import struct
import zipfile

import pytest

from mempalace_evolve import MemPalace, document_import as docs
from mempalace_evolve.desktop import DesktopError, DesktopStore


def _docx(path, xml=None):
    body = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t>学期</w:t></w:r><w:r><w:t>计划</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>表格文字</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      </w:body>
    </w:document>"""
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("word/document.xml", xml or body)
        package.writestr("word/embeddings/unused.txt", "do not import this")
        package.writestr("word/vbaProject.bin", "not text")


def _pdf(path, *, encrypted=False, blank=False):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(600, 800)
    if encrypted:
        writer.encrypt("only for this test")
    if not blank:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 12 Tf 25 500 Td (Astronomy project) Tj ET")
        page[NameObject("/Contents")] = content
    writer.write(str(path))


def _doc(path):
    """Build a minimal 512-byte-sector CFB container, Word FIB and two text pieces."""
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    head = bytearray(512)
    head[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into("<5H", head, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<9I", head, 40, 0, 1, 1, 0, 4096, end, 0, end, 0)
    struct.pack_into("<109I", head, 76, 0, *([free] * 108))
    fat = [free] * 128
    fat[0:2] = [0xFFFFFFFD, end]
    for first in (2, 10):
        fat[first : first + 8] = [*range(first + 1, first + 8), end]

    def entry(label, kind, start, size, left=free, child=free):
        data = bytearray(128)
        name = (label + "\x00").encode("utf-16le")
        data[: len(name)] = name
        struct.pack_into("<HBB3I", data, 64, len(name), kind, 1, left, free, child)
        struct.pack_into("<IQ", data, 116, start, size)
        return data

    directory = (
        entry("Root Entry", 5, end, 0, child=1)
        + entry("WordDocument", 2, 2, 4096, left=2)
        + entry("1Table", 2, 10, 4096)
        + bytes(128)
    )
    word = bytearray(4096)
    word[:4] = b"\xec\xa5\xc1\x00"
    struct.pack_into("<H", word, 10, 0x0200)
    first = b"Report "
    second = "旧版正文\r"
    n = len(first) + len(second)
    struct.pack_into("<I", word, 76, n)
    word[1024 : 1024 + len(first)] = first
    word[2048 : 2048 + 2 * len(second)] = second.encode("utf-16le")
    table = bytearray(4096)
    struct.pack_into("<BI3I", table, 0, 2, 28, 0, len(first), n)
    struct.pack_into("<I", table, 19, 0x40000000 + 2 * 1024)
    struct.pack_into("<I", table, 27, 2048)
    struct.pack_into("<II", word, 418, 0, 33)
    path.write_bytes(head + struct.pack("<128I", *fat) + directory + word + table)


@pytest.fixture
def load(palace):
    return lambda *paths, **params: DesktopStore(palace).dispatch(
        {"op": "import_documents", "paths": list(map(str, paths)), **params}
    )


def test_docx_pdf_doc_and_text_as_one_batch(tmp_path, palace, load):
    md, txt, docx, pdf, doc = [
        tmp_path / name for name in ("工作.MD", "旧编码.txt", "会议.docx", "课程.pdf", "档案.doc")
    ]
    md.write_text("# 记录\n项目安排", encoding="utf-8-sig")
    txt.write_bytes("数据备份".encode("gb18030"))
    _docx(docx)
    _doc(doc)
    _pdf(pdf)
    paths = (md, txt, docx, pdf, doc)
    result = load(*paths)
    assert result["count"] == 5, result["message"]
    assert len(result["files"]) == 5
    records = {i["source_file"]: i for i in palace.export()["memories"]}
    assert records[md.name]["content"] == "# 记录\n项目安排"
    assert records[txt.name]["content"] == "数据备份"
    assert records[docx.name]["content"] == "学期计划\n表格文字"
    assert records[pdf.name]["content"] == "Astronomy project"
    assert records[doc.name]["content"] == "Report 旧版正文"
    for name, item in records.items():
        assert item["room"] == "文档"
        assert item["metadata"]["chunk_index"] == 0
        assert len(item["metadata"]["document_sha256"]) == 64
        assert item["metadata"]["tags"] == name
    result = load(*paths)
    assert result["count"] == 0 and result["skipped"] == 5
    assert len(palace.export()["memories"]) == 5
    assert load(md, room="另一个分类")["count"] == 1
    with MemPalace(palace.path, wing="another") as other:
        assert docs.dispatch(DesktopStore(other), {"paths": [str(md)]})["count"] == 1


def test_long_lines_chunked_and_utf16_preserved(tmp_path, palace, load):
    path = tmp_path / "日志.txt"
    path.write_text("甲" * 900 + "乙" * 900 + "丙" * 140, encoding="utf-16")
    result = load(path, path, room="项目")
    assert (result["count"], result["skipped"]) == (3, 3)
    records = sorted(palace.export()["memories"], key=lambda r: r["metadata"]["chunk_index"])
    assert [len(r["content"]) for r in records] == [900, 900, 140]
    assert "".join(r["content"] for r in records) == path.read_text(encoding="utf-16")


def test_errors_are_per_file_and_no_xml_expansion(tmp_path, load, palace):
    dtd = tmp_path / "invalid.docx"
    _docx(dtd, '<!DOCTYPE doc [<!ENTITY data "not allowed">]><doc>&data;</doc>')
    pdf = tmp_path / "scan.pdf"
    _pdf(pdf, blank=True)
    private = tmp_path / "private.pdf"
    _pdf(private, encrypted=True)
    text = tmp_path / "notes.txt"
    text.write_text("可导入内容", encoding="utf-8")
    old = tmp_path / "broken.doc"
    old.write_bytes(b"broken")
    invalid = tmp_path / "program.exe"
    invalid.write_text("not a document", encoding="ascii")
    result = load(dtd, pdf, private, old, invalid, tmp_path / "missing.md", text)
    assert result["count"] == 1 and sum(bool(i["error"]) for i in result["files"]) == 6
    assert "OCR" in result["files"][1]["error"]
    assert "未加密" in result["files"][2]["error"]
    assert palace.export()["memories"][0]["content"] == "可导入内容"


def test_import_limits_and_relative_paths(tmp_path, load, monkeypatch):
    file = tmp_path / "sample.txt"
    file.write_bytes(b"123456")
    monkeypatch.setattr(docs, "MAX_BYTES", 5)
    assert load(file)["files"][0]["error"]
    assert load("relative.md")["files"][0]["error"]
    with pytest.raises(DesktopError):
        load()
    with pytest.raises(DesktopError):
        load(*([file] * 51))
    with pytest.raises(DesktopError):
        load(file, room="   ")
