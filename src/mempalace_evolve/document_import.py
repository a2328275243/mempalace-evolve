"""Read local documents as inert text and add deduplicated, source-labelled memories."""

from __future__ import annotations

import codecs
import hashlib
import re
import struct
import zipfile
from io import BytesIO
from pathlib import Path
from uuid import uuid4

MAX_FILES = 50
MAX_BYTES = 32 * 1024 * 1024
MAX_CHARACTERS = 1_000_000
CHUNK_SIZE = 900
EXTENSIONS = {".txt", ".md", ".markdown", ".doc", ".docx", ".pdf"}


class DocumentError(ValueError):
    """A user-facing message for one rejected document."""


def _decode(data: bytes) -> str:
    encodings = ("utf-8-sig", "gb18030")
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings = ("utf-32",)
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ("utf-16",)
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            break
        return text
    raise DocumentError("文本编码无法识别，请另存为 UTF-8。")


def _docx(data: bytes) -> str:
    from defusedxml.ElementTree import fromstring

    # Read just the document body. Do not extract or follow package relationships.
    with zipfile.ZipFile(BytesIO(data)) as package:
        info = package.getinfo("word/document.xml")
        if info.file_size > MAX_BYTES:
            raise DocumentError("Word 正文过大，请分成较小的文件。")
        root = fromstring(package.read(info), forbid_dtd=True)
    ns = root.tag.partition("}")[0] + "}"
    parts = []
    for paragraph in root.iter(ns + "p"):
        line = []
        for node in paragraph.iter():
            if node.tag == ns + "t":
                line.append(node.text or "")
            elif node.tag == ns + "tab":
                line.append("\t")
            elif node.tag in (ns + "br", ns + "cr"):
                line.append("\n")
        parts.append("".join(line))
    return "\n".join(parts)


def _word_pieces(word: bytes, table: bytes) -> str:
    """Decode the main story of a Word 97–2003 file per [MS-DOC] §2.4.1."""
    invalid = "无法读取旧版 Word 正文，请另存为 .docx。"
    if len(word) < 426 or word[:2] != b"\xec\xa5":
        raise DocumentError(invalid)
    # FibRgLw97.ccpText and FibRgFcLcb97.fcClx/lcbClx
    length = struct.unpack_from("<I", word, 76)[0]
    if length > MAX_CHARACTERS:
        raise DocumentError("Word 正文过长，请分成较小的文件。")
    start, size = struct.unpack_from("<II", word, 418)
    if start + size > len(table):
        raise DocumentError(invalid)
    clx = table[start : start + size]
    pos = 0
    while pos < size and clx[pos] == 1:  # skip formatting runs (Prc)
        pos += 3 + struct.unpack_from("<H", clx, pos + 1)[0]
    if pos + 5 > size or clx[pos] != 2:
        raise DocumentError(invalid)
    piece_size = struct.unpack_from("<I", clx, pos + 1)[0]
    n, rest = divmod(piece_size - 4, 12)
    if rest or not 0 < n <= 100_000 or pos + 5 + piece_size > size:
        raise DocumentError(invalid)
    plc = memoryview(clx)[pos + 5 :]
    text = []
    last = 0
    for index in range(n):
        cp, end = struct.unpack_from("<II", plc, 4 * index)
        if cp != last or end < cp:
            raise DocumentError(invalid)
        last = min(end, length)
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * index + 2)[0]
        compressed = bool(fc & 0x40000000)
        offset = (fc & 0x3FFFFFFF) // (2 if compressed else 1)
        stop = offset + (last - cp) * (1 if compressed else 2)
        if stop > len(word):
            raise DocumentError(invalid)
        text.append(word[offset:stop].decode("cp1252" if compressed else "utf-16le"))
        if last == length:
            break
    if last != length:
        raise DocumentError(invalid)
    # Discard field instructions (including link targets), preserving displayed text.
    return re.sub(r"\x13[^\x14\x15]*[\x14\x15]|\x15", "", "".join(text)).replace("\x07", "\n")


def _doc(data: bytes) -> str:
    import olefile

    # Never automate Word or activate embedded objects.
    with olefile.OleFileIO(BytesIO(data)) as document:
        word = document.openstream("WordDocument").read(MAX_BYTES + 1)
        flags = struct.unpack_from("<H", word, 10)[0]
        if flags & 0x8100:
            raise DocumentError("请先用 Word 将文档另存为未加密的 .docx 文件。")
        table = document.openstream("1Table" if flags & 0x0200 else "0Table")
        return _word_pieces(word, table.read(MAX_BYTES + 1))


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise DocumentError("请先另存为未加密的 PDF。")
    if len(reader.pages) > 500:
        raise DocumentError("PDF 超过 500 页，请拆分后导入。")
    pages, total = [], 0
    for page in reader.pages:
        text = page.extract_text() or ""
        total += len(text)
        if total > MAX_CHARACTERS:
            raise DocumentError("PDF 正文过长，请拆分后导入。")
        pages.append(text)
    return "\n\n".join(pages)


def _chunks(text: str):
    """Prefer natural boundaries and bound even a document with no line breaks."""
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            for boundary in ("\n", "。", "！", "？", ". ", " "):
                split = text.rfind(boundary, start + CHUNK_SIZE // 2, end)
                if split >= 0:
                    end = split + len(boundary)
                    break
        chunk = text[start:end].strip()
        if chunk:
            yield chunk
        start = end


def _read(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower()
    if ext not in EXTENSIONS:
        raise DocumentError("仅支持 TXT、Markdown、PDF、DOCX 和 DOC。")
    if not path.is_absolute() or not path.is_file():
        raise DocumentError("找不到文件，请重新选择。")
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise DocumentError("文件超过 32 MiB，请拆分后导入。")
    try:
        text = {".pdf": _pdf, ".docx": _docx, ".doc": _doc}.get(ext, _decode)(data)
    except DocumentError:
        raise
    except Exception as exc:
        # File parsers can expose filenames and parts of content in diagnostics.
        hint = "请另存为 .docx。" if ext in {".doc", ".docx"} else "请检查文件是否损坏。"
        raise DocumentError("无法解析文件，" + hint) from exc
    text = re.sub(r"[\x00-\x08\x0e-\x1f]", "", text).replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise DocumentError("未识别到可复制的文字，扫描件请先做 OCR。")
    if len(text) > MAX_CHARACTERS:
        raise DocumentError("正文超过 100 万字，请拆分后导入。")
    return text, hashlib.sha256(data).hexdigest()


def dispatch(store, request: dict) -> dict:
    """Import files independently, reporting partial results and idempotent retries."""
    from mempalace_evolve.desktop import DesktopError, _prepare

    paths = request.get("paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_FILES:
        raise DesktopError(f"请一次选择 1 到 {MAX_FILES} 个文件。")
    if not all(isinstance(p, str) for p in paths):
        raise DesktopError("文件路径无效，请重新选择。")
    room = request.get("room") or "文档"
    if not isinstance(room, str) or not room.strip() or len(room.strip()) > 100:
        raise DesktopError("请输入 1 到 100 个字符的分类名称。")
    room = room.strip()
    seen = {text for _, text, meta in store._records() if meta.get("room") == room}
    files, errors = [], []
    for source in paths:
        path = Path(source)
        result = {"name": path.name, "count": 0, "skipped": 0, "error": ""}
        files.append(result)
        try:
            text, fingerprint = _read(path)
            pending = {}
            for index, chunk in enumerate(_chunks(text)):
                if chunk in seen or chunk in pending:
                    result["skipped"] += 1
                    continue
                meta = {
                    "source_file": path.name,
                    "document_sha256": fingerprint,
                    "chunk_index": index,
                    "added_by": "desktop_import",
                    "tags": path.name.replace(",", "，"),
                }
                pending[chunk] = _prepare(chunk, room, store.wing, meta)
            batch_items = list(pending.items())
            for start in range(0, len(batch_items), 32):
                batch = batch_items[start : start + 32]
                store.collection.add(
                    ids=[f"drawer_document_{uuid4().hex}" for _ in batch],
                    documents=[part for part, _ in batch],
                    metadatas=[meta for _, meta in batch],
                )
                seen.update(part for part, _ in batch)
                result["count"] += len(batch)
        except DocumentError as exc:
            result["error"] = str(exc)
        except OSError:
            result["error"] = "无法读取文件，请检查路径或权限。"
        except Exception:
            result["error"] = "保存遇到问题，已写入的片段会保留，可再次导入。"
        if result["error"]:
            errors.append(f"{path.name}：{result['error']}")
    count = sum(r["count"] for r in files)
    skipped = sum(r["skipped"] for r in files)
    message = f"处理 {len(files)} 个文件，新增 {count} 条记忆，跳过 {skipped} 个重复片段。"
    if errors:
        message += f"\n{len(errors)} 个文件未完整导入。\n" + "\n".join(errors[:3])
    return {"count": count, "skipped": skipped, "files": files, "message": message}
