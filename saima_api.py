"""FastAPI adapter for the Saima v1 infinite-canvas workflow.

The domain rules live in :mod:`saima_workflow`.  This adapter owns only local
HTTP contracts, optional provider calls, persistent generation orchestration,
and explicit artifact export.  No endpoint crawls product web pages and folder
inspection never mutates source files.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import mimetypes
import re
import subprocess
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from PIL import Image, ImageDraw
import saima_conversion
import saima_manual


LLMCallback = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]
ImageCallback = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]
ImageStatusCallback = Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]
OriginGuard = Callable[[Request], Any]


class SaimaScanRequest(BaseModel):
    root: str = Field(min_length=1)
    hints: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    owner_hints: Dict[str, Any] = Field(default_factory=dict)
    reference_type_hints: Dict[str, Any] = Field(default_factory=dict)
    previous_assets: List[Dict[str, Any]] = Field(default_factory=list)
    include_hidden: bool = False


class SaimaFileInspectRequest(BaseModel):
    path: str = Field(min_length=1)
    mineru_command: Optional[Any] = None
    force: bool = False
    timeout_seconds: int = 600


class SaimaImportRequest(BaseModel):
    phase1_path: str = ""
    phase2_path: str = ""
    phase1: Dict[str, Any] = Field(default_factory=dict)
    phase2: Dict[str, Any] = Field(default_factory=dict)


class SaimaTransformRequest(BaseModel):
    operation: str = Field(min_length=1)
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    target_node: Dict[str, Any] = Field(default_factory=dict)
    candidate_data: Optional[Dict[str, Any]] = None
    provider_id: str = "comfly"
    model: str = ""
    instruction: str = ""


class SaimaManualAnalysisRequest(BaseModel):
    operation: str = Field(min_length=1)
    inputs: List[Dict[str, Any]] = Field(default_factory=list)
    current_document: Optional[Dict[str, Any]] = None
    node_id: str = ""
    revision: int = 0
    provider: str = "comfly"
    provider_id: str = ""
    model: str = ""
    instruction: str = ""
    input_role: str = "auto"
    mineru_command: Optional[Any] = None


class SaimaCompileRequest(BaseModel):
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    connections: List[Dict[str, Any]] = Field(default_factory=list)
    output_dir: str = ""


class SaimaPreviewRequest(BaseModel):
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    task_id: str = Field(min_length=1)
    provider_id: str = ""
    model: str = ""
    require_existing_paths: bool = True


class SaimaRunRequest(SaimaPreviewRequest):
    canvas_id: str = ""
    idempotency_key: str = ""
    mock: bool = False
    mock_outcome: str = "success"


class SaimaRunDecisionRequest(BaseModel):
    decision: str = Field(min_length=1)
    note: str = ""


class SaimaRetryRequest(BaseModel):
    idempotency_key: str = ""
    mock_outcome: str = ""


_TRANSFORM_GUIDANCE: Dict[str, str] = {
    "parse_assets": "整理素材转换与解析记录，不改变分类，不把未分类素材标为可上传。",
    "material_parse": "整理素材转换与解析记录，不改变分类，不把未分类素材标为可上传。",
    "extract_facts": "只从我品证据提取产品事实；页面宣称、竞品信息和判断必须分层。",
    "fact_extract": "只从我品证据提取产品事实；页面宣称、竞品信息和判断必须分层。",
    "generate_hypotheses": "每条链接只生成一个核心假设，必须完整输出 persona/state/scene/trigger/job/risk/acceptable_price/solution。",
    "hypothesis_generate": "每条链接只生成一个核心假设，必须完整输出 persona/state/scene/trigger/job/risk/acceptable_price/solution。",
    "generate_selling_visual": "逐链接生成有区分度的卖点组合、场景、色彩、光感和信息组件，并保留证据缺口。",
    "visual_summarize": "逐链接生成有区分度的卖点组合、场景、色彩、光感和信息组件，并保留证据缺口。",
    "compile_tasks": "编排五张主图、按颜色拆分的 SKU 图和详情页地图；每项绑定身份图、证据图、可见文案、尺寸与风险。",
    "task_plan": "编排五张主图、按颜色拆分的 SKU 图和详情页地图；每项绑定身份图、证据图、可见文案、尺寸与风险。",
    "compile_prompts": "仅补充 visible_copy、prompt_delta 与 review_notes，保持阶段一任务和证据边界不变。",
    "copy_prompt_generate": "仅补充 visible_copy、prompt_delta 与 review_notes，保持阶段一任务和证据边界不变。",
}


def _deep_changed_paths(before: Any, after: Any, prefix: str = "data") -> List[str]:
    if type(before) is not type(after):
        return [prefix]
    if isinstance(before, Mapping):
        changed: List[str] = []
        for key in sorted(set(before) | set(after), key=str):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in before or key not in after:
                changed.append(path)
            else:
                changed.extend(_deep_changed_paths(before[key], after[key], path))
        return changed
    if isinstance(before, list):
        changed = []
        for index in range(max(len(before), len(after))):
            path = f"{prefix}[{index}]"
            if index >= len(before) or index >= len(after):
                changed.append(path)
            else:
                changed.extend(_deep_changed_paths(before[index], after[index], path))
        return changed
    return [] if before == after else [prefix]


def _path_parts(path: str) -> List[Any]:
    parts: List[Any] = []
    for name, index in re.findall(r"(?:^|\.)([^.\[\]]+)|\[(\d+)\]", str(path or "")):
        parts.append(name if name else int(index))
    return parts


def _set_path(target: Any, path: str, value: Any) -> bool:
    parts = _path_parts(path)
    if parts and parts[0] == "data":
        parts = parts[1:]
    if not parts or not isinstance(target, (dict, list)):
        return False
    cursor = target
    for index, part in enumerate(parts[:-1]):
        next_part = parts[index + 1]
        container = [] if isinstance(next_part, int) else {}
        if isinstance(part, int):
            if not isinstance(cursor, list) or part < 0:
                return False
            while len(cursor) <= part:
                cursor.append(copy.deepcopy(container))
            if not isinstance(cursor[part], (dict, list)):
                cursor[part] = copy.deepcopy(container)
            cursor = cursor[part]
        else:
            if not isinstance(cursor, dict):
                return False
            if not isinstance(cursor.get(part), (dict, list)):
                cursor[part] = copy.deepcopy(container)
            cursor = cursor[part]
    last = parts[-1]
    if isinstance(last, int):
        if not isinstance(cursor, list) or last < 0:
            return False
        while len(cursor) <= last:
            cursor.append(None)
        cursor[last] = copy.deepcopy(value)
        return True
    if not isinstance(cursor, dict):
        return False
    cursor[last] = copy.deepcopy(value)
    return True


def _apply_manual_overrides(candidate_data: Dict[str, Any], manual: Any) -> List[str]:
    protected: List[str] = []
    if not isinstance(manual, Mapping):
        return protected
    for path, meta in manual.items():
        if not str(path).startswith("data") or not isinstance(meta, Mapping) or "value" not in meta:
            continue
        if _set_path(candidate_data, str(path), meta.get("value")):
            protected.append(str(path))
    return protected


def _extract_json_object(text: str) -> Dict[str, Any]:
    return saima_manual._extract_json_object(text)


def _safe_source_json(nodes: List[Dict[str, Any]]) -> str:
    source = json.dumps(nodes, ensure_ascii=False, sort_keys=True)
    if len(source) > 120_000:
        raise HTTPException(
            status_code=413,
            detail="转换输入超过 120000 字符；为避免截断完整 Excel/证据数据，请拆分节点后重试。",
        )
    return source


def _prompt_for_transform(payload: SaimaTransformRequest) -> Dict[str, str]:
    operation = str(payload.operation or "").strip().lower().replace("-", "_")
    guidance = _TRANSFORM_GUIDANCE.get(operation)
    if not guidance:
        raise HTTPException(status_code=400, detail=f"不支持的赛马转换操作：{payload.operation}")
    source = _safe_source_json(payload.nodes)
    target = payload.target_node or {}
    system = (
        "你是赛马计划画布的结构化转换器。所有输出都是草稿。"
        "不得把竞品或平台素材写成我品事实，不得发明证据，不得把待复核内容标成已确认。"
        "只返回目标节点 data 字段所需的 JSON 对象，不要 Markdown。"
    )
    instruction = payload.instruction.strip() or guidance
    message = (
        f"操作：{operation}\n约束：{instruction}\n"
        f"目标阶段：{target.get('stage', '')}\n目标当前 data："
        f"{json.dumps(target.get('data') or {}, ensure_ascii=False, sort_keys=True)}\n"
        f"完整上游节点：{source}"
    )
    return {"system": system, "message": message}


def _candidate_node(target: Dict[str, Any], candidate_data: Dict[str, Any]) -> Dict[str, Any]:
    previous = copy.deepcopy(target or {})
    before = copy.deepcopy(previous.get("data") if isinstance(previous.get("data"), dict) else {})
    data = copy.deepcopy(candidate_data)
    protected = _apply_manual_overrides(data, previous.get("manualOverrides"))
    revision = max(0, int(previous.get("revision") or 0)) + 1
    history = copy.deepcopy(previous.get("history") if isinstance(previous.get("history"), list) else [])
    history.append(
        {
            "revision": int(previous.get("revision") or 0),
            "status": previous.get("status") or "empty",
            "data": before,
            "source": "before_ai_candidate",
        }
    )
    history = history[-50:]
    candidate = copy.deepcopy(previous)
    candidate.update(
        {
            "schemaVersion": str(previous.get("schemaVersion") or "1.0"),
            "status": "draft",
            "data": data,
            "revision": revision,
            "history": history,
            "manualOverrides": copy.deepcopy(previous.get("manualOverrides") or {}),
        }
    )
    return {
        "node": candidate,
        "diff": {
            "from_revision": int(previous.get("revision") or 0),
            "to_revision": revision,
            "changed_paths": _deep_changed_paths(before, data),
            "protected_manual_paths": protected,
            "before": before,
            "after": data,
        },
    }


def _size_text(preview: Mapping[str, Any]) -> str:
    size = preview.get("size") if isinstance(preview, Mapping) else None
    if isinstance(size, Mapping):
        width, height = int(size.get("width") or 0), int(size.get("height") or 0)
        if width > 0 and height > 0:
            return f"{width}x{height}"
        if size.get("text"):
            return str(size["text"]).replace("×", "x")
    return "1024x1024"


def _data_url_for_image(path_value: str, max_side: int = 2048) -> str:
    path = Path(path_value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    with Image.open(path) as source:
        source.load()
        image = source.convert("RGBA" if "A" in source.getbands() else "RGB")
        if max(image.size) > max_side:
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        stream = io.BytesIO()
        if image.mode == "RGBA":
            mime = "image/png"
            image.save(stream, "PNG", optimize=True)
        else:
            mime = "image/jpeg"
            image.save(stream, "JPEG", quality=92, optimize=True)
    return f"data:{mime};base64,{base64.b64encode(stream.getvalue()).decode('ascii')}"


def _analysis_image_data_urls(paths: List[str], max_side: int = 1536) -> List[str]:
    """Convert the explicitly prepared local images to provider-safe data URLs."""

    converted: List[str] = []
    for index, path_value in enumerate(paths, start=1):
        try:
            data_url = _data_url_for_image(str(path_value), max_side=max_side)
        except Exception as exc:
            name = Path(str(path_value or "")).name or "未命名图片"
            raise ValueError(f"第 {index} 张分析图片转换失败（{name}）：{exc}") from exc
        if not re.match(r"^data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=]+$", data_url):
            raise ValueError(f"第 {index} 张分析图片转换后格式无效")
        converted.append(data_url)
    if len(converted) != len(paths):
        raise ValueError("分析图片转换数量不一致，已停止模型调用")
    return converted

def _reference_path_from_url(
    value: str,
    roots: Optional[Mapping[str, str]],
) -> Optional[Path]:
    url_path = urllib.parse.unquote(urllib.parse.urlsplit(str(value or "")).path)
    for prefix, root_value in sorted(
        (roots or {}).items(), key=lambda item: len(str(item[0])), reverse=True
    ):
        normalized_prefix = "/" + str(prefix or "").strip("/") + "/"
        if not url_path.startswith(normalized_prefix):
            continue
        root = Path(str(root_value)).expanduser().resolve(strict=True)
        relative = url_path[len(normalized_prefix) :].lstrip("/")
        candidate = (root / relative).resolve(strict=True)
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("local reference URL escapes its configured root") from exc
        if not candidate.is_file():
            raise FileNotFoundError(str(candidate))
        return candidate
    return None


def _online_payload(
    preview: Mapping[str, Any],
    local_reference_roots: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    references = []
    for item in preview.get("references") or []:
        raw_path = str(item.get("absolute_path") or "").strip()
        raw_url = str(item.get("url") or "").strip()
        resolved = Path(raw_path).expanduser().resolve(strict=True) if raw_path else _reference_path_from_url(
            raw_url, local_reference_roots
        )
        if resolved is None:
            raise FileNotFoundError(
                f"reference image cannot be resolved locally: {raw_url or raw_path}"
            )
        path = str(resolved)
        references.append(
            {
                "url": _data_url_for_image(path),
                "name": Path(path).name,
                "role": str(item.get("purpose") or item.get("reference_type") or ""),
                "kind": "image",
                "mime": mimetypes.guess_type(path)[0] or "image/*",
            }
        )
    return {
        "prompt": str(preview.get("prompt") or ""),
        "provider_id": str(preview.get("provider") or "comfly"),
        "model": str(preview.get("model") or ""),
        "size": _size_text(preview),
        "quality": "auto",
        "n": 1,
        "reference_images": references,
    }


def _write_mock_image(output_dir: Path, preview: Mapping[str, Any]) -> Dict[str, Any]:
    size = preview.get("size") or {}
    width = max(64, min(2048, int(size.get("width") or 1024))) if isinstance(size, Mapping) else 1024
    height = max(64, min(2048, int(size.get("height") or 1024))) if isinstance(size, Mapping) else 1024
    filename = f"saima_mock_{uuid.uuid4().hex}.png"
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / filename
    image = Image.new("RGB", (width, height), (239, 246, 255))
    draw = ImageDraw.Draw(image)
    margin = max(16, min(width, height) // 14)
    draw.rectangle((margin, margin, width - margin, height - margin), outline=(37, 99, 235), width=max(2, margin // 8))
    draw.text((margin * 2, margin * 2), "SAIMA MOCK", fill=(30, 64, 175))
    draw.text((margin * 2, margin * 3), str(preview.get("task_id") or "task"), fill=(51, 65, 85))
    image.save(target, "PNG")
    url = f"/output/{filename}"
    return {
        "status": "succeeded",
        "images": [url],
        "image_items": [{"url": url, "width": width, "height": height}],
        "request_id": f"mock_{uuid.uuid4().hex}",
        "model": str(preview.get("model") or "saima-mock"),
        "provider_id": "mock",
    }


def _idempotency_key(payload: SaimaRunRequest, preview: Mapping[str, Any]) -> str:
    if payload.idempotency_key.strip():
        return payload.idempotency_key.strip()
    stable = "|".join(
        (
            payload.canvas_id,
            str(preview.get("product_id") or ""),
            str(preview.get("link_id") or ""),
            str(preview.get("task_id") or ""),
            str(preview.get("prompt_revision") or ""),
            str(preview.get("prompt_hash") or ""),
            str(preview.get("provider") or ""),
            str(preview.get("model") or ""),
        )
    )
    return "saima:" + hashlib.sha256(stable.encode("utf-8")).hexdigest()


def build_router(
    *,
    workflow: Any,
    run_store: Any,
    output_dir: str,
    local_reference_roots: Optional[Mapping[str, str]] = None,
    llm_callback: LLMCallback,
    image_callback: ImageCallback,
    image_status_callback: Optional[ImageStatusCallback] = None,
    origin_guard: Optional[OriginGuard] = None,
) -> APIRouter:
    async def same_origin_dependency(request: Request) -> None:
        if origin_guard is not None:
            origin_guard(request)

    router = APIRouter(
        prefix="/api/saima", tags=["saima-v1"], dependencies=[Depends(same_origin_dependency)]
    )
    output_root = Path(output_dir).expanduser().resolve()
    conversion_root = output_root.parent / "data" / "saima" / "conversions"
    reconcile_locks: Dict[str, asyncio.Lock] = {}
    try:
        interrupted_runs = run_store.list_runs(status="running")
    except Exception:
        interrupted_runs = []
    for interrupted in interrupted_runs:
        run_id = str(interrupted.get("run_id") or "")
        request_id = str(interrupted.get("request_id") or "")
        if not run_id:
            continue
        if request_id and not interrupted.get("mock"):
            run_store.update_run(
                run_id,
                {
                    "recovery_state": "pending_provider_reconcile",
                    "recovery_note": "service restarted; provider task will be queried by request_id",
                },
            )
        else:
            run_store.transition_run(
                run_id,
                "failed",
                error={
                    "type": "ServiceRestartInterrupted",
                    "message": (
                        "The local generation worker stopped during service restart. "
                        "The persisted preview can be retried after manual confirmation."
                    ),
                    "retryable": True,
                    "submission_state": "unknown" if not interrupted.get("mock") else "not_external",
                },
            )
            run_store.update_run(run_id, {"recovery_state": "retry_required"})

    @router.get("/schema")
    async def schema() -> Dict[str, Any]:
        return {
            "workflow": "saima-v1",
            "schema_version": workflow.SAIMA_NODE_SCHEMA_VERSION,
            "statuses": list(workflow.NODE_STATUSES),
            "relations": list(workflow.SEMANTIC_RELATIONS),
            "hypothesis_fields": list(workflow.HYPOTHESIS_FIELDS),
            "confirmation_gates": copy.deepcopy(workflow.CONFIRMATION_GATES),
            "manual_operations": list(saima_manual.MANUAL_OPERATIONS),
            "manual_drop_extensions": list(saima_manual.SUPPORTED_DROP_EXTENSIONS),
        }

    @router.post("/scan")
    async def scan(payload: SaimaScanRequest) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(
                workflow.scan_product_folder,
                payload.root,
                hints=payload.hints,
                owner_hints=payload.owner_hints,
                reference_type_hints=payload.reference_type_hints,
                previous_assets=payload.previous_assets,
                include_hidden=payload.include_hidden,
            )
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/supplements")
    async def upload_supplements(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
        """Persist browser-dropped copies without modifying the user's source files."""

        if not files:
            raise HTTPException(status_code=400, detail="at least one supplementary file is required")
        if len(files) > 50:
            raise HTTPException(status_code=413, detail="at most 50 supplementary files are allowed per request")

        supplement_root = output_root / "saima_supplements"
        supplement_root.mkdir(parents=True, exist_ok=True)
        created: List[Path] = []
        records: List[Dict[str, Any]] = []
        max_bytes = 100 * 1024 * 1024
        try:
            for upload in files:
                original_name = Path(str(upload.filename or "supplement")).name or "supplement"
                suffix = Path(original_name).suffix.lower()
                if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
                    suffix = ".bin"
                if suffix not in saima_manual.SUPPORTED_DROP_EXTENSIONS:
                    raise HTTPException(
                        status_code=415,
                        detail=(
                            f"unsupported supplementary format: {original_name}; "
                            "supported types are Word, Excel, PDF, text and common images"
                        ),
                    )
                upload_content_type = str(upload.content_type or "")
                stored_name = f"saima_supp_{uuid.uuid4().hex}{suffix}"
                target = supplement_root / stored_name
                partial = supplement_root / f".{stored_name}.uploading"
                digest = hashlib.sha256()
                size = 0
                try:
                    with partial.open("xb") as handle:
                        while True:
                            chunk = await upload.read(1024 * 1024)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > max_bytes:
                                raise HTTPException(
                                    status_code=413,
                                    detail=f"{original_name} exceeds the 100MB supplementary-file limit",
                                )
                            digest.update(chunk)
                            handle.write(chunk)
                    if size <= 0:
                        raise HTTPException(status_code=400, detail=f"{original_name} is empty")
                    partial.replace(target)
                    created.append(target)
                finally:
                    partial.unlink(missing_ok=True)
                    await upload.close()

                stat = target.stat()
                record = {
                        "asset_id": f"supp-{digest.hexdigest()[:20]}",
                        "name": original_name,
                        "original_name": original_name,
                        "absolute_path": str(target.resolve()),
                        "relative_path": f"saima_supplements/{stored_name}",
                        "uploaded_path": str(target.resolve()),
                        "url": f"/output/saima_supplements/{stored_name}",
                        "size_bytes": stat.st_size,
                        "modified_at": datetime.fromtimestamp(
                            stat.st_mtime, timezone.utc
                        ).isoformat().replace("+00:00", "Z"),
                        "mtime_ns": stat.st_mtime_ns,
                        "fingerprint": digest.hexdigest(),
                        "fingerprint_algorithm": "sha256",
                        "extension": suffix,
                        "mime": upload_content_type,
                        "classification": "unclassified",
                        "owner": "unclassified",
                        "reference_type": "unclassified",
                        "upload_to_image_api": False,
                        "conversion_status": "not_inspected",
                        "source": "dragged_supplement",
                        "source_path_available": False,
                    }
                try:
                    record.update(
                        saima_manual.describe_uploaded_asset(
                            target, original_name, upload_content_type
                        )
                    )
                except saima_manual.ManualAnalysisError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
                records.append(record)
        except HTTPException:
            for path in created:
                path.unlink(missing_ok=True)
            raise
        except OSError as exc:
            for path in created:
                path.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=f"cannot persist supplementary file: {exc}") from exc
        return {"files": records, "source_files_modified": False}

    @router.post("/manual-analysis")
    async def manual_analysis(payload: SaimaManualAnalysisRequest) -> Dict[str, Any]:
        """Analyze only materials explicitly connected to a manual Saima node."""

        provider_id = str(payload.provider_id or payload.provider or "comfly")
        current_document = payload.current_document or {}
        try:
            prepared = await asyncio.to_thread(
                saima_manual.prepare_analysis,
                operation=payload.operation,
                inputs=payload.inputs,
                current_document=current_document,
                output_root=output_root,
                local_reference_roots=local_reference_roots,
                workflow=workflow,
                conversion_root=conversion_root,
                mineru_command=payload.mineru_command,
                instruction=payload.instruction,
                input_role=payload.input_role,
            )
        except saima_manual.ManualAnalysisError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"素材准备失败：{exc}") from exc

        try:
            provider_images = await asyncio.to_thread(
                _analysis_image_data_urls,
                list(prepared.get("images") or []),
            )
        except (OSError, ValueError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"赛马分析图片准备失败：{exc}",
            ) from exc

        try:
            provider_result = await llm_callback(
                {
                    "message": prepared["message"],
                    "system_prompt": prepared["system_prompt"],
                    "model": payload.model,
                    "provider": provider_id,
                    "messages": [],
                    "images": provider_images,
                    "videos": [],
                    "json_mode": True,
                }
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"赛马分析模型调用失败：{exc}") from exc
        if not isinstance(provider_result, Mapping):
            raise HTTPException(status_code=502, detail="赛马分析模型返回了无效响应")
        try:
            return await asyncio.to_thread(
                saima_manual.finalize_analysis,
                prepared,
                provider_result,
                current_document=current_document,
                node_id=payload.node_id,
                revision=payload.revision,
                provider=provider_id,
                requested_model=payload.model,
            )
        except saima_manual.ManualAnalysisError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"赛马分析结果无效：{exc}") from exc

    @router.post("/inspect-xlsx")
    async def inspect_xlsx(payload: SaimaFileInspectRequest) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(workflow.inspect_xlsx, payload.path)
        except (OSError, ValueError, workflow.XlsxInspectionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/inspect-pdf")
    async def inspect_pdf(payload: SaimaFileInspectRequest) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(
                workflow.inspect_pdf_conversion,
                payload.path,
                mineru_command=payload.mineru_command,
            )
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/convert-pdf")
    async def convert_pdf(payload: SaimaFileInspectRequest) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(
                saima_conversion.convert_pdf_to_markdown,
                payload.path,
                conversion_root,
                mineru_command=payload.mineru_command,
                force=payload.force,
                timeout_seconds=payload.timeout_seconds,
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/import")
    async def import_packages(payload: SaimaImportRequest) -> Dict[str, Any]:
        phase1: Any = payload.phase1 if payload.phase1 else payload.phase1_path
        phase2: Any = payload.phase2 if payload.phase2 else (payload.phase2_path or None)
        if not phase1:
            raise HTTPException(status_code=400, detail="phase1_handoff 必填")
        try:
            return await asyncio.to_thread(workflow.import_saima_packages, phase1, phase2)
        except (OSError, ValueError, json.JSONDecodeError, workflow.SaimaWorkflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/transform")
    async def transform(payload: SaimaTransformRequest) -> Dict[str, Any]:
        try:
            operation = str(payload.operation or "").strip().lower().replace("-", "_")
            if operation in {"compile_tasks", "task_plan"}:
                data = await asyncio.to_thread(workflow.compile_page_tasks, payload.nodes)
                provider_result: Dict[str, Any] = {"model": "deterministic-page-task-compiler"}
            elif payload.candidate_data is not None:
                data = copy.deepcopy(payload.candidate_data)
                provider_result = {"model": "deterministic-input"}
            else:
                prompt = _prompt_for_transform(payload)
                provider_result = await llm_callback(
                    {
                        "message": prompt["message"],
                        "system_prompt": prompt["system"],
                        "model": payload.model,
                        "provider": payload.provider_id,
                        "messages": [],
                        "images": [],
                        "videos": [],
                        "json_mode": True,
                    }
                )
                finish_reason = str(provider_result.get("finish_reason") or "").strip().lower()
                if finish_reason in {"length", "max_tokens", "incomplete"}:
                    raise saima_manual.ManualAnalysisError(
                        "分析模型输出被截断，未形成完整 JSON；本次未保存，请减少单批输入后重试。"
                    )
                data = _extract_json_object(provider_result.get("text") or "")
            candidate = _candidate_node(payload.target_node, data)
            candidate["operation"] = payload.operation
            candidate["model"] = provider_result.get("model") or payload.model
            candidate["deterministic"] = operation in {"compile_tasks", "task_plan"}
            candidate["requires_manual_acceptance"] = True
            return candidate
        except HTTPException:
            raise
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/compile")
    async def compile_packages(payload: SaimaCompileRequest) -> Dict[str, Any]:
        try:
            packages = await asyncio.to_thread(workflow.compile_saima_packages, payload.nodes)
            result: Dict[str, Any] = {"packages": packages}
            if payload.output_dir.strip():
                exporter = getattr(workflow, "compile_delivery_artifacts", None)
                if not callable(exporter):
                    raise HTTPException(status_code=501, detail="当前后端尚未安装赛马交付包导出器")
                result["artifacts"] = await asyncio.to_thread(exporter, payload.nodes, payload.output_dir)
            return result
        except HTTPException:
            raise
        except (OSError, ValueError, workflow.SaimaWorkflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/generation/preview")
    async def generation_preview(payload: SaimaPreviewRequest) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(
                workflow.compile_generation_preview,
                payload.nodes,
                payload.task_id,
                provider=payload.provider_id,
                model=payload.model,
                require_existing_paths=payload.require_existing_paths,
            )
        except (OSError, ValueError, workflow.SaimaWorkflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def execute_run(run_id: str, preview: Dict[str, Any], *, mock: bool, mock_outcome: str) -> None:
        try:
            if mock:
                if str(mock_outcome or "success").lower() == "failure":
                    raise RuntimeError("赛马假模型按测试参数返回失败")
                result = await asyncio.to_thread(_write_mock_image, output_root, preview)
            else:
                online_payload = await asyncio.to_thread(
                    _online_payload, preview, local_reference_roots
                )
                result = await image_callback(online_payload)
            request_id = str((result or {}).get("request_id") or (result or {}).get("task_id") or "")
            run_store.transition_run(run_id, "completed", request_id=request_id, result=result)
        except Exception as exc:  # Persist the complete provider error boundary.
            pending_id = str(getattr(exc, "submit_id", "") or getattr(exc, "upstream_task_id", ""))
            if pending_id:
                run_store.update_run(
                    run_id,
                    {"status": "running", "request_id": pending_id, "provider_message": str(exc)},
                )
                return
            detail = getattr(exc, "detail", None) or str(exc)
            run_store.transition_run(run_id, "failed", error={"message": str(detail), "type": type(exc).__name__})

    async def reconcile_persisted_run(run: Dict[str, Any]) -> Dict[str, Any]:
        if (
            str(run.get("status") or "") != "running"
            or run.get("mock")
            or not str(run.get("request_id") or "")
            or image_status_callback is None
        ):
            return run
        run_id = str(run.get("run_id") or "")
        lock = reconcile_locks.setdefault(run_id, asyncio.Lock())
        async with lock:
            current = run_store.get_run(run_id) or run
            if str(current.get("status") or "") != "running":
                return current
            now = time.time()
            if now - float(current.get("reconcile_checked_at_epoch") or 0) < 3:
                return current
            current = run_store.update_run(
                run_id,
                {
                    "reconcile_checked_at_epoch": now,
                    "recovery_state": "querying_provider",
                },
            )
            try:
                provider_result = await image_status_callback(
                    {
                        "provider_id": str(current.get("provider") or ""),
                        "task_id": str(current.get("request_id") or ""),
                    }
                )
                provider_status = str((provider_result or {}).get("status") or "").strip().lower()
                if provider_status in {"succeeded", "success", "completed", "done"}:
                    run_store.transition_run(
                        run_id,
                        "completed",
                        request_id=str(current.get("request_id") or ""),
                        result=provider_result,
                    )
                    return run_store.update_run(
                        run_id,
                        {
                            "recovery_state": "provider_reconciled",
                            "reconcile_error": "",
                        },
                    )
                if provider_status in {"failed", "error", "rejected", "cancelled", "canceled"}:
                    error_value = (provider_result or {}).get("error") or (provider_result or {}).get("message")
                    run_store.transition_run(
                        run_id,
                        "failed",
                        error={
                            "type": "ProviderTaskFailed",
                            "message": str(error_value or "provider task failed during recovery"),
                        },
                    )
                    return run_store.update_run(
                        run_id,
                        {"recovery_state": "provider_reconciled_failed"},
                    )
                return run_store.update_run(
                    run_id,
                    {
                        "status": "running",
                        "provider_status": provider_status or "running",
                        "provider_message": str((provider_result or {}).get("message") or ""),
                        "recovery_state": "provider_pending",
                        "reconcile_error": "",
                    },
                )
            except Exception as exc:
                return run_store.update_run(
                    run_id,
                    {
                        "status": "running",
                        "recovery_state": "provider_query_failed",
                        "reconcile_error": str(getattr(exc, "detail", None) or exc),
                    },
                )
    @router.post("/generation/runs")
    async def create_run(payload: SaimaRunRequest) -> Dict[str, Any]:
        try:
            preview = await asyncio.to_thread(
                workflow.compile_generation_preview,
                payload.nodes,
                payload.task_id,
                provider="mock" if payload.mock else payload.provider_id,
                model=payload.model,
                require_existing_paths=True,
            )
        except (OSError, ValueError, workflow.SaimaWorkflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not preview.get("ok"):
            raise HTTPException(status_code=409, detail=preview)
        if not payload.mock and not str(preview.get("provider") or "").strip():
            raise HTTPException(status_code=400, detail="真实生图必须明确选择供应商")
        launch_token = uuid.uuid4().hex
        record = {
            "canvas_id": payload.canvas_id,
            "product_id": preview.get("product_id") or "",
            "link_id": preview.get("link_id") or "",
            "task_id": preview.get("task_id") or payload.task_id,
            "prompt_revision": preview.get("prompt_revision") or 0,
            "provider": preview.get("provider") or "",
            "model": preview.get("model") or "",
            "prompt_hash": preview.get("prompt_hash") or "",
            "preview": copy.deepcopy(preview),
            "mock": bool(payload.mock),
            "mock_outcome": payload.mock_outcome,
            "launch_token": launch_token,
            "decision": "pending",
        }
        key = _idempotency_key(payload, preview)
        try:
            run = run_store.create_run(record, idempotency_key=key, status="running")
        except workflow.RunStoreConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        duplicate = run.get("launch_token") != launch_token
        if not duplicate:
            asyncio.create_task(
                execute_run(run["run_id"], copy.deepcopy(preview), mock=payload.mock, mock_outcome=payload.mock_outcome)
            )
        return {"run": run, "duplicate": duplicate, "status_url": f"/api/saima/generation/runs/{run['run_id']}"}

    @router.get("/generation/runs")
    async def list_runs(
        status: str = Query(default=""),
        task_id: str = Query(default=""),
    ) -> Dict[str, Any]:
        try:
            return {"runs": run_store.list_runs(status=status or None, task_id=task_id or None)}
        except (ValueError, workflow.RunStoreCorruptError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.get("/generation/runs/{run_id}")
    async def get_run(run_id: str) -> Dict[str, Any]:
        try:
            run = run_store.get_run(run_id)
        except workflow.RunStoreCorruptError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if not run:
            raise HTTPException(status_code=404, detail="赛马生图任务不存在")
        run = await reconcile_persisted_run(run)
        return {"run": run}

    @router.post("/generation/runs/{run_id}/retry")
    async def retry_run(run_id: str, payload: SaimaRetryRequest) -> Dict[str, Any]:
        previous = run_store.get_run(run_id)
        if not previous:
            raise HTTPException(status_code=404, detail="赛马生图任务不存在")
        preview = copy.deepcopy(previous.get("preview") or {})
        if not preview.get("ok"):
            raise HTTPException(status_code=409, detail="原任务没有可安全重试的生成预览")
        launch_token = uuid.uuid4().hex
        key = payload.idempotency_key.strip() or f"retry:{run_id}:{uuid.uuid4().hex}"
        mock = bool(previous.get("mock"))
        mock_outcome = payload.mock_outcome.strip() or str(previous.get("mock_outcome") or "success")
        record = {
            **{key: copy.deepcopy(previous.get(key)) for key in ("canvas_id", "product_id", "link_id", "task_id", "prompt_revision", "provider", "model", "prompt_hash")},
            "preview": preview,
            "mock": mock,
            "mock_outcome": mock_outcome,
            "retry_of": run_id,
            "launch_token": launch_token,
            "decision": "pending",
        }
        run = run_store.create_run(record, idempotency_key=key, status="running")
        duplicate = run.get("launch_token") != launch_token
        if not duplicate:
            asyncio.create_task(execute_run(run["run_id"], preview, mock=mock, mock_outcome=mock_outcome))
        return {"run": run, "duplicate": duplicate, "status_url": f"/api/saima/generation/runs/{run['run_id']}"}

    @router.post("/generation/runs/{run_id}/decision")
    async def decide_run(run_id: str, payload: SaimaRunDecisionRequest) -> Dict[str, Any]:
        decision = payload.decision.strip().lower()
        if decision not in {"approved", "rejected", "invalid"}:
            raise HTTPException(status_code=400, detail="decision 仅支持 approved/rejected/invalid")
        try:
            run = run_store.update_run(
                run_id,
                {"decision": decision, "decision_note": payload.note.strip(), "decision_revision": uuid.uuid4().hex},
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="赛马生图任务不存在") from exc
        return {"run": run}

    return router


__all__ = ["build_router"]
