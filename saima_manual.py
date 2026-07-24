"""Manual-wiring material analysis for the Saima infinite canvas.

This module deliberately separates local material preparation from provider
calls.  It reads only files below explicitly configured local roots, never
fetches remote URLs, never mutates source material, and records the conversion
quality of every connected input.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import mimetypes
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from PIL import Image

import saima_conversion


MANUAL_OPERATIONS: Tuple[str, ...] = (
    "product_profile",
    "product_profile_enrich",
    "competitor_analysis",
    "visual_style_analysis",
)

OPERATION_ALIASES: Dict[str, str] = {
    "product_profile": "product_profile",
    "product_introduction": "product_profile",
    "product_intro": "product_profile",
    "product_profile_enrich": "product_profile_enrich",
    "product_enrichment": "product_profile_enrich",
    "enrich_product_profile": "product_profile_enrich",
    "competitor_analysis": "competitor_analysis",
    "competitor": "competitor_analysis",
    "visual_style_analysis": "visual_style_analysis",
    "visual_analysis": "visual_style_analysis",
    "market_visual_analysis": "visual_style_analysis",
}

IMAGE_EXTENSIONS: Set[str] = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff",
    ".avif", ".heic", ".heif",
}
TEXT_EXTENSIONS: Set[str] = {".txt", ".md", ".markdown", ".json"}
TABLE_EXTENSIONS: Set[str] = {".xlsx", ".xlsm", ".csv"}
DOCUMENT_EXTENSIONS: Set[str] = {".pdf", ".docx"}
LEGACY_EXTENSIONS: Set[str] = {".doc", ".xls"}
SUPPORTED_DROP_EXTENSIONS: Tuple[str, ...] = tuple(
    sorted(IMAGE_EXTENSIONS | TEXT_EXTENSIONS | TABLE_EXTENSIONS | DOCUMENT_EXTENSIONS | LEGACY_EXTENSIONS)
)

MAX_INPUT_FILES = 80
MAX_PROMPT_CHARACTERS = 20_000
MAX_PROVIDER_IMAGES = 8


class ManualAnalysisError(ValueError):
    """A user-facing manual-analysis validation or conversion failure."""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


def canonical_operation(value: Any) -> str:
    key = str(value or "").strip().lower().replace("-", "_")
    operation = OPERATION_ALIASES.get(key)
    if not operation:
        raise ManualAnalysisError(f"不支持的手动赛马分析操作：{value}", status_code=400)
    return operation


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extension(value: Any) -> str:
    return Path(str(value or "")).suffix.lower()


def _file_family(extension: str) -> str:
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension == ".pdf":
        return "pdf"
    if extension in {".doc", ".docx"}:
        return "word"
    if extension in {".xls", ".xlsx", ".xlsm", ".csv"}:
        return "spreadsheet"
    if extension in TEXT_EXTENSIONS:
        return "text"
    return "unsupported"


def infer_document_type(value: Any) -> str:
    """Infer a material role from its original filename without asserting product facts."""

    name = str(value or "").strip().lower()
    if re.search(r"检测|检验|测试|质检|test.?report|inspection", name, re.I):
        return "test_report"
    if re.search(r"专利|patent", name, re.I):
        return "patent"
    if re.search(r"注册证|备案凭证|registration|certificate", name, re.I):
        return "registration"
    if re.search(r"说明书|使用说明|manual|instruction", name, re.I):
        return "manual"
    if re.search(r"搜索|关键词|search.?result|keyword", name, re.I):
        return "search_result"
    if re.search(r"竞品|竞争品|competitor", name, re.I):
        return "competitor_asset"
    if re.search(r"评论|评价|买家秀|review|comment", name, re.I):
        return "review"
    if re.search(r"详情|detail", name, re.I):
        return "detail_page"
    if re.search(r"(?:^|[^a-z])sku(?:[^a-z]|$)|规格图|颜色图", name, re.I):
        return "sku_image"
    if re.search(r"主图|首图|hero.?image|main.?image", name, re.I):
        return "main_image"
    if re.search(r"包装|外盒|标签|packag", name, re.I):
        return "packaging"
    if re.search(r"原链接|listing", name, re.I):
        return "original_listing"
    return "image" if _extension(name) in IMAGE_EXTENSIONS else "other"

def describe_uploaded_asset(path_value: Any, original_name: str, content_type: str = "") -> Dict[str, Any]:
    """Return deterministic metadata for a browser-dropped local copy."""

    path = Path(path_value).expanduser().resolve(strict=True)
    extension = _extension(original_name) or path.suffix.lower()
    family = _file_family(extension)
    if extension not in SUPPORTED_DROP_EXTENSIONS:
        raise ManualAnalysisError(
            f"不支持的素材格式：{original_name}。支持 Word、Excel、PDF、文本与常见图片。",
            status_code=415,
        )
    if extension in LEGACY_EXTENSIONS:
        status, quality = "needs_conversion", "unsupported_legacy_binary"
        warning = "旧版二进制文件无法可靠提取；请另存为 DOCX/XLSX 后重新拖入。"
    else:
        status, quality, warning = "ready_for_analysis", "not_yet_converted", ""
    result: Dict[str, Any] = {
        "file_family": family,
        "analysis_supported": extension not in LEGACY_EXTENSIONS,
        "conversion_status": status,
        "conversion_quality": quality,
        "document_type": infer_document_type(original_name),
        "analysis_role": infer_document_type(original_name),
        "mime": str(content_type or mimetypes.guess_type(original_name)[0] or "application/octet-stream"),
    }
    if warning:
        result["conversion_warning"] = warning
    if family == "image":
        try:
            with Image.open(path) as image:
                result["image_width"] = int(image.width)
                result["image_height"] = int(image.height)
                result["image_format"] = str(image.format or extension.lstrip(".")).upper()
                result["frame_count"] = int(getattr(image, "n_frames", 1) or 1)
        except Exception as exc:
            result.update(
                {
                    "analysis_supported": False,
                    "conversion_status": "inspection_failed",
                    "conversion_quality": "unreadable_image",
                    "conversion_warning": f"图片暂时无法由本地解析器打开：{exc}",
                }
            )
    return result


def _normalize_owner(value: Any) -> str:
    key = str(value or "").strip().lower().replace("-", "_")
    if key in {"self", "own", "my_product", "own_product", "self_listing", "evidence"}:
        return "self"
    if key in {"competitor", "competition", "competitor_asset", "竞品"}:
        return "competitor"
    if key in {"market", "platform", "search", "search_results", "market_info", "市场", "平台"}:
        return "market"
    return "unclassified"


def _owner_from_group(value: Any) -> str:
    key = str(value or "").strip().lower().replace("-", "_")
    if "competitor" in key or "竞品" in key:
        return "competitor"
    if key in {"self", "own_product", "self_listing", "evidence", "product_evidence", "我品"}:
        return "self"
    if any(token in key for token in ("market", "search", "platform", "市场", "搜索")):
        return "market"
    return "unclassified"


def _asset_like(value: Mapping[str, Any]) -> bool:
    return any(
        str(value.get(key) or "").strip()
        for key in ("absolute_path", "uploaded_path", "file_path", "local_path", "path", "url", "src")
    )


def _inline_document_like(value: Mapping[str, Any]) -> bool:
    node_type = str(value.get("type") or "").strip().lower()
    return node_type == "saima-document" or (
        bool(value.get("markdown")) and isinstance(value.get("data"), Mapping)
    )


def flatten_input_assets(inputs: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Flatten selected asset/group/document nodes without following graph edges."""

    found: List[Dict[str, Any]] = []
    seen_objects: Set[int] = set()

    def visit(value: Any, inherited: Optional[Mapping[str, Any]] = None, depth: int = 0) -> None:
        if depth > 12 or value is None:
            return
        if isinstance(value, list):
            for item in value:
                visit(item, inherited, depth + 1)
            return
        if not isinstance(value, Mapping):
            return
        identity = id(value)
        if identity in seen_objects:
            return
        seen_objects.add(identity)
        inherited_meta = dict(inherited or {})
        data = value.get("data") if isinstance(value.get("data"), Mapping) else {}
        group_kind = (
            value.get("saimaGroupKind") or value.get("group_kind") or value.get("groupKind")
            or data.get("saimaGroupKind") or data.get("group_kind") or data.get("groupKind")
        )
        group_owner = _owner_from_group(group_kind)
        own_owner = _normalize_owner(value.get("owner") or data.get("owner"))
        if own_owner == "unclassified" and group_owner != "unclassified":
            own_owner = group_owner
        if own_owner == "unclassified":
            own_owner = _normalize_owner(inherited_meta.get("owner"))
        current_meta = {
            "owner": own_owner,
            "reference_type": str(
                value.get("reference_type") or data.get("reference_type")
                or inherited_meta.get("reference_type") or "unclassified"
            ),
            "document_type": str(
                value.get("document_type") or data.get("document_type")
                or inherited_meta.get("document_type") or "unclassified"
            ),
            "group_kind": str(group_kind or inherited_meta.get("group_kind") or ""),
        }
        candidate: Mapping[str, Any] = value
        if _asset_like(data):
            candidate = {**dict(value), **dict(data)}
        if _asset_like(candidate):
            record = dict(candidate)
            for key, meta_value in current_meta.items():
                if not record.get(key):
                    record[key] = meta_value
            record.setdefault("node_id", str(value.get("id") or ""))
            found.append(record)
        elif _inline_document_like(value):
            found.append(
                {
                    "asset_id": str(value.get("id") or data.get("document_id") or f"inline-{len(found) + 1}"),
                    "node_id": str(value.get("id") or ""),
                    "name": str(value.get("title") or data.get("title") or "画布文档"),
                    "inline_markdown": str(value.get("markdown") or data.get("markdown") or ""),
                    "inline_data": copy.deepcopy(dict(data)),
                    **current_meta,
                }
            )
        for key in ("items", "assets", "files", "children", "members", "inputs"):
            visit(value.get(key), current_meta, depth + 1)
            visit(data.get(key), current_meta, depth + 1)
        # Asset-shaped data was already merged above; otherwise it may contain
        # a nested `asset`/`file` record used by the front-end card.
        for key in ("asset", "file", "material"):
            visit(value.get(key), current_meta, depth + 1)
            visit(data.get(key), current_meta, depth + 1)

    visit(list(inputs))
    unique: List[Dict[str, Any]] = []
    keys: Set[str] = set()
    for index, item in enumerate(found, start=1):
        key = str(
            item.get("asset_id") or item.get("fingerprint") or item.get("absolute_path")
            or item.get("uploaded_path") or item.get("url") or item.get("inline_markdown") or f"item-{index}"
        )
        if key in keys:
            continue
        keys.add(key)
        unique.append(item)
    if len(unique) > MAX_INPUT_FILES:
        raise ManualAnalysisError(
            f"一次最多分析 {MAX_INPUT_FILES} 个连线素材；请拆分分析节点。", status_code=413
        )
    return unique


def _path_below(path: Path, roots: Sequence[Path]) -> bool:
    for root in roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _resolve_local_path(
    item: Mapping[str, Any], roots: Sequence[Path], url_roots: Sequence[Tuple[str, Path]]
) -> Path:
    raw = next(
        (str(item.get(key) or "").strip() for key in
         ("absolute_path", "uploaded_path", "file_path", "local_path", "path")
         if str(item.get(key) or "").strip()),
        "",
    )
    if raw:
        candidate = Path(raw).expanduser().resolve(strict=True)
    else:
        url = str(item.get("url") or item.get("src") or "").strip()
        parsed = urlsplit(url)
        if parsed.scheme or parsed.netloc:
            raise ManualAnalysisError("手动赛马分析不会下载远程 URL；请先把素材拖入画布。", status_code=400)
        url_path = unquote(parsed.path)
        candidate = None
        for prefix, root in url_roots:
            normalized = "/" + prefix.strip("/") + "/"
            if not url_path.startswith(normalized):
                continue
            relative = url_path[len(normalized):].lstrip("/")
            candidate = (root / relative).resolve(strict=True)
            break
        if candidate is None:
            raise ManualAnalysisError(f"无法解析连线素材的本地路径：{url or item.get('name') or '未命名素材'}", status_code=400)
    if not candidate.is_file():
        raise ManualAnalysisError(f"连线素材不存在：{candidate}", status_code=400)
    if not _path_below(candidate, roots):
        raise ManualAnalysisError("连线素材路径不在允许的本地素材目录内。请通过拖入画布导入。", status_code=403)
    return candidate


def _read_text(path: Path) -> Tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ManualAnalysisError(f"无法识别文本编码：{path.name}")


def _docx_text(path: Path) -> Tuple[str, List[str]]:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                raise ManualAnalysisError(f"不是有效的 DOCX 文件：{path.name}")
            xml_names = ["word/document.xml"] + sorted(
                name for name in names
                if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)
                or name in {"word/footnotes.xml", "word/endnotes.xml"}
            )
            sections: List[str] = []
            for name in xml_names:
                root = ET.fromstring(archive.read(name))
                lines: List[str] = []
                for paragraph in root.findall(".//{*}p"):
                    pieces: List[str] = []
                    for node in paragraph.iter():
                        local = node.tag.rsplit("}", 1)[-1]
                        if local == "t" and node.text:
                            pieces.append(node.text)
                        elif local == "tab":
                            pieces.append("\t")
                        elif local in {"br", "cr"}:
                            pieces.append("\n")
                    line = "".join(pieces).strip()
                    if line:
                        lines.append(line)
                if lines:
                    sections.append(f"## {Path(name).name}\n" + "\n".join(lines))
            warnings: List[str] = []
            if any(name.startswith("word/media/") for name in names):
                warnings.append("DOCX 内嵌图片未拆成独立参考图；如需视觉分析，请把图片单独拖入并连线。")
            return "\n\n".join(sections), warnings
    except zipfile.BadZipFile as exc:
        raise ManualAnalysisError(f"不是有效的 DOCX ZIP 容器：{path.name}") from exc
    except ET.ParseError as exc:
        raise ManualAnalysisError(f"DOCX XML 解析失败：{path.name}: {exc}") from exc


def _csv_data(path: Path) -> Tuple[Dict[str, Any], str]:
    text, encoding = _read_text(path)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(row) for row in csv.reader(text.splitlines(), dialect)]
    width = max((len(row) for row in rows), default=0)
    return {
        "sheet_count": 1,
        "sheets": [{"name": path.stem, "row_count": len(rows), "max_column": width, "rows": rows}],
        "full_rows": True,
    }, encoding


def _xlsx_prompt_data(result: Mapping[str, Any]) -> Dict[str, Any]:
    sheets: List[Dict[str, Any]] = []
    for sheet in result.get("sheets") or []:
        rows = []
        for row in sheet.get("rows") or []:
            rows.append({"row_number": row.get("row_number"), "values": row.get("values") or []})
        sheets.append(
            {
                "name": sheet.get("name"),
                "row_count": sheet.get("row_count"),
                "max_row": sheet.get("max_row"),
                "max_column": sheet.get("max_column"),
                "rows": rows,
            }
        )
    return {"sheet_count": result.get("sheet_count"), "sheets": sheets, "full_rows": True}


@dataclass
class PreparedMaterial:
    asset_id: str
    name: str
    owner: str
    reference_type: str
    document_type: str
    kind: str
    content: Any = ""
    image_path: str = ""
    conversion: Dict[str, Any] = field(default_factory=dict)

    def prompt_record(self) -> Dict[str, Any]:
        record = {
            "asset_id": self.asset_id,
            "name": self.name,
            "owner": self.owner,
            "reference_type": self.reference_type,
            "document_type": self.document_type,
            "kind": self.kind,
        }
        if self.content not in (None, "", [], {}):
            record["extracted_content"] = self.content
        if self.image_path:
            record["image_attached"] = True
        return record


_INPUT_ROLE_ALIASES: Dict[str, str] = {
    "auto": "auto", "main": "main_image", "main_image": "main_image", "hero": "main_image",
    "detail": "detail_page", "detail_page": "detail_page", "review": "review", "comment": "review",
    "sku": "sku_image", "sku_image": "sku_image", "packaging": "packaging",
    "original_listing": "original_listing", "image": "image", "mixed": "mixed",
}


def normalize_input_role(value: Any) -> str:
    key = str(value or "auto").strip().lower().replace("-", "_").replace(" ", "_")
    return _INPUT_ROLE_ALIASES.get(key, key if key else "auto")


def suggested_material_role(material: PreparedMaterial) -> str:
    declared = normalize_input_role(material.document_type)
    # Visual page roles are meaningful only for actual image inputs. A text
    # note such as ``主图批次.txt`` may describe a batch, but it must not trigger
    # the strict main-image response contract by filename alone.
    if material.kind != "image" and declared in {"main_image", "detail_page", "sku_image", "image"}:
        declared = "auto"
    if declared not in {"", "auto", "unclassified", "other", "image"}:
        return declared
    if material.kind != "image":
        return material.kind or "other"
    inferred = normalize_input_role(infer_document_type(material.name))
    if inferred not in {"", "auto", "unclassified", "other"}:
        return inferred
    return "image"
def _material_id(item: Mapping[str, Any], path: Optional[Path], index: int) -> str:
    existing = str(item.get("asset_id") or item.get("id") or item.get("node_id") or "").strip()
    if existing:
        return existing
    if path is not None:
        return "material-" + _sha256_file(path)[:20]
    return f"inline-{index}"


def _conversion_record(
    material_id: str, item: Mapping[str, Any], path: Optional[Path], **updates: Any
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "asset_id": material_id,
        "name": str(item.get("name") or item.get("original_name") or (path.name if path else "画布文档")),
        "extension": path.suffix.lower() if path else "inline",
        "status": "converted",
        "backend": "inline-canvas-document" if path is None else "local-reader",
        "quality": "structured_source",
        "source_read_only": True,
        "source_modified": False,
    }
    record.update(updates)
    return record


def _prepare_one(
    item: Mapping[str, Any], index: int, *, roots: Sequence[Path],
    url_roots: Sequence[Tuple[str, Path]], workflow: Any, conversion_root: Path,
    mineru_command: Any = None,
) -> PreparedMaterial:
    owner = _normalize_owner(item.get("owner"))
    reference_type = str(item.get("reference_type") or "unclassified")
    document_type = str(item.get("document_type") or item.get("classification") or "unclassified")
    inline_markdown = str(item.get("inline_markdown") or "")
    if inline_markdown or isinstance(item.get("inline_data"), Mapping):
        asset_id = _material_id(item, None, index)
        content = {
            "markdown": inline_markdown,
            "data": copy.deepcopy(item.get("inline_data") or {}),
        }
        return PreparedMaterial(
            asset_id=asset_id,
            name=str(item.get("name") or "画布文档"), owner=owner,
            reference_type=reference_type, document_type=document_type,
            kind="inline_document", content=content,
            conversion=_conversion_record(asset_id, item, None),
        )
    path = _resolve_local_path(item, roots, url_roots)
    extension = path.suffix.lower()
    if extension not in SUPPORTED_DROP_EXTENSIONS:
        raise ManualAnalysisError(f"不支持分析的连线素材格式：{path.name}", status_code=415)
    asset_id = _material_id(item, path, index)
    name = str(item.get("name") or item.get("original_name") or path.name)
    if extension in LEGACY_EXTENSIONS:
        conversion = _conversion_record(
            asset_id, item, path, status="needs_conversion", backend="unsupported-legacy-binary",
            quality="unsupported_legacy_binary",
            warnings=["请另存为 DOCX/XLSX 后重新拖入；未将二进制乱码送入模型。"],
        )
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "legacy_unsupported",
            conversion=conversion,
        )
    if extension in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                dimensions = {"width": int(image.width), "height": int(image.height), "format": str(image.format or "")}
        except Exception as exc:
            raise ManualAnalysisError(f"图片无法读取：{path.name}: {exc}") from exc
        conversion = _conversion_record(
            asset_id, item, path, backend="pillow-verify", quality="original_image",
            dimensions=dimensions,
        )
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "image",
            content={"dimensions": dimensions}, image_path=str(path), conversion=conversion,
        )
    if extension == ".pdf":
        try:
            converted = saima_conversion.convert_pdf_to_markdown(
                path, conversion_root, mineru_command=mineru_command
            )
        except Exception as exc:
            raise ManualAnalysisError(f"PDF 转换失败，未静默跳过 {path.name}: {exc}") from exc
        content = str(converted.get("markdown_text") or "")
        quality = str(converted.get("quality") or "unknown")
        warnings = list(converted.get("warnings") or [])
        if not content.strip():
            raise ManualAnalysisError(f"PDF 未提取到可分析内容：{path.name}")
        conversion = _conversion_record(
            asset_id, item, path, backend=str(converted.get("backend") or "pdf-local"), quality=quality,
            status=str(converted.get("status") or "converted"), warnings=warnings,
            converted_path=str(converted.get("markdown_path") or ""),
        )
        if quality != "high":
            conversion.setdefault("warnings", []).append("PDF 未使用 MinerU 高质量转换，结论需结合原页复核。")
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "pdf", content=content,
            conversion=conversion,
        )
    if extension == ".docx":
        content, warnings = _docx_text(path)
        if not content.strip():
            raise ManualAnalysisError(f"DOCX 未提取到文字：{path.name}")
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "word", content=content,
            conversion=_conversion_record(
                asset_id, item, path, backend="stdlib-docx-xml", quality="text_and_tables_xml",
                warnings=warnings,
            ),
        )
    if extension in {".xlsx", ".xlsm"}:
        try:
            inspected = workflow.inspect_xlsx(path)
        except Exception as exc:
            raise ManualAnalysisError(f"Excel 完整行解析失败：{path.name}: {exc}") from exc
        content = _xlsx_prompt_data(inspected)
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "spreadsheet", content=content,
            conversion=_conversion_record(
                asset_id, item, path, backend=str(inspected.get("backend") or "stdlib-zip-xml"),
                quality="full_rows", full_rows=True, sheet_count=inspected.get("sheet_count"),
            ),
        )
    if extension == ".csv":
        content, encoding = _csv_data(path)
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "spreadsheet", content=content,
            conversion=_conversion_record(
                asset_id, item, path, backend="stdlib-csv", quality="full_rows",
                full_rows=True, encoding=encoding,
            ),
        )
    if extension in TEXT_EXTENSIONS:
        text, encoding = _read_text(path)
        content: Any = text
        backend = "plain-text"
        if extension == ".json":
            try:
                content = json.loads(text)
                backend = "stdlib-json"
            except json.JSONDecodeError as exc:
                raise ManualAnalysisError(f"JSON 解析失败：{path.name}: {exc}") from exc
        return PreparedMaterial(
            asset_id, name, owner, reference_type, document_type, "text", content=content,
            conversion=_conversion_record(
                asset_id, item, path, backend=backend, quality="complete_text", encoding=encoding,
            ),
        )
    raise ManualAnalysisError(f"没有可用解析器：{path.name}", status_code=415)


def _metadata_containers(current_document: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """Return outer and nested node/document metadata containers in priority order."""

    result: List[Mapping[str, Any]] = []
    queued: List[Tuple[Mapping[str, Any], int]] = [(current_document, 0)]
    seen: Set[int] = set()
    while queued:
        value, depth = queued.pop(0)
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(value)
        if depth >= 2:
            continue
        for key in ("document", "node", "data", "metadata"):
            child = value.get(key)
            if isinstance(child, Mapping):
                queued.append((child, depth + 1))
    return result


def _mapping_at(value: Mapping[str, Any], *path: str) -> Optional[Mapping[str, Any]]:
    cursor: Any = value
    for key in path:
        if not isinstance(cursor, Mapping):
            return None
        cursor = cursor.get(key)
    return cursor if isinstance(cursor, Mapping) else None


def _current_data(current_document: Mapping[str, Any]) -> Dict[str, Any]:
    """Extract business data without treating the canvas document envelope as data."""

    for path in (
        ("structured",),
        ("document", "structured"),
        ("node", "structured"),
        ("data", "structured"),
        ("document", "data", "structured"),
        ("node", "data", "structured"),
        ("data", "document", "structured"),
        ("data", "node", "structured"),
    ):
        structured = _mapping_at(current_document, *path)
        if structured is not None:
            return copy.deepcopy(dict(structured))
    data = current_document.get("data")
    if isinstance(data, Mapping):
        return copy.deepcopy(dict(data))
    business_keys = {
        "document_type", "product", "skus", "facts", "page_claims", "qualifications",
        "documents", "usage", "audiences", "needs", "scenes", "main_image_analysis", "gaps", "risk_notes",
    }
    if business_keys.intersection(current_document):
        return copy.deepcopy(dict(current_document))
    return {}


def _collect_string_refs(value: Any, result: Set[str]) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if str(key) in {"asset_id", "evidence_asset_ids", "source_asset_ids", "evidence_refs", "source_refs"}:
                candidates = child if isinstance(child, list) else [child]
                for item in candidates:
                    ref_id = _reference_id(item)
                    if ref_id:
                        result.add(ref_id)
            _collect_string_refs(child, result)
    elif isinstance(value, list):
        for child in value:
            _collect_string_refs(child, result)

def _system_prompt(operation: str) -> str:
    common = (
        "你是赛马计划无限画布的结构化分析器。只分析本次由用户手动连线的素材。"
        "所有 AI 结论默认草稿/待复核，不得虚构证据，不得把页面宣称或推断写成已核验事实。"
        "竞品、市场、平台搜索结果永远只能作为视觉参考或卖点参考，绝不能成为我品事实，"
        "也不能成为正式生图身份参考。必须保留 asset_id 作为来源。"
        "若提供 current_document，它只是已经人工接受的基线；本次仍只分析当前连线素材，"
        "输出相对基线的新增、修正、冲突与缺口候选，不得删除既有来源或人工结论。"
        "请只返回一个 JSON 对象，形如 {\"data\": {...}}，不要代码围栏、前后说明或 markdown。"
    )
    guidance = {
        "product_profile": (
            "生成一份我品产品介绍草稿。data 至少包含 document_type=product_profile、"
            "batch_summary、next_input_suggestions、product、skus、facts、page_claims、qualifications、"
            "documents、usage、audiences、needs、scenes、fact_problem_result_visual、assets、gaps、risk_notes。"
            "facts 每项包含 statement/value、evidence_refs 和 verification_status=pending_review；只有 owner=self "
            "的资料可支撑我品事实，unclassified 只能形成待补证线索。只总结当前批次手动连入的素材；"
            "允许本批只有主图、详情页、评论或其他单一部分。没有输入的类别只标记为本批未提供，不要求"
            "一次凑齐，也不得推测补全。若提供了 current_document，应在不删除既有来源与人工结论的前提下"
            "生成本批新增/修正候选，并根据仍存在的缺口给出下一批可选输入建议；建议不自动执行。"
            "batch_summary 使用中文概括本批新增、修正、证据、冲突与缺口；next_input_suggestions 只给可选输入。"
            "当 analysis_scope.input_role=main_image 时，data 必须额外包含 main_image_analysis："
            "content_summary 为本批主图内容总述；images 逐张覆盖当前 source_refs，每项包含 asset_id、asset_name、"
            "page_role、content_summary、visible_text、selling_point_ids、product_fact_ids、visual_style 和 limitations；"
            "selling_point_summary、selling_point_ids 总结主图可见卖点；visual_style_summary 固定包含 overall_impression、"
            "palette、lighting、background、composition、product_ratio、typography、info_components；"
            "product_basics_summary、product_fact_ids 总结由主图可见信息形成的产品基础知识；"
            "evidence_boundary 说明哪些只是页面宣称或视觉观察；source_refs 只列本批素材 ID。"
            "facts 每项必须有稳定 fact_id，page_claims 每项必须有稳定 claim_id；两者 evidence_refs 只能是 asset_id 字符串数组，"
            "证据位置另放 evidence_locations，页面卖点一律保持 pending_review，不能写成已核验功效。"
        ),
        "product_profile_enrich": (
            "在当前产品介绍文档上生成新候选版本，不覆盖人工字段。补充检测报告、专利、注册证、说明书"
            "等证据；新增事实仍为 pending_review。明确列出新增、冲突、未覆盖与需人工确认内容。"
        ),
        "competitor_analysis": (
            "输出竞品分析草稿，至少包含 competitors、visual_references、selling_point_references、"
            "page_roles、transferable_patterns、non_transferable_or_risky、gaps。每项绑定 source_refs；"
            "不得据此推导我品事实或合规结论。data 中清楚区分观察、推断与可借鉴模式。"
        ),
        "visual_style_analysis": (
            "分析关键词搜索结果或市场主图的视觉风格，至少包含 style_clusters、palette、lighting、"
            "composition、product_ratio、typography、info_components、page_roles、repeated_patterns、"
            "differentiation_opportunities、risks、source_refs。只作为风格讨论依据，不转成我品事实或"
            "正式参考图。data 使用中文，并注明样本范围和证据缺口。"
        ),
    }[operation]
    return common + guidance


def prepare_analysis(
    *, operation: Any, inputs: Sequence[Mapping[str, Any]], current_document: Mapping[str, Any],
    output_root: Any, local_reference_roots: Optional[Mapping[str, str]], workflow: Any,
    conversion_root: Any, mineru_command: Any = None, instruction: str = "",
    input_role: str = "auto",
) -> Dict[str, Any]:
    canonical = canonical_operation(operation)
    flattened = flatten_input_assets(inputs)
    if not flattened:
        raise ManualAnalysisError("分析节点没有连入任何可识别素材。请先拖入素材并手动连线。", status_code=400)
    output_path = Path(output_root).expanduser().resolve()
    roots: List[Path] = [output_path]
    url_roots: List[Tuple[str, Path]] = [("output", output_path)]
    for prefix, root_value in (local_reference_roots or {}).items():
        root = Path(str(root_value)).expanduser().resolve(strict=True)
        if root not in roots:
            roots.append(root)
        url_roots.append((str(prefix).strip("/"), root))
    materials = [
        _prepare_one(
            item, index, roots=roots, url_roots=url_roots, workflow=workflow,
            conversion_root=Path(conversion_root).expanduser().resolve(), mineru_command=mineru_command,
        )
        for index, item in enumerate(flattened, start=1)
    ]
    warnings: List[str] = []
    usable = [item for item in materials if item.kind != "legacy_unsupported"]
    for material in materials:
        warnings.extend(str(item) for item in material.conversion.get("warnings") or [] if str(item).strip())
    if not usable:
        raise ManualAnalysisError(
            "连线素材只有旧版 DOC/XLS，无法可靠解析。请先另存为 DOCX/XLSX 后重试。"
        )
    product_operation = canonical in {"product_profile", "product_profile_enrich"}
    if product_operation:
        excluded = [item for item in usable if item.owner in {"competitor", "market"}]
        if excluded:
            warnings.append(
                "已从我品事实分析中排除竞品/市场素材：" + "、".join(item.name for item in excluded)
            )
        usable = [item for item in usable if item.owner not in {"competitor", "market"}]
        if not usable:
            raise ManualAnalysisError("我品产品介绍没有可用的我品/待分类素材；竞品与市场素材不能支撑我品事实。")
        if any(item.owner == "unclassified" for item in usable):
            warnings.append("存在未分类素材：只可形成待复核线索，不能标记为已核验事实。")
    image_materials = [item for item in usable if item.image_path]
    if len(image_materials) > MAX_PROVIDER_IMAGES:
        raise ManualAnalysisError(
            f"当前批次连接了 {len(image_materials)} 张图片，单次最多分析 {MAX_PROVIDER_IMAGES} 张；"
            "请按主图、详情页、评论等批次拆分后再运行。所有连线保持不变，本次未调用模型。",
            status_code=413,
        )
    source_roles = [
        {"asset_id": item.asset_id, "name": item.name, "role": suggested_material_role(item)}
        for item in usable
    ]
    requested_input_role = normalize_input_role(input_role)
    detected_roles = [str(item["role"]) for item in source_roles if str(item.get("role") or "")]
    unique_roles = list(dict.fromkeys(detected_roles))
    if requested_input_role not in {"auto", ""}:
        primary_input_role = requested_input_role
        input_role_source = "manual_override"
    elif len(unique_roles) == 1:
        primary_input_role = unique_roles[0]
        input_role_source = "filename_and_metadata_heuristic"
    elif unique_roles and set(unique_roles).issubset({"main_image", "image", "original_listing"}) and "main_image" in unique_roles:
        primary_input_role = "main_image"
        input_role_source = "filename_and_metadata_heuristic"
    else:
        primary_input_role = "mixed"
        input_role_source = "filename_and_metadata_heuristic"
    role_by_id = {str(item["asset_id"]): str(item["role"]) for item in source_roles}
    prompt_sources = []
    for item in usable:
        record = item.prompt_record()
        record["suggested_input_role"] = role_by_id.get(item.asset_id, "other")
        prompt_sources.append(record)
    current = _current_data(current_document)
    current_for_prompt = copy.deepcopy(current)
    accepted_batches = current_for_prompt.pop("analysis_batches", [])
    omitted_baseline_fields: List[str] = []
    for field_name in ("batch_summary", "next_input_suggestions"):
        if field_name in current_for_prompt:
            current_for_prompt.pop(field_name, None)
            omitted_baseline_fields.append(field_name)
    if accepted_batches:
        omitted_baseline_fields.append("analysis_batches")
    analysis_scope = {
        "mode": "current_connected_batch_only",
        "source_count": len(usable),
        "source_kinds": list(dict.fromkeys(item.kind for item in usable)),
        "source_refs": [item.asset_id for item in usable],
        "input_role": primary_input_role,
        "input_role_source": input_role_source,
        "source_roles": source_roles,
        "instruction": "只总结本次连线输入；未输入部分不推测。",
    }
    message_payload: Dict[str, Any] = {
        "operation": canonical,
        "analysis_scope": analysis_scope,
        "selected_sources": prompt_sources,
        "current_document": current_for_prompt,
        "baseline_context": {
            "accepted_batch_count": len(accepted_batches) if isinstance(accepted_batches, list) else 0,
            "omitted_history_fields": omitted_baseline_fields,
            "note": "省略的仅是批次历史元数据；已接受的完整文档仍在本地保留并参与确定性合并。",
        },
        "additional_instruction": str(instruction or "").strip(),
        "output_status": "draft_pending_manual_review",
    }
    message = json.dumps(message_payload, ensure_ascii=False, sort_keys=True)
    if len(message) > MAX_PROMPT_CHARACTERS:
        raise ManualAnalysisError(
            f"完整解析内容为 {len(message)} 字符，超过单节点 {MAX_PROMPT_CHARACTERS} 字符上限；"
            "未进行截断，请拆分连线素材后重试。",
            status_code=413,
        )
    evidence_refs = [item.asset_id for item in usable]
    existing_refs: Set[str] = set()
    _collect_string_refs(current, existing_refs)
    return {
        "operation": canonical,
        "system_prompt": _system_prompt(canonical),
        "message": message,
        "images": [item.image_path for item in image_materials],
        "materials": materials,
        "evidence_refs": evidence_refs,
        "allowed_evidence_refs": sorted(set(evidence_refs) | existing_refs),
        "conversion_records": [copy.deepcopy(item.conversion) for item in materials],
        "warnings": list(dict.fromkeys(warnings)),
        "current_data": current,
        "analysis_scope": analysis_scope,
    }


_OPERATION_RESULT_KEYS: Dict[str, Set[str]] = {
    "product_profile": {
        "product", "skus", "facts", "page_claims", "qualifications", "documents",
        "usage", "audiences", "needs", "scenes", "fact_problem_result_visual",
        "assets", "main_image_analysis", "gaps", "risk_notes", "batch_summary", "next_input_suggestions",
    },
    "product_profile_enrich": {
        "product", "skus", "facts", "page_claims", "qualifications", "documents",
        "conflicts", "gaps", "risk_notes", "batch_summary", "next_input_suggestions",
    },
    "competitor_analysis": {
        "competitors", "visual_references", "selling_point_references", "page_roles",
        "transferable_patterns", "non_transferable_or_risky", "gaps", "batch_summary",
    },
    "visual_style_analysis": {
        "style_clusters", "palette", "lighting", "composition", "product_ratio",
        "typography", "info_components", "page_roles", "repeated_patterns",
        "differentiation_opportunities", "risks", "source_refs", "gaps", "batch_summary",
    },
}


def _balanced_json_objects(source: str) -> Iterable[str]:
    start: Optional[int] = None
    depth = 0
    in_string = False
    escaped = False
    for index, char in enumerate(source):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                yield source[start:index + 1]
                start = None


def _decoded_json_dict(candidate: str) -> Optional[Dict[str, Any]]:
    current = str(candidate or "").strip()
    for _ in range(2):
        try:
            value = json.loads(current)
        except json.JSONDecodeError:
            return None
        if isinstance(value, dict):
            return value
        if not isinstance(value, str):
            return None
        current = value.strip()
    return None


def _valid_analysis_envelope(value: Mapping[str, Any], operation: str) -> bool:
    business = value.get("data") if "data" in value else value
    if not isinstance(business, Mapping):
        return False
    expected = _OPERATION_RESULT_KEYS.get(str(operation or ""))
    return not expected or bool(expected.intersection(str(key) for key in business))


def _extract_json_object(text: Any, operation: str = "") -> Dict[str, Any]:
    source = str(text or "").lstrip("\ufeff").strip()
    candidate_texts = [source]
    fence = re.escape(chr(96) * 3)
    candidate_texts.extend(
        match.group(1).strip()
        for match in re.finditer(
            fence + r"(?:json)?\s*(.*?)" + fence,
            source,
            flags=re.I | re.S,
        )
    )
    candidate_texts.extend(_balanced_json_objects(source))
    valid: Dict[str, Dict[str, Any]] = {}
    for candidate in candidate_texts:
        value = _decoded_json_dict(candidate)
        if value is None or not _valid_analysis_envelope(value, operation):
            continue
        canonical = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        valid.setdefault(canonical, value)
    if len(valid) == 1:
        return next(iter(valid.values()))
    if len(valid) > 1:
        raise ManualAnalysisError(
            "分析模型返回了多个不同的 JSON 结果，无法确定应采用哪一个；本次未保存。"
        )
    diagnostic_id = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    raise ManualAnalysisError(
        f"分析模型没有返回符合当前赛马节点结构的 JSON；本次未保存。"
        f"回复长度 {len(source)}，诊断标识 {diagnostic_id}。"
    )

def _deep_merge(base: Any, update: Any) -> Any:
    if isinstance(base, Mapping) and isinstance(update, Mapping):
        result = copy.deepcopy(dict(base))
        for key, value in update.items():
            result[key] = _deep_merge(result.get(key), value) if key in result else copy.deepcopy(value)
        return result
    return copy.deepcopy(update)


_LIST_IDENTITY_KEYS: Tuple[str, ...] = (
    "batch_id", "fact_id", "asset_id", "sku_id", "claim_id", "document_id",
    "qualification_id", "gap_id", "risk_id", "competitor_id", "style_id",
    "task_id", "id", "field", "statement", "name", "title",
)
_LATEST_BATCH_FIELDS: Set[str] = {"batch_summary", "next_input_suggestions"}


def _stable_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(value)


def _list_item_identity(value: Any) -> str:
    if isinstance(value, Mapping):
        for key in _LIST_IDENTITY_KEYS:
            candidate = value.get(key)
            if candidate not in (None, "", [], {}):
                return f"{key}:{_stable_json(candidate)}"
        return "mapping:" + _stable_json(value)
    return "value:" + _stable_json(value)


def _progressive_merge(base: Any, update: Any, *, field_name: str = "") -> Any:
    """Merge one accepted analysis baseline with only the current batch candidate."""

    if field_name in _LATEST_BATCH_FIELDS:
        return copy.deepcopy(update)
    if isinstance(base, Mapping) and isinstance(update, Mapping):
        result = copy.deepcopy(dict(base))
        for key, value in update.items():
            result[key] = (
                _progressive_merge(result[key], value, field_name=str(key))
                if key in result
                else copy.deepcopy(value)
            )
        return result
    if isinstance(base, list) and isinstance(update, list):
        result = copy.deepcopy(base)
        positions = {_list_item_identity(item): index for index, item in enumerate(result)}
        for item in update:
            identity = _list_item_identity(item)
            if identity in positions:
                index = positions[identity]
                if isinstance(result[index], Mapping) and isinstance(item, Mapping):
                    result[index] = _progressive_merge(result[index], item)
                continue
            positions[identity] = len(result)
            result.append(copy.deepcopy(item))
        return result
    return copy.deepcopy(update)


def _analysis_batch_record(
    *, operation: str, prepared: Mapping[str, Any], data: Mapping[str, Any],
    current_data: Mapping[str, Any], node_id: str,
) -> Tuple[str, Dict[str, Any]]:
    scope = copy.deepcopy(dict(prepared.get("analysis_scope") or {}))
    source_refs = [str(item) for item in scope.get("source_refs") or [] if str(item).strip()]
    token = _stable_json({"operation": operation, "source_refs": source_refs})
    batch_id = "batch-" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    existing_batches = [
        copy.deepcopy(dict(item))
        for item in current_data.get("analysis_batches") or []
        if isinstance(item, Mapping)
    ]
    previous = next((item for item in existing_batches if str(item.get("batch_id")) == batch_id), None)
    max_sequence = max(
        (int(item.get("sequence") or 0) for item in existing_batches),
        default=0,
    )
    record = {
        "batch_id": batch_id,
        "batch_revision": int(previous.get("batch_revision") or 0) + 1 if previous else 1,
        "sequence": int(previous.get("sequence") or 0) if previous else max_sequence + 1,
        "operation": operation,
        "mode": str(scope.get("mode") or "current_connected_batch_only"),
        "source_count": int(scope.get("source_count") or len(source_refs)),
        "source_kinds": copy.deepcopy(scope.get("source_kinds") or []),
        "source_refs": source_refs,
        "input_role": str(scope.get("input_role") or "mixed"),
        "source_roles": copy.deepcopy(scope.get("source_roles") or []),
        "analysis_node_id": str(node_id or ""),
        "status": "draft_pending_manual_review",
        "batch_summary": copy.deepcopy(data.get("batch_summary")),
        "next_input_suggestions": copy.deepcopy(data.get("next_input_suggestions") or []),
    }
    return batch_id, record

def _path_parts(path: str) -> List[Any]:
    result: List[Any] = []
    for name, index in re.findall(r"(?:^|\.)([^.\[\]]+)|\[(\d+)\]", str(path or "")):
        result.append(name if name else int(index))
    while result and isinstance(result[0], str) and result[0] in {"data", "structured", "document", "node"}:
        result.pop(0)
    return result


def _set_path(target: Any, path: str, value: Any) -> bool:
    parts = _path_parts(path)
    if not parts:
        return False
    cursor = target
    for part in parts[:-1]:
        if isinstance(part, int):
            if not isinstance(cursor, list) or part >= len(cursor):
                return False
            cursor = cursor[part]
        else:
            if not isinstance(cursor, dict) or part not in cursor:
                return False
            cursor = cursor[part]
    last = parts[-1]
    if isinstance(last, int):
        if not isinstance(cursor, list) or last >= len(cursor):
            return False
        cursor[last] = copy.deepcopy(value)
    elif isinstance(cursor, dict):
        cursor[last] = copy.deepcopy(value)
    else:
        return False
    return True


def _restore_manual_overrides(data: Dict[str, Any], current_document: Mapping[str, Any]) -> List[str]:
    protected: List[str] = []
    seen_paths: Set[str] = set()
    for container in _metadata_containers(current_document):
        manual = container.get("manualOverrides") or container.get("manual_overrides") or {}
        if not isinstance(manual, Mapping):
            continue
        for path, meta in manual.items():
            normalized_path = str(path)
            if normalized_path in seen_paths:
                continue
            seen_paths.add(normalized_path)
            if isinstance(meta, Mapping):
                if "value" not in meta:
                    continue
                value = meta.get("value")
            else:
                value = meta
            if _set_path(data, normalized_path, value):
                protected.append(normalized_path)
    return protected


def _current_revision(current_document: Mapping[str, Any]) -> int:
    for container in _metadata_containers(current_document):
        try:
            value = int(container.get("revision") or 0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0


def _reference_id(value: Any) -> str:
    if isinstance(value, Mapping):
        for key in ("asset_id", "source_ref", "evidence_ref", "id"):
            candidate = str(value.get(key) or "").strip()
            if candidate:
                return candidate
        return ""
    return str(value or "").strip()


def _sanitize_evidence_refs(value: Any, allowed: Set[str], warnings: List[str]) -> None:
    if isinstance(value, dict):
        for key, child in list(value.items()):
            if key in {"evidence_refs", "source_refs", "evidence_asset_ids", "source_asset_ids"}:
                refs = child if isinstance(child, list) else [child]
                cleaned: List[str] = []
                dropped: List[str] = []
                locations: List[Dict[str, str]] = []
                for item in refs:
                    ref_id = _reference_id(item)
                    if not ref_id:
                        continue
                    if ref_id not in allowed:
                        dropped.append(ref_id)
                        continue
                    cleaned.append(ref_id)
                    if isinstance(item, Mapping):
                        location = str(
                            item.get("evidence_location") or item.get("location")
                            or item.get("position") or ""
                        ).strip()
                        if location:
                            locations.append({"asset_id": ref_id, "location": location})
                value[key] = list(dict.fromkeys(cleaned))
                if locations:
                    existing = value.get("evidence_locations")
                    merged = list(existing) if isinstance(existing, list) else []
                    seen = {_stable_json(item) for item in merged}
                    for item in locations:
                        token = _stable_json(item)
                        if token not in seen:
                            merged.append(item)
                            seen.add(token)
                    value["evidence_locations"] = merged
                if dropped:
                    warnings.append("模型返回了未连接的证据 ID，已移除：" + "、".join(dict.fromkeys(dropped)))
            else:
                _sanitize_evidence_refs(child, allowed, warnings)
    elif isinstance(value, list):
        for child in value:
            _sanitize_evidence_refs(child, allowed, warnings)


def _ensure_stable_analysis_ids(data: Dict[str, Any]) -> None:
    definitions = (
        ("facts", "fact_id", "fact", ("field", "statement", "value")),
        ("page_claims", "claim_id", "claim", ("claim", "text", "statement")),
    )
    for field_name, id_key, prefix, text_keys in definitions:
        values = data.get(field_name)
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict) or str(item.get(id_key) or "").strip():
                continue
            signature = {key: item.get(key) for key in text_keys if item.get(key) not in (None, "", [], {})}
            if not signature:
                signature = item
            token = hashlib.sha256(_stable_json(signature).encode("utf-8")).hexdigest()[:12]
            item[id_key] = f"{prefix}-{token}"


def _has_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return bool(value) and any(_has_value(item) for item in value.values())
    if isinstance(value, list):
        return bool(value) and any(_has_value(item) for item in value)
    return value is not None


def _normalize_main_image_contract(data: Dict[str, Any], prepared: Mapping[str, Any]) -> None:
    _ensure_stable_analysis_ids(data)
    main = data.get("main_image_analysis")
    if not isinstance(main, dict):
        return
    scope = prepared.get("analysis_scope") or {}
    expected_refs = [str(item) for item in scope.get("source_refs") or [] if str(item).strip()]
    main.setdefault("source_refs", expected_refs)
    facts = [item for item in data.get("facts") or [] if isinstance(item, Mapping)]
    claims = [item for item in data.get("page_claims") or [] if isinstance(item, Mapping)]
    main.setdefault("product_fact_ids", [str(item.get("fact_id")) for item in facts if str(item.get("fact_id") or "")])
    main.setdefault("selling_point_ids", [str(item.get("claim_id")) for item in claims if str(item.get("claim_id") or "")])
    names = {
        str(item.get("asset_id") or ""): str(item.get("name") or "")
        for item in scope.get("source_roles") or [] if isinstance(item, Mapping)
    }
    for image in main.get("images") or []:
        if isinstance(image, dict):
            asset_id = str(image.get("asset_id") or "")
            if asset_id and not str(image.get("asset_name") or "").strip():
                image["asset_name"] = names.get(asset_id, asset_id)


def _validate_main_image_contract(data: Mapping[str, Any], prepared: Mapping[str, Any]) -> None:
    scope = prepared.get("analysis_scope") or {}
    if str(prepared.get("operation") or "") != "product_profile" or str(scope.get("input_role") or "") != "main_image":
        return
    problems: List[str] = []
    main = data.get("main_image_analysis")
    if not isinstance(main, Mapping):
        raise ManualAnalysisError(
            "当前输入已识别为我品主图，但模型未返回 main_image_analysis；本次未保存。"
        )
    for key, label in (
        ("content_summary", "主图内容总结"),
        ("selling_point_summary", "主图卖点总结"),
        ("product_basics_summary", "产品基础知识总结"),
        ("evidence_boundary", "证据边界"),
    ):
        if not _has_value(main.get(key)):
            problems.append(label)
    expected_refs = [str(item) for item in scope.get("source_refs") or [] if str(item).strip()]
    source_refs = [str(item) for item in main.get("source_refs") or [] if str(item).strip()]
    if set(source_refs) != set(expected_refs):
        problems.append("主图 source_refs 与当前连线素材不一致")
    images = [item for item in main.get("images") or [] if isinstance(item, Mapping)]
    covered_refs = {str(item.get("asset_id") or "") for item in images}
    if set(expected_refs) - covered_refs:
        problems.append("逐张主图内容未覆盖全部当前素材")
    for item in images:
        if not _has_value(item.get("content_summary")):
            problems.append(f"{item.get('asset_name') or item.get('asset_id') or '某张主图'}缺少画面内容")
        if not isinstance(item.get("visual_style"), Mapping) or not item.get("visual_style"):
            problems.append(f"{item.get('asset_name') or item.get('asset_id') or '某张主图'}缺少视觉风格")
    visual = main.get("visual_style_summary")
    required_visual = (
        "palette", "lighting", "background", "composition",
        "product_ratio", "typography", "info_components",
    )
    if not isinstance(visual, Mapping):
        problems.append("视觉风格总结")
    else:
        missing_visual = [key for key in required_visual if not _has_value(visual.get(key))]
        if missing_visual:
            problems.append("视觉风格维度：" + "/".join(missing_visual))
    allowed = set(prepared.get("allowed_evidence_refs") or [])
    for field_name, text_key in (("facts", "statement"), ("page_claims", "claim")):
        values = data.get(field_name)
        if not isinstance(values, list):
            problems.append(field_name)
            continue
        for item in values:
            if not isinstance(item, Mapping) or not _has_value(item.get(text_key) or item.get("value") or item.get("text")):
                continue
            refs = [str(ref) for ref in item.get("evidence_refs") or [] if str(ref).strip()]
            if not refs or any(ref not in allowed for ref in refs):
                problems.append(f"{field_name} 存在未绑定当前合法素材的结论")
                break
    fact_ids = {str(item.get("fact_id") or "") for item in data.get("facts") or [] if isinstance(item, Mapping)}
    claim_ids = {str(item.get("claim_id") or "") for item in data.get("page_claims") or [] if isinstance(item, Mapping)}
    if any(str(item) not in fact_ids for item in main.get("product_fact_ids") or []):
        problems.append("product_fact_ids 引用了不存在的事实")
    if any(str(item) not in claim_ids for item in main.get("selling_point_ids") or []):
        problems.append("selling_point_ids 引用了不存在的页面卖点")
    if problems:
        raise ManualAnalysisError(
            "主图分析结果结构不完整：" + "；".join(dict.fromkeys(problems)) + "；本次未保存。"
        )

def _force_ai_fact_status(data: Dict[str, Any], operation: str, current_data: Mapping[str, Any]) -> None:
    if operation not in {"product_profile", "product_profile_enrich"}:
        return
    for field_name, identity_keys in (
        ("facts", ("fact_id", "field", "statement")),
        ("page_claims", ("claim_id", "claim", "statement")),
    ):
        existing_status: Dict[str, str] = {}
        for item in current_data.get(field_name) or []:
            if not isinstance(item, Mapping):
                continue
            signature = next((str(item.get(key) or "") for key in identity_keys if str(item.get(key) or "")), "")
            if signature:
                existing_status[signature] = str(item.get("verification_status") or item.get("status") or "")
        for item in data.get(field_name) or []:
            if not isinstance(item, dict):
                continue
            signature = next((str(item.get(key) or "") for key in identity_keys if str(item.get(key) or "")), "")
            prior = existing_status.get(signature, "")
            if prior in {"verified", "confirmed", "已核验", "denied", "rejected", "已否定"}:
                item["verification_status"] = prior
            else:
                item["verification_status"] = "pending_review"

def _changed_paths(before: Any, after: Any, prefix: str = "data") -> List[str]:
    if type(before) is not type(after):
        return [prefix]
    if isinstance(before, Mapping):
        result: List[str] = []
        for key in sorted(set(before) | set(after), key=str):
            path = f"{prefix}.{key}"
            if key not in before or key not in after:
                result.append(path)
            else:
                result.extend(_changed_paths(before[key], after[key], path))
        return result
    if isinstance(before, list):
        result = []
        for index in range(max(len(before), len(after))):
            path = f"{prefix}[{index}]"
            if index >= len(before) or index >= len(after):
                result.append(path)
            else:
                result.extend(_changed_paths(before[index], after[index], path))
        return result
    return [] if before == after else [prefix]


def _value_text(value: Any) -> str:
    if value in (None, "", [], {}):
        return "—"
    if isinstance(value, Mapping):
        for key in ("value", "statement", "claim", "text", "content", "summary", "name", "title"):
            if value.get(key) not in (None, "", [], {}):
                return _value_text(value.get(key))
        parts = [f"{key}：{_value_text(child)}" for key, child in value.items() if child not in (None, "", [], {})]
        return "；".join(parts) if parts else "—"
    if isinstance(value, list):
        return "、".join(_value_text(item) for item in value if item not in (None, "", [], {})) or "—"
    return str(value)


def _evidence_text(item: Mapping[str, Any]) -> str:
    refs = [str(value) for value in item.get("evidence_refs") or [] if str(value).strip()]
    status = str(item.get("verification_status") or item.get("status") or "pending_review")
    status_label = {
        "pending_review": "待复核", "verified": "已核验", "confirmed": "已确认",
        "denied": "已否定", "rejected": "已否定",
    }.get(status, status)
    return f"{status_label}；证据：{'、'.join(refs) if refs else '未绑定证据'}"


def _selected_by_ids(values: Any, key: str, selected: Any) -> List[Mapping[str, Any]]:
    items = [item for item in values or [] if isinstance(item, Mapping)]
    selected_ids = {str(item) for item in selected or [] if str(item).strip()}
    return [item for item in items if str(item.get(key) or "") in selected_ids] if selected_ids else items


def _product_profile_markdown(data: Mapping[str, Any], title: str) -> str:
    lines = [f"# {title}", "", "> 状态：待人工复核。仅依据本分析节点当前连线素材。", ""]
    summary = _value_text(data.get("batch_summary"))
    if summary != "—":
        lines.extend(("## 本批分析摘要", "", summary, ""))

    main = data.get("main_image_analysis")
    if isinstance(main, Mapping):
        lines.extend(("## 主图内容", "", _value_text(main.get("content_summary")), ""))
        for image in main.get("images") or []:
            if not isinstance(image, Mapping):
                continue
            name = str(image.get("asset_name") or image.get("asset_id") or "主图")
            lines.append(f"### {name}")
            lines.append("")
            if _has_value(image.get("page_role")):
                lines.append(f"- 页面任务：{_value_text(image.get('page_role'))}")
            lines.append(f"- 画面内容：{_value_text(image.get('content_summary'))}")
            if _has_value(image.get("visible_text")):
                lines.append(f"- 可见文字：{_value_text(image.get('visible_text'))}")
            lines.append(f"- 来源素材：{image.get('asset_id') or '未绑定证据'}")
            if _has_value(image.get("limitations")):
                lines.append(f"- 局限：{_value_text(image.get('limitations'))}")
            lines.append("")

        lines.extend(("## 页面卖点", "", _value_text(main.get("selling_point_summary")), ""))
        claims = _selected_by_ids(data.get("page_claims"), "claim_id", main.get("selling_point_ids"))
        if claims:
            for item in claims:
                claim_type = str(item.get("claim_type") or "页面可见宣称")
                lines.append(f"- {_value_text(item.get('claim') or item)}（{claim_type}；{_evidence_text(item)}）")
        else:
            lines.append("- 未观察到可单列的页面卖点，禁止为了补齐结构而虚构。")
        lines.append("")

        lines.extend(("## 视觉风格", ""))
        visual = main.get("visual_style_summary") if isinstance(main.get("visual_style_summary"), Mapping) else {}
        visual_labels = (
            ("overall_impression", "整体气质"), ("palette", "配色"), ("lighting", "光感"),
            ("background", "背景"), ("composition", "构图"), ("product_ratio", "产品占比"),
            ("typography", "字体层级"), ("info_components", "信息组件"),
        )
        for key, label in visual_labels:
            lines.append(f"- {label}：{_value_text(visual.get(key))}")
        lines.append("")

        lines.extend(("## 产品基础知识", "", _value_text(main.get("product_basics_summary")), ""))
        facts = _selected_by_ids(data.get("facts"), "fact_id", main.get("product_fact_ids"))
        if facts:
            for item in facts:
                lines.append(f"- {_value_text(item.get('statement') or item)}：{_value_text(item.get('value'))}（{_evidence_text(item)}）")
        else:
            lines.append("- 本批未形成有图片证据绑定的产品基础事实候选。")
        lines.append("")

        lines.extend(("## 证据边界", "", _value_text(main.get("evidence_boundary")), ""))
    else:
        lines.extend(("## 产品基础知识", ""))
        product = data.get("product") if isinstance(data.get("product"), Mapping) else {}
        for key, value in product.items():
            lines.append(f"- {key}：{_value_text(value)}")
        for item in data.get("facts") or []:
            if isinstance(item, Mapping):
                lines.append(f"- {_value_text(item.get('statement') or item)}（{_evidence_text(item)}）")
        if not product and not data.get("facts"):
            lines.append("- 本批未形成产品基础知识候选。")
        lines.append("")
        lines.extend(("## 页面卖点", ""))
        for item in data.get("page_claims") or []:
            if isinstance(item, Mapping):
                lines.append(f"- {_value_text(item.get('claim') or item)}（页面宣称；{_evidence_text(item)}）")
        if not data.get("page_claims"):
            lines.append("- 本批未提供页面卖点素材。")
        lines.extend(("", "## 视觉风格", "", "- 本批未按主图结构提取视觉风格；请将主图单独连线后重新运行产品解析。", "", "## 证据边界", "", "页面可见文字只属于页面宣称；未经独立证据核验，不得转为已核验产品事实。", ""))

    for key, label in (("gaps", "信息缺口"), ("risk_notes", "风险与待复核"), ("next_input_suggestions", "下一步可选输入")):
        values = data.get(key)
        if values in (None, "", [], {}):
            continue
        lines.extend((f"## {label}", ""))
        if isinstance(values, list):
            lines.extend(f"- {_value_text(item)}" for item in values)
        else:
            lines.append(_value_text(values))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _fallback_markdown(operation: str, data: Mapping[str, Any]) -> str:
    titles = {
        "product_profile": "我品产品介绍（AI 草稿）",
        "product_profile_enrich": "我品产品介绍补充候选（AI 草稿）",
        "competitor_analysis": "竞品分析（AI 草稿）",
        "visual_style_analysis": "市场主图视觉风格分析（AI 草稿）",
    }
    if operation in {"product_profile", "product_profile_enrich"}:
        return _product_profile_markdown(data, titles[operation])
    preferred = {
        "competitor_analysis": ("competitors", "visual_references", "selling_point_references", "page_roles", "transferable_patterns", "non_transferable_or_risky", "gaps"),
        "visual_style_analysis": ("style_clusters", "palette", "lighting", "composition", "product_ratio", "typography", "info_components", "page_roles", "repeated_patterns", "differentiation_opportunities", "risks", "source_refs"),
    }[operation]
    lines = [f"# {titles[operation]}", "", "> 状态：待人工复核。仅依据本分析节点当前连线素材。", ""]
    for key in preferred:
        if key in data:
            lines.extend((f"## {key}", "", _value_text(data.get(key)), ""))
    return "\n".join(lines).rstrip() + "\n"

def finalize_analysis(
    prepared: Mapping[str, Any], provider_result: Mapping[str, Any], *,
    current_document: Mapping[str, Any], node_id: str = "", revision: int = 0,
    provider: str = "", requested_model: str = "",
) -> Dict[str, Any]:
    finish_reason = str(provider_result.get("finish_reason") or "").strip().lower()
    if finish_reason in {"length", "max_tokens", "incomplete"}:
        raise ManualAnalysisError(
            "分析模型输出被截断，未形成完整 JSON；本次未保存，请减少单批输入后重试。"
        )
    parsed = _extract_json_object(
        provider_result.get("text") or "",
        operation=str(prepared["operation"]),
    )
    if isinstance(parsed.get("data"), Mapping):
        candidate_data = copy.deepcopy(dict(parsed["data"]))
        markdown = str(parsed.get("markdown") or "").strip()
    else:
        candidate_data = copy.deepcopy(parsed)
        markdown = str(candidate_data.pop("markdown", "") or "").strip()

    operation = str(prepared["operation"])
    current_data = copy.deepcopy(prepared.get("current_data") or {})
    warnings = list(prepared.get("warnings") or [])
    # Batch history is application-owned provenance, never provider-authored data.
    candidate_data.pop("analysis_batches", None)
    _normalize_main_image_contract(candidate_data, prepared)
    _sanitize_evidence_refs(
        candidate_data,
        set(prepared.get("allowed_evidence_refs") or []),
        warnings,
    )
    _validate_main_image_contract(candidate_data, prepared)
    data = (
        _progressive_merge(current_data, candidate_data)
        if current_data
        else copy.deepcopy(candidate_data)
    )
    data.setdefault("document_type", {
        "product_profile": "product_profile",
        "product_profile_enrich": "product_profile",
        "competitor_analysis": "competitor_analysis",
        "visual_style_analysis": "visual_style_analysis",
    }[operation])
    data["status"] = "draft"

    protected = _restore_manual_overrides(data, current_document)
    _sanitize_evidence_refs(data, set(prepared.get("allowed_evidence_refs") or []), warnings)
    _force_ai_fact_status(data, operation, current_data)

    batch_id, batch_record = _analysis_batch_record(
        operation=operation,
        prepared=prepared,
        data=data,
        current_data=current_data,
        node_id=node_id,
    )
    batch_record["changed_paths"] = _changed_paths(current_data, data)
    existing_batches = data.get("analysis_batches")
    if not isinstance(existing_batches, list):
        existing_batches = []
    data["analysis_batches"] = _progressive_merge(
        existing_batches,
        [batch_record],
        field_name="analysis_batches",
    )

    if operation in {"product_profile", "product_profile_enrich"} or not markdown:
        markdown = _fallback_markdown(operation, data)
        warnings.append("展示文档已由结构化 data 确定性生成。")

    from_revision = max(0, int(revision or _current_revision(current_document)))
    cumulative_refs: Set[str] = set()
    _collect_string_refs(current_data, cumulative_refs)
    cumulative_evidence_refs = list(
        dict.fromkeys(
            [
                *sorted(cumulative_refs),
                *(str(item) for item in prepared.get("evidence_refs") or [] if str(item).strip()),
            ]
        )
    )
    previous_conversions = current_document.get("conversion_records") or []
    if not isinstance(previous_conversions, list):
        previous_conversions = []
    conversion_records = _progressive_merge(
        previous_conversions,
        list(prepared.get("conversion_records") or []),
        field_name="conversion_records",
    )
    result = {
        "operation": operation,
        "node_id": str(node_id or ""),
        "revision": from_revision + 1,
        "status": "draft",
        "data": data,
        "markdown": markdown.rstrip() + chr(10),
        "evidence_refs": cumulative_evidence_refs,
        "conversion_records": conversion_records,
        "warnings": list(dict.fromkeys(str(item) for item in warnings if str(item).strip())),
        "provider": str(provider or ""),
        "model": str(provider_result.get("model") or requested_model or ""),
        "source_count": len(prepared.get("materials") or []),
        "image_count": len(prepared.get("images") or []),
        "analysis_scope": copy.deepcopy(prepared.get("analysis_scope") or {}),
        "batch_id": batch_id,
        "requires_manual_acceptance": True,
        "protected_manual_paths": protected,
        "diff": {
            "from_revision": from_revision,
            "to_revision": from_revision + 1,
            "changed_paths": _changed_paths(current_data, data),
            "before": current_data,
            "after": copy.deepcopy(data),
        },
    }
    return result
