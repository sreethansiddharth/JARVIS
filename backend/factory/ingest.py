"""Document validation and text extraction for the Agent Factory.

Supported: PDF with extractable text, DOCX, XLSX, CSV, TXT, Markdown, JSON. Anything else, or a file that is
encrypted, corrupt, oversized or has no text, fails with a plain message. Office files are read with the standard
library (zip + XML) under strict size limits, so a crafted archive can't exhaust memory.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from xml.etree import ElementTree as ET

SUPPORTED = {"pdf": "PDF", "docx": "Word document", "xlsx": "Excel workbook", "csv": "CSV", "txt": "text",
             "md": "Markdown", "json": "JSON"}
TEXT_EXTS = ("csv", "txt", "md", "json")
MAX_UNZIPPED_BYTES = 60 * 1024 * 1024  # all XML read from one Office file
MAX_ZIP_ENTRIES = 2000
MAX_EXTRACTED_CHARS = 2_000_000
MAX_XLSX_ROWS = 20_000
CHUNK_CHARS = 1200
FILENAME_RE = re.compile(r"[^A-Za-z0-9._ ()-]+")

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


class IngestError(Exception):
    """A user-presentable reason the file was refused or could not be read."""


def clean_filename(name: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1].strip()
    base = FILENAME_RE.sub("_", base)[:120].strip(" .")
    if not base or "." not in base:
        raise IngestError("The file needs a name with an extension, e.g. invoices.csv.")
    return base


def extension(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext == "markdown":
        ext = "md"
    if ext not in SUPPORTED:
        raise IngestError(f"'.{ext}' files are not supported. Supported: {', '.join('.' + e for e in SUPPORTED)}. "
                          "Scanned PDFs, images, audio and video are not supported yet.")
    return ext


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate(data: bytes, ext: str, max_bytes: int) -> None:
    """Size and file-signature checks. Raises IngestError."""
    if not data:
        raise IngestError("The file is empty.")
    if len(data) > max_bytes:
        raise IngestError(f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit.")
    if ext == "pdf" and not data.lstrip()[:5] == b"%PDF-":
        raise IngestError("This is not a valid PDF file.")
    if ext in ("docx", "xlsx") and not data[:4] == b"PK\x03\x04":
        raise IngestError(f"This is not a valid {SUPPORTED[ext]} (.{ext}) file.")
    if ext in TEXT_EXTS and b"\x00" in data[:65536]:
        raise IngestError("This file contains binary data, not text.")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise IngestError("The text encoding could not be read (save it as UTF-8).")


# ---------------------------------------------------------------- Office files
def _zip_reader(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise IngestError("The file is corrupt (not a readable Office file).") from None
    infos = z.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise IngestError("The file has too many parts to process safely.")
    if any(i.flag_bits & 0x1 for i in infos):
        raise IngestError("The file is encrypted or password-protected.")
    return z


class _Budget:
    def __init__(self) -> None:
        self.left = MAX_UNZIPPED_BYTES

    def read(self, z: zipfile.ZipFile, name: str) -> bytes:
        try:
            info = z.getinfo(name)
        except KeyError:
            raise IngestError("The file is missing required parts (it may be corrupt).") from None
        if info.file_size > self.left:
            raise IngestError("The file expands to too much data to process safely.")
        with z.open(info) as f:
            out = f.read(self.left + 1)  # never trust the declared size alone
        if len(out) > self.left:
            raise IngestError("The file expands to too much data to process safely.")
        self.left -= len(out)
        return out


def _xml(raw: bytes) -> ET.Element:
    if b"<!DOCTYPE" in raw[:2048] or b"<!ENTITY" in raw[:4096]:
        raise IngestError("The file contains XML features that are not allowed.")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        raise IngestError("The file is corrupt (its XML could not be read).") from None


def extract_docx(data: bytes) -> list[tuple[str, str]]:
    z = _zip_reader(data)
    if "word/document.xml" not in z.namelist():
        if "EncryptedPackage" in z.namelist():
            raise IngestError("The file is encrypted or password-protected.")
        raise IngestError("This is not a Word document (.docx).")
    root = _xml(_Budget().read(z, "word/document.xml"))
    paras = []
    for p in root.iter(f"{W_NS}p"):
        text = "".join(t.text or "" for t in p.iter(f"{W_NS}t")).strip()
        if text:
            paras.append(text)
    return [("\n".join(paras), "document")]


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref or "A")
    n = 0
    for ch in letters.group(0) if letters else "A":
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def extract_xlsx(data: bytes) -> list[tuple[str, str]]:
    z = _zip_reader(data)
    names = set(z.namelist())
    if "xl/workbook.xml" not in names:
        if "EncryptedPackage" in names:
            raise IngestError("The file is encrypted or password-protected.")
        raise IngestError("This is not an Excel workbook (.xlsx).")
    budget = _Budget()
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in _xml(budget.read(z, "xl/sharedStrings.xml")).iter(f"{S_NS}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{S_NS}t")))
    wb = _xml(budget.read(z, "xl/workbook.xml"))
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for rel in _xml(budget.read(z, "xl/_rels/workbook.xml.rels")):
            rels[rel.get("Id")] = rel.get("Target", "")
    segments = []
    rows_total = 0
    for sheet in wb.iter(f"{S_NS}sheet"):
        target = rels.get(sheet.get(f"{R_NS}id"), "")
        path = "xl/" + target.lstrip("/").removeprefix("xl/") if target else ""
        if path not in names:
            continue
        rows = []
        for row in _xml(budget.read(z, path)).iter(f"{S_NS}row"):
            cells: dict[int, str] = {}
            for c in row.iter(f"{S_NS}c"):
                t, v = c.get("t"), c.find(f"{S_NS}v")
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{S_NS}t"))
                elif v is None or v.text is None:
                    continue
                elif t == "s":
                    i = int(v.text) if v.text.isdigit() else -1
                    val = shared[i] if 0 <= i < len(shared) else ""
                else:
                    val = v.text
                cells[_col_index(c.get("r", ""))] = val
            if cells:
                rows.append(",".join(_csv_cell(cells.get(i, "")) for i in range(max(cells) + 1)))
            rows_total += 1
            if rows_total > MAX_XLSX_ROWS:
                raise IngestError(f"The workbook has more than {MAX_XLSX_ROWS} rows; split it into smaller files.")
        if rows:
            segments.append(("\n".join(rows), f"sheet {sheet.get('name', '?')}"))
    return segments


def _csv_cell(v: str) -> str:
    return f'"{v.replace(chr(34), chr(34) * 2)}"' if any(c in v for c in ',"\n') else v


def extract_pdf(data: bytes) -> list[tuple[str, str]]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError:
        raise IngestError("PDF support needs the 'pypdf' package (pip install -r requirements.txt).") from None
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IngestError("The PDF is encrypted or password-protected.")
        pages = []
        total = 0
        for i, page in enumerate(reader.pages):
            text = (page.extract_text() or "").strip()
            total += len(text)
            if text:
                pages.append((text, f"page {i + 1}"))
            if total > MAX_EXTRACTED_CHARS:
                break
    except IngestError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError):
        raise IngestError("The PDF is corrupt and could not be read.") from None
    if not pages:
        raise IngestError("No text could be extracted. It may be a scanned PDF; OCR is not supported yet.")
    return pages


def extract_text_file(data: bytes, ext: str) -> list[tuple[str, str]]:
    text = _decode(data)
    if ext == "json":
        try:
            text = json.dumps(json.loads(text), indent=1, ensure_ascii=False)
        except ValueError:
            raise IngestError("The JSON file is not valid JSON.") from None
    if ext == "csv":
        try:
            rows = list(csv.reader(io.StringIO(text)))
        except csv.Error:
            raise IngestError("The CSV file could not be parsed.") from None
        if not rows:
            raise IngestError("The CSV file has no rows.")
    return [(text, "file")]


def extract(data: bytes, ext: str) -> list[tuple[str, str]]:
    """[(text, location)] for the file. Raises IngestError."""
    if ext == "pdf":
        segments = extract_pdf(data)
    elif ext == "docx":
        segments = extract_docx(data)
    elif ext == "xlsx":
        segments = extract_xlsx(data)
    else:
        segments = extract_text_file(data, ext)
    segments = [(t.strip(), loc) for t, loc in segments if t and t.strip()]
    if not segments:
        raise IngestError("The file contains no readable text.")
    if sum(len(t) for t, _ in segments) > MAX_EXTRACTED_CHARS:
        raise IngestError(f"The file has more than {MAX_EXTRACTED_CHARS:,} characters of text; split it up.")
    return segments


def chunk(segments: list[tuple[str, str]], size: int = CHUNK_CHARS) -> list[tuple[str, str]]:
    """Split into ~size-char chunks on line breaks, keeping each chunk's location (page / sheet / lines)."""
    out: list[tuple[str, str]] = []
    for text, loc in segments:
        lines = text.split("\n")
        buf: list[str] = []
        start = 1
        n = 0
        for i, line in enumerate(lines, 1):
            while len(line) > size:  # one very long line
                if buf:
                    out.append(("\n".join(buf), _loc(loc, start, i - 1)))
                    buf, n = [], 0
                out.append((line[:size], _loc(loc, i, i)))
                line = line[size:]
                start = i
            if buf and n + len(line) > size:
                out.append(("\n".join(buf), _loc(loc, start, i - 1)))
                buf, n, start = [], 0, i
            buf.append(line)
            n += len(line) + 1
        if "".join(buf).strip():
            out.append(("\n".join(buf), _loc(loc, start, len(lines))))
    return [(c.strip(), loc) for c, loc in out if c.strip()]


def _loc(base: str, a: int, b: int) -> str:
    rng = f"line {a}" if a >= b else f"lines {a}-{b}"
    return rng if base in ("file", "document") else f"{base}, {rng}"
