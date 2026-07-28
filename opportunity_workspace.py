"""Local persistence for the Product Opportunity unified canvas.

This module deliberately keeps product-opportunity data local to the copied
application.  It does not access the original Infinite Canvas installation,
nor does it make any network calls.  The canvas JSON remains the source of
truth for layout and edges; this store owns the immutable file copies and
small workflow manifests that must survive a browser refresh.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field


WORKFLOW_ID = "product-opportunity-v1"
TEMPLATE_LIBRARY_SCHEMA_VERSION = "1.1"
MAX_UPLOAD_FILES = 50
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
SUPPORTED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".heif",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".csv", ".txt", ".md", ".markdown", ".json",
}
WORKSPACE_FOLDERS = (
    "source_assets",
    "analysis_snapshots",
    "node_outputs",
    "generation/task_configs",
    "generation/results",
    "confirmed_exports",
    "recycle_bin",
)


class NodeOutputRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=160)
    title: str = Field(default="节点结果", min_length=1, max_length=180)
    payload: Dict[str, Any] = Field(default_factory=dict)


class TemplateLibraryUpdateRequest(BaseModel):
    library: Dict[str, Any] = Field(default_factory=dict)


class TemplateCreateRequest(BaseModel):
    template: Dict[str, Any] = Field(default_factory=dict)


class TemplatePatchRequest(BaseModel):
    template: Dict[str, Any] = Field(default_factory=dict)


class TemplateCopyRequest(BaseModel):
    name: str = Field(default="", max_length=160)


class TemplateCategoryRequest(BaseModel):
    kind: Literal["node", "workflow"]
    name: str = Field(min_length=1, max_length=80)


class SnapshotRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=160)
    kind: str = Field(default="analysis", max_length=80)
    payload: Dict[str, Any] = Field(default_factory=dict)


class TemplateUpdateRequest(BaseModel):
    templates: Dict[str, Any] = Field(default_factory=dict)


class DocumentExportRequest(BaseModel):
    title: str = Field(default="产品介绍文档", min_length=1, max_length=120)
    format: str = Field(default="markdown", min_length=1, max_length=12)
    document: Dict[str, Any] = Field(default_factory=dict)


class GenerationRecordRequest(BaseModel):
    task_id: str = Field(min_length=1, max_length=180)
    kind: str = Field(default="generation", max_length=80)
    payload: Dict[str, Any] = Field(default_factory=dict)
    result_urls: List[str] = Field(default_factory=list, max_length=24)


class RecycleEntryRequest(BaseModel):
    kind: str = Field(default="canvas_node", max_length=80)
    payload: Dict[str, Any] = Field(default_factory=dict)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_canvas_id(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(value or ""))
    if not cleaned:
        raise HTTPException(status_code=400, detail="无效的产品机会画布 ID")
    return cleaned


def _safe_filename(value: str) -> str:
    name = Path(str(value or "material")).name.strip() or "material"
    return re.sub(r"[<>:\\|?*\x00-\x1f]", "_", name)[:180]


def _safe_relative_path(value: str, fallback: str = "material") -> str:
    """Keep a display-only relative source path without accepting traversal."""
    raw = str(value or "").replace("\\", "/").strip()
    parts = []
    for part in raw.split("/"):
        cleaned = re.sub(r"[<>:\\|?*\x00-\x1f]", "_", part).strip()
        if cleaned and cleaned not in {".", ".."}:
            parts.append(cleaned[:180])
    return "/".join(parts)[:900] or _safe_filename(fallback)

def _json_read(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback


def _json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _workspace_root(output_root: Path, canvas_id: str) -> Path:
    return output_root / "product_opportunities" / _safe_canvas_id(canvas_id)


def _manifest_path(root: Path) -> Path:
    return root / "workspace_manifest.json"


def ensure_workspace(output_root: Path, canvas_id: str) -> Dict[str, Any]:
    root = _workspace_root(output_root, canvas_id)
    for relative in WORKSPACE_FOLDERS:
        (root / relative).mkdir(parents=True, exist_ok=True)
    manifest_path = _manifest_path(root)
    manifest = _json_read(manifest_path, {})
    if not isinstance(manifest, dict):
        manifest = {}
    if not manifest:
        manifest = {
            "schema_version": "1.0",
            "workflow": WORKFLOW_ID,
            "canvas_id": _safe_canvas_id(canvas_id),
            "created_at": _now(),
            "updated_at": _now(),
            "assets": [],
            "snapshots": [],
        }
        _json_write(manifest_path, manifest)
    return manifest


def _update_manifest(output_root: Path, canvas_id: str, update) -> Dict[str, Any]:
    root = _workspace_root(output_root, canvas_id)
    manifest = ensure_workspace(output_root, canvas_id)
    update(manifest)
    manifest["updated_at"] = _now()
    _json_write(_manifest_path(root), manifest)
    return manifest


def _safe_segment(value: str, fallback: str = "record") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(value or "")).strip("_")[:100]
    return cleaned or fallback


def _output_file_from_url(output_root: Path, raw_url: str) -> Path | None:
    value = str(raw_url or "").split("?", 1)[0].split("#", 1)[0]
    if not value.startswith("/output/"):
        return None
    candidate = (output_root / value[len("/output/"):]).resolve()
    try:
        candidate.relative_to(output_root.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None

def _asset_media_kind(filename: str, mime: str) -> str:
    suffix = Path(filename).suffix.lower()
    if str(mime or "").startswith("image/") or suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif", ".heic", ".heif"}:
        return "image"
    if suffix == ".pdf":
        return "pdf"
    if suffix in {".xls", ".xlsx", ".xlsm", ".csv"}:
        return "spreadsheet"
    if suffix in {".doc", ".docx", ".txt", ".md", ".markdown"}:
        return "document"
    return "file"


DOCUMENT_FIELD_LABELS = {
    "product_id": "产品编号", "style_code": "款式编码", "sku_code": "商品编码", "name": "产品名称",
    "brand": "品牌", "category": "类目", "skus": "SKU / 规格", "facts": "可核验事实",
    "page_claims": "页面宣称", "qualifications": "资质与证据", "documents": "文档记录",
    "usage": "用途与使用方式", "audiences": "适用人群", "needs": "需求", "scenes": "场景",
    "gaps": "信息缺口", "risk_notes": "风险与复核", "evidence_refs": "证据引用",
}


def _document_label(key: Any) -> str:
    return DOCUMENT_FIELD_LABELS.get(str(key), str(key).replace("_", " "))


def _markdown_value(value: Any, indent: int = 0) -> List[str]:
    prefix = "  " * max(0, indent)
    if isinstance(value, dict):
        lines: List[str] = []
        for key, child in value.items():
            label = _document_label(key)
            if isinstance(child, (dict, list)):
                lines.append(f"{prefix}- {label}：")
                lines.extend(_markdown_value(child, indent + 1))
            elif child not in (None, "", [], {}):
                lines.append(f"{prefix}- {label}：{child}")
        return lines
    if isinstance(value, list):
        lines = []
        for child in value:
            if isinstance(child, (dict, list)):
                lines.append(f"{prefix}-")
                lines.extend(_markdown_value(child, indent + 1))
            elif child not in (None, ""):
                lines.append(f"{prefix}- {child}")
        return lines
    return [f"{prefix}- {value}"] if value not in (None, "") else []


def product_document_markdown(title: str, document: Dict[str, Any]) -> str:
    doc = document if isinstance(document, dict) else {}
    lines = [f"# {title}", "", f"导出时间：{_now()}", ""]
    body = str(doc.get("markdown") or "").strip()
    if body:
        lines.extend(["## 文档正文", "", body, ""])
    structured = doc.get("structured") if isinstance(doc.get("structured"), dict) else doc
    if structured:
        lines.extend(["## 结构化信息", ""])
        for key, value in structured.items():
            if key in {"markdown", "analysis_batches", "next_input_suggestions"} or value in (None, "", [], {}):
                continue
            lines.extend([f"### {_document_label(key)}", ""])
            lines.extend(_markdown_value(value))
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def _document_runtime_python() -> Path:
    candidates: List[Path] = []
    configured = os.getenv("CODEX_WORKSPACE_PYTHON", "").strip()
    if configured:
        candidates.append(Path(configured))
    try:
        import docx  # noqa: F401
        import reportlab  # noqa: F401
        candidates.append(Path(sys.executable))
    except Exception:
        pass
    cache_root = Path.home() / ".cache" / "codex-runtimes"
    if cache_root.exists():
        candidates.extend(sorted(cache_root.glob("*/dependencies/python/python.exe"), reverse=True))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError("未找到可用于 Word/PDF 导出的本机文档运行时")


def _render_document_export(markdown_path: Path, target: Path, export_format: str) -> None:
    helper = Path(__file__).with_name("opportunity_document_export.py")
    if not helper.is_file():
        raise RuntimeError("缺少产品机会文档导出辅助程序")
    result = subprocess.run(
        [str(_document_runtime_python()), str(helper), "--input", str(markdown_path), "--output", str(target), "--format", export_format],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if result.returncode != 0 or not target.is_file() or target.stat().st_size <= 0:
        detail = (result.stderr or result.stdout or "文档导出失败").strip()[:1200]
        raise RuntimeError(detail or "文档导出失败")


def _template_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _system_node_template(
    template_id: str,
    name: str,
    category: str,
    tags: List[str],
    description: str,
    input_requirements: List[Dict[str, Any]],
    prompt: str,
    output_requirements: str,
    output_fields: List[str],
    version: int = 1,
) -> Dict[str, Any]:
    stamp = _now()
    return {
        "id": template_id,
        "kind": "node",
        "source": "system",
        "immutable": True,
        "version": max(1, int(version or 1)),
        "name": name,
        "category": category,
        "tags": tags,
        "description": description,
        "input_requirements": input_requirements,
        "prompt": prompt,
        "output_requirements": output_requirements,
        "output_fields": output_fields,
        "example_output": "",
        "created_at": stamp,
        "updated_at": stamp,
    }


def default_template_library() -> Dict[str, Any]:
    """Return the immutable system baseline for the v1.1 reusable library."""
    node_templates = {
        "free-node": _system_node_template(
            "free-node", "自由节点", "通用", ["自由分析", "整理"],
            "由用户定义问题和输出结构的通用处理节点。",
            [{"name": "材料", "allowed_types": ["file", "image", "text", "result"], "required": False, "multiple": True, "description": "可按需要连接素材或上游结果。"}],
            "请基于输入材料完成以下分析：\n{{analysis_request}}", "必须遵守以下输出格式：\n{{output_format}}", ["markdown"],
        ),
        "market-summary": _system_node_template(
            "market-summary", "市场总结", "分析", ["市场", "价格", "数据表"],
            "对市场数据和补充素材做可复用的交叉分析。",
            [{"name": "市场数据", "allowed_types": ["file", "text"], "required": True, "multiple": True, "description": "至少一份含商品名称、商品 ID、现价和规模信号的市场数据。"}],
            "基于接入的市场数据和补充素材完成可追溯的市场交叉分析。先说明数据观察周期、样本量、字段可用性和规模口径；只使用输入中存在的字段与数值。真实销售额优先；缺少真实销售额时，只有同时具备现价和收货人数才可计算“估算销售额 = 现价 × 收货人数”，并在每次引用处标注“估算”。识别品牌、价格、产品类型、人群、需求与场景，区分原始数据、计算结果和推断；缺失或不可比字段必须列入数据缺口。对可量化内容优先给出 1–3 个 chart 图表代码块：类别或价格段比较使用 bar，按日期或周期连续变化使用 line，互斥分类且可构成整体的份额使用 pie。图表只使用可追溯数值，最多 12 个数据点，禁止补造或猜测数值。",
            "使用 Markdown 输出，结构固定为：\n# 市场总结\n## 1. 数据口径与质量（观察期、样本量、可用字段、规模口径、估算规则）\n## 2. 核心图表（优先 1–3 张；无可靠数值时说明原因）\n每张图表必须独占一个 chart 代码块，严格使用 JSON：\n```chart\n{\"type\":\"bar|line|pie\",\"title\":\"图表标题\",\"unit\":\"单位\",\"labels\":[\"标签\"],\"values\":[0],\"source\":\"字段、计算口径或数据范围\"}\n```\nbar 用于价格段、品牌或类型比较；line 仅用于有时间顺序的连续数据；pie 仅用于互斥分类且合计有意义的份额。图表后的 Markdown 表格列出同一组精确数值和口径。\n## 3. 价格段与规模分布\n## 4. 集中度、结构信号与异常值\n## 5. 市场机会与风险（每条区分数据事实与分析判断）\n## 6. 待补数据与下一步\n不得把文件路径、文件名或解析状态当作市场结论；不得用图表表达没有输入依据的数字。",
            ["market_overview", "data_quality", "charts", "price_bands", "concentration", "opportunities", "gaps"], 2,
        ),
        "link-performance-analysis": _system_node_template(
            "link-performance-analysis", "链接与推广数据分析", "分析", ["链接", "经营数据", "推广", "曝光", "转化", "退货"],
            "统一分析近期链接经营数据和可选推广数据，输出可追溯的趋势图表、经营诊断与推广优化建议。",
            [
                {"name": "近期链接经营数据", "allowed_types": ["file"], "required": True, "multiple": True, "description": "至少连接一份近期链接/商品经营数据表。优先包含平台、日期或周期、链接/商品 ID、曝光、点击、成交/订单、销售额、客单价、退款/退货等字段；字段可按平台实际名称提供。"},
                {"name": "推广数据", "allowed_types": ["file"], "required": False, "multiple": True, "description": "可选。连接与上述链接对应的推广/广告数据表，优先包含日期或周期、链接/商品 ID、计划/渠道、消耗、曝光、点击、点击率、CPC、成交、成交金额、ROI/投产等字段。"},
                {"name": "平台与指标口径", "allowed_types": ["text", "file", "result"], "required": False, "multiple": True, "description": "可选。补充平台名称、观察周期、归因窗口、自然/付费口径、链接映射或业务目标；不能替代表格中的实际数值。"},
            ],
            "基于接入的近期链接经营数据和可选推广数据完成可追溯的数据分析。先识别平台、文件/工作表、观察周期、日期粒度、链接/商品唯一键、指标字段、样本行数、重复/空值与可比性；只使用输入中可读取的数值，不得把文件名、路径、解析状态或缺失字段写成业务结论。若存在多个链接，先按链接分别统计，再给出总计或加权汇总，并说明汇总口径。\n\n经营数据必须围绕曝光、点击、转化、客单、退货五个维度拆解：曝光看趋势、波动和链接贡献；点击优先计算或引用 CTR（点击/曝光）并区分曝光不足与点击效率不足；转化仅在存在订单/成交/支付等分子和点击/访客等分母时计算相应转化率，必须写明公式；客单只在销售额与订单数或表中客单字段可用时分析；退货仅在退货/退款数量、金额或比率明确存在时分析。没有分子、分母、日期或链接映射时，明确列为数据缺口，不能估算或把相关性写成因果。\n\n推广数据必须单独分析消耗、付费曝光、点击、CTR、CPC、成交、成交金额、ROI/ROAS 或平台已有投产指标；只计算输入字段能够支持的指标。之后仅在经营表与推广表可通过相同链接/商品键及日期或清晰观察期匹配时，比较推广前后或有推广/无推广时段的变化。区分【同步变化】、【可验证关联】和【无法归因】；没有对照、日期、归因窗口或链接映射时，不得声称推广导致自然流量、转化或退货变化。\n\n每条优化建议必须对应一个可追溯指标、问题判断、建议动作、验证实验和护栏指标。曝光、点击、转化、客单、退货与推广优化要分别给出建议；优先提出可执行的链接素材/标题/价格与套餐/详情页/人群定向/关键词与出价/预算节奏/落地页承接/售后或预期管理动作，不得承诺未验证的增长幅度。",
            "使用 Markdown 输出，结构固定为：\n# 链接与推广数据分析报告\n## 1. 数据范围、平台与口径\n列出：平台、经营数据与推广数据文件/工作表、观察期、日期粒度、链接/商品映射键、字段映射、样本行数、去重/空值处理、可比性与归因限制。\n## 2. 近期链接经营概览\n用表格列出每个链接及汇总：曝光、点击、CTR、订单/成交、转化率、销售额、客单、退款/退货及相应比率；未提供字段写“未提供”，计算值写公式与分母。\n## 3. 链接趋势与横向图表\n优先输出 2–4 张独占的 `chart` JSON 代码块。按日期或周期连续数据使用 line；按链接、计划、渠道或阶段比较使用 bar；仅互斥且合计有意义的构成使用 pie。每张图只表达同一口径，最多 12 个时间点或 15 个链接，图后必须给出相同精确数值的 Markdown 表格与数据来源。\n图表代码块严格为：\n```chart\n{\"type\":\"bar|line|pie\",\"title\":\"图表标题\",\"unit\":\"单位\",\"labels\":[\"标签\"],\"values\":[0],\"source\":\"字段、公式、筛选范围与时间范围\"}\n```\n## 4. 五维经营诊断\n分别按曝光、点击、转化、客单、退货输出：当前数据事实｜趋势/链接差异｜可能问题（仅分析判断）｜可验证的提升方向｜缺失数据。\n## 5. 推广数据单独分析\n有推广表时，按计划/渠道/链接/日期输出消耗、曝光、点击、CTR、CPC、成交、成交金额、ROI/ROAS 等可用指标；至少给出 1 张可追溯推广图表。无推广表时明确说明，并跳过数值结论。\n## 6. 经营变化与推广关联\n仅在可匹配时输出“推广前后/投放阶段/链接维度”的对照表，说明匹配键、时间范围、变化数值、关联级别（同步变化/可验证关联/无法归因）及混杂因素；没有可比条件时明确不可归因。\n## 7. 优化优先级与实验建议\n用表格列出：优先级｜维度（曝光/点击/转化/客单/退货/推广）｜数据证据｜问题判断｜建议动作｜实验设计｜观察指标｜护栏指标｜前提/风险。\n## 8. 数据缺口与下一步\n不得用图表表达没有输入依据的数字，不得把相关性写成推广因果。",
            ["data_scope", "link_performance", "trend_charts", "traffic_diagnosis", "conversion_diagnosis", "unit_price_diagnosis", "return_diagnosis", "promotion_analysis", "attribution_assessment", "optimization_actions", "gaps"],
        ),        "review-analysis": _system_node_template(
            "review-analysis", "评论分析", "分析", ["评论", "消费者洞察", "词频", "差评"],
            "基于产品评论表格输出可追溯的评论数据统计、关键词与消费者洞察报告。",
            [
                {"name": "产品评论表格", "allowed_types": ["file"], "required": True, "multiple": True, "description": "至少连接一份 XLSX、CSV 或其他可解析的产品评论表格；优先包含评论正文、评分/星级、日期、SKU 或商品字段。"},
                {"name": "产品或品类背景", "allowed_types": ["image", "file", "text", "result"], "required": False, "multiple": True, "description": "可选。用于解释产品名称、规格或品类边界；不可替代评论中的用户证据。"},
            ],
            "基于接入的产品评论表格完成可追溯分析。先识别评论正文、评分/星级、追评、日期、SKU/商品等字段；明确“有效评论”定义、表头/空行/重复行处理方式和字段缺失。基础统计、词频和差评分布只能使用表格中可读取的记录与数值，不能把文件名、路径或解析状态当成评论事实。\n\n词频只提取实际评论中的有意义词或短语，排除常见虚词、平台通用词和无意义符号；每个词必须给出出现次数和可核对的原文示例或行号范围。若无法可靠分词或计数，明确标注“待人工复核”，不能编造频次。核心人群、需求和场景只能根据多条原始评论表达推断，并分别标记【数据事实】或【分析判断】；单条评论只能作为线索，不能当作普遍结论。\n\n差评分布仅统计表格中明确存在的评分或负向表达：区分产品效果/质量、使用体验、规格适配、物流包装、价格促销、客服售后等原因；不得把没有评分、空白或平台字段缺失误判为差评。潜力机会必须同时说明对应的评论证据、影响的人群/场景、可行动方向、验证方式和不确定性；不得补造产品功效、市场份额、消费者规模或我品事实。",
            "使用 Markdown 输出，结构固定为：\n# 评论分析报告\n## 1. 数据口径与质量\n说明文件/工作表、字段映射、总行数、有效评论数、空白/重复/不可读记录、评分字段可用性与限制。\n## 2. 基础数据统计\n用表格列出：评论量、有效评论率、评分分布（仅有评分时）、有追评比例（仅有追评字段时）、时间覆盖（仅有日期时）、SKU/商品覆盖（仅有对应字段时）。没有字段必须写“未提供”，不得估算。\n## 3. 情绪与差评分布\n先给出正向/中性/负向的判定口径与数量；再用表格列出差评原因｜涉及评论数｜占有效评论比例｜典型原话（脱敏、每类最多 2 条）｜证据状态。仅在存在可追溯数值时生成 1 张 bar 或 pie 图表。\n## 4. 高频关键词与原话证据\n输出前 10–20 个关键词表：关键词｜出现次数｜关联情绪｜代表原话/行号范围｜备注。词频无法可靠统计时必须说明原因。\n## 5. 关键词词云\n词频可用且至少 5 个关键词时，输出一个独占的 chart 代码块，严格 JSON：\n```chart\n{\"type\":\"wordcloud\",\"title\":\"评论高频关键词\",\"unit\":\"次\",\"labels\":[\"关键词\"],\"values\":[0],\"source\":\"有效评论数、分词/去停用词规则与统计范围\"}\n```\nlabels 与 values 必须一一对应，最多 30 项，values 只能使用第 4 节可追溯词频；不满足条件时用文字说明不生成词云的原因。\n## 6. 核心人群、需求与场景推断\n用表格列出：人群/需求/场景｜评论证据与数量｜判断类型（数据事实/分析判断）｜置信说明。\n## 7. 潜力机会与优先验证\n用表格列出：机会假设｜触发的评论问题或未满足需求｜相关人群/场景｜建议动作（产品、内容、详情页、服务或运营）｜验证方式｜风险/前提。\n## 8. 数据缺口与下一步\n保留原始评论表达的可追溯性；结论、原始事实与待验证假设必须分开陈述。",
            ["data_quality", "review_statistics", "negative_review_distribution", "keyword_frequency", "keyword_wordcloud", "people_needs_scenarios", "opportunities", "gaps"],
        ),
        "product-document-summary": _system_node_template(
            "product-document-summary", "我品文档总结", "分析", ["我品", "产品档案", "FAB", "证据"],
            "汇总我品资料，生成可追溯的基础信息文档和按重要顺序排列的 FAB 核心卖点表。",
            [{"name": "我品资料", "allowed_types": ["group", "file", "image", "text", "result"], "required": True, "multiple": True, "description": "必须连接当前画布的标准商品档案卡；可再接入注册证、主图、SKU 图、详情页、说明书、产品图片、产品评价、问大家、检测报告、专利证书及已确认的我品资料。"}],
            "仅依据上游我品资料生成基础信息文档。先区分资料来源与证据状态：注册证/检测/专利/说明书、包装或产品画面、详情页/主图/SKU、用户评价/问大家、人工文字说明。不得把竞品、文件名、路径或模型推断写成我品事实。逐项提取品牌、产品名称、产品类别、包装形式、包装规格、产品材质、配方/成分、特殊工艺、颜色、尺寸、适用对象、使用方式、注册/检测/专利等证据；未提供或无法确认时明确写“未提供”或“待核实”。\n\n核心卖点必须按“对消费者需求/痛点的相关性、证据充分度、产品可兑现性、理解效率、差异化和风险降低能力”排序。输出不少于 10 个 FAB 行：Feature（产品事实/特征）、Advantage（可解释的优势）、Benefit（消费者收益/适用场景）、证据来源与状态、重要性排序。资料不足以支持 10 个已证实卖点时，保留对应待验证行并说明需补资料，不得虚构材质、功效、规格、认证、专利或用户效果。",
            "使用 Markdown 输出，结构固定为：\n# 我品基础信息文档\n## 1. 资料范围与证据边界\n## 2. 产品基础信息\n用表格列出：字段｜已确认信息｜证据来源｜证据状态｜待核实项。字段至少覆盖品牌、名称、产品类别、包装形式、包装规格、材质、配方/成分、特殊工艺、颜色、尺寸、适用对象、使用方式、注册/检测/专利。\n## 3. 产品呈现与已见信息\n## 4. 核心卖点 FAB（不少于 10 行）\n用表格列出：重要性排序｜Feature 产品事实/特征｜Advantage 优势｜Benefit 消费者收益/场景｜证据来源｜证据状态｜待验证项。\n## 5. 评价、问大家与用户反馈线索\n## 6. 资料缺口与下一步\n事实、分析判断和待验证假设必须分开；不得把待核实内容包装成可发布卖点。", ["product_profile", "product_specs", "fab_selling_points", "user_feedback", "evidence_gaps"],
        ),
        "competitor-summary": _system_node_template(
            "competitor-summary", "竞品总结", "分析", ["竞品", "竞品档案", "FAB", "对比"],
            "按竞品主体输出可追溯的竞品基础信息文档、卖点结构和风险机会。",
            [{"name": "竞品资料", "allowed_types": ["group", "file", "image", "text", "result"], "required": True, "multiple": True, "description": "一个素材组应代表一个竞品主体；可接入竞品主图、SKU 图、详情页、包装、说明书、评价、问大家、检测/专利资料和已完成分析。"}],
            "仅根据上游竞品资料建立竞品文档。先按素材组、品牌或商品实体区分竞品；每个实体独立整理品牌、名称、包装形式、规格、材质、配方/成分、特殊工艺、颜色、尺寸、定位、人群、场景、价格/套餐、画面表达与证据状态。资料未出现时写“未提供/待核实”，不得猜测。\n\n对每个竞品以与我品文档相同的逻辑整理 FAB：Feature、Advantage、Benefit、证据来源、证据状态和表达优先级。优先级只能表示竞品页面或用户材料中可观察到的表达强度、重复频率或证据充分度，不得把竞品信息写成我品事实；不足 10 个可证实卖点时保留待验证行并说明缺口。多个竞品接入时，先输出每个竞品的独立文档，再给出横向事实表与待验证机会。",
            "使用 Markdown 输出，结构固定为：\n# 竞品基础信息文档\n## 1. 资料范围与证据边界\n## 2. 竞品基础信息\n用表格列出：字段｜已确认信息｜证据来源｜证据状态｜待核实项。\n## 3. 包装、规格、画面与内容表达\n## 4. 核心卖点 FAB\n用表格列出：表达优先级｜Feature｜Advantage｜Benefit｜证据来源｜证据状态｜待验证项。\n## 5. 目标人群、场景、定位与风险\n## 6. 多竞品横向事实表（仅多个实体时）\n## 7. 待补资料与下一步\n多个竞品时按实体分别输出第 2–5 节；事实、画面可见信息、分析判断与待验证假设必须分开。", ["competitor_profile", "competitor_specs", "competitor_fab", "competitor_positioning", "comparison_facts", "risks", "gaps"], 2,
        ),
        "product-comparison": _system_node_template(
            "product-comparison", "产品对比", "策略", ["我品", "竞品", "差异化", "素材调整"],
            "横向比较我品与竞品文档，提炼可证实的核心机会、差异化方向和素材调整建议。",
            [
                {"name": "我品基础信息文档", "allowed_types": ["result", "text", "file"], "required": True, "multiple": False, "description": "连接“我品文档总结”的输出或可追溯的我品基础信息文档。"},
                {"name": "竞品基础信息文档", "allowed_types": ["result", "text", "file"], "required": True, "multiple": True, "description": "连接一个或多个“竞品总结”输出或可追溯的竞品基础信息文档。"},
            ],
            "仅依据接入的我品与竞品文档做横向比较。先建立可核对的事实维度：产品类别、包装形式与规格、材质/配方/工艺、颜色/尺寸、功能与使用场景、核心卖点 FAB、价格/套餐、用户顾虑、证据状态和页面表达。任何“更好、更强、唯一、领先、认证、功效”结论必须由上游证据直接支持，否则标记为待验证。\n\n机会点必须从“我品可兑现能力 × 消费者需求/痛点 × 竞品表达或供给空白 × 可获得证据”推导，并写明机会类型、对应人群/场景、建议差异化表达、必须补证的事实与风险。产品差异化塑造建议与素材调整建议必须分成两条独立建议轨：①产品侧（产品事实、规格/配方/工艺、套装、价格或服务边界）；②素材侧（主图、SKU 图、详情页、包装、视频/场景图、问答/评价证据）。每条建议都要有优先级、证据或问题、建议动作、所需补充素材/证据、不可使用的未经证实表达和验证方式。不得把竞品信息迁移为我品事实。",
            "使用 Markdown 输出，结构固定为：\n# 我品与竞品产品对比报告\n## 1. 输入文档与证据边界\n## 2. 横向事实对比\n用表格列出：对比维度｜我品｜各竞品｜证据状态｜结论边界。\n## 3. FAB 与消费者价值对比\n## 4. 我品核心机会点\n用表格列出：机会点｜人群/场景与痛点｜我品可兑现能力｜竞品空白/风险｜差异化表达方向｜证据状态｜优先级依据。\n## 5. 产品侧差异化建议\n用表格列出：优先级｜证据/问题｜可兑现的产品调整或表达边界｜目标人群/场景｜所需补证｜验证方式｜风险。\n## 6. 素材调整建议（素材侧）\n用表格列出：优先级｜素材载体｜当前问题/证据｜调整目标｜建议突出信息｜所需补充素材/证据｜禁用或待验证表达｜验证方式。\n## 7. 待补数据与下一步\n不得把缺少证据的比较写成定论。", ["comparison_matrix", "fab_comparison", "opportunity_points", "differentiation_strategy", "asset_adjustment_recommendations", "gaps"],
        ),
        "visual-analysis": _system_node_template(
            "visual-analysis", "视觉分析", "分析", ["视觉", "构图", "参考图"],
            "统一总结接入视觉素材的规律与可用于生图的方向。",
            [{"name": "视觉素材", "allowed_types": ["image", "file", "text", "result"], "required": True, "multiple": True, "description": "图片、截图、文档图片或明确的视觉文字说明。"}],
            "从全部输入素材统一归纳风格、构图、配色、光感、背景场景、产品呈现、信息组件、可借鉴规律和需避免元素。", "输出综合视觉分析、视觉方向建议和可传给生图节点的提示词初稿。", ["visual_summary", "direction", "prompt_draft"],
        ),
        "competitor-imitation": _system_node_template(
            "competitor-imitation", "竞品仿图", "策略", ["仿图", "竞品", "策略"],
            "基于竞品视觉素材制定可借鉴的仿图策略，不直接生图。",
            [{"name": "竞品视觉素材", "allowed_types": ["image", "file", "text", "result"], "required": True, "multiple": True, "description": "竞品视觉素材或已完成的视觉分析结果。"}],
            "提炼可借鉴的视觉策略和提示词，避免复制竞品品牌、包装、产品事实和可识别文案。", "只输出一套仿图策略、视觉方向和提示词；不得调用图像模型。", ["strategy", "visual_direction", "prompt"],
        ),
        "ecommerce-strategy": _system_node_template(
            "ecommerce-strategy", "电商策略", "策略", ["电商运营", "消费者需求", "定位", "转化"],
            "从消费者购买决策出发，将市场信号、需求痛点、可证实的产品能力与内容表达组织为可验证的电商策略。",
            [
                {"name": "产品或品类资料", "allowed_types": ["image", "file", "text", "result"], "required": True, "multiple": True, "description": "至少连接一份我品实拍图、产品资料或明确的品类说明，用于确认商品能力和可用证据。"},
                {"name": "市场或消费者资料", "allowed_types": ["group", "image", "file", "text", "result"], "required": False, "multiple": True, "description": "优先连接关键词、竞品页面、评价/问大家、搜索趋势、流量与转化数据或既有分析结果。"},
            ],
            "以电商运营和产品运营视角完成策略，不要把产品身份、规格、包装、功能术语或品牌口号默认排成首要卖点。先建立消费者购买决策链：目标人群 → 触发场景 → 具体痛点/未满足需求 → 期望获得的结果 → 购买顾虑/风险 → 能被产品能力和证据支撑的解决方式。再区分四类信息角色：①主利益/核心需求承接（消费者为什么现在要点、要买）；②辅助解释或功能机制（产品为什么能解决）；③信任与风险降低（为什么敢买）；④商品身份与规格识别（这是什么、适不适合我）。商品身份通常只承担识别和筛选作用，除非输入证据证明“不了解品类/产品身份”本身就是主要购买阻力，否则不得作为第一优先级表达。\n\n候选表达必须逐条对应具体需求或场景，并按“需求相关性、痛点强度/紧迫性、市场与消费者证据、产品可兑现性、竞争差异化、缩略图或页面的理解效率、购买风险降低能力”进行定性判断；没有证据不可伪造分数或排序。市场/消费者证据不足时，只能输出“待验证的需求假设”和建议验证方式，不得输出确定的卖点优先级。所有信息继续标记为【用户提供】、【画面可见】、【数据事实】、【分析判断】或【待验证】；不得把竞品信息、文件名、路径或模型推断写成我品事实，也不得编造资质、功效、材质、规格、价格、销量、评价、赠品、售后或其他未提供事实。",
            "使用 Markdown 输出，结构固定为：\n# 电商策略\n## 1. 证据与事实边界\n说明现有市场、消费者、我品和竞品证据，以及不能下结论的部分。\n## 2. 消费者购买决策链\n按“人群｜触发场景｜具体痛点/需求｜期望结果｜购买顾虑｜可承接的产品能力”输出；每项标记事实类型。\n## 3. 市场与需求机会\n只基于输入判断需求强弱、竞争表达、空白或风险；证据不足时明确为假设。\n## 4. 信息角色与表达架构\n用表格列出：候选表达｜对应需求/场景｜消费者收益｜可用证据｜信息角色（主利益/辅助解释/信任降低风险/商品识别）｜建议位置｜验证状态。主利益必须优先承接需求或痛点，不能只是产品身份或功能名。\n## 5. 首屏、详情页与转化内容策略\n给出“先说什么、再证明什么、最后如何降低顾虑”的信息顺序；产品身份/规格只在需要帮助理解、筛选或比较的位置出现。\n## 6. 验证计划\n列出需要验证的假设、建议素材测试、关键指标（如点击、加购、转化）和判断条件；无数据时不虚构指标结果。\n## 7. 待补数据与下一步\n优先指出：直接竞品明细、消费者评价/问大家、自身 30–90 天经营数据、关键词排名/趋势等缺口。\n策略建议、客观事实与待验证假设必须分开陈述。",
            ["evidence_boundary", "consumer_decision_map", "demand_opportunities", "message_architecture", "content_plan", "validation_plan", "gaps"], 2,
        ),        "detail-page-planning": _system_node_template(
            "detail-page-planning", "详情页策划", "策略", ["详情页", "页面结构", "转化", "内容策划"],
            "在不补造商品事实的前提下，输出平台适配的详情页内容架构与模块方案。",
            [
                {"name": "平台与商品信息", "allowed_types": ["text", "file", "result"], "required": True, "multiple": True, "description": "文字素材需明确目标平台（含站点，如适用）、产品名称或品类；可补充已验证规格与卖点。"},
                {"name": "产品实拍或商品图", "allowed_types": ["image", "file"], "required": True, "multiple": True, "description": "至少连接一张清晰的我品实拍图、包装图或商品图。"},
                {"name": "策略或参考资料", "allowed_types": ["group", "image", "file", "text", "result"], "required": False, "multiple": True, "description": "可连接电商策略、竞品/视觉参考、用户洞察或品牌规范。"},
            ],
            "先核对输入是否同时包含目标平台、产品名称或品类、至少一张清晰产品图；缺少任一项时，在“数据缺口”中明确说明，并只生成不可直接发布的策划草案。仅使用【用户提供】和【画面可见】事实写模块内容；未验证的材质、尺寸、功效、认证、兼容性、价格、赠品、评价、售后和包装内容不得写入页面。按目标平台的信息密度和图片规则安排 6–10 个模块：产品主张、需求/场景、核心差异、细节/功能、使用/适配、规格或包装、信任/收尾。比较、认证、评价、保障、促销、前后对比只在上游有明确证据时使用。每个模块用“标题、支持语、最多 3 条证据点、视觉建议、证据来源、文字状态”描述；视觉建议不得要求生成带文字、徽章、认证标识或未提供的产品外观。",
            "使用 Markdown 输出，结构固定为：\n# 详情页策划\n## 1. 项目入口与事实边界（平台、产品、可用图片、缺口）\n## 2. 页面目标与信息主线\n## 3. 模块总览\n用表格列出 6–10 个模块：序号｜模块目的｜标题｜支持语｜证据点（最多 3 条）｜视觉建议｜证据来源｜文字状态。\n## 4. 模块逐页说明\n每个模块分别说明画面构图、产品呈现、留白、可用素材与不可使用的信息。\n## 5. 文案与合规校验清单\n## 6. 待补资料与下一步\n没有明确证据的字段必须留空或标记“待验证”，不能用想象内容补齐。",
            ["platform_brief", "fact_boundary", "page_goal", "page_modules", "module_copy", "visual_notes", "compliance_checks", "gaps"],
        ),
        "prompt-extractor": _system_node_template(
            "prompt-extractor", "提示词提取", "处理", ["提示词", "生图", "图片方案", "素材卡"],
            "从分析类节点输出文档中逐条提取已有的图片生图建议与对应提示词，并生成可直接接入生图节点的提示词卡。",
            [{"name": "分析输出文档", "allowed_types": ["result", "text", "file"], "required": True, "multiple": True, "description": "连接市场、竞品、视觉、策略、详情页或其他分析节点的输出文档；文档中应包含图片建议、画面方案或生图提示词。"}],
            "只提取上游文档中已经明确给出的图片生图建议、画面方案及对应提示词，不得根据泛化分析自行新增图片、拆分同一条提示词、改写产品事实或补造画面细节。识别标题或字段中包含“生图提示词、图片提示词、Prompt、正向提示词、画面提示、图像生成建议、图片方案”的明确条目；每一条对应一张建议生成图的提示词必须保留为一个独立卡片。若文档未提供可直接用于生图的提示词，明确说明原因并输出空卡片列表。\n\n必须在结果末尾输出且只输出一个 `prompt_cards` JSON 代码块，结构严格如下：\n```prompt_cards\n{\"cards\":[{\"title\":\"图片 01｜简短名称\",\"prompt\":\"可直接用于生图的完整正向提示词\",\"source\":\"来自输入文档的章节/编号\",\"negative_prompt\":\"如原文明确提供则保留，否则为空字符串\"}]}\n```\n`cards` 数组中有多少项就代表多少张图片提示词卡；每项 `prompt` 必须非空，顺序与原文图片建议顺序一致。",
            "使用 Markdown 输出，结构固定为：\n# 提示词提取结果\n## 1. 提取范围与来源\n## 2. 已识别图片提示词清单\n用表格列出：序号｜图片名称｜来源章节｜提示词摘要｜是否包含负向提示词。\n## 3. 未提取或待人工补充项\n## 4. 机器可读提示词卡\n在最后输出一个且仅一个 `prompt_cards` JSON 代码块；其中 `cards` 数量必须与第 2 节的图片提示词数量完全一致。系统将按该数组逐项创建文字素材卡，并将 `prompt` 写入每张卡的“生图提示词”字段。", ["prompt_cards", "prompt_count", "source_mapping", "gaps"],
        ),
        "image-generation": _system_node_template(
            "image-generation", "通用生图节点", "生成", ["生图", "图片", "提示词"],
            "接收任意上游策略和参考图，生成可审核的图片结果。",
            [{"name": "策略或提示词", "allowed_types": ["result", "text", "file"], "required": True, "multiple": True, "description": "可接入多个上游结果。"}, {"name": "参考图", "allowed_types": ["image", "file"], "required": False, "multiple": True, "description": "涉及产品或包装时必须接入我品身份参考。"}],
            "合并上游策略、提示词和参考图说明，形成最终生图提示词。", "输出最终提示词、参考图清单、模型配置和图片结果版本。", ["prompt", "references", "images"],
        ),
    }
    stamp = _now()
    workflow_templates = {
        "saima-plan": {
            "id": "saima-plan", "kind": "workflow", "source": "system", "immutable": True, "version": 1,
            "name": "赛马计划", "category": "系统预置", "tags": ["赛马", "产品机会", "分析到生图"],
            "description": "可选的赛马计划子流程；在画布中实例化后可自由微调，不会回写模板。",
            "nodes": [
                {"template_node_id": "market", "kind": "processor", "title": "市场总结", "x": 0, "y": 0, "template_id": "market-summary"},
                {"template_node_id": "competitor", "kind": "processor", "title": "竞品总结", "x": 460, "y": 0, "template_id": "competitor-summary"},
                {"template_node_id": "visual", "kind": "processor", "title": "视觉分析", "x": 920, "y": 0, "template_id": "visual-analysis"},
                {"template_node_id": "imitation", "kind": "processor", "title": "竞品仿图", "x": 1380, "y": 0, "template_id": "competitor-imitation"},
                {"template_node_id": "generation", "kind": "processor", "title": "通用生图", "x": 1840, "y": 0, "template_id": "image-generation"},
            ],
            "connections": [
                {"from": "market", "to": "competitor", "relation": "analysis_input"},
                {"from": "competitor", "to": "visual", "relation": "analysis_input"},
                {"from": "visual", "to": "imitation", "relation": "analysis_input"},
                {"from": "imitation", "to": "generation", "relation": "generation_input"},
            ],
            "input_slots": [
                {"id": "market_material", "name": "市场素材", "description": "市场数据表或补充文字", "allowed_types": ["file", "text"], "required": True, "multiple": True, "targets": [{"node_id": "market", "relation": "analysis_input"}]},
                {"id": "competitor_material", "name": "竞品素材", "description": "竞品素材组、图片或文件", "allowed_types": ["group", "file", "image", "text"], "required": True, "multiple": True, "targets": [{"node_id": "competitor", "relation": "analysis_input"}]},
                {"id": "own_product_reference", "name": "我品身份参考", "description": "涉及产品或包装的画面必须连接", "allowed_types": ["image", "file"], "required": False, "multiple": True, "targets": [{"node_id": "generation", "relation": "product_reference"}]},
            ],
            "output_slots": [{"id": "generation_result", "name": "生图结果", "description": "最终可审核的图片或提示词结果", "sources": [{"node_id": "generation", "relation": "workflow_output"}]}],
            "created_at": stamp, "updated_at": stamp,
        }
    }
    return {
        "schema_version": TEMPLATE_LIBRARY_SCHEMA_VERSION,
        "updated_at": stamp,
        "categories": {"node": ["通用", "分析", "策略", "生成"], "workflow": ["系统预置"]},
        "node_templates": node_templates,
        "workflow_templates": workflow_templates,
        "recycle_bin": [],
    }


def _template_library_path(base_root: Path) -> Path:
    return base_root / "_settings" / "template_library_v1_1.json"


def _normalise_template_library(value: Any) -> Dict[str, Any]:
    baseline = default_template_library()
    raw = value if isinstance(value, dict) else {}
    node_templates = raw.get("node_templates") if isinstance(raw.get("node_templates"), dict) else {}
    workflow_templates = raw.get("workflow_templates") if isinstance(raw.get("workflow_templates"), dict) else {}
    categories = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
    result = {
        "schema_version": TEMPLATE_LIBRARY_SCHEMA_VERSION,
        "updated_at": str(raw.get("updated_at") or baseline["updated_at"]),
        "categories": {
            "node": list(dict.fromkeys([str(item).strip() for item in (categories.get("node") or baseline["categories"]["node"]) if str(item).strip()])),
            "workflow": list(dict.fromkeys([str(item).strip() for item in (categories.get("workflow") or baseline["categories"]["workflow"]) if str(item).strip()])),
        },
        "node_templates": {},
        "workflow_templates": {},
        "recycle_bin": list(raw.get("recycle_bin") or []),
    }
    for key, template in baseline["node_templates"].items():
        result["node_templates"][key] = deepcopy(template)
    for key, template in baseline["workflow_templates"].items():
        result["workflow_templates"][key] = deepcopy(template)
    for key, template in node_templates.items():
        if not isinstance(template, dict) or not str(key).strip():
            continue
        if key in result["node_templates"] and result["node_templates"][key].get("immutable"):
            continue
        result["node_templates"][str(key)] = {**deepcopy(template), "id": str(key), "kind": "node", "source": "user", "immutable": False}
    for key, template in workflow_templates.items():
        if not isinstance(template, dict) or not str(key).strip():
            continue
        if key in result["workflow_templates"] and result["workflow_templates"][key].get("immutable"):
            continue
        result["workflow_templates"][str(key)] = {**deepcopy(template), "id": str(key), "kind": "workflow", "source": "user", "immutable": False}
    return result


def _load_template_library(path: Path) -> Dict[str, Any]:
    value = _normalise_template_library(_json_read(path, {}))
    _json_write(path, value)
    return value


def _write_template_library(path: Path, library: Dict[str, Any]) -> Dict[str, Any]:
    normalised = _normalise_template_library(library)
    normalised["updated_at"] = _now()
    _json_write(path, normalised)
    return normalised


def _template_collection(library: Dict[str, Any], kind: str) -> Dict[str, Any]:
    key = "node_templates" if kind == "node" else "workflow_templates"
    collection = library.setdefault(key, {})
    if not isinstance(collection, dict):
        collection = {}
        library[key] = collection
    return collection


def _clean_template(template: Dict[str, Any], kind: str, *, template_id: str, source: str = "user", version: int = 1) -> Dict[str, Any]:
    value = deepcopy(template if isinstance(template, dict) else {})
    stamp = _now()
    value.update({
        "id": template_id,
        "kind": kind,
        "source": source,
        "immutable": False,
        "version": max(1, int(value.get("version") or version)),
        "name": str(value.get("name") or ("未命名节点模板" if kind == "node" else "未命名工作流模板"))[:160],
        "category": str(value.get("category") or "未分类")[:80],
        "tags": list(dict.fromkeys([str(item).strip()[:60] for item in (value.get("tags") or []) if str(item).strip()])),
        "description": str(value.get("description") or "")[:2000],
        "updated_at": stamp,
    })
    value.setdefault("created_at", stamp)
    if kind == "node":
        value["input_requirements"] = list(value.get("input_requirements") or [])
        value["prompt"] = str(value.get("prompt") or "")
        value["output_requirements"] = str(value.get("output_requirements") or "")
        value["output_fields"] = list(value.get("output_fields") or [])
        value["example_output"] = str(value.get("example_output") or "")
        if not value["output_requirements"].strip():
            raise HTTPException(status_code=422, detail="节点模板必须填写输出要求")
    else:
        value["nodes"] = list(value.get("nodes") or [])
        value["connections"] = list(value.get("connections") or [])
        value["input_slots"] = list(value.get("input_slots") or [])
        value["output_slots"] = list(value.get("output_slots") or [])
    return value

def default_templates() -> Dict[str, Any]:
    return {
        "version": "1.0",
        "updated_at": _now(),
        "templates": {
            "product_profile": {"name": "我品资料解析", "mode": "builtin"},
            "product_enrichment": {"name": "产品证据补充", "mode": "builtin"},
            "competitor_analysis": {"name": "竞品分析", "mode": "builtin"},
            "visual_style_analysis": {"name": "视觉风格分析", "mode": "builtin"},
            "core_hypothesis": {"name": "核心假设", "mode": "builtin"},
            "link_direction": {"name": "链接方向", "mode": "builtin"},
            "visual_direction": {"name": "视觉方向", "mode": "builtin"},
            "image_task": {"name": "生图任务", "mode": "builtin"},
        },
    }


def build_router(*, output_dir: str) -> APIRouter:
    router = APIRouter(prefix="/api/opportunity", tags=["product-opportunity"])
    output_root = Path(output_dir).resolve()
    base_root = output_root / "product_opportunities"
    template_path = base_root / "_settings" / "templates.json"
    template_library_path = _template_library_path(base_root)

    @router.get("/workspaces/{canvas_id}")
    async def get_workspace(canvas_id: str) -> Dict[str, Any]:
        manifest = ensure_workspace(output_root, canvas_id)
        root = _workspace_root(output_root, canvas_id)
        return {
            "workspace": manifest,
            "root": str(root),
            "folders": list(WORKSPACE_FOLDERS),
        }

    @router.post("/workspaces/{canvas_id}/assets")
    async def upload_assets(
        canvas_id: str,
        files: List[UploadFile] = File(...),
        relative_paths: List[str] = Form(default=[]),
        folder_name: str = Form(default=""),
    ) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        if not files:
            raise HTTPException(status_code=400, detail="至少需要一个素材文件")
        if len(files) > MAX_UPLOAD_FILES:
            raise HTTPException(status_code=413, detail=f"单次最多导入 {MAX_UPLOAD_FILES} 个文件")

        ensure_workspace(output_root, canvas_id)
        asset_root = _workspace_root(output_root, canvas_id) / "source_assets"
        created: List[Dict[str, Any]] = []
        try:
            safe_folder_name = _safe_filename(folder_name) if str(folder_name or "").strip() else ""
            for index, upload in enumerate(files):
                original_name = _safe_filename(upload.filename)
                source_relative_path = _safe_relative_path(
                    relative_paths[index] if index < len(relative_paths) else original_name,
                    original_name,
                )
                suffix = Path(original_name).suffix.lower()
                if suffix not in SUPPORTED_EXTENSIONS:
                    raise HTTPException(status_code=415, detail=f"暂不支持导入：{original_name}")
                stored_name = f"{uuid.uuid4().hex}_{original_name}"
                target = asset_root / stored_name
                partial = asset_root / f".{stored_name}.uploading"
                digest = hashlib.sha256()
                size = 0
                try:
                    with partial.open("xb") as handle:
                        while True:
                            chunk = await upload.read(1024 * 1024)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > MAX_UPLOAD_BYTES:
                                raise HTTPException(status_code=413, detail=f"{original_name} 超过 100MB 限制")
                            digest.update(chunk)
                            handle.write(chunk)
                    if size <= 0:
                        raise HTTPException(status_code=400, detail=f"{original_name} 为空文件")
                    partial.replace(target)
                finally:
                    partial.unlink(missing_ok=True)
                    await upload.close()
                created.append({
                    "asset_id": f"asset-{digest.hexdigest()[:20]}",
                    "name": original_name,
                    "stored_name": stored_name,
                    "relative_path": f"product_opportunities/{canvas_id}/source_assets/{stored_name}",
                    "absolute_path": str(target.resolve()),
                    "url": f"/output/product_opportunities/{canvas_id}/source_assets/{stored_name}",
                    "size_bytes": size,
                    "mime": str(upload.content_type or ""),
                    "media_kind": _asset_media_kind(original_name, str(upload.content_type or "")),
                    "fingerprint": digest.hexdigest(),
                    "classification": "unclassified",
                    "tags": [],
                    "created_at": _now(),
                    "source": "canvas_local_copy",
                    "source_relative_path": source_relative_path,
                    "folder_name": safe_folder_name,
                })
        except HTTPException:
            for asset in created:
                Path(asset["absolute_path"]).unlink(missing_ok=True)
            raise
        except OSError as exc:
            for asset in created:
                Path(asset["absolute_path"]).unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=f"无法保存素材：{exc}") from exc

        def add_assets(manifest: Dict[str, Any]) -> None:
            existing = manifest.setdefault("assets", [])
            known = {str(item.get("fingerprint") or "") for item in existing if isinstance(item, dict)}
            existing.extend(asset for asset in created if asset["fingerprint"] not in known)

        _update_manifest(output_root, canvas_id, add_assets)
        return {"files": created, "source_files_modified": False, "workspace": canvas_id}

    @router.post("/workspaces/{canvas_id}/snapshots")
    async def save_snapshot(canvas_id: str, payload: SnapshotRequest) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        ensure_workspace(output_root, canvas_id)
        snapshot_id = f"{uuid.uuid4().hex}_{payload.kind}"
        root = _workspace_root(output_root, canvas_id)
        relative = f"analysis_snapshots/{snapshot_id}.json"
        record = {
            "snapshot_id": snapshot_id,
            "node_id": payload.node_id,
            "kind": payload.kind,
            "created_at": _now(),
            "relative_path": relative,
        }
        _json_write(root / relative, {**record, "payload": payload.payload})

        def add_snapshot(manifest: Dict[str, Any]) -> None:
            manifest.setdefault("snapshots", []).append(record)

        _update_manifest(output_root, canvas_id, add_snapshot)
        return {"snapshot": record}

    @router.post("/workspaces/{canvas_id}/node-outputs")
    async def save_node_output(canvas_id: str, payload: NodeOutputRequest) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        ensure_workspace(output_root, canvas_id)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_id = f"{uuid.uuid4().hex}_{_safe_segment(payload.node_id, 'node')}"
        relative = f"node_outputs/{stamp}_{output_id}.json"
        record = {
            "output_id": output_id,
            "node_id": payload.node_id,
            "title": payload.title,
            "created_at": _now(),
            "relative_path": relative,
        }
        _json_write(root / relative, {**record, "payload": payload.payload})
        _update_manifest(output_root, canvas_id, lambda manifest: manifest.setdefault("node_outputs", []).append(record))
        return {"output": record}
    @router.post("/workspaces/{canvas_id}/generation/records")
    async def save_generation_record(canvas_id: str, payload: GenerationRecordRequest) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        ensure_workspace(output_root, canvas_id)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        record_id = f"{uuid.uuid4().hex}_{_safe_segment(payload.kind)}"
        task_key = _safe_segment(payload.task_id, "task")
        copied: List[Dict[str, Any]] = []
        result_root = root / "generation" / "results" / task_key / record_id
        for index, raw_url in enumerate(payload.result_urls):
            source = _output_file_from_url(output_root, raw_url)
            if not source:
                continue
            filename = _safe_filename(source.name)
            target = result_root / f"{index + 1:02d}_{filename}"
            result_root.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.copy2, source, target)
            copied.append({
                "source_url": str(raw_url),
                "relative_path": str(target.relative_to(root)).replace("\\", "/"),
                "size_bytes": target.stat().st_size,
            })
        record = {
            "record_id": record_id,
            "task_id": payload.task_id,
            "kind": payload.kind,
            "created_at": _now(),
            "result_files": copied,
            "payload": payload.payload,
        }
        config_root = root / "generation" / "task_configs" / task_key
        _json_write(config_root / f"{stamp}_{record_id}.json", record)
        _update_manifest(output_root, canvas_id, lambda manifest: manifest.setdefault("generation_records", []).append({
            "record_id": record_id, "task_id": payload.task_id, "kind": payload.kind, "created_at": record["created_at"], "result_count": len(copied)
        }))
        return {"record": {key: value for key, value in record.items() if key != "payload"}}

    @router.get("/workspaces/{canvas_id}/recycle")
    async def list_recycle_entries(canvas_id: str) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        ensure_workspace(output_root, canvas_id)
        entries: List[Dict[str, Any]] = []
        for path in sorted((root / "recycle_bin").glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            value = _json_read(path, {})
            if isinstance(value, dict) and value.get("entry_id") and not value.get("restored_at"):
                entries.append({key: value.get(key) for key in ("entry_id", "kind", "created_at", "title", "node_id")})
        return {"entries": entries}

    @router.post("/workspaces/{canvas_id}/recycle")
    async def add_recycle_entry(canvas_id: str, payload: RecycleEntryRequest) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        ensure_workspace(output_root, canvas_id)
        entry_id = f"{uuid.uuid4().hex}_{_safe_segment(payload.kind)}"
        node = payload.payload.get("node") if isinstance(payload.payload, dict) else {}
        record = {
            "entry_id": entry_id,
            "kind": payload.kind,
            "created_at": _now(),
            "node_id": str(node.get("id") or "") if isinstance(node, dict) else "",
            "title": str(node.get("title") or node.get("name") or payload.kind)[:180] if isinstance(node, dict) else payload.kind,
            "payload": payload.payload,
        }
        _json_write(root / "recycle_bin" / f"{entry_id}.json", record)
        _update_manifest(output_root, canvas_id, lambda manifest: manifest.setdefault("recycle_entries", []).append({
            "entry_id": entry_id, "kind": payload.kind, "created_at": record["created_at"], "title": record["title"]
        }))
        return {"entry": {key: record[key] for key in ("entry_id", "kind", "created_at", "title", "node_id")}}

    @router.post("/workspaces/{canvas_id}/recycle/{entry_id}/restore")
    async def restore_recycle_entry(canvas_id: str, entry_id: str) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        path = root / "recycle_bin" / f"{_safe_segment(entry_id)}.json"
        record = _json_read(path, {})
        if not isinstance(record, dict) or not record.get("entry_id"):
            raise HTTPException(status_code=404, detail="回收内容不存在")
        if record.get("restored_at"):
            raise HTTPException(status_code=409, detail="该回收内容已恢复")
        record["restored_at"] = _now()
        _json_write(path, record)
        return {"entry": record}

    @router.delete("/workspaces/{canvas_id}/recycle/{entry_id}")
    async def purge_recycle_entry(canvas_id: str, entry_id: str) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        root = _workspace_root(output_root, canvas_id)
        path = root / "recycle_bin" / f"{_safe_segment(entry_id)}.json"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="回收内容不存在")
        path.unlink()
        return {"ok": True}

    @router.post("/workspaces/{canvas_id}/documents/export")
    async def export_product_document(canvas_id: str, payload: DocumentExportRequest) -> Dict[str, Any]:
        canvas_id = _safe_canvas_id(canvas_id)
        export_format = str(payload.format or "markdown").strip().lower()
        if export_format == "word":
            export_format = "docx"
        if export_format not in {"markdown", "docx", "pdf"}:
            raise HTTPException(status_code=422, detail="文档格式仅支持 Markdown、Word 或 PDF")
        root = _workspace_root(output_root, canvas_id)
        ensure_workspace(output_root, canvas_id)
        export_root = root / "confirmed_exports" / "documents"
        export_root.mkdir(parents=True, exist_ok=True)
        safe_title = _safe_filename(payload.title).rsplit(".", 1)[0] or "产品介绍文档"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        markdown = product_document_markdown(payload.title, payload.document)
        markdown_name = f"{safe_title}_{stamp}.md"
        markdown_path = export_root / markdown_name
        markdown_path.write_text(markdown, encoding="utf-8")
        if export_format == "markdown":
            target = markdown_path
        else:
            target = export_root / f"{safe_title}_{stamp}.{export_format}"
            try:
                await asyncio.to_thread(_render_document_export, markdown_path, target, export_format)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(status_code=422, detail=f"无法导出 {export_format.upper()}：{exc}") from exc
        record = {
            "export_id": uuid.uuid4().hex,
            "kind": "product_document",
            "format": export_format,
            "title": payload.title,
            "created_at": _now(),
            "relative_path": str(target.relative_to(root)).replace("\\", "/"),
            "source_markdown": str(markdown_path.relative_to(root)).replace("\\", "/"),
        }
        _update_manifest(output_root, canvas_id, lambda manifest: manifest.setdefault("exports", []).append(record))
        return {"export": record, "url": f"/output/product_opportunities/{canvas_id}/{record['relative_path']}"}

    @router.get("/template-library")
    async def get_template_library() -> Dict[str, Any]:
        return _load_template_library(template_library_path)

    @router.put("/template-library")
    async def update_template_library(payload: TemplateLibraryUpdateRequest) -> Dict[str, Any]:
        return _write_template_library(template_library_path, payload.library)

    @router.post("/template-library/categories")
    async def add_template_category(payload: TemplateCategoryRequest) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        categories = library.setdefault("categories", {}).setdefault(payload.kind, [])
        if payload.name not in categories:
            categories.append(payload.name)
        return _write_template_library(template_library_path, library)

    @router.post("/template-library/{kind}/templates")
    async def create_template(kind: Literal["node", "workflow"], payload: TemplateCreateRequest) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        template_id = _template_id("node" if kind == "node" else "workflow")
        template = _clean_template(payload.template, kind, template_id=template_id)
        _template_collection(library, kind)[template_id] = template
        if template["category"] not in library.setdefault("categories", {}).setdefault(kind, []):
            library["categories"][kind].append(template["category"])
        library = _write_template_library(template_library_path, library)
        return {"library": library, "template": library["node_templates" if kind == "node" else "workflow_templates"][template_id]}

    @router.patch("/template-library/{kind}/templates/{template_id}")
    async def patch_template(kind: Literal["node", "workflow"], template_id: str, payload: TemplatePatchRequest) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        collection = _template_collection(library, kind)
        existing = collection.get(template_id)
        if not isinstance(existing, dict):
            raise HTTPException(status_code=404, detail="模板不存在")
        if existing.get("immutable"):
            raise HTTPException(status_code=403, detail="系统预置模板为只读基线，请先复制后再编辑")
        merged = {**existing, **payload.template, "created_at": existing.get("created_at"), "version": int(existing.get("version") or 1) + 1}
        collection[template_id] = _clean_template(merged, kind, template_id=template_id, version=int(merged["version"]))
        if collection[template_id]["category"] not in library.setdefault("categories", {}).setdefault(kind, []):
            library["categories"][kind].append(collection[template_id]["category"])
        library = _write_template_library(template_library_path, library)
        return {"library": library, "template": library["node_templates" if kind == "node" else "workflow_templates"][template_id]}

    @router.post("/template-library/{kind}/templates/{template_id}/copy")
    async def copy_template(kind: Literal["node", "workflow"], template_id: str, payload: TemplateCopyRequest) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        source = _template_collection(library, kind).get(template_id)
        if not isinstance(source, dict):
            raise HTTPException(status_code=404, detail="模板不存在")
        clone_id = _template_id("node" if kind == "node" else "workflow")
        clone = deepcopy(source)
        clone["name"] = payload.name.strip() or f"{source.get('name') or '模板'} 副本"
        clone["source"] = "user"
        clone["immutable"] = False
        clone["version"] = 1
        clone = _clean_template(clone, kind, template_id=clone_id)
        _template_collection(library, kind)[clone_id] = clone
        library = _write_template_library(template_library_path, library)
        return {"library": library, "template": library["node_templates" if kind == "node" else "workflow_templates"][clone_id]}

    @router.delete("/template-library/{kind}/templates/{template_id}")
    async def delete_template(kind: Literal["node", "workflow"], template_id: str) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        collection = _template_collection(library, kind)
        template = collection.get(template_id)
        if not isinstance(template, dict):
            raise HTTPException(status_code=404, detail="模板不存在")
        if template.get("immutable"):
            raise HTTPException(status_code=403, detail="系统预置模板不能删除；可复制为本机模板后管理副本")
        collection.pop(template_id, None)
        library.setdefault("recycle_bin", []).append({"entry_id": _template_id("recycle"), "kind": kind, "deleted_at": _now(), "template": template})
        library = _write_template_library(template_library_path, library)
        return {"library": library}

    @router.post("/template-library/recycle/{entry_id}/restore")
    async def restore_template(entry_id: str) -> Dict[str, Any]:
        library = _load_template_library(template_library_path)
        entries = library.setdefault("recycle_bin", [])
        index = next((idx for idx, item in enumerate(entries) if isinstance(item, dict) and item.get("entry_id") == entry_id), -1)
        if index < 0:
            raise HTTPException(status_code=404, detail="模板回收记录不存在")
        entry = entries.pop(index)
        template = entry.get("template") if isinstance(entry.get("template"), dict) else {}
        kind = str(entry.get("kind") or template.get("kind") or "node")
        if kind not in {"node", "workflow"} or not template.get("id"):
            raise HTTPException(status_code=422, detail="模板回收记录无效")
        _template_collection(library, kind)[str(template["id"])] = template
        library = _write_template_library(template_library_path, library)
        return {"library": library, "template": template}
    @router.get("/templates")
    async def get_templates() -> Dict[str, Any]:
        data = _json_read(template_path, default_templates())
        if not isinstance(data, dict):
            data = default_templates()
        return data

    @router.put("/templates")
    async def update_templates(payload: TemplateUpdateRequest) -> Dict[str, Any]:
        data = {"version": "1.0", "updated_at": _now(), "templates": payload.templates}
        _json_write(template_path, data)
        return data

    return router

