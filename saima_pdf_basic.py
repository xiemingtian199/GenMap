"""Small dependency-free fallback for extracting embedded PDF text.

This is deliberately labelled low quality: it does not perform OCR or layout
analysis.  It exists so Saima intake can still build page-level Markdown when
MinerU and optional PDF libraries are unavailable.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path
from typing import List, Tuple, Union


_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_PAGE_RE = re.compile(rb"/Type\s*/Page\b")
_TEXT_TOKEN_RE = re.compile(
    rb"(\((?:\\.|[^\\()])*(?:\((?:\\.|[^\\()])*\)(?:\\.|[^\\()])*)*\)|<(?!<)[0-9A-Fa-f\s]+>(?!>))\s*Tj\b"
    rb"|\[(.*?)\]\s*TJ\b",
    re.S,
)
_ARRAY_TOKEN_RE = re.compile(rb"\((?:\\.|[^\\()])*\)|<(?!<)[0-9A-Fa-f\s]+>(?!>)")


def _decode_pdf_bytes(value: bytes) -> str:
    if value.startswith(b"\xfe\xff"):
        return value[2:].decode("utf-16-be", errors="replace")
    if value.startswith(b"\xff\xfe"):
        return value[2:].decode("utf-16-le", errors="replace")
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            continue
    return value.decode("latin-1", errors="replace")


def _literal_bytes(token: bytes) -> bytes:
    body = token[1:-1]
    output = bytearray()
    index = 0
    escapes = {
        ord("n"): ord("\n"),
        ord("r"): ord("\r"),
        ord("t"): ord("\t"),
        ord("b"): ord("\b"),
        ord("f"): ord("\f"),
        ord("("): ord("("),
        ord(")"): ord(")"),
        ord("\\"): ord("\\"),
    }
    while index < len(body):
        current = body[index]
        if current != 0x5C:
            output.append(current)
            index += 1
            continue
        index += 1
        if index >= len(body):
            break
        current = body[index]
        if current in (0x0D, 0x0A):
            if current == 0x0D and index + 1 < len(body) and body[index + 1] == 0x0A:
                index += 1
            index += 1
            continue
        if current in escapes:
            output.append(escapes[current])
            index += 1
            continue
        if 0x30 <= current <= 0x37:
            digits = bytearray([current])
            index += 1
            while index < len(body) and len(digits) < 3 and 0x30 <= body[index] <= 0x37:
                digits.append(body[index])
                index += 1
            output.append(int(digits.decode("ascii"), 8) & 0xFF)
            continue
        output.append(current)
        index += 1
    return bytes(output)


def _token_text(token: bytes) -> str:
    if token.startswith(b"("):
        raw = _literal_bytes(token)
    else:
        compact = re.sub(rb"\s+", b"", token[1:-1])
        if len(compact) % 2:
            compact += b"0"
        try:
            raw = bytes.fromhex(compact.decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            return ""
    return _decode_pdf_bytes(raw).replace("\x00", "").strip()


def _stream_text(stream: bytes) -> str:
    chunks: List[str] = []
    for match in _TEXT_TOKEN_RE.finditer(stream):
        single, array = match.group(1), match.group(2)
        tokens = [single] if single else _ARRAY_TOKEN_RE.findall(array or b"")
        value = "".join(_token_text(token) for token in tokens if token)
        if value:
            chunks.append(value)
    return "\n".join(chunks).strip()


def extract_basic_pdf_pages(path: Union[str, Path]) -> Tuple[List[str], bool]:
    source = Path(path).expanduser().resolve(strict=True)
    data = source.read_bytes()
    page_count = max(1, len(_PAGE_RE.findall(data)))
    extracted: List[str] = []
    for match in _STREAM_RE.finditer(data):
        payload = match.group(1)
        header = data[max(0, match.start() - 512) : match.start()]
        if b"/FlateDecode" in header:
            try:
                payload = zlib.decompress(payload)
            except zlib.error:
                continue
        text = _stream_text(payload)
        if text:
            extracted.append(text)
    has_text = bool(extracted)
    pages = extracted[:page_count]
    if len(extracted) > page_count:
        pages[-1] = "\n".join([pages[-1], *extracted[page_count:]]).strip()
    while len(pages) < page_count:
        pages.append("[No embedded text was extracted from this page; OCR review is required.]")
    return pages, has_text


__all__ = ["extract_basic_pdf_pages"]
