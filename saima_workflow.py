"""Pure backend domain helpers for the Infinite Canvas Saima v1 workflow.

This module deliberately has no FastAPI dependency.  ``main.py`` can expose the
functions below through local-only endpoints while tests and migration tools can
use the same behaviour directly.

Public API
==========

``normalize_status`` / ``normalize_relation``
    Validate the stable node states and semantic edge relations.
``compose_hypothesis_sentence``
    Deterministically render the eight-field Saima core hypothesis.
``scan_product_folder``
    Read-only recursive inventory with stable IDs and SHA-256 fingerprints.
``inspect_xlsx``
    Read every OOXML worksheet row with the Python standard library.
``inspect_pdf_conversion``
    Inspect (but never run) MinerU or local PDF fallback availability.
``import_saima_packages``
    Import a phase-one handoff and optional phase-two output into normalized
    ``saima-form`` / ``saima-transform`` canvas nodes and semantic edges.
``compile_phase1_handoff`` / ``compile_phase2_output`` /
``compile_saima_packages``
    Compile normalized nodes back to schema-1.0 compatible JSON payloads.
``compile_generation_tasks`` / ``compile_delivery_artifacts``
    Merge executable task rows and write a versioned Markdown, JSON, workbook,
    and ``final_delivery`` compatibility package without touching source files.
``compose_generation_prompt`` / ``compile_generation_preview``
    Deterministically compose the image prompt and enforce all confirmation,
    size, identity, ownership, and upload-approval gates before generation.
``mark_downstream_stale``
    Propagate staleness over semantic edges only; legacy execution edges are
    intentionally ignored.
``AtomicJSONRunStore``
    A persistent, same-directory atomic JSON store for generation runs.

All path-oriented inspection functions are read-only.  In particular, scanning
never classifies from filenames, never follows symlinks, and never enables API
upload.  A competitor asset is forced to ``upload_to_image_api = False`` during
normalization and compilation even when legacy input says otherwise.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shlex
import shutil
import tempfile
import threading
import unicodedata
import uuid
import zipfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple, Union
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape


SAIMA_NODE_SCHEMA_VERSION = "1.0"
COMPAT_SCHEMA_VERSION = "1.0"

NODE_STATUSES: Tuple[str, ...] = (
    "empty",
    "draft",
    "review",
    "confirmed",
    "stale",
    "running",
    "failed",
    "completed",
)
STATUS_LABELS: Mapping[str, str] = {
    "empty": "空白",
    "draft": "草稿",
    "review": "待复核",
    "confirmed": "已确认",
    "stale": "已过期",
    "running": "运行中",
    "failed": "失败",
    "completed": "已完成",
}
_STATUS_ALIASES: Mapping[str, str] = {
    **{value: key for key, value in STATUS_LABELS.items()},
    "pending_review": "review",
    "needs_review": "review",
    "outdated": "stale",
    "done": "completed",
}

SEMANTIC_RELATIONS: Tuple[str, ...] = (
    "supports",
    "contradicts",
    "derives",
    "requires",
    "leads_to",
)

HYPOTHESIS_FIELDS: Tuple[str, ...] = (
    "persona",
    "state",
    "scene",
    "trigger",
    "job",
    "risk",
    "acceptable_price",
    "solution",
)

OWNER_VALUES = frozenset(("self", "competitor", "platform", "unclassified"))
REFERENCE_TYPES = frozenset(
    (
        "identity",
        "evidence",
        "visual",
        "selling_point",
        "fixed_asset",
        "sku",
        "unclassified",
    )
)

FORM_STAGES: Tuple[str, ...] = (
    "materials",
    "product-facts",
    "link-hypotheses",
    "visual-directions",
    "page-tasks",
    "generation-tasks",
)
TRANSFORM_STAGES: Tuple[str, ...] = (
    "material-parse",
    "fact-extract",
    "hypothesis-generate",
    "visual-summarize",
    "task-plan",
    "copy-prompt-generate",
)
STAGE_ALIASES: Mapping[str, Tuple[str, ...]] = {
    "materials": ("materials",),
    "material-parse": ("material-parse", "material_parse"),
    "fact-extract": ("fact-extract", "fact_extract"),
    "product-facts": ("product-facts", "product_facts"),
    "hypothesis-generate": ("hypothesis-generate", "hypothesis_generate", "hypothesis_synthesis"),
    "link-hypotheses": ("link-hypotheses", "link_hypotheses"),
    "visual-summarize": ("visual-summarize", "visual_summarize", "selling_visual_synthesis"),
    "visual-directions": ("visual-directions", "visual_directions", "selling_visual"),
    "task-plan": ("task-plan", "task_plan", "task_compilation"),
    "page-tasks": ("page-tasks", "page_tasks"),
    "copy-prompt-generate": ("copy-prompt-generate", "copy_prompt_generate", "prompt_compilation"),
    "generation-tasks": ("generation-tasks", "generation_tasks", "generation", "prompt_compilation"),
}



# Four user-facing gates.  Strategy spans link and visual nodes.  Gate four is
# deliberately two-part: approving a page plan is not approval of the copy and
# prompt increments that will actually be sent to an image provider.
CONFIRMATION_GATES: Mapping[str, Tuple[str, ...]] = {
    "materials": ("materials",),
    "facts": ("product-facts",),
    "strategy": ("link-hypotheses", "visual-directions"),
    "generation": ("page-tasks", "generation-tasks"),
}

PAGE_TASK_COMPILER_NAME = "saima-deterministic-page-task-compiler"
PAGE_TASK_COMPILER_VERSION = "2.0"
PRODUCT_FIELD_STATUSES = frozenset(("verified", "review", "rejected"))
PRODUCT_BASE_FIELDS: Tuple[str, ...] = (
    "product_id",
    "brand",
    "name",
    "category",
    "is_medical_device",
    "primary_skus",
)

_MEDIA_EXTENSIONS: Mapping[str, frozenset[str]] = {
    "image": frozenset((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".svg")),
    "video": frozenset((".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")),
    "audio": frozenset((".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")),
    "pdf": frozenset((".pdf",)),
    "spreadsheet": frozenset((".xlsx", ".xlsm", ".xls", ".csv", ".tsv")),
    "document": frozenset((".doc", ".docx", ".ppt", ".pptx", ".rtf")),
    "json": frozenset((".json", ".jsonl")),
    "text": frozenset((".txt", ".md", ".html", ".htm", ".xml", ".yaml", ".yml")),
    "archive": frozenset((".zip", ".7z", ".rar", ".tar", ".gz")),
}


class SaimaWorkflowError(ValueError):
    """Base error for malformed Saima domain input."""


class XlsxInspectionError(SaimaWorkflowError):
    """Raised when an XLSX package cannot be inspected safely."""


class RunStoreConflict(SaimaWorkflowError):
    """Raised when optimistic run revision checking detects a stale writer."""


class RunStoreCorruptError(SaimaWorkflowError):
    """Raised when a persisted run store is not valid JSON/store data."""


def normalize_status(value: Any, default: str = "draft") -> str:
    """Return a stable status key, accepting Chinese UI labels and aliases."""

    raw = str(value or "").strip()
    candidate = _STATUS_ALIASES.get(raw, raw.lower().replace("-", "_"))
    if candidate in NODE_STATUSES:
        return candidate
    fallback = str(default or "draft").strip().lower().replace("-", "_")
    if fallback not in NODE_STATUSES:
        raise SaimaWorkflowError(f"Unknown Saima node status: {value!r}")
    return fallback

def _strict_status(value: Any) -> str:
    """Normalize a status while rejecting typos instead of defaulting them."""

    raw = str(value or "").strip()
    candidate = _STATUS_ALIASES.get(raw, raw.lower().replace("-", "_"))
    if candidate not in NODE_STATUSES:
        raise SaimaWorkflowError(f"Unknown Saima node status: {value!r}")
    return candidate



def normalize_relation(value: Any) -> str:
    """Return a stable semantic relation or raise for an unsupported value."""

    candidate = str(value or "").strip().lower().replace("-", "_")
    if candidate not in SEMANTIC_RELATIONS:
        raise SaimaWorkflowError(f"Unknown Saima semantic relation: {value!r}")
    return candidate


def stable_domain_id(kind: str, *parts: Any) -> str:
    """Build an ASCII canvas-safe ID that is stable for the same domain parts."""

    normalized_parts = [unicodedata.normalize("NFKC", str(part or "")).strip().casefold() for part in parts]
    seed = "\x1f".join((str(kind or "domain").strip().casefold(), *normalized_parts))
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    safe_kind = re.sub(r"[^a-z0-9_-]+", "_", str(kind or "domain").strip().lower()).strip("_") or "domain"
    return f"saima_{safe_kind}_{digest}"


def _clean_phrase(value: Any, placeholder: str) -> str:
    if isinstance(value, (list, tuple, set)):
        value = "、".join(str(item).strip() for item in value if str(item).strip())
    text = str(value or "").strip()
    text = re.sub(r"[，,。.;；]+$", "", text).strip()
    return text or placeholder


def compose_hypothesis_sentence(
    hypothesis: Optional[Mapping[str, Any]] = None,
    *,
    placeholder: str = "待补充",
    **overrides: Any,
) -> str:
    """Compose the canonical eight-field Chinese core-hypothesis sentence."""

    values: Dict[str, Any] = dict(hypothesis or {})
    values.update(overrides)
    cleaned = {field: _clean_phrase(values.get(field), placeholder) for field in HYPOTHESIS_FIELDS}
    return (
        f"{cleaned['persona']}，在{cleaned['state']}和{cleaned['scene']}下，"
        f"因为{cleaned['trigger']}，想完成{cleaned['job']}，但担心{cleaned['risk']}，"
        f"因此愿意用{cleaned['acceptable_price']}购买{cleaned['solution']}。"
    )


def _media_kind(extension: str) -> str:
    ext = extension.lower()
    for kind, extensions in _MEDIA_EXTENSIONS.items():
        if ext in extensions:
            return kind
    return "other"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _iso_from_timestamp(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normal_path_key(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).replace("\\", "/").strip("/").casefold()


_COMPETITOR_MARKERS: Tuple[str, ...] = ("竞品", "竞对", "对标", "competitor", "benchmark")
_ASSET_PATH_FIELDS: Tuple[str, ...] = (
    "absolute_path",
    "absolutePath",
    "relative_path",
    "relativePath",
    "path",
    "source_path",
    "sourcePath",
    "origin_path",
    "originPath",
)
_SOURCE_SIGNAL_FIELDS: Tuple[str, ...] = (
    "source_owner",
    "sourceOwner",
    "source_type",
    "sourceType",
    "provenance_owner",
    "provenanceOwner",
    "provenance_type",
    "provenanceType",
    "origin_owner",
    "originOwner",
    "origin_type",
    "originType",
)
_NESTED_SOURCE_FIELDS: Tuple[str, ...] = ("source", "provenance", "origin")
_NESTED_SIGNAL_FIELDS: Tuple[str, ...] = (
    "owner",
    "type",
    "kind",
    "category",
    "source_owner",
    "sourceOwner",
    "source_type",
    "sourceType",
)


def _competitor_marker(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return next((marker for marker in _COMPETITOR_MARKERS if marker in text), "")


def _competitor_safety_reasons(asset: Mapping[str, Any]) -> List[str]:
    """Detect competitor provenance independently of the declared owner."""

    reasons: List[str] = []
    if asset.get("safety_competitor") is True:
        reasons.append("competitor_safety_flag")

    owner_marker = _competitor_marker(asset.get("owner"))
    if owner_marker:
        reasons.append(f"competitor_owner:{owner_marker}")

    for field in _ASSET_PATH_FIELDS:
        raw_path = asset.get(field)
        if raw_path in (None, ""):
            continue
        normalized_path = unicodedata.normalize("NFKC", str(raw_path)).replace(chr(92), "/").casefold()
        for segment in normalized_path.split("/"):
            marker = _competitor_marker(segment)
            if marker:
                reasons.append(f"competitor_path:{field}:{marker}")
                break

    for field in _SOURCE_SIGNAL_FIELDS:
        marker = _competitor_marker(asset.get(field))
        if marker:
            reasons.append(f"competitor_source:{field}:{marker}")

    for container_name in _NESTED_SOURCE_FIELDS:
        source = asset.get(container_name)
        if isinstance(source, Mapping):
            for field in _NESTED_SIGNAL_FIELDS:
                marker = _competitor_marker(source.get(field))
                if marker:
                    reasons.append(f"competitor_source:{container_name}.{field}:{marker}")
            for field in _ASSET_PATH_FIELDS:
                raw_path = source.get(field)
                if raw_path in (None, ""):
                    continue
                normalized_path = unicodedata.normalize("NFKC", str(raw_path)).replace(chr(92), "/").casefold()
                for segment in normalized_path.split("/"):
                    marker = _competitor_marker(segment)
                    if marker:
                        reasons.append(f"competitor_path:{container_name}.{field}:{marker}")
                        break
        else:
            marker = _competitor_marker(source)
            if marker:
                reasons.append(f"competitor_source:{container_name}:{marker}")
    return list(dict.fromkeys(reasons))


def _hint_value(
    relative_path: str,
    absolute_path: str,
    hints: Optional[Mapping[str, Any]],
    direct_hints: Optional[Mapping[str, Any]],
    key: str,
) -> Any:
    wanted = {_normal_path_key(relative_path), _normal_path_key(absolute_path)}
    if direct_hints:
        for hint_path, value in direct_hints.items():
            if _normal_path_key(hint_path) in wanted:
                return value
    if hints:
        for hint_path, value in hints.items():
            if _normal_path_key(hint_path) not in wanted or not isinstance(value, Mapping):
                continue
            return value.get(key)
    return None


def _fingerprint_key(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("fingerprint")
    return str(value or "").strip().casefold().removeprefix("sha256:")


_SCANNED_OBSERVED_FIELDS = frozenset(
    (
        "asset_id",
        "name",
        "absolute_path",
        "absolutePath",
        "relative_path",
        "relativePath",
        "size_bytes",
        "sizeBytes",
        "modified_at",
        "modifiedAt",
        "mtime_ns",
        "file_identity",
        "fingerprint",
        "fingerprint_algorithm",
        "extension",
        "media_kind",
        "duplicate_of_asset_id",
        "safety_competitor",
        "safety_flags",
        "declared_owner",
        "_owner_hint_applied",
        "_reference_type_hint_applied",
        "_matched_previous",
    )
)


def _merge_previous_asset_metadata(current: Dict[str, Any], previous: Mapping[str, Any]) -> None:
    """Preserve prior human metadata without replacing freshly observed facts."""

    owner_hint_applied = bool(current.get("_owner_hint_applied"))
    reference_hint_applied = bool(current.get("_reference_type_hint_applied"))
    for key, value in previous.items():
        name = str(key)
        if name in _SCANNED_OBSERVED_FIELDS:
            continue
        if name == "owner" and owner_hint_applied:
            continue
        if name == "reference_type" and reference_hint_applied:
            continue
        current[name] = deepcopy(value)
    current["_matched_previous"] = True


def _normalize_scanned_asset_safety(item: Dict[str, Any]) -> None:
    """Recompute scan classification/upload while keeping provenance as a flag."""

    matched_previous = bool(item.pop("_matched_previous", False))
    item.pop("_owner_hint_applied", None)
    item.pop("_reference_type_hint_applied", None)

    owner = str(item.get("owner") or "unclassified").strip().lower()
    item["owner"] = owner if owner in OWNER_VALUES else "unclassified"
    reference_type = str(item.get("reference_type") or "unclassified").strip().lower()
    item["reference_type"] = reference_type if reference_type in REFERENCE_TYPES else "unclassified"

    reasons = _competitor_safety_reasons(item)
    item["safety_competitor"] = bool(reasons)
    item["safety_flags"] = reasons

    classified = (
        matched_previous
        and item["owner"] != "unclassified"
        and item["reference_type"] != "unclassified"
    )
    if reasons and item["owner"] != "competitor":
        classified = False
    item["classification"] = "classified" if classified else "unclassified"
    item["upload_to_image_api"] = (
        matched_previous
        and item.get("upload_to_image_api") is True
        and classified
        and item["owner"] != "competitor"
        and not reasons
    )


def _assign_scan_asset_ids(
    assets: List[Dict[str, Any]],
    previous_assets: Optional[Union[Sequence[Mapping[str, Any]], Mapping[str, Any]]],
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Reuse prior IDs deterministically, then mark exact-content duplicates."""

    previous_source: Any = previous_assets
    if isinstance(previous_source, Mapping):
        previous_source = previous_source.get("assets")
    if not isinstance(previous_source, Sequence) or isinstance(previous_source, (str, bytes, bytearray)):
        previous_source = []

    previous_records: List[Dict[str, Any]] = []
    for index, raw in enumerate(previous_source):
        if not isinstance(raw, Mapping):
            continue
        asset_id = str(raw.get("asset_id") or "").strip()
        if not asset_id:
            continue
        previous_records.append(
            {
                "index": index,
                "asset_id": asset_id,
                "path_key": _normal_path_key(raw.get("relative_path")),
                "fingerprint": _fingerprint_key(raw),
                "asset": deepcopy(dict(raw)),
            }
        )

    assets.sort(key=lambda item: _normal_path_key(item.get("relative_path")))
    used_previous: set[int] = set()
    used_asset_ids: set[str] = set()

    def reuse(current: Dict[str, Any], record_index: int) -> bool:
        record = previous_records[record_index]
        identifier = record["asset_id"]
        if record_index in used_previous or identifier in used_asset_ids:
            return False
        current["asset_id"] = identifier
        _merge_previous_asset_metadata(current, record["asset"])
        used_previous.add(record_index)
        used_asset_ids.add(identifier)
        return True

    previous_by_path: Dict[str, List[int]] = {}
    for record_index, record in enumerate(previous_records):
        if record["path_key"]:
            previous_by_path.setdefault(record["path_key"], []).append(record_index)

    # Same relative path wins even when file contents have changed.
    for current in assets:
        path_key = _normal_path_key(current.get("relative_path"))
        candidates = [
            index
            for index in previous_by_path.get(path_key, [])
            if index not in used_previous and previous_records[index]["asset_id"] not in used_asset_ids
        ]
        current_fingerprint = _fingerprint_key(current)
        candidates.sort(
            key=lambda index: (
                previous_records[index]["fingerprint"] != current_fingerprint,
                previous_records[index]["index"],
            )
        )
        for record_index in candidates:
            if reuse(current, record_index):
                break

    # A renamed file may reuse an unclaimed prior ID only when the fingerprint
    # is a unique one-to-one match among the remaining records.
    current_by_fingerprint: Dict[str, List[int]] = {}
    for current_index, current in enumerate(assets):
        if current.get("asset_id"):
            continue
        fingerprint = _fingerprint_key(current)
        if fingerprint:
            current_by_fingerprint.setdefault(fingerprint, []).append(current_index)
    previous_by_fingerprint: Dict[str, List[int]] = {}
    for record_index, record in enumerate(previous_records):
        if record_index in used_previous or record["asset_id"] in used_asset_ids or not record["fingerprint"]:
            continue
        previous_by_fingerprint.setdefault(record["fingerprint"], []).append(record_index)
    for fingerprint, current_indexes in current_by_fingerprint.items():
        previous_indexes = previous_by_fingerprint.get(fingerprint, [])
        if len(current_indexes) == 1 and len(previous_indexes) == 1:
            reuse(assets[current_indexes[0]], previous_indexes[0])

    fingerprint_counts: Dict[str, int] = {}
    for item in assets:
        fingerprint = _fingerprint_key(item)
        fingerprint_counts[fingerprint] = fingerprint_counts.get(fingerprint, 0) + 1
    for item in assets:
        if item.get("asset_id"):
            continue
        fingerprint = _fingerprint_key(item)
        if item.get("file_identity"):
            identity_parts = ("native", item["file_identity"])
        elif fingerprint_counts[fingerprint] == 1:
            identity_parts = ("content", fingerprint)
        else:
            identity_parts = ("duplicate", fingerprint, _normal_path_key(item.get("relative_path")))
        identifier = stable_domain_id("asset", *identity_parts)
        collision = 1
        while identifier in used_asset_ids:
            identifier = stable_domain_id("asset", *identity_parts, "collision", collision)
            collision += 1
        item["asset_id"] = identifier
        used_asset_ids.add(identifier)

    duplicate_groups: Dict[str, List[Dict[str, Any]]] = {}
    for item in assets:
        item["duplicate_of_asset_id"] = ""
        duplicate_groups.setdefault(_fingerprint_key(item), []).append(item)
    for group in duplicate_groups.values():
        if len(group) < 2:
            continue
        canonical_id = group[0]["asset_id"]
        for duplicate in group[1:]:
            duplicate["duplicate_of_asset_id"] = canonical_id

    for item in assets:
        _normalize_scanned_asset_safety(item)

    missing = [
        deepcopy(record["asset"])
        for record_index, record in enumerate(previous_records)
        if record_index not in used_previous
    ]
    missing.sort(key=lambda item: (_normal_path_key(item.get("relative_path")), str(item.get("asset_id") or "")))
    return missing, len(previous_records), len(used_previous)


def _generated_scan_directory_reason(relative_path: Any) -> str:
    parts = [
        unicodedata.normalize("NFKC", part).casefold()
        for part in Path(str(relative_path or "")).parts
        if part not in ("", ".")
    ]
    if not parts:
        return ""
    name = parts[-1]
    if name == "saima_delivery" or name.startswith("saima_delivery_"):
        return "generated_saima_delivery"
    if name == "final_delivery" or name.startswith("final_delivery_"):
        return "generated_final_delivery"
    if name.startswith(".") and ".building" in name:
        return "generated_building_temp"
    if len(parts) >= 3 and tuple(parts[-3:]) == ("data", "saima", "conversions"):
        return "generated_conversion_cache"
    return ""


def scan_product_folder(
    root: Union[str, os.PathLike[str]],
    *,
    hints: Optional[Mapping[str, Mapping[str, Any]]] = None,
    owner_hints: Optional[Mapping[str, Any]] = None,
    reference_type_hints: Optional[Mapping[str, Any]] = None,
    previous_assets: Optional[Union[Sequence[Mapping[str, Any]], Mapping[str, Any]]] = None,
    include_hidden: bool = False,
    include_generated: bool = False,
) -> Dict[str, Any]:
    """Create a read-only, deterministic inventory of a local product folder.

    Hints may set only ``owner`` and ``reference_type``.  They never constitute
    classification approval and can never turn on ``upload_to_image_api``.
    Symlinks are skipped so an in-scope scan cannot escape the selected root.
    When previous_assets is supplied, an unchanged relative path reuses its ID
    first; otherwise a unique unclaimed fingerprint may match a renamed file.
    Prior records not matched by the current scan are returned as missing.
    Generated delivery/conversion/temp directories are pruned by default and
    may be included only with include_generated=True.
    """

    root_path = Path(root).expanduser().resolve(strict=True)
    if not root_path.is_dir():
        raise NotADirectoryError(str(root_path))

    assets: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    excluded_directories: List[Dict[str, str]] = []

    def on_walk_error(error: OSError) -> None:
        errors.append({"path": str(getattr(error, "filename", root_path)), "error": str(error)})

    for dirpath, dirnames, filenames in os.walk(root_path, topdown=True, followlinks=False, onerror=on_walk_error):
        current = Path(dirpath)
        retained_directories: List[str] = []
        for name in sorted(
            dirnames,
            key=lambda item: unicodedata.normalize("NFKC", item).casefold(),
        ):
            candidate = current / name
            if candidate.is_symlink():
                continue
            relative_directory = str(candidate.relative_to(root_path))
            generated_reason = (
                "" if include_generated else _generated_scan_directory_reason(relative_directory)
            )
            if generated_reason:
                excluded_directories.append(
                    {"path": relative_directory, "reason": generated_reason}
                )
                continue
            if not include_hidden and name.startswith("."):
                continue
            retained_directories.append(name)
        dirnames[:] = retained_directories
        for filename in sorted(filenames, key=lambda item: unicodedata.normalize("NFKC", item).casefold()):
            if not include_hidden and filename.startswith("."):
                continue
            path = current / filename
            relative = str(path.relative_to(root_path))
            if path.is_symlink():
                errors.append({"path": relative, "error": "symlink_skipped"})
                continue
            try:
                before = path.stat()
                fingerprint = _sha256_file(path)
                after = path.stat()
                if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
                    fingerprint = _sha256_file(path)
                    after = path.stat()
            except (OSError, PermissionError) as exc:
                errors.append({"path": relative, "error": str(exc)})
                continue

            absolute = str(path.resolve(strict=True))
            owner_hint_value = _hint_value(relative, absolute, hints, owner_hints, "owner")
            owner = str(owner_hint_value or "unclassified").strip().lower()
            if owner not in OWNER_VALUES:
                owner = "unclassified"
            reference_type_hint_value = _hint_value(
                relative, absolute, hints, reference_type_hints, "reference_type"
            )
            reference_type = str(reference_type_hint_value or "unclassified").strip().lower()
            if reference_type not in REFERENCE_TYPES:
                reference_type = "unclassified"
            extension = path.suffix.lower()
            assets.append(
                {
                    "asset_id": "",
                    "name": path.name,
                    "absolute_path": absolute,
                    "relative_path": relative,
                    "size_bytes": after.st_size,
                    "modified_at": _iso_from_timestamp(after.st_mtime),
                    "mtime_ns": after.st_mtime_ns,
                    "file_identity": f"{after.st_dev}:{after.st_ino}" if int(after.st_ino or 0) else "",
                    "fingerprint": fingerprint,
                    "fingerprint_algorithm": "sha256",
                    "extension": extension,
                    "media_kind": _media_kind(extension),
                    "classification": "unclassified",
                    "owner": owner,
                    "reference_type": reference_type,
                    "upload_to_image_api": False,
                    "_owner_hint_applied": owner_hint_value is not None,
                    "_reference_type_hint_applied": reference_type_hint_value is not None,
                    "conversion_status": "not_inspected",
                }
            )

    missing_assets, previous_asset_count, matched_previous_asset_count = _assign_scan_asset_ids(
        assets,
        previous_assets,
    )
    return {
        "schema_version": SAIMA_NODE_SCHEMA_VERSION,
        "root": str(root_path),
        "scanned_at": _now_iso(),
        "file_count": len(assets),
        "assets": assets,
        "previous_asset_count": previous_asset_count,
        "matched_previous_asset_count": matched_previous_asset_count,
        "missing_assets": missing_assets,
        "excluded_directories": excluded_directories,
        "errors": errors,
        "read_only": True,
    }


_CELL_REF_RE = re.compile(r"^([A-Za-z]+)([0-9]+)$")


def _column_number(letters: str) -> int:
    value = 0
    for char in letters.upper():
        if not ("A" <= char <= "Z"):
            raise XlsxInspectionError(f"Invalid cell column: {letters!r}")
        value = value * 26 + ord(char) - ord("A") + 1
    return value


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> List[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    values: List[str] = []
    for item in root.findall(".//{*}si"):
        values.append("".join(node.text or "" for node in item.findall(".//{*}t")))
    return values


def _xlsx_relationships(archive: zipfile.ZipFile) -> Dict[str, str]:
    path = "xl/_rels/workbook.xml.rels"
    if path not in archive.namelist():
        raise XlsxInspectionError("XLSX is missing workbook relationships")
    root = ET.fromstring(archive.read(path))
    relationships: Dict[str, str] = {}
    for relation in root.findall(".//{*}Relationship"):
        relation_id = relation.attrib.get("Id", "")
        target = relation.attrib.get("Target", "")
        if not relation_id or not target:
            continue
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            resolved = posixpath.normpath(posixpath.join("xl", target))
        relationships[relation_id] = resolved
    return relationships


def _xlsx_cell_value(cell: ET.Element, shared_strings: Sequence[str]) -> Tuple[Any, str, Optional[str]]:
    data_type = cell.attrib.get("t", "n")
    formula_node = cell.find("{*}f")
    formula = formula_node.text if formula_node is not None else None
    if data_type == "inlineStr":
        value = "".join(node.text or "" for node in cell.findall(".//{*}t"))
        return value, "inline_string", formula
    value_node = cell.find("{*}v")
    raw = value_node.text if value_node is not None else None
    if raw is None:
        return None, "blank", formula
    if data_type == "s":
        try:
            return shared_strings[int(raw)], "shared_string", formula
        except (ValueError, IndexError) as exc:
            raise XlsxInspectionError(f"Invalid shared string index: {raw!r}") from exc
    if data_type == "b":
        return raw == "1", "boolean", formula
    if data_type in ("str", "e", "d"):
        labels = {"str": "string", "e": "error", "d": "date"}
        return raw, labels[data_type], formula
    try:
        if re.fullmatch(r"[-+]?[0-9]+", raw):
            return int(raw), "number", formula
        return float(raw), "number", formula
    except ValueError:
        return raw, "string", formula


def inspect_xlsx(path: Union[str, os.PathLike[str]]) -> Dict[str, Any]:
    """Read complete XLSX worksheet row metadata through ZIP/XML only."""

    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError(str(source))
    try:
        with zipfile.ZipFile(source, "r") as archive:
            names = set(archive.namelist())
            if "xl/workbook.xml" not in names:
                raise XlsxInspectionError("File is not a valid OOXML workbook")
            shared_strings = _xlsx_shared_strings(archive)
            relationships = _xlsx_relationships(archive)
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            sheets: List[Dict[str, Any]] = []
            for order, sheet in enumerate(workbook.findall(".//{*}sheets/{*}sheet"), start=1):
                relation_id = sheet.attrib.get(
                    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", ""
                )
                target = relationships.get(relation_id, "")
                if not target or target not in names:
                    raise XlsxInspectionError(f"Worksheet target is missing for {sheet.attrib.get('name', order)!r}")
                worksheet = ET.fromstring(archive.read(target))
                rows: List[Dict[str, Any]] = []
                max_column = 0
                max_row = 0
                for fallback_row, row in enumerate(worksheet.findall(".//{*}sheetData/{*}row"), start=1):
                    row_number = int(row.attrib.get("r") or fallback_row)
                    max_row = max(max_row, row_number)
                    cells: List[Dict[str, Any]] = []
                    row_max_column = 0
                    for fallback_col, cell in enumerate(row.findall("{*}c"), start=1):
                        coordinate = cell.attrib.get("r") or f"A{row_number}"
                        match = _CELL_REF_RE.match(coordinate)
                        column_index = _column_number(match.group(1)) if match else fallback_col
                        row_max_column = max(row_max_column, column_index)
                        value, data_type, formula = _xlsx_cell_value(cell, shared_strings)
                        cells.append(
                            {
                                "coordinate": coordinate,
                                "column_index": column_index,
                                "value": value,
                                "data_type": data_type,
                                "formula": formula,
                                "style_index": int(cell.attrib.get("s") or 0),
                            }
                        )
                    values: List[Any] = [None] * row_max_column
                    for item in cells:
                        values[item["column_index"] - 1] = item["value"]
                    max_column = max(max_column, row_max_column)
                    rows.append(
                        {
                            "row_number": row_number,
                            "values": values,
                            "cells": cells,
                            "non_empty_count": sum(value not in (None, "") for value in values),
                        }
                    )
                merged = [node.attrib.get("ref", "") for node in worksheet.findall(".//{*}mergeCells/{*}mergeCell")]
                sheets.append(
                    {
                        "name": sheet.attrib.get("name") or f"Sheet{order}",
                        "order": order,
                        "sheet_id": sheet.attrib.get("sheetId", ""),
                        "row_count": len(rows),
                        "max_row": max_row,
                        "max_column": max_column,
                        "rows": rows,
                        "merged_ranges": merged,
                    }
                )
    except zipfile.BadZipFile as exc:
        raise XlsxInspectionError(f"Invalid XLSX ZIP container: {source}") from exc
    stat = source.stat()
    return {
        "schema_version": SAIMA_NODE_SCHEMA_VERSION,
        "absolute_path": str(source),
        "backend": "stdlib-zip-xml",
        "size_bytes": stat.st_size,
        "modified_at": _iso_from_timestamp(stat.st_mtime),
        "fingerprint": _sha256_file(source),
        "sheet_count": len(sheets),
        "sheets": sheets,
        "full_rows": True,
        "source_modified": False,
    }


def _command_available(command: Optional[Union[str, Sequence[str]]]) -> Tuple[bool, Optional[str]]:
    if not command:
        return False, None
    if isinstance(command, str):
        try:
            parts = shlex.split(command, posix=os.name != "nt")
        except ValueError:
            parts = [command]
    else:
        parts = [str(item) for item in command]
    if not parts:
        return False, None
    executable = parts[0].strip('"\'')
    explicit = Path(executable).expanduser()
    resolved = str(explicit.resolve()) if explicit.is_file() else shutil.which(executable)
    return bool(resolved), str(command) if isinstance(command, str) else " ".join(parts)


def _detect_pdf_fallback() -> Tuple[bool, Optional[str]]:
    for command in ("pdftotext", "mutool"):
        resolved = shutil.which(command)
        if resolved:
            return True, command
    for module in ("pypdf", "PyPDF2", "fitz"):
        try:
            if importlib.util.find_spec(module) is not None:
                return True, module
        except (ImportError, ValueError, AttributeError):
            continue
    return False, None


def inspect_pdf_conversion(
    path: Union[str, os.PathLike[str]],
    *,
    mineru_command: Optional[Union[str, Sequence[str]]] = None,
    fallback_available: Optional[bool] = None,
    fallback_backend: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect PDF conversion readiness without invoking or writing anything."""

    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError(str(source))
    with source.open("rb") as handle:
        is_pdf = handle.read(5) == b"%PDF-"

    configured = mineru_command or os.environ.get("SAIMA_MINERU_COMMAND")
    mineru_available, detected_mineru = _command_available(configured)
    if not mineru_available and not configured:
        for candidate in ("mineru", "magic-pdf"):
            mineru_available, detected_mineru = _command_available(candidate)
            if mineru_available:
                break

    if fallback_available is None:
        has_fallback, detected_fallback = _detect_pdf_fallback()
    else:
        has_fallback = bool(fallback_available)
        detected_fallback = fallback_backend or ("configured-local-parser" if has_fallback else None)

    if not is_pdf:
        status = "invalid_pdf"
        preferred_backend = None
    elif mineru_available:
        status = "mineru_available"
        preferred_backend = "mineru"
    elif has_fallback:
        status = "fallback_available"
        preferred_backend = detected_fallback or "local_pdf_parser"
    else:
        status = "unsupported"
        preferred_backend = None
    stat = source.stat()
    return {
        "schema_version": SAIMA_NODE_SCHEMA_VERSION,
        "absolute_path": str(source),
        "status": status,
        "preferred_backend": preferred_backend,
        "mineru": {"available": mineru_available, "command": detected_mineru or configured},
        "fallback": {"available": has_fallback, "backend": detected_fallback},
        "fallback_quality": "lower_than_mineru" if status == "fallback_available" else None,
        "size_bytes": stat.st_size,
        "modified_at": _iso_from_timestamp(stat.st_mtime),
        "source_modified": False,
        "conversion_performed": False,
    }


def _read_json_object(value: Union[str, os.PathLike[str], Mapping[str, Any]], label: str) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return deepcopy(dict(value))
    path = Path(value).expanduser().resolve(strict=True)
    with path.open("r", encoding="utf-8-sig") as handle:
        result = json.load(handle)
    if not isinstance(result, dict):
        raise SaimaWorkflowError(f"{label} must contain a JSON object")
    return result


def _as_list(value: Any) -> List[Any]:
    return deepcopy(value) if isinstance(value, list) else []


def _normalize_asset(asset: Mapping[str, Any]) -> Dict[str, Any]:
    item = deepcopy(dict(asset))
    path_key = item.get("relative_path") or item.get("absolute_path") or item.get("name") or json.dumps(item, sort_keys=True)
    item["asset_id"] = str(item.get("asset_id") or stable_domain_id("asset", path_key))
    declared_owner = str(item.get("owner") or "unclassified").strip().lower()
    declared_owner = declared_owner if declared_owner in OWNER_VALUES else "unclassified"
    safety_reasons = _competitor_safety_reasons(item)
    owner = "competitor" if safety_reasons else declared_owner
    if safety_reasons and declared_owner != "competitor":
        item["declared_owner"] = declared_owner
    item["owner"] = owner if owner in OWNER_VALUES else "unclassified"
    item["safety_competitor"] = bool(safety_reasons)
    item["safety_flags"] = safety_reasons

    reference_type = str(item.get("reference_type") or "unclassified").strip().lower()
    item["reference_type"] = reference_type if reference_type in REFERENCE_TYPES else "unclassified"
    item.pop("classification_issue", None)
    item.pop("original_reference_type", None)
    if item["owner"] == "competitor" and item["reference_type"] not in {"visual", "selling_point"}:
        item["original_reference_type"] = item["reference_type"]
        item["reference_type"] = "unclassified"
        item["classification_issue"] = "competitor_reference_type_not_allowed"
    classified = item["owner"] != "unclassified" and item["reference_type"] != "unclassified"
    item["classification"] = "classified" if classified else "unclassified"
    item["upload_to_image_api"] = (
        item.get("upload_to_image_api") is True
        and item["owner"] != "competitor"
        and not safety_reasons
        and classified
    )
    return item


_ASSET_REF_SINGLE_KEYS = frozenset(
    (
        "asset_id",
        "assetId",
        "evidence_asset_id",
        "evidenceAssetId",
        "reference_asset_id",
        "referenceAssetId",
    )
)
_ASSET_REF_LIST_KEYS = frozenset(
    (
        "asset_ids",
        "assetIds",
        "evidence_asset_ids",
        "evidenceAssetIds",
        "reference_asset_ids",
        "referenceAssetIds",
        "evidence_refs",
        "evidenceRefs",
    )
)


def _remove_forbidden_asset_refs(value: Any, forbidden_ids: set[str]) -> Any:
    if isinstance(value, Mapping):
        result: Dict[str, Any] = {}
        for key, child in value.items():
            name = str(key)
            if name in _ASSET_REF_SINGLE_KEYS and str(child or "") in forbidden_ids:
                continue
            if name in _ASSET_REF_LIST_KEYS and isinstance(child, list):
                result[name] = [
                    _remove_forbidden_asset_refs(item, forbidden_ids)
                    for item in child
                    if not (
                        (isinstance(item, str) and item in forbidden_ids)
                        or (
                            isinstance(item, Mapping)
                            and str(item.get("asset_id") or item.get("assetId") or "") in forbidden_ids
                        )
                    )
                ]
                continue
            result[name] = _remove_forbidden_asset_refs(child, forbidden_ids)
        return result
    if isinstance(value, list):
        return [
            _remove_forbidden_asset_refs(item, forbidden_ids)
            for item in value
            if not (
                isinstance(item, Mapping)
                and str(item.get("asset_id") or item.get("assetId") or "") in forbidden_ids
            )
        ]
    return deepcopy(value)


def _sanitize_claims(claims: Any, assets: Sequence[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    non_self_ids = {
        str(asset.get("asset_id"))
        for asset in assets
        if str(asset.get("asset_id") or "")
        and (
            str(asset.get("owner") or "") != "self"
            or bool(_competitor_safety_reasons(asset))
        )
    }
    clean: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for index, raw in enumerate(claims if isinstance(claims, list) else []):
        if not isinstance(raw, Mapping):
            continue
        claim = deepcopy(dict(raw))
        rejected = sorted(set(_collect_evidence_refs(claim)) & non_self_ids)
        if rejected:
            claim = _remove_forbidden_asset_refs(claim, set(rejected))
            previous = claim.get("rejected_evidence_refs") if isinstance(claim.get("rejected_evidence_refs"), list) else []
            claim["rejected_evidence_refs"] = list(dict.fromkeys([*previous, *rejected]))
            claim["status"] = "review"
            warnings.append(
                f"claim {claim.get('claim_id') or index + 1} needs review: non-self evidence {', '.join(rejected)}"
            )
        clean.append(claim)
    return clean, warnings


def _normalize_hypothesis(link: Mapping[str, Any], source_confirmed: bool) -> Dict[str, Any]:
    nested = link.get("hypothesis") if isinstance(link.get("hypothesis"), Mapping) else {}
    hypothesis: Dict[str, Any] = deepcopy(dict(nested))
    for field in HYPOTHESIS_FIELDS:
        value = nested.get(field) if isinstance(nested, Mapping) else None
        if value in (None, "") and field in link:
            value = link.get(field)
        hypothesis[field] = deepcopy(value) if value is not None else ""
    missing = [field for field in HYPOTHESIS_FIELDS if not str(hypothesis.get(field) or "").strip()]
    hypothesis["status"] = "review" if missing else ("confirmed" if source_confirmed else "draft")
    hypothesis["missing_fields"] = missing
    return hypothesis


def _normalize_links(links: Iterable[Any], source_confirmed: bool) -> Tuple[List[Dict[str, Any]], List[str]]:
    normalized: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for index, raw in enumerate(links, start=1):
        if not isinstance(raw, Mapping):
            warnings.append(f"links[{index - 1}] was ignored because it is not an object")
            continue
        link = deepcopy(dict(raw))
        link["link_id"] = str(link.get("link_id") or stable_domain_id("link", index, link.get("name")))
        link["order"] = int(link.get("order") or index)
        hypothesis = _normalize_hypothesis(link, source_confirmed)
        link["hypothesis"] = hypothesis
        link["hypothesis_sentence"] = compose_hypothesis_sentence(hypothesis)
        if hypothesis["missing_fields"]:
            warnings.append(
                f"{link['link_id']} hypothesis needs review: missing {', '.join(hypothesis['missing_fields'])}"
            )
        normalized.append(link)
    normalized.sort(key=lambda item: (int(item.get("order") or 0), str(item.get("link_id") or "")))
    return normalized, warnings


def _normalize_phase2_tasks(payload: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    if not payload:
        return []
    tasks: List[Dict[str, Any]] = []
    for raw in payload.get("tasks") if isinstance(payload.get("tasks"), list) else []:
        if not isinstance(raw, Mapping) or not str(raw.get("task_id") or "").strip():
            continue
        task: Dict[str, Any] = {"task_id": str(raw["task_id"])}
        if isinstance(raw.get("visible_copy"), Mapping):
            task["visible_copy"] = deepcopy(dict(raw["visible_copy"]))
        if isinstance(raw.get("prompt_delta"), Mapping):
            task["prompt_delta"] = deepcopy(dict(raw["prompt_delta"]))
        if isinstance(raw.get("review_notes"), list):
            task["review_notes"] = deepcopy(raw["review_notes"])
        elif raw.get("review_notes") not in (None, ""):
            task["review_notes"] = [str(raw["review_notes"])]
        if raw.get("prompt_revision") not in (None, ""):
            task["prompt_revision"] = deepcopy(raw["prompt_revision"])
        if raw.get("generation_prompt") not in (None, ""):
            task["legacy_generation_prompt"] = str(raw["generation_prompt"])
        visible = task.get("visible_copy") if isinstance(task.get("visible_copy"), Mapping) else {}
        delta = task.get("prompt_delta") if isinstance(task.get("prompt_delta"), Mapping) else {}
        missing = [
            *[f"visible_copy.{key}" for key in ("headline", "subtitle", "cards", "footer") if key not in visible],
            *[f"prompt_delta.{key}" for key in ("composition", "visual_evidence", "page_specific_constraints") if key not in delta],
        ]
        if missing:
            task["contract_status"] = "review"
            task["contract_missing_fields"] = missing
            task["legacy_schema_version"] = COMPAT_SCHEMA_VERSION
        tasks.append(task)
    return tasks


def _annotate_legacy_page_tasks(tasks: Any, product_id: str) -> List[Dict[str, Any]]:
    required = (
        "task_id", "product_id", "link_id", "type", "identity_bindings",
        "evidence_bindings", "visible_copy", "prompt_delta", "dimensions",
        "risks", "status", "review",
    )
    normalized: List[Dict[str, Any]] = []
    for raw in tasks if isinstance(tasks, list) else []:
        if not isinstance(raw, Mapping):
            continue
        task = deepcopy(dict(raw))
        missing = [field for field in required if field not in task]
        if "product_id" in missing and product_id:
            # Preserve the old task verbatim; product_id is only an annotation
            # for review and is not injected as if the legacy task supplied it.
            pass
        if missing:
            task["contract_status"] = "review"
            task["contract_missing_fields"] = missing
            task["legacy_schema_version"] = COMPAT_SCHEMA_VERSION
            task.setdefault("review_notes", [])
            if not isinstance(task["review_notes"], list):
                task["review_notes"] = [str(task["review_notes"])]
            task["review_notes"].append("旧 1.0 页面任务缺少新编译契约字段，需人工复核")
        normalized.append(task)
    return normalized
def _collect_evidence_refs(value: Any) -> List[str]:
    found: List[str] = []
    keys = _ASSET_REF_SINGLE_KEYS | _ASSET_REF_LIST_KEYS

    def visit(item: Any, parent_key: str = "") -> None:
        if isinstance(item, Mapping):
            for key, child in item.items():
                key_string = str(key)
                if key_string in keys:
                    if isinstance(child, str) and child.strip():
                        found.append(child.strip())
                    elif isinstance(child, list):
                        for part in child:
                            if isinstance(part, str) and part.strip():
                                found.append(part.strip())
                            elif isinstance(part, Mapping):
                                nested_id = part.get("asset_id") or part.get("assetId")
                                if str(nested_id or "").strip():
                                    found.append(str(nested_id).strip())
                visit(child, key_string)
        elif isinstance(item, list):
            for child in item:
                visit(child, parent_key)

    visit(value)
    return list(dict.fromkeys(found))


def _field_name(record: Mapping[str, Any]) -> str:
    for key in ("field", "field_name", "fieldName", "key", "name"):
        value = str(record.get(key) or "").strip()
        if value:
            return value
    return ""


def _product_field_metadata(product: Mapping[str, Any], facts: Any) -> Dict[str, Dict[str, Any]]:
    """Collect field-level evidence metadata without changing source values."""

    records: Dict[str, Dict[str, Any]] = {}
    sources: List[Any] = [
        product.get("field_evidence"),
        product.get("fieldEvidence"),
        product.get("product_field_evidence"),
        product.get("productFieldEvidence"),
        facts,
    ]
    for source in sources:
        if isinstance(source, Mapping):
            for field, raw in source.items():
                if isinstance(raw, Mapping):
                    item = deepcopy(dict(raw))
                    item.setdefault("field", str(field))
                    records[str(field)] = item
        elif isinstance(source, list):
            for raw in source:
                if not isinstance(raw, Mapping):
                    continue
                field = _field_name(raw)
                if field:
                    records[field] = deepcopy(dict(raw))
    for field in PRODUCT_BASE_FIELDS:
        raw_value = product.get(field)
        if isinstance(raw_value, Mapping) and any(
            key in raw_value for key in ("value", "status", "evidence_asset_ids", "evidenceRefs")
        ):
            item = deepcopy(dict(raw_value))
            item.setdefault("field", field)
            records[field] = item
    return records


def _product_field_value(product: Mapping[str, Any], field: str, metadata: Mapping[str, Mapping[str, Any]]) -> Any:
    raw = product.get(field)
    if isinstance(raw, Mapping) and "value" in raw:
        return deepcopy(raw.get("value"))
    record = metadata.get(field)
    if isinstance(record, Mapping) and "value" in record:
        return deepcopy(record.get("value"))
    return deepcopy(raw)


def validate_product_facts(
    product: Mapping[str, Any],
    facts: Any = None,
    assets: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Validate every base field against self-owned evidence and review state.

    Older schema-1.0 scalar fields are retained verbatim, but receive a review
    record rather than being silently treated as verified.
    """

    source_product = product if isinstance(product, Mapping) else {}
    metadata = _product_field_metadata(source_product, facts)
    asset_map = {
        str(asset.get("asset_id") or ""): asset
        for asset in (assets or [])
        if isinstance(asset, Mapping) and str(asset.get("asset_id") or "")
    }
    fields: List[Dict[str, Any]] = []
    issues: List[str] = []
    for field in PRODUCT_BASE_FIELDS:
        record = deepcopy(metadata.get(field) or {})
        value = _product_field_value(source_product, field, metadata)
        has_value = value is not None and value != "" and value != []
        declared = str(record.get("status") or "review").strip().lower()
        invalid_status = declared not in PRODUCT_FIELD_STATUSES
        status = "review" if invalid_status else declared
        refs = _collect_evidence_refs(record)
        rejected_refs: List[str] = []
        accepted_refs: List[str] = []
        for asset_id in refs:
            asset = asset_map.get(asset_id)
            if (
                asset is not None
                and str(asset.get("owner") or "") == "self"
                and not _competitor_safety_reasons(asset)
            ):
                accepted_refs.append(asset_id)
            else:
                rejected_refs.append(asset_id)
        reasons: List[str] = []
        if invalid_status:
            reasons.append(f"invalid_status:{declared or 'empty'}")
        if not has_value:
            reasons.append("value_missing")
        if rejected_refs:
            reasons.append("non_self_or_missing_evidence")
        if status == "verified" and not accepted_refs:
            reasons.append("verified_without_self_evidence")
        if reasons and status == "verified":
            status = "review"
        if status != "verified":
            reasons.append(f"status_{status}")
        normalized = {
            "field": field,
            "value": value,
            "status": status,
            "evidence_asset_ids": list(dict.fromkeys(accepted_refs)),
            "rejected_evidence_refs": list(dict.fromkeys(rejected_refs)),
            "review_reasons": list(dict.fromkeys(reasons)),
        }
        fields.append(normalized)
        if normalized["review_reasons"]:
            issues.append(f"产品字段 {field} 待复核：{', '.join(normalized['review_reasons'])}")
    return {
        "valid": not issues,
        "fields": fields,
        "by_field": {item["field"]: deepcopy(item) for item in fields},
        "issues": issues,
    }
def _node(
    product_key: str,
    stage: str,
    node_type: str,
    title: str,
    status: str,
    data: Mapping[str, Any],
    x: int,
    y: int,
    evidence_refs: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    node_id = stable_domain_id(node_type.replace("saima-", ""), product_key, stage)
    return {
        "id": node_id,
        "domainId": stable_domain_id("domain", product_key, stage),
        "type": node_type,
        "title": title,
        "x": x,
        "y": y,
        "w": 420,
        "h": 320,
        "schemaVersion": SAIMA_NODE_SCHEMA_VERSION,
        "stage": stage,
        "status": normalize_status(status),
        "data": deepcopy(dict(data)),
        "evidenceRefs": list(dict.fromkeys(evidence_refs or [])),
        "manualOverrides": {},
        "revision": 1,
        "upstreamRevisions": {},
        "fieldMeta": {"source": "import", "authorship": "imported", "confirmation": normalize_status(status)},
        "history": [],
    }


def _semantic_edges(product_key: str, nodes: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    by_stage = {str(node.get("stage")): str(node.get("id")) for node in nodes}
    ordered = (
        "materials",
        "material-parse",
        "fact-extract",
        "product-facts",
        "hypothesis-generate",
        "link-hypotheses",
        "visual-summarize",
        "visual-directions",
        "task-plan",
        "page-tasks",
        "copy-prompt-generate",
        "generation-tasks",
    )
    edges: List[Dict[str, Any]] = []
    for source_stage, target_stage in zip(ordered, ordered[1:]):
        relation = "derives" if target_stage in FORM_STAGES else "leads_to"
        source = by_stage[source_stage]
        target = by_stage[target_stage]
        edges.append(
            {
                "id": stable_domain_id("edge", product_key, source_stage, target_stage, relation),
                "from": source,
                "to": target,
                "channel": "semantic",
                "relation": relation,
            }
        )
    return edges


def import_saima_packages(
    phase1_handoff: Union[str, os.PathLike[str], Mapping[str, Any]],
    phase2_output: Optional[Union[str, os.PathLike[str], Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Normalize existing Saima JSON packages into a classic-canvas template."""

    phase1 = _read_json_object(phase1_handoff, "phase1_handoff")
    phase2 = _read_json_object(phase2_output, "phase2_output") if phase2_output is not None else None
    product = deepcopy(phase1.get("product")) if isinstance(phase1.get("product"), Mapping) else {}
    product_key = str(product.get("product_id") or stable_domain_id("product", product.get("name"), phase1.get("product_root")))
    source_confirmed = str(phase1.get("status") or "").strip().lower() == "confirmed"
    base_status = "confirmed" if source_confirmed else "draft"
    warnings: List[str] = []

    assets = [_normalize_asset(item) for item in _as_list(phase1.get("assets")) if isinstance(item, Mapping)]
    claims, claim_warnings = _sanitize_claims(phase1.get("claims"), assets)
    warnings.extend(claim_warnings)
    links, link_warnings = _normalize_links(_as_list(phase1.get("links")), source_confirmed)
    warnings.extend(link_warnings)
    tasks = _annotate_legacy_page_tasks(phase1.get("tasks"), product_key)
    phase2_tasks = _normalize_phase2_tasks(phase2)
    product_validation = validate_product_facts(product, product.get("facts"), assets)

    materials_status = base_status
    if any(asset.get("classification") == "unclassified" for asset in assets):
        materials_status = "review"
    facts_status = (
        base_status
        if product and isinstance(phase1.get("claims"), list) and not claim_warnings and product_validation["valid"]
        else "review"
    )
    hypothesis_status = base_status
    if not links or any(link["hypothesis"].get("missing_fields") for link in links):
        hypothesis_status = "review"
    visual_system = deepcopy(phase1.get("visual_system")) if isinstance(phase1.get("visual_system"), Mapping) else {}
    visual_directions = [
        {"link_id": link["link_id"], "visual_direction": deepcopy(link.get("visual_direction") or "")}
        for link in links
    ]
    visual_status = base_status if visual_system and all(item["visual_direction"] for item in visual_directions) else "review"
    task_status = base_status if tasks else "review"
    generation_status = base_status if phase2_tasks else "empty"

    meta = {
        "schema_version": str(phase1.get("schema_version") or COMPAT_SCHEMA_VERSION),
        "source_status": str(phase1.get("status") or "draft"),
        "product_root": str(phase1.get("product_root") or ""),
        "strategy_markdown": str(phase1.get("strategy_markdown") or ""),
        "stage2_contract": deepcopy(phase1.get("stage2_contract")) if isinstance(phase1.get("stage2_contract"), Mapping) else {},
    }
    specifications = (
        ("materials", "saima-form", "素材输入与分类", materials_status, {"handoffMeta": meta, "assets": assets}, 0, 80),
        ("material-parse", "saima-transform", "素材解析", "completed" if assets else "empty", {"operation": "parse_assets", "recordCount": len(assets)}, 520, 80),
        ("fact-extract", "saima-transform", "事实提取", "completed" if product else "empty", {"operation": "extract_facts"}, 1040, 80),
        ("product-facts", "saima-form", "产品事实与证据", facts_status, {"product": product, "claims": claims, "facts": deepcopy(product.get("facts")) if isinstance(product.get("facts"), list) else [], "product_field_validation": product_validation, "legacy_compatibility": True, "compliance": deepcopy(phase1.get("compliance")) if isinstance(phase1.get("compliance"), Mapping) else {}}, 1560, 80),
        ("hypothesis-generate", "saima-transform", "核心假设生成", "completed" if links else "empty", {"operation": "generate_hypotheses"}, 2080, 80),
        ("link-hypotheses", "saima-form", "链接核心假设", hypothesis_status, {"links": links}, 2600, 80),
        ("visual-summarize", "saima-transform", "视觉总结", "completed" if visual_system else "empty", {"operation": "generate_selling_visual"}, 3120, 80),
        ("visual-directions", "saima-form", "链接视觉方向", visual_status, {"visual_system": visual_system, "linkVisualDirections": visual_directions}, 3640, 80),
        ("task-plan", "saima-transform", "页面任务规划", "completed" if tasks else "empty", {"operation": "compile_tasks", "recordCount": len(tasks)}, 4160, 80),
        ("page-tasks", "saima-form", "主图、SKU图与详情页任务", task_status, {"tasks": tasks}, 4680, 80),
        ("copy-prompt-generate", "saima-transform", "文案与提示词生成", "completed" if phase2_tasks else "empty", {"operation": "compile_prompts"}, 5200, 80),
        ("generation-tasks", "saima-form", "生图任务与版本", generation_status, {"handoff_source": str((phase2 or {}).get("handoff_source") or "phase1_handoff.json"), "tasks": phase2_tasks}, 5720, 80),
    )
    nodes: List[Dict[str, Any]] = []
    for stage, node_type, title, status, data, x, y in specifications:
        nodes.append(
            _node(
                product_key,
                stage,
                node_type,
                title,
                status,
                data,
                x,
                y,
                _collect_evidence_refs(data),
            )
        )
    connections = _semantic_edges(product_key, nodes)
    return {
        "schema_version": SAIMA_NODE_SCHEMA_VERSION,
        "settings": {"workflow": "saima-v1", "schemaVersion": SAIMA_NODE_SCHEMA_VERSION, "productId": product_key},
        "nodes": nodes,
        "connections": connections,
        "warnings": warnings,
    }


def _coerce_nodes(value: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]]) -> List[Dict[str, Any]]:
    raw = value.get("nodes") if isinstance(value, Mapping) else value
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise SaimaWorkflowError("nodes must be a list or an object containing a nodes list")
    return [deepcopy(dict(item)) for item in raw if isinstance(item, Mapping)]


def _stage_node(nodes: Sequence[Mapping[str, Any]], stage: str) -> Optional[Mapping[str, Any]]:
    accepted = set(STAGE_ALIASES.get(stage, (stage,)))
    return next((node for node in nodes if str(node.get("stage") or "") in accepted), None)


def _stage_data(nodes: Sequence[Mapping[str, Any]], stage: str) -> Dict[str, Any]:
    node = _stage_node(nodes, stage)
    return deepcopy(dict(node.get("data"))) if node and isinstance(node.get("data"), Mapping) else {}


def _visual_string_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item or "").strip()]
    text = str(value or "").strip()
    return [text] if text else []


def _first_visual_value(value: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        text = str(value.get(key) or "").strip()
        if text:
            return text
    return ""


def _visual_direction_details(value: Any) -> Tuple[str, List[str]]:
    """Return deterministic display text plus missing structured components."""

    if isinstance(value, str):
        return value.strip(), []
    if not isinstance(value, Mapping):
        return "", ["场景", "色彩", "光感", "信息组件"]

    atmosphere = _first_visual_value(value, "atmosphere", "scene_atmosphere", "sceneAtmosphere", "scene")
    primary = _first_visual_value(value, "primary_color", "primaryColor")
    secondary = _first_visual_value(value, "secondary_color", "secondaryColor")
    lighting = _first_visual_value(value, "lighting", "light")
    backgrounds = _visual_string_list(
        value.get("background_elements")
        if "background_elements" in value
        else value.get("backgroundElements")
    )
    components = _visual_string_list(
        value.get("information_components")
        if "information_components" in value
        else value.get("informationComponents")
    )

    missing: List[str] = []
    if not atmosphere:
        missing.append("场景")
    if not primary and not secondary:
        missing.append("色彩")
    if not lighting:
        missing.append("光感")
    if not components:
        missing.append("信息组件")

    parts: List[str] = []
    if atmosphere:
        parts.append(f"场景氛围：{atmosphere}")
    colors = [item for item in (primary, secondary) if item]
    if colors:
        parts.append(f"色彩：{'搭配'.join(colors)}")
    if lighting:
        parts.append(f"光感：{lighting}")
    if backgrounds:
        parts.append(f"背景元素：{'、'.join(backgrounds)}")
    if components:
        parts.append(f"信息组件：{'、'.join(components)}")
    return "；".join(parts), missing

def _visual_direction_signature(value: Any) -> Dict[str, str]:
    """Normalize scene/color/light/components independently for comparison."""

    def clean(raw: Any) -> str:
        if isinstance(raw, list):
            raw = "、".join(str(item) for item in raw)
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(raw or "")).casefold())

    if isinstance(value, Mapping):
        colors = [
            _first_visual_value(value, "primary_color", "primaryColor"),
            _first_visual_value(value, "secondary_color", "secondaryColor"),
        ]
        return {
            "scene": clean(_first_visual_value(value, "atmosphere", "scene_atmosphere", "sceneAtmosphere", "scene")),
            "color": clean([item for item in colors if item]),
            "light": clean(_first_visual_value(value, "lighting", "light")),
            "components": clean(
                value.get("information_components")
                if "information_components" in value
                else value.get("informationComponents")
            ),
        }
    text = str(value or "").strip()
    if not text:
        return {"scene": "", "color": "", "light": "", "components": ""}
    labelled: Dict[str, str] = {}
    aliases = {"场景氛围": "scene", "场景": "scene", "色彩": "color", "颜色": "color", "光感": "light", "光线": "light", "信息组件": "components", "组件": "components"}
    for part in re.split(r"[；;]", text):
        if "：" in part:
            label, raw = part.split("：", 1)
        elif ":" in part:
            label, raw = part.split(":", 1)
        else:
            continue
        key = aliases.get(label.strip())
        if key:
            labelled[key] = clean(raw)
    if labelled:
        return {key: labelled.get(key, "") for key in ("scene", "color", "light", "components")}
    return {"scene": clean(text), "color": "", "light": "", "components": ""}

_MAIN_PAGE_ROLES: Tuple[Tuple[str, str], ...] = (
    ("场景需求点击图", "呈现该链接已确认的使用场景与产品身份"),
    ("产品事实证明图", "仅呈现已绑定证据支持的产品事实"),
    ("结构或材质证明图", "仅呈现已绑定证据支持的结构或材质"),
    ("使用体验图", "呈现已确认的使用场景，不添加效果承诺"),
    ("核心解决方案图", "汇总该链接已确认且有证据的购买理由"),
)
_DETAIL_PAGE_ROLES: Tuple[Tuple[str, str], ...] = (
    ("信任建立", "产品身份与已核验购买理由"),
    ("场景问题", "链接假设中已经确认的具体场景"),
    ("核心方案", "已有产品事实如何回应场景"),
    ("结构或材质", "有证据的结构、材质或组成"),
    ("细节特写", "有证据的产品细节"),
    ("人群与场景", "已确认人群和场景"),
    ("选择决策", "SKU、颜色或规格选择"),
    ("使用方法", "有证据的使用步骤"),
    ("参数与边界", "已核验参数及合规边界"),
    ("信息收口", "包装、服务或日常使用信息"),
)


def _variant_values(value: Any) -> List[Dict[str, Any]]:
    values: List[Dict[str, Any]] = []
    if isinstance(value, Mapping):
        values = [deepcopy(dict(value))]
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, Mapping):
                values.append(deepcopy(dict(item)))
            elif str(item or "").strip():
                values.append({"value": str(item).strip()})
    elif str(value or "").strip():
        for part in re.split(r"[,，、;/；|]+", str(value)):
            if part.strip():
                values.append({"value": part.strip()})
    return values


def _variant_label(item: Mapping[str, Any]) -> str:
    for key in ("color", "colour", "颜色", "sku_name", "skuName", "name", "label", "value", "sku_id", "skuId"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def _sku_variants(product: Mapping[str, Any], fact_records: Any) -> List[Dict[str, Any]]:
    """Return only source-present SKU/color candidates; never invent a color."""

    collected: List[Dict[str, Any]] = []

    def add(raw: Any, metadata: Optional[Mapping[str, Any]] = None) -> None:
        source = raw.get("value") if isinstance(raw, Mapping) and "value" in raw else raw
        inherited = metadata if metadata is not None else (raw if isinstance(raw, Mapping) else {})
        for candidate in _variant_values(source):
            for key in ("status", "evidence_asset_ids", "evidenceRefs", "evidence_refs"):
                if key not in candidate and isinstance(inherited, Mapping) and key in inherited:
                    candidate[key] = deepcopy(inherited[key])
            collected.append(candidate)

    for key in ("primary_skus", "skus", "sku", "colors", "colours", "颜色"):
        add(product.get(key))
    if isinstance(fact_records, list):
        for record in fact_records:
            if not isinstance(record, Mapping):
                continue
            field = _field_name(record).strip().casefold()
            if field not in {"primary_skus", "skus", "sku", "colors", "colours", "color", "colour", "颜色"}:
                continue
            if str(record.get("status") or "review").strip().lower() == "rejected":
                continue
            add(record.get("value"), record)
    deduped: Dict[str, Dict[str, Any]] = {}
    for item in collected:
        label = _variant_label(item)
        if not label:
            continue
        key = unicodedata.normalize("NFKC", label).strip().casefold()
        candidate = deepcopy(item)
        candidate["label"] = label
        candidate["status"] = (
            str(item.get("status") or "review").strip().lower()
            if str(item.get("status") or "review").strip().lower() in PRODUCT_FIELD_STATUSES
            else "review"
        )
        deduped.setdefault(key, candidate)
    return [deduped[key] for key in sorted(deduped)]


def _matching_identity_assets(
    assets: Sequence[Mapping[str, Any]],
    variant: Optional[Mapping[str, Any]] = None,
) -> List[Mapping[str, Any]]:
    identities = [
        asset
        for asset in assets
        if str(asset.get("owner") or "") == "self"
        and str(asset.get("reference_type") or "") == "identity"
        and not _competitor_safety_reasons(asset)
    ]
    identities.sort(key=lambda item: str(item.get("asset_id") or ""))
    label = _variant_label(variant or {})
    if not label:
        return identities
    wanted = unicodedata.normalize("NFKC", label).casefold()
    matched = []
    for asset in identities:
        values = [asset.get(key) for key in ("color", "colour", "颜色", "sku_name", "skuName", "variant")]
        if any(wanted == unicodedata.normalize("NFKC", str(value or "")).strip().casefold() for value in values):
            matched.append(asset)
    return matched


def _claim_evidence_bindings(
    claim_ids: Sequence[str],
    claims: Sequence[Mapping[str, Any]],
    assets: Mapping[str, Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    wanted = {str(item) for item in claim_ids if str(item).strip()}
    bindings: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for claim in claims:
        claim_id = str(claim.get("claim_id") or "")
        if wanted and claim_id not in wanted:
            continue
        if str(claim.get("status") or "review").strip().lower() == "rejected":
            continue
        for asset_id in _collect_evidence_refs(claim):
            asset = assets.get(asset_id)
            if (
                asset_id in seen
                or asset is None
                or str(asset.get("owner") or "") != "self"
                or _competitor_safety_reasons(asset)
            ):
                continue
            seen.add(asset_id)
            bindings.append(
                {
                    "asset_id": asset_id,
                    "claim_id": claim_id,
                    "purpose": "我品事实证据",
                    "include_in_api": asset.get("upload_to_image_api") is True,
                }
            )
    return bindings


def _variant_evidence_bindings(
    variant: Mapping[str, Any], assets: Mapping[str, Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    bindings: List[Dict[str, Any]] = []
    for asset_id in _collect_evidence_refs(variant):
        asset = assets.get(asset_id)
        if (
            asset is None
            or str(asset.get("owner") or "") != "self"
            or _competitor_safety_reasons(asset)
        ):
            continue
        bindings.append(
            {
                "asset_id": asset_id,
                "purpose": "SKU/颜色事实证据",
                "include_in_api": asset.get("upload_to_image_api") is True,
            }
        )
    return bindings
def _task_record(
    *,
    product_id: str,
    link_id: str,
    task_type: str,
    sequence: int,
    role: str,
    objective: str,
    identity_assets: Sequence[Mapping[str, Any]],
    evidence_bindings: Sequence[Mapping[str, Any]],
    claim_ids: Sequence[str],
    dimensions: str,
    variant: Optional[Mapping[str, Any]] = None,
    extra_review_reasons: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    type_code = {"main": "M", "sku": "S", "detail": "D"}[task_type]
    task_id = f"{link_id}-{type_code}{sequence:02d}"
    identity = identity_assets[0] if identity_assets else None
    identity_bindings = []
    if identity is not None:
        identity_bindings.append(
            {
                "asset_id": str(identity.get("asset_id") or ""),
                "purpose": "唯一产品身份基准",
                "include_in_api": identity.get("upload_to_image_api") is True,
            }
        )
    evidence = [deepcopy(dict(item)) for item in evidence_bindings]
    reference_bindings = [*identity_bindings, *evidence]
    reasons = list(extra_review_reasons or [])
    if identity is None:
        reasons.append("缺少我品身份基准")
    if not evidence:
        reasons.append("当前页尚未绑定已核验我品证据")
    reasons.append("visible_copy 与 prompt_delta 待阶段二填写并复核")
    reasons = [reason for reason in reasons if not str(reason).startswith("visible_copy ")]
    if variant and str(variant.get("status") or "review") != "verified":
        reasons.append("SKU/颜色字段尚未通过逐字段证据核验")
    reasons = list(dict.fromkeys(reasons))
    reference_asset_ids = [str(item.get("asset_id") or "") for item in reference_bindings if str(item.get("asset_id") or "")]
    risks = [
        {"code": stable_domain_id("risk", task_id, reason), "message": reason, "status": "open"}
        for reason in reasons
    ]
    return {
        "schema_version": PAGE_TASK_COMPILER_VERSION,
        "compiler_contract": PAGE_TASK_COMPILER_NAME,
        "task_id": task_id,
        "stable_id": stable_domain_id("page_task", product_id, link_id, task_type, sequence, _variant_label(variant or {})),
        "product_id": product_id,
        "link_id": link_id,
        "type": task_type,
        "sequence": sequence,
        "role": role,
        "objective": objective,
        "variant": deepcopy(dict(variant)) if isinstance(variant, Mapping) else {},
        "identity_asset_id": str(identity.get("asset_id") or "") if identity else "",
        "identity_bindings": identity_bindings,
        "evidence_bindings": evidence,
        "reference_asset_ids": reference_asset_ids,
        "reference_bindings": reference_bindings,
        "required_claim_ids": list(dict.fromkeys(str(item) for item in claim_ids if str(item).strip())),
        "visible_copy": {"headline": "", "subtitle": "", "cards": [], "footer": ""},
        "prompt_delta": {"composition": "", "visual_evidence": [], "page_specific_constraints": []},
        "dimensions": dimensions,
        "risks": risks,
        "risk_level": "review" if reasons else "normal",
        "status": "review" if reasons else "draft",
        "review": {"required": bool(reasons), "status": "review" if reasons else "draft", "reasons": reasons},
        "review_notes": reasons,
        "output_filename": f"{product_id}_{link_id}_{task_type}_{sequence:02d}.png" if product_id else f"{link_id}_{task_type}_{sequence:02d}.png",
    }


def compile_page_tasks(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
) -> Dict[str, Any]:
    """Deterministically compile the complete page-plan skeleton.

    The compiler only copies source-present product/claim/asset identifiers.  It
    creates empty copy/prompt increments, making evidence gaps reviewable rather
    than asking an LLM to guess missing product facts.
    """

    nodes = _coerce_nodes(node_input)
    materials = _stage_data(nodes, "materials")
    facts_data = _stage_data(nodes, "product-facts")
    hypothesis_data = _stage_data(nodes, "link-hypotheses")
    product = facts_data.get("product") if isinstance(facts_data.get("product"), Mapping) else {}
    product_metadata = _product_field_metadata(product, facts_data.get("facts"))
    product_id = str(_product_field_value(product, "product_id", product_metadata) or facts_data.get("product_id") or "").strip()
    assets = [_normalize_asset(item) for item in _as_list(materials.get("assets")) if isinstance(item, Mapping)]
    asset_map = {str(item.get("asset_id") or ""): item for item in assets if str(item.get("asset_id") or "")}
    claims, _ = _sanitize_claims(facts_data.get("claims"), assets)
    links, _ = _normalize_links(_as_list(hypothesis_data.get("links")), False)
    field_validation = validate_product_facts(product, facts_data.get("facts"), assets)
    variants = _sku_variants(product, facts_data.get("facts"))
    if not variants:
        variants = [{"label": "", "status": "review", "review_reason": "未提供颜色或 SKU 事实"}]

    tasks: List[Dict[str, Any]] = []
    page_map: List[Dict[str, Any]] = []
    detail_page_map: List[Dict[str, Any]] = []
    for link in links:
        link_id = str(link.get("link_id") or "")
        claim_ids = [
            *[str(item) for item in _as_list(link.get("core_claim_ids"))],
            *[str(item) for item in _as_list(link.get("supporting_claim_ids"))],
        ]
        evidence_bindings = _claim_evidence_bindings(claim_ids, claims, asset_map)
        identities = _matching_identity_assets(assets)
        link_task_ids: Dict[str, List[str]] = {"main": [], "sku": [], "detail": []}
        for sequence, (role, objective) in enumerate(_MAIN_PAGE_ROLES, start=1):
            task = _task_record(
                product_id=product_id,
                link_id=link_id,
                task_type="main",
                sequence=sequence,
                role=role,
                objective=objective,
                identity_assets=identities,
                evidence_bindings=evidence_bindings,
                claim_ids=claim_ids,
                dimensions="1440x1440",
            )
            tasks.append(task)
            link_task_ids["main"].append(task["task_id"])
        for sequence, variant in enumerate(variants, start=1):
            task = _task_record(
                product_id=product_id,
                link_id=link_id,
                task_type="sku",
                sequence=sequence,
                role="购买选择图",
                objective="仅呈现产品事实中已有的颜色或 SKU 选择信息",
                identity_assets=_matching_identity_assets(assets, variant),
                evidence_bindings=_variant_evidence_bindings(variant, asset_map),
                claim_ids=[],
                dimensions="1440x1440",
                variant=variant,
                extra_review_reasons=[str(variant.get("review_reason") or "")] if variant.get("review_reason") else [],
            )
            tasks.append(task)
            link_task_ids["sku"].append(task["task_id"])
        for sequence, (role, objective) in enumerate(_DETAIL_PAGE_ROLES, start=1):
            task = _task_record(
                product_id=product_id,
                link_id=link_id,
                task_type="detail",
                sequence=sequence,
                role=role,
                objective=objective,
                identity_assets=identities,
                evidence_bindings=evidence_bindings,
                claim_ids=claim_ids,
                dimensions="1440x1920",
            )
            tasks.append(task)
            link_task_ids["detail"].append(task["task_id"])
            detail_page_map.append(
                {"link_id": link_id, "sequence": sequence, "role": role, "task_id": task["task_id"]}
            )
        page_map.append(
            {
                "link_id": link_id,
                "main_task_ids": link_task_ids["main"],
                "sku_task_ids": link_task_ids["sku"],
                "detail_task_ids": link_task_ids["detail"],
            }
        )
    return {
        "product_id": product_id,
        "compiler_contract": {
            "name": PAGE_TASK_COMPILER_NAME,
            "version": PAGE_TASK_COMPILER_VERSION,
            "deterministic": True,
            "main_count_per_link": 5,
            "main_size": "1440x1440",
            "sku_size": "1440x1440",
            "detail_size": "1440x1920",
            "sku_split_by_color": True,
        },
        "defaults": {
            "main_count": 5,
            "main_size": "1440x1440",
            "detail_size": "1440x1920",
            "sku_split_by_color": True,
        },
        "product_field_validation": field_validation,
        "page_map": page_map,
        "detail_page_map": detail_page_map,
        "tasks": tasks,
    }
def _uses_page_task_contract(task_data: Mapping[str, Any]) -> bool:
    contract = task_data.get("compiler_contract")
    return (
        isinstance(contract, Mapping)
        and str(contract.get("name") or "") == PAGE_TASK_COMPILER_NAME
        and str(contract.get("version") or "") == PAGE_TASK_COMPILER_VERSION
    )


def _page_task_contract_issues(task_data: Mapping[str, Any], links: Sequence[Mapping[str, Any]]) -> List[str]:
    if not _uses_page_task_contract(task_data):
        return []
    tasks = [item for item in _as_list(task_data.get("tasks")) if isinstance(item, Mapping)]
    issues: List[str] = []
    required = {
        "task_id", "stable_id", "product_id", "link_id", "type", "identity_bindings",
        "evidence_bindings", "visible_copy", "prompt_delta", "dimensions", "risks", "status", "review",
    }
    task_ids: set[str] = set()
    stable_ids: set[str] = set()
    for index, task in enumerate(tasks, start=1):
        missing = sorted(required - set(task))
        if missing:
            issues.append(f"任务 {task.get('task_id') or index} 缺少编译契约字段 {', '.join(missing)}")
        task_id = str(task.get("task_id") or "")
        stable_id = str(task.get("stable_id") or "")
        if not task_id or task_id in task_ids:
            issues.append(f"页面任务 ID 缺失或重复：{task_id or index}")
        task_ids.add(task_id)
        if not stable_id or stable_id in stable_ids:
            issues.append(f"页面任务 stable_id 缺失或重复：{stable_id or index}")
        stable_ids.add(stable_id)
        if str(task.get("status") or "") != "confirmed":
            issues.append(f"任务 {task_id or index} 尚未逐项确认")
        if not isinstance(task.get("visible_copy"), Mapping) or not isinstance(task.get("prompt_delta"), Mapping):
            issues.append(f"任务 {task_id or index} 缺少结构化文案或提示词增量")
        if not isinstance(task.get("risks"), list) or not isinstance(task.get("review"), Mapping):
            issues.append(f"任务 {task_id or index} 缺少风险/复核信息")
        else:
            review = task.get("review") or {}
            unresolved_risks = [risk for risk in task.get("risks") or [] if isinstance(risk, Mapping) and str(risk.get("status") or "open") not in {"resolved", "accepted", "closed"}]
            if review.get("required") is True or unresolved_risks:
                issues.append(f"任务 {task_id or index} 仍有未关闭的复核或风险项")
        if not isinstance(task.get("identity_bindings"), list) or not task.get("identity_bindings"):
            issues.append(f"任务 {task_id or index} 缺少我品身份绑定")
        if not isinstance(task.get("evidence_bindings"), list) or not task.get("evidence_bindings"):
            issues.append(f"任务 {task_id or index} 缺少我品事实证据绑定")
    for link in links:
        link_id = str(link.get("link_id") or "")
        by_type = {
            task_type: [task for task in tasks if str(task.get("link_id") or "") == link_id and str(task.get("type") or "") == task_type]
            for task_type in ("main", "sku", "detail")
        }
        if len(by_type["main"]) != 5:
            issues.append(f"{link_id} 必须恰好有 5 张主图任务")
        if any(_task_size(task) != {"width": 1440, "height": 1440, "text": "1440x1440"} for task in by_type["main"]):
            issues.append(f"{link_id} 主图必须为 1440x1440 方图")
        if not by_type["sku"]:
            issues.append(f"{link_id} 至少需要 1 个 SKU 任务")
        if any(_task_size(task) != {"width": 1440, "height": 1440, "text": "1440x1440"} for task in by_type["sku"]):
            issues.append(f"{link_id} SKU 图必须为 1440x1440 方图")
        if not by_type["detail"]:
            issues.append(f"{link_id} 缺少详情页地图任务")
        if any(_task_size(task) != {"width": 1440, "height": 1920, "text": "1440x1920"} for task in by_type["detail"]):
            issues.append(f"{link_id} 详情页任务必须为 1440x1920")
    if not isinstance(task_data.get("page_map"), list) or not isinstance(task_data.get("detail_page_map"), list):
        issues.append("新页面编译契约缺少 page_map/detail_page_map")
    return list(dict.fromkeys(issues))


def _generation_content_issues(nodes: Sequence[Mapping[str, Any]]) -> List[Tuple[str, str]]:
    page_data = _stage_data(nodes, "page-tasks")
    generation = _stage_data(nodes, "generation-tasks")
    if not _uses_page_task_contract(page_data):
        return []
    page_tasks = [item for item in _as_list(page_data.get("tasks")) if isinstance(item, Mapping)]
    generation_tasks = _generation_task_payloads(generation)
    by_id = {str(item.get("task_id") or ""): item for item in generation_tasks}
    issues: List[Tuple[str, str]] = []
    for page_task in page_tasks:
        task_id = str(page_task.get("task_id") or "")
        task = by_id.get(task_id)
        if task is None:
            issues.append(("generation-tasks", f"任务 {task_id} 缺少 generation-task 文案与提示词"))
            continue
        visible = task.get("visible_copy")
        delta = task.get("prompt_delta")
        if not isinstance(visible, Mapping) or not str(visible.get("headline") or "").strip():
            issues.append(("generation-tasks", f"任务 {task_id} 缺少消费者可见主标题"))
        if not isinstance(delta, Mapping) or not str(delta.get("composition") or "").strip():
            issues.append(("generation-tasks", f"任务 {task_id} 缺少 prompt_delta.composition"))
        if isinstance(delta, Mapping):
            for key in ("visual_evidence", "page_specific_constraints"):
                if not isinstance(delta.get(key), list):
                    issues.append(("generation-tasks", f"任务 {task_id} 的 prompt_delta.{key} 必须为数组"))
    extra = sorted(set(by_id) - {str(item.get("task_id") or "") for item in page_tasks})
    if extra:
        issues.append(("generation-tasks", f"存在未绑定 page-task 的提示词任务：{', '.join(extra)}"))
    return issues
def _phase1_content_issues(nodes: Sequence[Mapping[str, Any]]) -> List[Tuple[str, str]]:
    issues: List[Tuple[str, str]] = []
    materials = _stage_data(nodes, "materials")
    facts = _stage_data(nodes, "product-facts")
    hypotheses = _stage_data(nodes, "link-hypotheses")
    visuals = _stage_data(nodes, "visual-directions")
    task_data = _stage_data(nodes, "page-tasks")

    assets = [_normalize_asset(item) for item in _as_list(materials.get("assets")) if isinstance(item, Mapping)]
    if not assets:
        issues.append(("materials", "素材清单为空"))
    if any(asset.get("classification") == "unclassified" for asset in assets):
        issues.append(("materials", "仍有未分类或不允许分类的素材"))

    product = facts.get("product")
    if not isinstance(product, Mapping) or not product:
        issues.append(("product-facts", "产品基础信息为空"))
    elif facts.get("legacy_compatibility") is not True:
        field_validation = validate_product_facts(product, facts.get("facts"), assets)
        for message in field_validation["issues"]:
            issues.append(("product-facts", message))
    claims, claim_warnings = _sanitize_claims(facts.get("claims"), assets)
    if not claims:
        issues.append(("product-facts", "产品卖点与事实为空"))
    for warning in claim_warnings:
        issues.append(("product-facts", warning))
    self_asset_ids = {
        str(asset.get("asset_id"))
        for asset in assets
        if (
            str(asset.get("owner") or "") == "self"
            and not _competitor_safety_reasons(asset)
        )
    }
    for index, claim in enumerate(claims, start=1):
        refs = set(_collect_evidence_refs(claim))
        if not refs:
            issues.append(("product-facts", f"claim {claim.get('claim_id') or index} 缺少我品证据"))
        elif not refs <= self_asset_ids:
            issues.append(("product-facts", f"claim {claim.get('claim_id') or index} 含非我品证据"))

    links, _ = _normalize_links(_as_list(hypotheses.get("links")), True)
    if not links:
        issues.append(("link-hypotheses", "链接核心假设为空"))
    for link in links:
        missing = link.get("hypothesis", {}).get("missing_fields", [])
        if missing:
            issues.append(("link-hypotheses", f"{link.get('link_id')} 核心假设缺少 {', '.join(missing)}"))

    visual_items = _as_list(
        visuals.get("linkVisualDirections")
        if isinstance(visuals.get("linkVisualDirections"), list)
        else visuals.get("links")
    )
    direction_inputs: Dict[str, Any] = {}
    for item in visual_items:
        if not isinstance(item, Mapping):
            continue
        raw_direction: Any = ""
        for key in ("visual_direction", "visualDirection", "direction"):
            if key in item:
                raw_direction = item.get(key)
                break
        direction_inputs[str(item.get("link_id") or item.get("linkId") or "")] = raw_direction

    seen_directions: Dict[str, str] = {}
    for link in links:
        link_id = str(link.get("link_id") or "")
        raw_direction = (
            direction_inputs[link_id]
            if link_id in direction_inputs
            else link.get("visual_direction")
        )
        direction, missing_parts = _visual_direction_details(raw_direction)
        if missing_parts:
            issues.append(
                ("visual-directions", f"{link_id} 视觉方向缺少 {', '.join(missing_parts)}")
            )
        elif not direction:
            issues.append(("visual-directions", f"{link.get('link_id')} 缺少独立视觉方向"))
        else:
            component_signature = _visual_direction_signature(raw_direction)
            direction_key = "|".join(
                f"{key}={component_signature[key]}"
                for key in ("scene", "color", "light", "components")
            )
            if direction_key in seen_directions:
                repeated_parts = [
                    key for key in ("scene", "color", "light", "components")
                    if component_signature[key]
                ]
                issues.append(
                    (
                        "visual-directions",
                        f"{link_id} 与 {seen_directions[direction_key]} 的视觉方向未形成区分"
                        f"（重复项：{', '.join(repeated_parts) or 'legacy'}）",
                    )
                )
            else:
                seen_directions[direction_key] = link_id

    tasks = [item for item in _as_list(task_data.get("tasks")) if isinstance(item, Mapping)]
    if not tasks:
        issues.append(("page-tasks", "页面任务为空"))
    for message in _page_task_contract_issues(task_data, links):
        issues.append(("page-tasks", message))
    return issues


def _phase1_gate_confirmed(nodes: Sequence[Mapping[str, Any]]) -> bool:
    for stage in ("materials", "product-facts", "link-hypotheses", "visual-directions", "page-tasks"):
        node = _stage_node(nodes, stage)
        if not node or normalize_status(node.get("status"), "empty") != "confirmed":
            return False
    return not _phase1_content_issues(nodes)


def compile_phase1_handoff(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
) -> Dict[str, Any]:
    """Compile normalized nodes into a phase1_handoff schema-1.0 object."""

    nodes = _coerce_nodes(node_input)
    materials = _stage_data(nodes, "materials")
    facts = _stage_data(nodes, "product-facts")
    hypotheses = _stage_data(nodes, "link-hypotheses")
    visuals = _stage_data(nodes, "visual-directions")
    task_data = _stage_data(nodes, "page-tasks")
    meta = deepcopy(materials.get("handoffMeta")) if isinstance(materials.get("handoffMeta"), Mapping) else {}

    assets = [_normalize_asset(item) for item in _as_list(materials.get("assets")) if isinstance(item, Mapping)]
    claims, _ = _sanitize_claims(facts.get("claims"), assets)
    product = deepcopy(dict(facts.get("product"))) if isinstance(facts.get("product"), Mapping) else {}
    if isinstance(facts.get("facts"), list) and not isinstance(product.get("facts"), list):
        product["facts"] = deepcopy(facts["facts"])
    visual_items = visuals.get("linkVisualDirections")
    if not isinstance(visual_items, list):
        visual_items = visuals.get("links") if isinstance(visuals.get("links"), list) else []
    visual_system_value = visuals.get("visual_system")
    if not isinstance(visual_system_value, Mapping):
        visual_system_value = visuals.get("visualSystem") if isinstance(visuals.get("visualSystem"), Mapping) else {}

    gate_confirmed = _phase1_gate_confirmed(nodes)
    links, _ = _normalize_links(_as_list(hypotheses.get("links")), gate_confirmed)
    visual_map: Dict[str, str] = {}
    for item in visual_items:
        if not isinstance(item, Mapping):
            continue
        link_id = str(item.get("link_id") or item.get("linkId") or "").strip()
        if not link_id:
            continue
        raw_direction: Any = ""
        for key in ("visual_direction", "visualDirection", "direction"):
            if key in item:
                raw_direction = item.get(key)
                break
        visual_map[link_id] = _visual_direction_details(raw_direction)[0]
    for link in links:
        if link["link_id"] in visual_map:
            link["visual_direction"] = visual_map[link["link_id"]]
        else:
            link["visual_direction"] = _visual_direction_details(link.get("visual_direction"))[0]
        hypothesis = _normalize_hypothesis(link, gate_confirmed)
        link["hypothesis"] = hypothesis
        link["hypothesis_sentence"] = compose_hypothesis_sentence(hypothesis)

    return {
        "schema_version": COMPAT_SCHEMA_VERSION,
        "status": "confirmed" if gate_confirmed else "draft",
        "product_root": str(meta.get("product_root") or materials.get("productRoot") or materials.get("product_root") or ""),
        "strategy_markdown": str(meta.get("strategy_markdown") or ""),
        "product": product,
        "claims": claims,
        "compliance": deepcopy(facts.get("compliance")) if isinstance(facts.get("compliance"), Mapping) else {},
        "visual_system": deepcopy(dict(visual_system_value)),
        "assets": assets,
        "links": links,
        "tasks": [deepcopy(dict(item)) for item in _as_list(task_data.get("tasks")) if isinstance(item, Mapping)],
        "stage2_contract": deepcopy(meta.get("stage2_contract")) if isinstance(meta.get("stage2_contract"), Mapping) else {},
    }


def _generation_task_payloads(data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    collected: List[Mapping[str, Any]] = []

    def collect(value: Any) -> None:
        if isinstance(value, list):
            collected.extend(item for item in value if isinstance(item, Mapping))
        elif isinstance(value, Mapping):
            nested = value.get("tasks")
            if isinstance(nested, list):
                collected.extend(item for item in nested if isinstance(item, Mapping))
            elif value.get("task_id"):
                collected.append(value)

    collect(data.get("tasks"))
    collect(data.get("candidate"))
    collect(data.get("output"))
    collect(data.get("result"))
    by_id: Dict[str, Dict[str, Any]] = {}
    for item in collected:
        task_id = str(item.get("task_id") or "").strip()
        if task_id:
            by_id[task_id] = deepcopy(dict(item))
    return list(by_id.values())


def compile_phase2_output(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
    *,
    handoff_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Compile only the allowed phase-two incremental fields."""

    nodes = _coerce_nodes(node_input)
    generation = _stage_data(nodes, "generation-tasks")
    tasks: List[Dict[str, Any]] = []
    for raw in _generation_task_payloads(generation):
        if not str(raw.get("task_id") or "").strip():
            continue
        task: Dict[str, Any] = {"task_id": str(raw["task_id"])}
        task["visible_copy"] = deepcopy(dict(raw.get("visible_copy"))) if isinstance(raw.get("visible_copy"), Mapping) else {}
        task["prompt_delta"] = deepcopy(dict(raw.get("prompt_delta"))) if isinstance(raw.get("prompt_delta"), Mapping) else {}
        notes = raw.get("review_notes")
        task["review_notes"] = deepcopy(notes) if isinstance(notes, list) else ([] if notes in (None, "") else [str(notes)])
        tasks.append(task)
    return {
        "schema_version": COMPAT_SCHEMA_VERSION,
        "handoff_source": str(handoff_source or generation.get("handoff_source") or generation.get("handoffSource") or "phase1_handoff.json"),
        "tasks": tasks,
    }


def compile_saima_packages(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
) -> Dict[str, Any]:
    """Compile both compatibility packages from one normalized node graph."""

    return {
        "phase1_handoff": compile_phase1_handoff(node_input),
        "phase2_output": compile_phase2_output(node_input),
    }


def _flatten_visible_copy(value: Any) -> List[str]:
    if not isinstance(value, Mapping):
        return []
    labels = (("headline", "主标题"), ("subtitle", "副标题"), ("cards", "辅助卖点"), ("footer", "底部信息"))
    lines: List[str] = []
    for key, label in labels:
        raw = value.get(key)
        if isinstance(raw, list):
            text = "；".join(str(item).strip() for item in raw if str(item).strip())
        else:
            text = str(raw or "").strip()
        if text:
            lines.append(f"{label}：{text}")
    for key in sorted(set(value.keys()) - {item[0] for item in labels}):
        raw = value.get(key)
        if raw not in (None, "", []):
            text = "；".join(map(str, raw)) if isinstance(raw, list) else str(raw)
            lines.append(f"{key}：{text}")
    return lines


def _task_size(task: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    raw = task.get("dimensions") or task.get("outputSize") or task.get("output_size") or task.get("size")
    width: Optional[int] = None
    height: Optional[int] = None
    if isinstance(raw, Mapping):
        try:
            width, height = int(raw.get("width")), int(raw.get("height"))
        except (TypeError, ValueError):
            return None
    elif raw not in (None, ""):
        match = re.fullmatch(r"\s*([0-9]{2,6})\s*[xX×*]\s*([0-9]{2,6})\s*", str(raw))
        if match:
            width, height = int(match.group(1)), int(match.group(2))
    if not width or not height or width <= 0 or height <= 0:
        return None
    return {"width": width, "height": height, "text": f"{width}x{height}"}


def _shape_value(value: Mapping[str, Any]) -> str:
    for key in ("product_form", "target_form", "target_shape", "identity_shape", "shape", "variant"):
        if str(value.get(key) or "").strip():
            return unicodedata.normalize("NFKC", str(value[key])).strip().casefold()
    return ""


def compose_generation_prompt(
    phase1_handoff: Mapping[str, Any],
    phase2_task: Mapping[str, Any],
    *,
    task: Optional[Mapping[str, Any]] = None,
    references: Optional[Sequence[Mapping[str, Any]]] = None,
) -> str:
    """Compose the compact three-block API prompt from structured fields."""

    source_task = dict(task or {})
    if not source_task:
        wanted = str(phase2_task.get("task_id") or "")
        source_task = next(
            (dict(item) for item in phase1_handoff.get("tasks", []) if isinstance(item, Mapping) and str(item.get("task_id")) == wanted),
            {},
        )
    link_id = str(source_task.get("link_id") or "")
    link = next(
        (item for item in phase1_handoff.get("links", []) if isinstance(item, Mapping) and str(item.get("link_id")) == link_id),
        {},
    )
    reference_lines: List[str] = []
    for index, reference in enumerate(references or [], start=1):
        role = "唯一产品身份基准" if index == 1 else str(reference.get("purpose") or reference.get("reference_type") or "证据参考")
        summary = str(reference.get("summary") or "").strip()
        reference_lines.append(f"第{index}张：{role}" + (f"，{summary}" if summary else ""))
    if not reference_lines:
        reference_lines.append("第一张：唯一产品身份基准")

    delta = phase2_task.get("prompt_delta") if isinstance(phase2_task.get("prompt_delta"), Mapping) else {}
    visual_parts: List[str] = []
    for value in (
        _visual_direction_details(link.get("visual_direction"))[0] if isinstance(link, Mapping) else "",
        source_task.get("visual_brief"),
        delta.get("composition"),
    ):
        if str(value or "").strip():
            visual_parts.append(str(value).strip())
    evidence = delta.get("visual_evidence")
    if isinstance(evidence, list) and evidence:
        visual_parts.append("视觉证据：" + "；".join(str(item) for item in evidence if str(item).strip()))
    constraints: List[str] = []
    for raw_constraints in (source_task.get("prompt_constraints"), delta.get("page_specific_constraints")):
        if isinstance(raw_constraints, list):
            constraints.extend(str(item).strip() for item in raw_constraints if str(item).strip())
        elif str(raw_constraints or "").strip():
            constraints.append(str(raw_constraints).strip())
    if constraints:
        visual_parts.append("当前页限制：" + "；".join(dict.fromkeys(constraints)))
    size = _task_size(source_task)
    if size:
        visual_parts.insert(0, f"画面尺寸 {size['text']}")
    visible_lines = _flatten_visible_copy(phase2_task.get("visible_copy"))
    return "\n".join(
        (
            "参考图说明：" + "；".join(reference_lines),
            "画面描述：" + "；".join(dict.fromkeys(visual_parts)),
            "页面中需要带出的文字：" + ("；".join(visible_lines) if visible_lines else "无"),
        )
    )


def compile_generation_preview(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
    task_id: str,
    *,
    provider: str = "",
    model: str = "",
    require_existing_paths: bool = True,
) -> Dict[str, Any]:
    """Compile a generation preview and hard-block every unsafe condition."""

    nodes = _coerce_nodes(node_input)
    phase1 = compile_phase1_handoff(nodes)
    phase2 = compile_phase2_output(nodes)
    blockers: List[Dict[str, Any]] = []
    gate_state: Dict[str, Any] = {}
    for gate, stages in CONFIRMATION_GATES.items():
        statuses: Dict[str, str] = {}
        for stage in stages:
            node = _stage_node(nodes, stage)
            status = normalize_status(node.get("status"), "empty") if node else "empty"
            statuses[stage] = status
            if status != "confirmed":
                blockers.append(
                    {
                        "code": "gate_not_confirmed",
                        "gate": gate,
                        "stage": stage,
                        "status": status,
                        "message": f"确认门 {gate}/{stage} 尚未确认",
                    }
                )
        gate_state[gate] = {"confirmed": all(value == "confirmed" for value in statuses.values()), "stages": statuses}
    stage_to_gate = {
        "materials": "materials",
        "product-facts": "facts",
        "link-hypotheses": "strategy",
        "visual-directions": "strategy",
        "page-tasks": "generation",
        "generation-tasks": "generation",
    }
    for stage, message in [*_phase1_content_issues(nodes), *_generation_content_issues(nodes)]:
        gate = stage_to_gate.get(stage, "generation")
        blockers.append(
            {
                "code": "gate_content_invalid",
                "gate": gate,
                "stage": stage,
                "message": message,
            }
        )
        if gate in gate_state:
            gate_state[gate]["confirmed"] = False
            gate_state[gate].setdefault("content_issues", []).append(message)

    task = next(
        (item for item in phase1.get("tasks", []) if isinstance(item, Mapping) and str(item.get("task_id")) == str(task_id)),
        None,
    )
    phase2_task = next(
        (item for item in phase2.get("tasks", []) if isinstance(item, Mapping) and str(item.get("task_id")) == str(task_id)),
        None,
    )
    generation_node = _stage_node(nodes, "generation-tasks")
    generation_data = _stage_data(nodes, "generation-tasks")
    internal_phase2_task = next(
        (item for item in _generation_task_payloads(generation_data) if str(item.get("task_id")) == str(task_id)),
        {},
    )
    if task is None:
        blockers.append({"code": "task_missing", "message": f"未找到任务 {task_id}"})
        task = {"task_id": str(task_id)}
    if phase2_task is None:
        blockers.append({"code": "prompt_task_missing", "message": f"任务 {task_id} 尚无文案与提示词增量"})
        phase2_task = {"task_id": str(task_id), "visible_copy": {}, "prompt_delta": {}, "review_notes": []}

    size = _task_size(task)
    if size is None:
        blockers.append({"code": "size_missing", "message": "生图任务缺少明确的宽×高尺寸"})

    assets = {str(item.get("asset_id")): item for item in phase1.get("assets", []) if isinstance(item, Mapping)}
    bindings = task.get("reference_bindings") if isinstance(task.get("reference_bindings"), list) else []
    candidates: List[Dict[str, Any]] = []
    filtered: List[Dict[str, Any]] = []
    if bindings:
        for binding in bindings:
            if not isinstance(binding, Mapping):
                continue
            asset_id = str(binding.get("asset_id") or "")
            if not asset_id:
                continue
            if binding.get("include_in_api") is False:
                filtered.append({"asset_id": asset_id, "reason": "not_selected_for_api"})
                continue
            candidates.append({"asset_id": asset_id, "purpose": str(binding.get("purpose") or "")})
    else:
        for asset_id in task.get("reference_asset_ids") if isinstance(task.get("reference_asset_ids"), list) else []:
            candidates.append({"asset_id": str(asset_id), "purpose": ""})

    references: List[Dict[str, Any]] = []
    candidate_assets: List[Tuple[Dict[str, Any], Optional[Mapping[str, Any]]]] = []
    for candidate in candidates:
        asset = assets.get(candidate["asset_id"])
        candidate_assets.append((candidate, asset))
        if asset is None:
            blockers.append({"code": "reference_missing", "asset_id": candidate["asset_id"], "message": "引用资产不存在"})
            filtered.append({"asset_id": candidate["asset_id"], "reason": "missing"})
            continue
        competitor_reasons = _competitor_safety_reasons(asset)
        if str(asset.get("owner") or "") == "competitor" or competitor_reasons:
            blockers.append(
                {
                    "code": "competitor_reference",
                    "asset_id": candidate["asset_id"],
                    "safety_flags": competitor_reasons,
                    "message": "竞品资产或竞品来源路径禁止上传",
                }
            )
            filtered.append({"asset_id": candidate["asset_id"], "reason": "competitor"})
            continue
        if asset.get("upload_to_image_api") is not True:
            blockers.append({"code": "reference_unapproved", "asset_id": candidate["asset_id"], "message": "参考图尚未批准上传"})
            filtered.append({"asset_id": candidate["asset_id"], "reason": "upload_not_approved"})
            continue
        path = str(asset.get("absolute_path") or "").strip()
        if not path:
            blockers.append({"code": "reference_path_missing", "asset_id": candidate["asset_id"], "message": "参考图缺少本地路径"})
            filtered.append({"asset_id": candidate["asset_id"], "reason": "path_missing"})
            continue
        current_fingerprint = ""
        if require_existing_paths:
            source_path = Path(path)
            if not source_path.is_file():
                blockers.append({"code": "reference_path_unavailable", "asset_id": candidate["asset_id"], "message": "参考图路径不可用"})
                filtered.append({"asset_id": candidate["asset_id"], "reason": "path_unavailable"})
                continue
            if _media_kind(source_path.suffix.lower()) != "image" and str(asset.get("media_kind") or "") != "image":
                blockers.append({"code": "reference_not_image", "asset_id": candidate["asset_id"], "message": "正式生图参考必须是图片文件"})
                filtered.append({"asset_id": candidate["asset_id"], "reason": "not_image"})
                continue
            try:
                current_fingerprint = _sha256_file(source_path)
            except OSError:
                blockers.append({"code": "reference_unreadable", "asset_id": candidate["asset_id"], "message": "参考图不可读取"})
                filtered.append({"asset_id": candidate["asset_id"], "reason": "unreadable"})
                continue
            expected_fingerprint = str(asset.get("fingerprint") or "").removeprefix("sha256:")
            if expected_fingerprint and expected_fingerprint != current_fingerprint:
                blockers.append({"code": "reference_fingerprint_changed", "asset_id": candidate["asset_id"], "message": "参考图内容已变化，请重新确认"})
                filtered.append({"asset_id": candidate["asset_id"], "reason": "fingerprint_changed"})
                continue
        references.append(
            {
                "asset_id": candidate["asset_id"],
                "absolute_path": path,
                "owner": asset.get("owner"),
                "reference_type": asset.get("reference_type"),
                "purpose": candidate.get("purpose") or "",
                "summary": asset.get("summary") or "",
                "fingerprint": current_fingerprint or asset.get("fingerprint") or "",
            }
        )

    first_candidate = candidate_assets[0] if candidate_assets else None
    if first_candidate is None or first_candidate[1] is None:
        blockers.append({"code": "identity_reference_missing", "message": "第一参考图必须是我品身份图"})
    else:
        candidate, identity = first_candidate
        is_identity = (
            str(identity.get("owner") or "") == "self"
            and str(identity.get("reference_type") or "") == "identity"
            and not _competitor_safety_reasons(identity)
        )
        explicit_identity = str(task.get("identity_asset_id") or "")
        if explicit_identity and explicit_identity != candidate["asset_id"]:
            is_identity = False
        if not is_identity:
            blockers.append(
                {
                    "code": "identity_reference_not_first",
                    "asset_id": candidate["asset_id"],
                    "message": "第一参考图不是匹配的我品身份基准",
                }
            )
        expected_shape = _shape_value(task)
        actual_shape = _shape_value(identity)
        if expected_shape and not actual_shape:
            blockers.append({"code": "identity_shape_unverified", "asset_id": candidate["asset_id"], "message": "身份图未标注目标产品形态"})
        elif expected_shape and actual_shape != expected_shape:
            blockers.append({"code": "identity_shape_mismatch", "asset_id": candidate["asset_id"], "message": "身份图与任务产品形态不匹配"})

    prompt_revision = internal_phase2_task.get("prompt_revision")
    is_long_adaptation = (
        task.get("is_long_adaptation") is True
        or str(task.get("task_kind") or "") == "main_long"
        or str(task.get("type") or "") == "main_long"
    )
    approved_reference = task.get("approved_result_reference")
    if is_long_adaptation:
        approved_mapping = approved_reference if isinstance(approved_reference, Mapping) else {}
        source_run_id = str(
            approved_mapping.get("run_id") or task.get("adaptation_source_run_id") or ""
        ).strip()
        raw_images = approved_mapping.get("images")
        if not isinstance(raw_images, list):
            raw_images = task.get("visual_reference_urls")
        if not isinstance(raw_images, list):
            raw_images = []
        accepted_adaptation_refs = 0
        seen_adaptation_refs: set[str] = set()
        for index, raw_image in enumerate(raw_images, start=1):
            if isinstance(raw_image, Mapping):
                value = str(
                    raw_image.get("local_path")
                    or raw_image.get("absolute_path")
                    or raw_image.get("url")
                    or ""
                ).strip()
            else:
                value = str(raw_image or "").strip()
            if not value or value in seen_adaptation_refs:
                continue
            seen_adaptation_refs.add(value)
            if _competitor_marker(value):
                blockers.append(
                    {
                        "code": "adaptation_reference_competitor",
                        "message": "approved-result adaptation reference contains competitor provenance",
                    }
                )
                continue
            reference: Dict[str, Any] = {
                "asset_id": f"approved-result:{source_run_id}:{index}",
                "owner": "self_generated",
                "reference_type": "approved_result",
                "purpose": "approved same-version visual reference",
                "summary": "approved square-main result used only after the product identity image",
                "source_run_id": source_run_id,
            }
            if value.startswith(("/output/", "/assets/", "/api/storage-files/generated/")):
                reference["url"] = value
            else:
                candidate_path = Path(value)
                if require_existing_paths and not candidate_path.is_file():
                    blockers.append(
                        {
                            "code": "adaptation_reference_unavailable",
                            "message": "approved-result adaptation reference is not an available local image",
                        }
                    )
                    continue
                reference["absolute_path"] = str(candidate_path)
            references.append(reference)
            accepted_adaptation_refs += 1
        if not source_run_id or not accepted_adaptation_refs:
            blockers.append(
                {
                    "code": "adaptation_reference_missing",
                    "message": "long-image adaptation requires an approved local result reference",
                }
            )
    if prompt_revision in (None, ""):
        prompt_revision = int((generation_node or {}).get("revision") or 1)
    prompt = compose_generation_prompt(phase1, phase2_task, task=task, references=references)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    link_id = str(task.get("link_id") or "")
    product_id = str((phase1.get("product") or {}).get("product_id") or "") if isinstance(phase1.get("product"), Mapping) else ""
    return {
        "ok": not blockers,
        "blocked": bool(blockers),
        "blockers": blockers,
        "gates": gate_state,
        "product_id": product_id,
        "link_id": link_id,
        "task_id": str(task_id),
        "provider": str(provider or internal_phase2_task.get("provider") or ""),
        "model": str(model or internal_phase2_task.get("model") or ""),
        "size": size,
        "prompt": prompt,
        "prompt_revision": prompt_revision,
        "prompt_hash": prompt_hash,
        "references": references,
        "filtered_references": filtered,
        "filtered_reference_paths": [item.get("absolute_path") or item.get("url") for item in references],
        "request_metadata": {
            "product_id": product_id,
            "link_id": link_id,
            "task_id": str(task_id),
            "prompt_revision": prompt_revision,
            "provider": str(provider or internal_phase2_task.get("provider") or ""),
            "request_id": "",
        },
    }


def _task_reference_records(
    task: Mapping[str, Any],
    assets: Mapping[str, Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    bindings = task.get("reference_bindings") if isinstance(task.get("reference_bindings"), list) else []
    selected: List[Tuple[str, str]] = []
    if bindings:
        for binding in bindings:
            if not isinstance(binding, Mapping) or binding.get("include_in_api") is False:
                continue
            asset_id = str(binding.get("asset_id") or "").strip()
            if asset_id:
                selected.append((asset_id, str(binding.get("purpose") or "")))
    else:
        selected.extend(
            (str(asset_id), "")
            for asset_id in task.get("reference_asset_ids", [])
            if str(asset_id).strip()
        )

    records: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for asset_id, purpose in selected:
        if asset_id in seen:
            continue
        seen.add(asset_id)
        asset = assets.get(asset_id)
        if not asset:
            continue
        if (
            str(asset.get("owner") or "") != "self"
            or asset.get("upload_to_image_api") is not True
            or bool(_competitor_safety_reasons(asset))
        ):
            continue
        path = str(asset.get("absolute_path") or "").strip()
        if not path:
            continue
        records.append(
            {
                "asset_id": asset_id,
                "absolute_path": path,
                "reference_type": str(asset.get("reference_type") or ""),
                "purpose": purpose,
                "summary": str(asset.get("summary") or ""),
            }
        )
    return records


def compile_generation_tasks(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge phase-one tasks and phase-two increments for export without competitor paths."""

    nodes = _coerce_nodes(node_input)
    phase1 = compile_phase1_handoff(nodes)
    phase2 = compile_phase2_output(nodes)
    assets = {
        str(item.get("asset_id")): item
        for item in phase1.get("assets", [])
        if isinstance(item, Mapping)
    }
    links = {
        str(item.get("link_id")): item
        for item in phase1.get("links", [])
        if isinstance(item, Mapping)
    }
    phase2_by_id = {
        str(item.get("task_id")): item
        for item in phase2.get("tasks", [])
        if isinstance(item, Mapping)
    }
    generation_data = _stage_data(nodes, "generation-tasks")
    internal_by_id = {
        str(item.get("task_id")): item
        for item in _generation_task_payloads(generation_data)
    }
    compiled: List[Dict[str, Any]] = []
    for source_task in phase1.get("tasks", []):
        if not isinstance(source_task, Mapping):
            continue
        task_id = str(source_task.get("task_id") or "").strip()
        if not task_id:
            continue
        phase2_task = phase2_by_id.get(
            task_id,
            {"task_id": task_id, "visible_copy": {}, "prompt_delta": {}, "review_notes": []},
        )
        references = _task_reference_records(source_task, assets)
        link = links.get(str(source_task.get("link_id") or ""), {})
        internal = internal_by_id.get(task_id, {})
        size = _task_size(source_task)
        compiled.append(
            {
                "task_id": task_id,
                "product_id": str((phase1.get("product") or {}).get("product_id") or ""),
                "link_id": str(source_task.get("link_id") or ""),
                "link_order": int(link.get("order") or 0) if isinstance(link, Mapping) else 0,
                "type": str(source_task.get("type") or ""),
                "sequence": int(source_task.get("sequence") or 0),
                "role": str(source_task.get("role") or ""),
                "objective": str(source_task.get("objective") or ""),
                "dimensions": size["text"] if size else "",
                "reference_asset_ids": [item["asset_id"] for item in references],
                "reference_paths": [item["absolute_path"] for item in references],
                "references": references,
                "visible_copy": deepcopy(phase2_task.get("visible_copy") or {}),
                "prompt_delta": deepcopy(phase2_task.get("prompt_delta") or {}),
                "generation_prompt": compose_generation_prompt(
                    phase1,
                    phase2_task,
                    task=source_task,
                    references=references,
                ),
                "prompt_revision": internal.get("prompt_revision") or 1,
                "review_notes": deepcopy(phase2_task.get("review_notes") or []),
                "risk_level": str(source_task.get("risk_level") or ""),
                "output_filename": str(source_task.get("output_filename") or ""),
            }
        )
    type_order = {"main": 0, "main_long": 1, "sku": 2, "detail": 3}
    compiled.sort(
        key=lambda item: (
            int(item.get("link_order") or 0),
            type_order.get(str(item.get("type") or ""), 9),
            int(item.get("sequence") or 0),
            str(item.get("task_id") or ""),
        )
    )
    return compiled


def _strategy_markdown(phase1: Mapping[str, Any]) -> str:
    product = phase1.get("product") if isinstance(phase1.get("product"), Mapping) else {}
    title = " ".join(
        part
        for part in (
            str(product.get("product_id") or "").strip(),
            str(product.get("name") or "").strip(),
            "赛马策略与必要信息",
        )
        if part
    )
    lines = [
        f"# {title}",
        "",
        f"- 状态：{phase1.get('status') or 'draft'}",
        f"- 品牌：{product.get('brand') or ''}",
        f"- 类目：{product.get('category') or ''}",
        f"- 主推 SKU：{product.get('primary_sku') or product.get('primary_skus') or ''}",
        "",
        "## 产品事实与卖点",
        "",
    ]
    facts = product.get("facts") if isinstance(product.get("facts"), list) else []
    if facts:
        lines.extend(f"- {item}" for item in facts)
    else:
        lines.append("- 待从产品事实节点确认。")
    for claim in phase1.get("claims", []):
        if not isinstance(claim, Mapping):
            continue
        claim_id = str(claim.get("claim_id") or "")
        value = (
            claim.get("consumer_value")
            or claim.get("claim")
            or claim.get("value")
            or claim.get("selling_point")
            or ""
        )
        lines.append(f"- {claim_id}: {value}".rstrip())
    lines.extend(("", "## 链接核心假设", ""))
    for link in phase1.get("links", []):
        if not isinstance(link, Mapping):
            continue
        lines.extend(
            (
                f"### 链接 {link.get('order') or ''} {link.get('name') or link.get('link_id') or ''}".rstrip(),
                "",
                str(link.get("hypothesis_sentence") or compose_hypothesis_sentence(link.get("hypothesis") or {})),
                "",
                f"- 宣传方向：{link.get('direction') or ''}",
                f"- 视觉方向：{link.get('visual_direction') or ''}",
                "",
            )
        )
    task_counts: Dict[str, int] = {}
    for task in phase1.get("tasks", []):
        if isinstance(task, Mapping):
            kind = str(task.get("type") or "other")
            task_counts[kind] = task_counts.get(kind, 0) + 1
    lines.extend(("## 页面任务", "", f"- 任务数量：{sum(task_counts.values())}"))
    for kind in ("main", "sku", "detail"):
        if task_counts.get(kind):
            lines.append(f"- {kind}: {task_counts[kind]}")
    return "\n".join(lines).rstrip() + "\n"


def _xml_text(value: Any) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    elif value is None:
        text = ""
    else:
        text = str(value)
    text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", text)
    return escape(text)


def _xml_attribute(value: Any) -> str:
    return escape(str(value), {'"': "&quot;"})


def _column_letters(number: int) -> str:
    letters = ""
    value = number
    while value:
        value, remainder = divmod(value - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters or "A"


def _worksheet_xml(rows: Sequence[Sequence[Any]]) -> str:
    row_xml: List[str] = []
    for row_index, row in enumerate(rows, start=1):
        cells: List[str] = []
        for column_index, value in enumerate(row, start=1):
            coordinate = f"{_column_letters(column_index)}{row_index}"
            cells.append(
                f'<c r="{coordinate}" t="inlineStr"><is><t xml:space="preserve">{_xml_text(value)}</t></is></c>'
            )
        row_xml.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )


def _safe_sheet_name(value: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]+", "_", str(value or "Sheet")).strip()[:31] or "Sheet"
    candidate = base
    suffix = 2
    while candidate.casefold() in used:
        tail = f"_{suffix}"
        candidate = base[: 31 - len(tail)] + tail
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def _write_xlsx(path: Path, sheets: Sequence[Tuple[str, Sequence[Sequence[Any]]]]) -> None:
    used: set[str] = set()
    normalized = [(_safe_sheet_name(name, used), rows) for name, rows in sheets]
    content_overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for index in range(1, len(normalized) + 1)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        f"{content_overrides}</Types>"
    )
    root_relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    sheet_entries = "".join(
        f'<sheet name="{_xml_attribute(name)}" sheetId="{index}" r:id="rId{index}"/>'
        for index, (name, _) in enumerate(normalized, start=1)
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{sheet_entries}</sheets></workbook>"
    )
    relationships = "".join(
        f'<Relationship Id="rId{index}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(normalized) + 1)
    )
    relationships += (
        f'<Relationship Id="rId{len(normalized) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    workbook_relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{relationships}</Relationships>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        '</styleSheet>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_relationships)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_relationships)
        archive.writestr("xl/styles.xml", styles)
        for index, (_, rows) in enumerate(normalized, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _worksheet_xml(rows))


def _visible_copy_text(value: Any) -> str:
    return "\n".join(_flatten_visible_copy(value))


def _display_workbook_sheets(
    phase1: Mapping[str, Any],
    compiled_tasks: Sequence[Mapping[str, Any]],
) -> List[Tuple[str, List[List[Any]]]]:
    product = phase1.get("product") if isinstance(phase1.get("product"), Mapping) else {}
    product_rows: List[List[Any]] = [["字段", "内容"]]
    for key, value in product.items():
        product_rows.append([key, value])
    headers = ["编号", "链接", "图片角色", "消费者可见文案", "参考图的位置", "生成提示词", "成图尺寸"]
    sheet_specs = (
        ("主图提示词", ("main", "main_long"), "主图编号"),
        ("SKU图提示词", ("sku",), "SKU图编号"),
        ("详情页提示词", ("detail",), "详情页编号"),
    )
    result: List[Tuple[str, List[List[Any]]]] = [("产品必要信息", product_rows)]
    for sheet_name, task_types, first_header in sheet_specs:
        rows: List[List[Any]] = [[first_header, *headers[1:]]]
        for task in compiled_tasks:
            if task.get("type") not in task_types:
                continue
            rows.append(
                [
                    task.get("task_id"),
                    task.get("link_id"),
                    task.get("role"),
                    _visible_copy_text(task.get("visible_copy")),
                    "\n".join(task.get("reference_paths") or []),
                    task.get("generation_prompt"),
                    task.get("dimensions"),
                ]
            )
        result.append((sheet_name, rows))
    return result


def _script_workbook_rows(compiled_tasks: Sequence[Mapping[str, Any]]) -> List[List[Any]]:
    rows: List[List[Any]] = [["说明", "参考图的位置", "生成提示词"]]
    groups: Dict[Tuple[int, str], List[Mapping[str, Any]]] = {}
    for task in compiled_tasks:
        key = (int(task.get("link_order") or 0), str(task.get("type") or ""))
        groups.setdefault(key, []).append(task)
    labels = {"main": "主图", "main_long": "主图长图", "sku": "SKU图", "detail": "详情页"}
    for task in compiled_tasks:
        key = (int(task.get("link_order") or 0), str(task.get("type") or ""))
        group = groups[key]
        position = next(index for index, item in enumerate(group, start=1) if item.get("task_id") == task.get("task_id"))
        description = f"链接{key[0]}｜{labels.get(key[1], key[1])}｜第{position}/{len(group)}张"
        rows.append(
            [
                description,
                "\n".join(task.get("reference_paths") or []),
                task.get("generation_prompt") or "",
            ]
        )
    return rows


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _safe_delivery_name(value: Any, fallback: str = "saima") -> str:
    name = re.sub(r'[\\/:*?"<>|]+', "_", str(value or "")).strip(" ._")
    return name or fallback


def _versioned_directory(desired: Path) -> Tuple[Path, bool]:
    if not desired.exists():
        return desired, False
    index = 2
    while True:
        candidate = desired.with_name(f"{desired.name}_v{index}")
        if not candidate.exists():
            return candidate, True
        index += 1


def _approved_local_generation_results(nodes: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Collect approved canvas results and existing local image paths only."""

    approved_values = {"approved", "accepted", "passed", "pass", "通过", "已通过"}
    path_keys = ("local_path", "localPath", "output_path", "outputPath", "absolute_path", "absolutePath", "path")
    lineage_keys = ("run_id", "request_id", "rework_of", "retry_of", "parent_run_id", "source_run_id", "decision_note")
    records: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, str]] = set()

    def visit(value: Any, inherited: Optional[Mapping[str, Any]] = None) -> None:
        context = dict(inherited or {})
        if isinstance(value, Mapping):
            for key in ("task_id", "decision", *lineage_keys):
                if value.get(key) not in (None, ""):
                    context[key] = deepcopy(value.get(key))
            decision = str(context.get("decision") or "").strip().casefold()
            explicit_decision = value.get("decision") not in (None, "")
            paths: List[str] = []
            for key in path_keys:
                if str(value.get(key) or "").strip():
                    paths.append(str(value.get(key)).strip())
            images = value.get("images")
            if isinstance(images, list):
                for item in images:
                    if isinstance(item, str) and item.strip():
                        paths.append(item.strip())
                    elif isinstance(item, Mapping):
                        for key in path_keys:
                            if str(item.get(key) or "").strip():
                                paths.append(str(item.get(key)).strip())
            if decision in approved_values and (paths or explicit_decision):
                if not paths:
                    paths = [""]
                for raw_path in paths:
                    local_path = ""
                    if raw_path and not re.match(r"^[a-z][a-z0-9+.-]*://", raw_path, flags=re.I):
                        candidate = Path(raw_path).expanduser()
                        try:
                            candidate = candidate.resolve(strict=True)
                        except (OSError, RuntimeError):
                            candidate = Path()
                        if candidate.is_file() and _media_kind(candidate.suffix.lower()) == "image":
                            local_path = str(candidate)
                    key = (str(context.get("task_id") or ""), str(context.get("run_id") or context.get("request_id") or ""), raw_path)
                    if key in seen:
                        continue
                    seen.add(key)
                    record = {
                        "task_id": str(context.get("task_id") or ""),
                        "decision": str(context.get("decision") or ""),
                        "source_path": raw_path,
                        "local_path": local_path,
                    }
                    for lineage_key in lineage_keys:
                        if context.get(lineage_key) not in (None, ""):
                            record[lineage_key] = deepcopy(context[lineage_key])
                    records.append(record)
            for child in value.values():
                visit(child, context)
        elif isinstance(value, list):
            for child in value:
                visit(child, context)

    for node in nodes:
        if str(node.get("stage") or "") in set(STAGE_ALIASES.get("generation-tasks", ("generation-tasks",))):
            visit(node.get("data") or {}, {})
    return records
def compile_delivery_artifacts(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
    output_dir: Union[str, os.PathLike[str]],
) -> Dict[str, Any]:
    """Write a versioned Saima delivery package without overwriting source files."""

    nodes = _coerce_nodes(node_input)
    packages = compile_saima_packages(nodes)
    phase1 = deepcopy(packages["phase1_handoff"])
    phase2 = deepcopy(packages["phase2_output"])
    compiled_tasks = compile_generation_tasks(nodes)
    approved_results = _approved_local_generation_results(nodes)
    product = phase1.get("product") if isinstance(phase1.get("product"), Mapping) else {}
    product_id = _safe_delivery_name(product.get("product_id"), "saima")

    desired = Path(output_dir).expanduser().resolve()
    desired.parent.mkdir(parents=True, exist_ok=True)
    target, versioned = _versioned_directory(desired)
    temporary = target.parent / f".{target.name}.building-{uuid.uuid4().hex[:12]}"
    temporary.mkdir(exist_ok=False)
    try:
        final_delivery = temporary / "final_delivery"
        final_delivery.mkdir()

        strategy_name = f"{product_id}_赛马策略与必要信息.md"
        display_name = f"{product_id}_主图与详情页生图任务表.xlsx"
        script_name = f"{product_id}_脚本生图交接表.xlsx"
        phase1["strategy_markdown"] = str(target / strategy_name)
        phase2["handoff_source"] = "phase1_handoff.json"

        (temporary / strategy_name).write_text(_strategy_markdown(phase1), encoding="utf-8")
        _atomic_write_json(temporary / "phase1_handoff.json", phase1)
        _atomic_write_json(temporary / "phase2_output.json", phase2)
        _atomic_write_json(
            temporary / "compiled_tasks.json",
            {
                "schema_version": COMPAT_SCHEMA_VERSION,
                "product_id": product_id,
                "tasks": compiled_tasks,
            },
        )
        _write_xlsx(
            temporary / display_name,
            _display_workbook_sheets(phase1, compiled_tasks),
        )
        _write_xlsx(
            temporary / script_name,
            [("生图任务表", _script_workbook_rows(compiled_tasks))],
        )

        export_file_names = [
            strategy_name,
            "phase1_handoff.json",
            "phase2_output.json",
            "compiled_tasks.json",
            display_name,
            script_name,
        ]
        for name in export_file_names:
            shutil.copy2(temporary / name, final_delivery / name)
        copied_result_files: List[str] = []
        copied_results: List[Dict[str, Any]] = []
        image_dir: Optional[Path] = None
        for index, result in enumerate(approved_results, start=1):
            indexed = deepcopy(result)
            local_path = str(result.get("local_path") or "")
            if local_path:
                if image_dir is None:
                    image_dir = final_delivery / "images"
                    image_dir.mkdir()
                source = Path(local_path)
                stem = _safe_delivery_name(
                    f"{result.get('task_id') or 'task'}_{result.get('run_id') or result.get('request_id') or index}_{source.stem}",
                    f"approved_result_{index}",
                )
                filename = f"{stem}{source.suffix.lower()}"
                destination = image_dir / filename
                collision = 2
                while destination.exists():
                    destination = image_dir / f"{stem}_{collision}{source.suffix.lower()}"
                    collision += 1
                shutil.copy2(source, destination)
                relative = f"images/{destination.name}"
                indexed["copied_file"] = relative
                copied_result_files.append(relative)
            copied_results.append(indexed)
        final_index = {
            "schema_version": SAIMA_NODE_SCHEMA_VERSION,
            "product_id": product_id,
            "task_count": len(compiled_tasks),
            "files": [*export_file_names, *copied_result_files],
            "approved_results": copied_results,
            "note": "本目录为可独立打开的最终交付副本；仅复制画布中已通过且本地可访问的结果图。",
        }
        _atomic_write_json(final_delivery / "index.json", final_index)
        final_delivery_names = [
            f"final_delivery/{name}"
            for name in [*export_file_names, *copied_result_files]
        ]
        artifact_names = [
            *export_file_names,
            *final_delivery_names,
            "final_delivery/index.json",
            "manifest.json",
        ]
        manifest = {
            "schema_version": SAIMA_NODE_SCHEMA_VERSION,
            "product_id": product_id,
            "output_dir": str(target),
            "versioned": versioned,
            "task_count": len(compiled_tasks),
            "artifacts": artifact_names,
            "created_at": _now_iso(),
        }
        manifest["paths"] = {name: str(target / name) for name in artifact_names}
        _atomic_write_json(temporary / "manifest.json", manifest)
        os.replace(temporary, target)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    return manifest


def mark_downstream_stale(
    node_input: Union[Sequence[Mapping[str, Any]], Mapping[str, Any]],
    connections: Sequence[Mapping[str, Any]],
    changed_node_id: str,
    *,
    reason: str = "upstream_changed",
    increment_source_revision: bool = True,
) -> List[Dict[str, Any]]:
    """Return copied nodes with semantic descendants marked stale."""

    nodes = _coerce_nodes(node_input)
    by_id = {str(node.get("id")): node for node in nodes}
    source = by_id.get(str(changed_node_id))
    if source is None:
        raise SaimaWorkflowError(f"Unknown changed node: {changed_node_id}")
    if increment_source_revision:
        source["revision"] = int(source.get("revision") or 0) + 1
    source_revision = int(source.get("revision") or 0)

    adjacency: Dict[str, List[str]] = {}
    for edge in connections:
        if not isinstance(edge, Mapping) or str(edge.get("channel") or "") not in {"semantic", "saima"}:
            continue
        try:
            normalize_relation(edge.get("relation"))
        except SaimaWorkflowError:
            continue
        from_id, to_id = str(edge.get("from") or ""), str(edge.get("to") or "")
        if from_id and to_id:
            adjacency.setdefault(from_id, []).append(to_id)

    queue = list(adjacency.get(str(changed_node_id), []))
    visited: set[str] = {str(changed_node_id)}
    while queue:
        node_id = queue.pop(0)
        if node_id in visited:
            continue
        visited.add(node_id)
        node = by_id.get(node_id)
        if node is not None:
            node["status"] = "stale"
            node["staleReason"] = reason
            upstream = deepcopy(node.get("upstreamRevisions")) if isinstance(node.get("upstreamRevisions"), Mapping) else {}
            # Preserve the source revision this result was built from.
            if str(changed_node_id) not in upstream:
                offset = 1 if increment_source_revision else 0
                upstream[str(changed_node_id)] = max(0, source_revision - offset)
            node["upstreamRevisions"] = upstream
        queue.extend(adjacency.get(node_id, []))
    return nodes


_RUN_STORE_LOCKS: Dict[str, threading.RLock] = {}
_RUN_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(path: Path) -> threading.RLock:
    key = os.path.normcase(str(path.resolve()))
    with _RUN_STORE_LOCKS_GUARD:
        return _RUN_STORE_LOCKS.setdefault(key, threading.RLock())


class AtomicJSONRunStore:
    """Persistent atomic JSON store for Saima generation runs.

    The full store is re-read while holding a process-wide per-path lock for
    each operation, then written to a temporary file in the same directory,
    ``fsync``-ed, and installed with ``os.replace``.  ``expected_revision``
    enables optimistic conflict detection for API clients.
    """

    def __init__(self, path: Union[str, os.PathLike[str]], clock: Optional[Callable[[], str]] = None):
        self.path = Path(path).expanduser().resolve()
        self._clock = clock or _now_iso
        self._lock = _store_lock(self.path)

    @staticmethod
    def _empty() -> Dict[str, Any]:
        return {"schema_version": SAIMA_NODE_SCHEMA_VERSION, "runs": {}}

    def _load_unlocked(self) -> Dict[str, Any]:
        if not self.path.exists():
            return self._empty()
        try:
            with self.path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise RunStoreCorruptError(f"Cannot read run store {self.path}: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("runs"), dict):
            raise RunStoreCorruptError(f"Invalid run store structure: {self.path}")
        return payload

    def _write_unlocked(self, payload: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, self.path)
        except Exception:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise

    def create_run(
        self,
        record: Optional[Mapping[str, Any]] = None,
        *,
        run_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        status: str = "draft",
    ) -> Dict[str, Any]:
        """Create a run, returning an existing record for the same idempotency key."""

        stable_status = _strict_status(status)
        if stable_status not in {"draft", "running", "failed", "completed"}:
            raise SaimaWorkflowError(f"Invalid generation run status: {status!r}")
        with self._lock:
            payload = self._load_unlocked()
            if idempotency_key:
                for existing in payload["runs"].values():
                    if existing.get("idempotency_key") == idempotency_key:
                        return deepcopy(existing)
            identifier = str(run_id or (record or {}).get("run_id") or f"saima_run_{uuid.uuid4().hex}")
            if identifier in payload["runs"]:
                raise RunStoreConflict(f"Run already exists: {identifier}")
            now = self._clock()
            item = deepcopy(dict(record or {}))
            item.update(
                {
                    "run_id": identifier,
                    "status": stable_status,
                    "revision": 1,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            if idempotency_key:
                item["idempotency_key"] = str(idempotency_key)
            payload["runs"][identifier] = item
            self._write_unlocked(payload)
            return deepcopy(item)

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Return one persisted run, or ``None`` when absent."""

        with self._lock:
            item = self._load_unlocked()["runs"].get(str(run_id))
            return deepcopy(item) if isinstance(item, Mapping) else None

    def list_runs(self, *, status: Optional[str] = None, task_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """List runs newest first, optionally filtering by status and task ID."""

        wanted_status = _strict_status(status) if status else None
        with self._lock:
            records = [deepcopy(item) for item in self._load_unlocked()["runs"].values() if isinstance(item, Mapping)]
        if wanted_status:
            records = [item for item in records if item.get("status") == wanted_status]
        if task_id is not None:
            records = [item for item in records if str(item.get("task_id") or "") == str(task_id)]
        records.sort(key=lambda item: (str(item.get("updated_at") or ""), str(item.get("run_id") or "")), reverse=True)
        return records

    def update_run(
        self,
        run_id: str,
        patch: Mapping[str, Any],
        *,
        expected_revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Atomically merge a top-level patch into a run."""

        with self._lock:
            payload = self._load_unlocked()
            current = payload["runs"].get(str(run_id))
            if not isinstance(current, MutableMapping):
                raise KeyError(str(run_id))
            current_revision = int(current.get("revision") or 0)
            if expected_revision is not None and current_revision != int(expected_revision):
                raise RunStoreConflict(
                    f"Run {run_id} revision conflict: expected {expected_revision}, found {current_revision}"
                )
            changes = deepcopy(dict(patch))
            for protected in ("run_id", "created_at", "revision"):
                changes.pop(protected, None)
            if "status" in changes:
                changes["status"] = _strict_status(changes["status"])
                if changes["status"] not in {"draft", "running", "failed", "completed"}:
                    raise SaimaWorkflowError(f"Invalid generation run status: {changes['status']!r}")
            current.update(changes)
            current["revision"] = current_revision + 1
            current["updated_at"] = self._clock()
            payload["runs"][str(run_id)] = current
            self._write_unlocked(payload)
            return deepcopy(dict(current))

    def transition_run(
        self,
        run_id: str,
        status: str,
        *,
        request_id: Optional[str] = None,
        result: Any = None,
        error: Any = None,
        expected_revision: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Convenience wrapper for generation lifecycle updates."""

        patch: Dict[str, Any] = {"status": status}
        if request_id is not None:
            patch["request_id"] = request_id
        if result is not None:
            patch["result"] = deepcopy(result)
        if error is not None:
            patch["error"] = deepcopy(error)
        return self.update_run(run_id, patch, expected_revision=expected_revision)


__all__ = [
    "AtomicJSONRunStore",
    "COMPAT_SCHEMA_VERSION",
    "CONFIRMATION_GATES",
    "FORM_STAGES",
    "HYPOTHESIS_FIELDS",
    "NODE_STATUSES",
    "PAGE_TASK_COMPILER_NAME",
    "PAGE_TASK_COMPILER_VERSION",
    "PRODUCT_BASE_FIELDS",
    "PRODUCT_FIELD_STATUSES",
    "REFERENCE_TYPES",
    "RunStoreConflict",
    "RunStoreCorruptError",
    "SAIMA_NODE_SCHEMA_VERSION",
    "SEMANTIC_RELATIONS",
    "STAGE_ALIASES",
    "STATUS_LABELS",
    "SaimaWorkflowError",
    "TRANSFORM_STAGES",
    "XlsxInspectionError",
    "compile_delivery_artifacts",
    "compile_generation_tasks",
    "compile_page_tasks",
    "compile_generation_preview",
    "compile_phase1_handoff",
    "compile_phase2_output",
    "compile_saima_packages",
    "compose_generation_prompt",
    "compose_hypothesis_sentence",
    "import_saima_packages",
    "inspect_pdf_conversion",
    "inspect_xlsx",
    "mark_downstream_stale",
    "normalize_relation",
    "normalize_status",
    "scan_product_folder",
    "stable_domain_id",
    "validate_product_facts",
]
