"""Read-only PDF to Markdown conversion for Saima material intake.

MinerU is preferred when explicitly configured.  Fallbacks use installed local
libraries or the ``pdftotext`` executable.  Source files are fingerprinted and
checked after conversion; all generated files live below the configured output
root and existing conversion versions are preserved.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

import saima_pdf_basic


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _version_dir(root: Path, stem: str, fingerprint: str, force: bool) -> Path:
    base = root / f"{stem}-{fingerprint[:16]}"
    if not base.exists():
        return base
    # A previous failed conversion may have created the destination without a
    # usable Markdown artifact. Preserve that diagnostic directory and write
    # the retry to a new version instead of failing on mkdir(exist_ok=False).
    if not force and (base / "converted.md").exists():
        return base
    index = 2
    while (root / f"{base.name}-v{index}").exists():
        index += 1
    return root / f"{base.name}-v{index}"


def _mineru_args(
    command: Union[str, Sequence[str]], source: Path, output_dir: Path
) -> List[str]:
    tokens = shlex.split(command, posix=os.name != "nt") if isinstance(command, str) else [str(item) for item in command]
    if not tokens:
        raise ValueError("MinerU command is empty")
    has_input = any("{input}" in item for item in tokens)
    has_output = any("{output}" in item for item in tokens)
    args = [item.replace("{input}", str(source)).replace("{output}", str(output_dir)) for item in tokens]
    if not has_input:
        args.extend(["-p", str(source)])
    if not has_output:
        args.extend(["-o", str(output_dir)])
    return args


def _extract_pypdf(source: Path) -> List[str]:
    from pypdf import PdfReader  # type: ignore

    reader = PdfReader(str(source))
    return [str(page.extract_text() or "").strip() for page in reader.pages]


def _extract_fitz(source: Path) -> List[str]:
    import fitz  # type: ignore

    document = fitz.open(str(source))
    try:
        return [str(page.get_text("text") or "").strip() for page in document]
    finally:
        document.close()


def _extract_pdftotext(source: Path, target: Path, timeout_seconds: int) -> List[str]:
    executable = shutil.which("pdftotext")
    if not executable:
        raise RuntimeError("pdftotext is not installed")
    text_path = target / "pdftotext.txt"
    process = subprocess.run(
        [executable, "-layout", "-enc", "UTF-8", str(source), str(text_path)],
        cwd=str(target),
        capture_output=True,
        text=True,
        shell=False,
        timeout=timeout_seconds,
        check=False,
    )
    if process.returncode != 0 or not text_path.exists():
        raise RuntimeError((process.stderr or process.stdout or "pdftotext failed").strip())
    return text_path.read_text(encoding="utf-8", errors="replace").split("\f")


def _markdown_from_pages(source: Path, pages: Sequence[str]) -> str:
    lines = [f"# {source.stem}", "", f"> Source: {source.name}", ""]
    for index, page in enumerate(pages, start=1):
        lines.extend((f"## Page {index}", "", str(page or "").strip(), ""))
    return "\n".join(lines).rstrip() + "\n"


def convert_pdf_to_markdown(
    source_path: Union[str, os.PathLike[str]],
    output_root: Union[str, os.PathLike[str]],
    *,
    mineru_command: Optional[Union[str, Sequence[str]]] = None,
    force: bool = False,
    timeout_seconds: int = 600,
) -> Dict[str, Any]:
    source = Path(source_path).expanduser().resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".pdf":
        raise ValueError("source must be an existing PDF file")
    root = Path(output_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    before = source.stat()
    fingerprint = _sha256(source)
    target = _version_dir(root, source.stem, fingerprint, force)
    markdown_path = target / "converted.md"
    if markdown_path.exists() and not force:
        return {
            "status": "converted",
            "backend": "cached",
            "quality": "previous_conversion",
            "source_path": str(source),
            "markdown_text": markdown_path.read_text(encoding="utf-8", errors="replace"),
            "source_fingerprint": fingerprint,
            "markdown_path": str(markdown_path),
            "output_dir": str(target),
            "source_modified": False,
            "cached": True,
        }
    target.mkdir(parents=True, exist_ok=False)

    backend = ""
    quality = ""
    warnings: List[str] = []
    performed = False
    configured = mineru_command or os.environ.get("SAIMA_MINERU_COMMAND")
    if configured:
        args = _mineru_args(configured, source, target)
        executable = shutil.which(args[0]) or (args[0] if Path(args[0]).is_file() else None)
        if executable:
            args[0] = executable
            process = subprocess.run(
                args,
                cwd=str(target),
                capture_output=True,
                text=True,
                shell=False,
                timeout=max(30, min(3600, int(timeout_seconds))),
                check=False,
            )
            candidates = [item for item in target.rglob("*.md") if item.resolve() != markdown_path.resolve()]
            if process.returncode == 0 and candidates:
                chosen = max(candidates, key=lambda item: item.stat().st_size)
                markdown_path.write_text(chosen.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
                backend, quality, performed = "mineru", "high", True
            else:
                warnings.append((process.stderr or process.stdout or "MinerU produced no Markdown")[-2000:])
        else:
            warnings.append("Configured MinerU executable is unavailable")

    if not performed:
        pages: Optional[List[str]] = None
        errors: List[str] = []
        for name, available, extractor in (
            ("pypdf", importlib.util.find_spec("pypdf") is not None, _extract_pypdf),
            ("fitz", importlib.util.find_spec("fitz") is not None, _extract_fitz),
        ):
            if not available:
                continue
            try:
                candidate_pages = extractor(source)
                if any(str(page or "").strip() for page in candidate_pages):
                    pages = candidate_pages
                    backend = name
                    quality = "fallback_embedded_text"
                    break
                errors.append(f"{name}: no embedded text")
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        if pages is None:
            try:
                candidate_pages = _extract_pdftotext(source, target, max(30, min(3600, int(timeout_seconds))))
                if any(str(page or "").strip() for page in candidate_pages):
                    pages = candidate_pages
                    backend = "pdftotext"
                    quality = "fallback_embedded_text"
                else:
                    errors.append("pdftotext: no embedded text")
            except Exception as exc:
                errors.append(f"pdftotext: {exc}")
        if pages is None:
            try:
                pages, basic_has_text = saima_pdf_basic.extract_basic_pdf_pages(source)
                backend = "basic_pdf"
                quality = "fallback_embedded_text" if basic_has_text else "fallback_page_index_only"
            except Exception as exc:
                errors.append(f"basic_pdf: {exc}")
        if pages is None:
            raise RuntimeError("No local PDF fallback succeeded: " + "; ".join(errors))
        markdown_path.write_text(_markdown_from_pages(source, pages), encoding="utf-8")
        quality = quality or "fallback_text_only"
        performed = True
        warnings.extend(errors)

    after = source.stat()
    source_modified = (before.st_size, before.st_mtime_ns, fingerprint) != (
        after.st_size,
        after.st_mtime_ns,
        _sha256(source),
    )
    if source_modified:
        raise RuntimeError("source PDF changed during conversion")
    return {
        "status": "converted" if performed else "failed",
        "backend": backend,
        "quality": quality,
        "source_path": str(source),
        "source_fingerprint": fingerprint,
        "markdown_path": str(markdown_path),
        "output_dir": str(target),
        "size_bytes": markdown_path.stat().st_size,
        "warnings": warnings,
        "source_modified": False,
        "markdown_text": markdown_path.read_text(encoding="utf-8", errors="replace"),
        "cached": False,
        "converted_at": int(time.time()),
    }


__all__ = ["convert_pdf_to_markdown"]
