/**
 * Infinite Canvas - Saima manual-wiring workflow helpers.
 *
 * This module deliberately does not read or mutate canvas.js globals. Canvas integration may:
 *   - use hasSupportedDrop()/handleDrop() for Saima-canvas file drops;
 *   - use createAnalysisNode() and createDocumentNode() from toolbar/menu actions;
 *   - render manual cards with renderNodeBody();
 *   - call runAnalysis() and append the returned documentNode/semantic connection itself.
 *
 * The persisted node types remain the two generic Saima types required by saima-v1:
 *   - saima-form + data.manualKind="asset" or "document"
 *   - saima-transform + data.manualOperation
 * Legacy saima-asset / saima-document nodes are still recognized on read.
 */
(function initSaimaManualWorkflow(global) {
    'use strict';

    const WORKFLOW = 'saima-v1';
    const NODE_SCHEMA_VERSION = '1.0';
    const SEMANTIC_CHANNEL = 'saima';
    const FORM_NODE_TYPE = 'saima-form';
    const TRANSFORM_NODE_TYPE = 'saima-transform';
    const LEGACY_ASSET_NODE_TYPE = 'saima-asset';
    const LEGACY_DOCUMENT_NODE_TYPE = 'saima-document';
    const DEFAULT_ANALYSIS_ENDPOINT = '/api/saima/manual-analysis';
    const DEFAULT_UPLOAD_ENDPOINT = '/api/saima/supplements';
    const DEFAULT_MAX_FILES = 20;

    const IMAGE_EXTENSIONS = Object.freeze([
        'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'tif', 'tiff', 'avif', 'heic', 'heif'
    ]);
    const PDF_EXTENSIONS = Object.freeze(['pdf']);
    const SPREADSHEET_EXTENSIONS = Object.freeze(['xlsx', 'xlsm', 'xls', 'csv']);
    const DOCUMENT_EXTENSIONS = Object.freeze(['docx', 'doc', 'txt', 'md', 'markdown', 'json']);
    const SUPPORTED_EXTENSIONS = Object.freeze([
        ...IMAGE_EXTENSIONS,
        ...PDF_EXTENSIONS,
        ...SPREADSHEET_EXTENSIONS,
        ...DOCUMENT_EXTENSIONS
    ]);
    const ACCEPT = [
        'image/*', '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.xlsm', '.csv', '.txt', '.md', '.markdown', '.json'
    ].join(',');

    const STATUS_ALIASES = Object.freeze({
        blank: 'empty', pending: 'review', pending_review: 'review', approved: 'confirmed',
        outdated: 'stale', done: 'completed', complete: 'completed', error: 'failed'
    });
    const STATUS_LABELS = Object.freeze({
        empty: '空白', draft: '草稿', review: '待复核', confirmed: '已确认', stale: '已过期',
        running: '运行中', failed: '失败', completed: '已完成'
    });

    const OPERATION_ALIASES = Object.freeze({
        product_profile: 'product_profile',
        product_profile_analysis: 'product_profile',
        product_analysis: 'product_profile',
        product_enrichment: 'product_enrichment',
        product_profile_enrich: 'product_enrichment',
        product_profile_enrichment: 'product_enrichment',
        evidence_enrichment: 'product_enrichment',
        competitor_analysis: 'competitor_analysis',
        competitor: 'competitor_analysis',
        visual_style_analysis: 'visual_style_analysis',
        visual_analysis: 'visual_style_analysis',
        market_visual_analysis: 'visual_style_analysis'
    });

    const OPERATION_META = Object.freeze({
        product_profile: Object.freeze({
            label: '我品产品解析',
            shortLabel: '产品解析',
            stage: 'product-profile-analysis',
            documentKind: 'product-profile',
            documentStage: 'product-profile-document',
            documentTitle: '我品产品介绍文档',
            icon: 'scan-search',
            inputHint: '连接原链接图片、我品包装图、SKU 图及现有产品资料。',
            instruction: [
                '仅分析当前连线选中的我品素材，禁止把竞品内容写成我品事实。',
                '先识别本批是主图、详情页、评论、包装、SKU 还是其他资料，并只总结本批已输入部分。',
                '若为我品主图，逐张输出画面内容、页面可见卖点、配色/光感/背景/构图/产品占比/字体/信息组件，以及可确认的产品基础知识。',
                '输出产品身份、基础信息、SKU、规格、材质、包装、用途与使用方式、适用人群/需求/场景。',
                '逐字段区分可核验事实、页面宣称、AI 推断与信息缺口；每条事实绑定来源素材和证据位置。',
                '整理素材清单与转换质量，保留待复核、冲突和合规风险，不为缺失信息编造结论。'
            ].join('\n')
        }),
        product_enrichment: Object.freeze({
            label: '产品证据补充',
            shortLabel: '证据补充',
            stage: 'product-profile-enrichment',
            documentKind: 'product-profile',
            documentStage: 'product-profile-document',
            documentTitle: '我品产品介绍文档（补充候选）',
            icon: 'file-plus-2',
            inputHint: '连接检测报告、专利证明、注册证、说明书及待补充的产品文档。',
            instruction: [
                '以当前产品介绍文档为基线，仅从连线证据中提取可追溯的新增或修正候选。',
                '检测报告、专利、注册证和说明书分别记录文档类型、编号/项目、结论、有效范围、证据页和转换质量。',
                '不得覆盖人工保护字段或已确认版本；冲突项单列，生成新旧差异并等待人工确认。',
                '竞品资料不得成为我品事实，缺页、低质量解析和无法辨认内容必须明确标记。'
            ].join('\n')
        }),
        competitor_analysis: Object.freeze({
            label: '竞品分析',
            shortLabel: '竞品分析',
            stage: 'competitor-analysis',
            documentKind: 'competitor-report',
            documentStage: 'competitor-report-document',
            documentTitle: '竞品分析文档',
            icon: 'git-compare-arrows',
            inputHint: '连接已按竞品打组的图片、文档和页面信息。',
            instruction: [
                '仅分析当前连线的竞品与市场素材，并明确区分视觉参考、卖点参考、页面宣称和待补证判断。',
                '按竞品/链接整理产品形态、价格信号、主卖点、证据表达、页面结构、视觉构图、可借鉴点与不可照搬项。',
                '竞品页面内容不是市场事实，也不能成为我品事实或正式生图参考图。',
                '输出证据引用、信息缺口、风险和需要人工复核的比较口径。'
            ].join('\n')
        }),
        visual_style_analysis: Object.freeze({
            label: '关键词主图视觉分析',
            shortLabel: '视觉分析',
            stage: 'visual-style-analysis',
            documentKind: 'visual-style-report',
            documentStage: 'visual-style-document',
            documentTitle: '搜索结果视觉风格分析',
            icon: 'palette',
            inputHint: '连接关键词搜索结果截图、市场主图页和同类视觉样本。',
            instruction: [
                '把搜索结果截图视为市场/页面视觉信号，不把其中宣称写成我品事实。',
                '提炼视觉风格簇、主辅色、光感、背景、构图、产品占比、字体层级、信息组件、页面角色和重复模式。',
                '指出同质化、可识别性、合规与误导风险，并保留每个观察对应的来源素材。',
                '结果只作为后续链接视觉方向讨论依据，不自动进入正式生图参考图。'
            ].join('\n')
        })
    });

    const DOCUMENT_KIND_META = Object.freeze({
        'product-profile': Object.freeze({ label: '产品介绍', stage: 'product-profile-document', title: '我品产品介绍文档' }),
        'competitor-report': Object.freeze({ label: '竞品分析', stage: 'competitor-report-document', title: '竞品分析文档' }),
        'visual-style-report': Object.freeze({ label: '视觉风格', stage: 'visual-style-document', title: '搜索结果视觉风格分析' }),
        'market-report': Object.freeze({ label: '市场信息', stage: 'market-report-document', title: '市场信息分析文档' })
    });

    let localIdCounter = 0;

    function isPlainObject(value) {
        if (!value || Object.prototype.toString.call(value) !== '[object Object]') return false;
        const proto = Object.getPrototypeOf(value);
        return proto === Object.prototype || proto === null;
    }

    function clone(value, seen) {
        if (value == null || typeof value !== 'object') return value;
        const visited = seen || new WeakMap();
        if (visited.has(value)) return null;
        if (Array.isArray(value)) {
            visited.set(value, true);
            return value.map((item) => clone(item, visited));
        }
        if (!isPlainObject(value)) return value;
        visited.set(value, true);
        const result = {};
        Object.keys(value).forEach((key) => {
            if (key === '__proto__' || key === 'prototype' || key === 'constructor') return;
            result[key] = clone(value[key], visited);
        });
        return result;
    }

    function text(value) {
        return value == null ? '' : String(value).trim();
    }

    function list(value) {
        if (Array.isArray(value)) return value;
        if (value == null || value === '') return [];
        if (typeof value !== 'string' && typeof value[Symbol.iterator] === 'function') return Array.from(value);
        return [value];
    }

    function selectChatProvider(providersInput, requestedId) {
        const requested = text(requestedId).toLowerCase();
        const configured = list(providersInput).filter((provider) => (
            isPlainObject(provider)
            && provider.enabled !== false
            && list(provider.chat_models || provider.chatModels).map(text).filter(Boolean).length > 0
            && provider.has_key === true
        ));
        if (!configured.length) return null;
        return configured.find((provider) => text(provider.id).toLowerCase() === requested)
            || configured.find((provider) => provider.primary === true)
            || configured[0];
    }

    function selectChatConfig(providersInput, requestedId, requestedModel) {
        const provider = selectChatProvider(providersInput, requestedId);
        if (!provider) return null;
        const providerId = text(provider.id);
        const models = list(provider.chat_models || provider.chatModels).map(text).filter(Boolean);
        const requestedProvider = text(requestedId).toLowerCase();
        const candidateModel = requestedProvider === providerId.toLowerCase() ? text(requestedModel) : '';
        return {
            provider: providerId,
            model: models.includes(candidateModel) ? candidateModel : (models[0] || '')
        };
    }

    function nowIso() {
        return new Date().toISOString();
    }

    function uid(prefix) {
        const stem = text(prefix) || 'saima';
        try {
            if (global.crypto && typeof global.crypto.randomUUID === 'function') return `${stem}-${global.crypto.randomUUID()}`;
        } catch (_) { /* use deterministic local fallback */ }
        localIdCounter += 1;
        return `${stem}-${Date.now().toString(36)}-${localIdCounter.toString(36)}`;
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value).replace(/[&<>"']/g, (char) => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[char]));
    }

    function escapeAttr(value) {
        return escapeHtml(value).replace(/`/g, '&#96;');
    }

    function safeMediaUrl(value) {
        const url = text(value);
        if (!url) return '';
        if (/^(?:https?:|blob:)/i.test(url)) return url;
        if (/^data:image\/(?:png|jpe?g|gif|webp|bmp|avif);/i.test(url)) return url;
        if (/^(?:\/(?!\/)|\.\/|\.\.\/|assets\/|output\/|static\/)/i.test(url)) return url;
        return '';
    }

    function normalizeStatus(value) {
        const key = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        if (Object.prototype.hasOwnProperty.call(STATUS_LABELS, key)) return key;
        return STATUS_ALIASES[key] || 'empty';
    }

    function statusLabel(value) {
        return STATUS_LABELS[normalizeStatus(value)] || STATUS_LABELS.empty;
    }

    function extensionOf(value) {
        const name = typeof value === 'string' ? value : text(value && (value.name || value.original_name || value.path || value.url));
        const clean = name.split(/[?#]/)[0].toLowerCase();
        const match = clean.match(/\.([a-z0-9]+)$/);
        return match ? match[1] : '';
    }

    function fileKind(value) {
        const extension = extensionOf(value);
        const mime = text(value && typeof value === 'object' ? (value.type || value.mime || value.mime_type) : '').toLowerCase();
        if (IMAGE_EXTENSIONS.includes(extension) || mime.startsWith('image/')) return 'image';
        if (PDF_EXTENSIONS.includes(extension) || mime === 'application/pdf') return 'pdf';
        if (SPREADSHEET_EXTENSIONS.includes(extension) || /(?:spreadsheet|excel|csv)/.test(mime)) return 'spreadsheet';
        if (DOCUMENT_EXTENSIONS.includes(extension) || /(?:word|document|text\/|json)/.test(mime)) return 'document';
        return 'unsupported';
    }

    function isSupportedFile(value) {
        return fileKind(value) !== 'unsupported';
    }

    function inferDocumentType(value) {
        const name = text(typeof value === 'string' ? value : value && (value.original_name || value.name || value.path)).toLowerCase();
        if (/(检测|检验|测试|质检|test.?report|inspection)/i.test(name)) return 'test_report';
        if (/(专利|patent)/i.test(name)) return 'patent';
        if (/(注册证|备案凭证|registration|certificate)/i.test(name)) return 'registration';
        if (/(说明书|使用说明|manual|instruction)/i.test(name)) return 'manual';
        if (/(搜索|关键词|search.?result|keyword)/i.test(name)) return 'search_result';
        if (/(竞品|竞争品|competitor)/i.test(name)) return 'competitor_asset';
        if (/(评论|评价|买家秀|review|comment)/i.test(name)) return 'review';
        if (/(详情|detail)/i.test(name)) return 'detail_page';
        if (/(sku|规格图|颜色图)/i.test(name)) return 'sku_image';
        if (/(主图|首图|hero.?image|main.?image)/i.test(name)) return 'main_image';
        if (/(包装|外盒|标签|packag)/i.test(name)) return 'packaging';
        if (/(原链接|listing)/i.test(name)) return 'original_listing';
        if (fileKind(value) === 'image') return 'image';
        return 'other';
    }
    function normalizeOperation(value) {
        const key = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        return OPERATION_ALIASES[key] || '';
    }

    function operationMeta(value) {
        const operation = normalizeOperation(value);
        return OPERATION_META[operation] || null;
    }

    function operationLabel(value) {
        return operationMeta(value)?.label || '赛马手动分析';
    }

    function operationInstruction(value) {
        return operationMeta(value)?.instruction || '';
    }

    function fingerprintValue(value) {
        const hash = text(value).toLowerCase().replace(/^sha256:/, '');
        return /^[a-f0-9]{64}$/.test(hash) ? hash : '';
    }

    async function sha256File(file) {
        if (!file || typeof file.arrayBuffer !== 'function' || !global.crypto?.subtle) return '';
        try {
            const bytes = await file.arrayBuffer();
            const digest = await global.crypto.subtle.digest('SHA-256', bytes);
            return [...new Uint8Array(digest)].map((part) => part.toString(16).padStart(2, '0')).join('');
        } catch (_) {
            return '';
        }
    }

    function normalizeAssetRecord(source, originalFile, options) {
        const raw = isPlainObject(source) ? source : {};
        const file = originalFile && typeof originalFile === 'object' ? originalFile : {};
        const opts = isPlainObject(options) ? options : {};
        const name = text(raw.original_name || raw.name || file.name || opts.name || '未命名素材');
        const fingerprint = fingerprintValue(raw.fingerprint || raw.sha256 || opts.fingerprint);
        const absolutePath = text(raw.absolute_path || raw.absolutePath || raw.path || opts.absolute_path);
        const relativePath = text(raw.relative_path || raw.relativePath || raw.uploaded_path || raw.url || opts.relative_path);
        const url = text(raw.url || opts.url || relativePath);
        const declaredKind = text(raw.media_kind || raw.mediaKind || opts.media_kind).toLowerCase();
        const kind = ['image', 'pdf', 'spreadsheet', 'document'].includes(declaredKind)
            ? declaredKind
            : fileKind({ name, type: raw.mime || raw.mime_type || file.type || opts.mime });
        const owner = text(opts.owner || raw.owner || raw.asset_owner || 'unclassified').toLowerCase() || 'unclassified';
        const referenceType = text(opts.reference_type || opts.referenceType || raw.reference_type || raw.referenceType || 'unclassified').toLowerCase() || 'unclassified';
        const classification = text(opts.classification || raw.classification || owner || 'unclassified').toLowerCase() || 'unclassified';
        const modified = raw.source_modified_at || raw.modified_at || opts.modified_at
            || (Number(file.lastModified) ? new Date(Number(file.lastModified)).toISOString() : nowIso());
        return {
            asset_id: text(raw.asset_id || raw.assetId || opts.asset_id)
                || (fingerprint ? `asset-${fingerprint.slice(0, 20)}` : uid('asset')),
            name,
            original_name: text(raw.original_name || file.name || name),
            absolute_path: absolutePath,
            relative_path: relativePath,
            uploaded_path: text(raw.uploaded_path || relativePath),
            url,
            extension: extensionOf(name),
            media_kind: kind,
            mime: text(raw.mime || raw.mime_type || file.type || opts.mime),
            size_bytes: Math.max(0, Number(raw.size_bytes ?? raw.size ?? file.size ?? opts.size_bytes) || 0),
            modified_at: text(modified),
            source_modified_at: text(raw.source_modified_at || opts.source_modified_at || modified),
            source_relative_path: text(raw.source_relative_path || raw.sourceRelativePath || file.webkitRelativePath || opts.source_relative_path),
            source_path_available: raw.source_path_available === true || opts.source_path_available === true,
            fingerprint: fingerprint ? `sha256:${fingerprint}` : '',
            fingerprint_algorithm: fingerprint ? 'sha256' : text(raw.fingerprint_algorithm),
            classification,
            owner,
            reference_type: referenceType,
            document_type: (() => {
                const declared = text(opts.document_type || opts.documentType || raw.document_type || raw.documentType).toLowerCase();
                return ['', 'unclassified', 'other', 'image'].includes(declared) ? inferDocumentType({name, type: raw.mime || raw.mime_type || file.type || opts.mime}) : declared;
            })(),
            upload_to_image_api: opts.upload_to_image_api === true || raw.upload_to_image_api === true,
            conversion_status: text(raw.conversion_status || opts.conversion_status) || 'not_inspected',
            conversion_quality: text(raw.conversion_quality || opts.conversion_quality) || 'unknown',
            source: text(raw.source || opts.source) || 'dragged_supplement',
            source_copy: raw.source_copy !== false,
            metadata: clone(raw.metadata || opts.metadata || {})
        };
    }

    function baseNode(options) {
        const opts = isPlainObject(options) ? options : {};
        return {
            id: text(opts.id) || uid('saima'),
            type: text(opts.type) || FORM_NODE_TYPE,
            x: Number.isFinite(Number(opts.x)) ? Number(opts.x) : 0,
            y: Number.isFinite(Number(opts.y)) ? Number(opts.y) : 0,
            w: Number.isFinite(Number(opts.w)) ? Number(opts.w) : 320,
            h: Number.isFinite(Number(opts.h)) ? Number(opts.h) : 250,
            title: text(opts.title) || '赛马节点',
            summary: text(opts.summary),
            schemaVersion: text(opts.schemaVersion) || NODE_SCHEMA_VERSION,
            stage: text(opts.stage) || 'manual',
            status: normalizeStatus(opts.status),
            data: clone(opts.data || {}),
            evidenceRefs: clone(Array.isArray(opts.evidenceRefs) ? opts.evidenceRefs : []),
            manualOverrides: clone(isPlainObject(opts.manualOverrides) ? opts.manualOverrides : {}),
            revision: Math.max(0, Number(opts.revision) || 0),
            upstreamRevisions: clone(isPlainObject(opts.upstreamRevisions) ? opts.upstreamRevisions : {}),
            history: clone(Array.isArray(opts.history) ? opts.history : []),
            staleInfo: clone(isPlainObject(opts.staleInfo) ? opts.staleInfo : null),
            createdAt: text(opts.createdAt) || nowIso(),
            updatedAt: text(opts.updatedAt || opts.createdAt) || nowIso()
        };
    }

    function isAssetNode(node) {
        return Boolean(node && (node.type === LEGACY_ASSET_NODE_TYPE
            || (node.type === FORM_NODE_TYPE && (node.data?.manualKind === 'asset' || node.stage === 'manual-asset'))));
    }

    function isDocumentNode(node) {
        return Boolean(node && (node.type === LEGACY_DOCUMENT_NODE_TYPE
            || (node.type === FORM_NODE_TYPE && (node.data?.manualKind === 'document' || /-document$/.test(text(node.stage))))));
    }

    function isAnalysisNode(node) {
        return Boolean(node && node.type === TRANSFORM_NODE_TYPE && normalizeOperation(node.data?.manualOperation || node.operation));
    }

    function createAssetNode(assetInput, options) {
        const opts = isPlainObject(options) ? options : {};
        const asset = normalizeAssetRecord(assetInput, opts.file, opts);
        return baseNode({
            ...opts,
            type: FORM_NODE_TYPE,
            stage: 'manual-asset',
            title: text(opts.title) || asset.name,
            summary: text(opts.summary) || `${asset.media_kind === 'unsupported' ? '待识别' : asset.media_kind} · ${asset.document_type}`,
            status: opts.status || (asset.classification === 'unclassified' ? 'review' : 'draft'),
            w: opts.w || 300,
            h: opts.h || (asset.media_kind === 'image' ? 270 : 220),
            data: {
                manualKind: 'asset',
                asset,
                classification: {
                    owner: asset.owner,
                    reference_type: asset.reference_type,
                    document_type: asset.document_type,
                    status: asset.classification === 'unclassified' ? 'review' : 'draft'
                },
                ...(isPlainObject(opts.data) ? clone(opts.data) : {})
            },
            evidenceRefs: opts.evidenceRefs || [asset.asset_id]
        });
    }

    function normalizeDocumentKind(value) {
        const key = text(value).toLowerCase().replace(/[\s_]+/g, '-');
        if (DOCUMENT_KIND_META[key]) return key;
        if (key.includes('competitor')) return 'competitor-report';
        if (key.includes('visual')) return 'visual-style-report';
        if (key.includes('market')) return 'market-report';
        return 'product-profile';
    }

    function createDocumentNode(documentInput, options) {
        const opts = isPlainObject(options) ? options : {};
        const source = isPlainObject(documentInput) ? clone(documentInput) : { markdown: text(documentInput) };
        const kind = normalizeDocumentKind(opts.documentKind || source.documentKind || source.document_kind);
        const meta = DOCUMENT_KIND_META[kind];
        const document = {
            document_id: text(source.document_id || source.documentId) || uid('document'),
            document_kind: kind,
            title: text(source.title || opts.title) || meta.title,
            markdown: text(source.markdown || source.content),
            structured: clone(source.structured || source.data || {}),
            evidence_refs: clone(source.evidence_refs || source.evidenceRefs || []),
            conversion_records: clone(source.conversion_records || source.conversionRecords || []),
            warnings: clone(source.warnings || []),
            version: Math.max(0, Number(source.version) || Number(opts.version) || 0),
            source_operation: normalizeOperation(source.source_operation || source.operation || opts.operation),
            source_node_id: text(source.source_node_id || opts.sourceNodeId),
            source_revision: Math.max(0, Number(source.source_revision ?? opts.sourceRevision) || 0),
            provider: text(source.provider || opts.provider),
            model: text(source.model || opts.model),
            source_count: Math.max(0, Number(source.source_count) || 0),
            result_status: text(source.result_status || source.status),
            analysis_revision: Math.max(0, Number(source.analysis_revision ?? source.revision) || 0),
            image_count: Math.max(0, Number(source.image_count) || 0),
            requires_manual_acceptance: source.requires_manual_acceptance !== false,
            protected_manual_paths: clone(source.protected_manual_paths || source.protectedManualPaths || []),
            generated_at: text(source.generated_at || source.generatedAt) || nowIso(),
            diff: clone(source.diff || null)
        };
        return baseNode({
            ...opts,
            type: FORM_NODE_TYPE,
            stage: meta.stage,
            title: document.title,
            summary: text(opts.summary) || (document.markdown ? `文档 v${document.version || 1}，等待人工复核。` : '等待分析节点输出内容。'),
            status: opts.status || (document.markdown ? 'review' : 'empty'),
            w: opts.w || 360,
            h: opts.h || 280,
            data: {
                manualKind: 'document',
                documentKind: kind,
                document,
                candidates: clone(source.candidates || []),
                ...(isPlainObject(opts.data) ? clone(opts.data) : {})
            },
            evidenceRefs: opts.evidenceRefs || document.evidence_refs,
            revision: opts.revision ?? document.version
        });
    }

    function createAnalysisNode(operationInput, options) {
        const opts = isPlainObject(options) ? options : {};
        const operation = normalizeOperation(operationInput || opts.operation);
        const meta = OPERATION_META[operation];
        if (!meta) throw new Error(`不支持的赛马分析操作：${text(operationInput || opts.operation) || '空'}`);
        return baseNode({
            ...opts,
            type: TRANSFORM_NODE_TYPE,
            stage: meta.stage,
            title: text(opts.title) || meta.label,
            summary: text(opts.summary) || meta.inputHint,
            status: opts.status || 'empty',
            w: opts.w || 330,
            h: opts.h || 250,
            data: {
                manualKind: 'analysis',
                manualOperation: operation,
                inputRole: text(opts.inputRole || opts.input_role) || 'auto',
                instruction: text(opts.instruction) || meta.instruction,
                inputHint: meta.inputHint,
                outputDocumentKind: meta.documentKind,
                lastRun: null,
                ...(isPlainObject(opts.data) ? clone(opts.data) : {})
            }
        });
    }

    function createProductProfileNode(options) {
        return createAnalysisNode('product_profile', options);
    }

    function createProductEnrichmentNode(options) {
        return createAnalysisNode('product_enrichment', options);
    }

    function createCompetitorAnalysisNode(options) {
        return createAnalysisNode('competitor_analysis', options);
    }

    function createVisualStyleAnalysisNode(options) {
        return createAnalysisNode('visual_style_analysis', options);
    }

    function fileTypeLabel(asset) {
        const kind = text(asset?.media_kind) || fileKind(asset);
        return { image: '图片', pdf: 'PDF', spreadsheet: '表格', document: '文档', unsupported: '未知文件' }[kind] || '文件';
    }

    function ownerLabel(value) {
        const owner = text(value).toLowerCase();
        return { self: '我品', own: '我品', product: '我品', competitor: '竞品', market: '市场', platform: '平台', unclassified: '未分类' }[owner] || value || '未分类';
    }

    function markdownSnippet(value, length) {
        const clean = text(value).replace(/[#>*_`\[\]()|]+/g, ' ').replace(/\s+/g, ' ');
        const limit = Math.max(40, Number(length) || 150);
        return clean.length > limit ? `${clean.slice(0, limit)}…` : clean;
    }

    function conclusionText(value) {
        if (value == null || value === '') return '';
        if (Array.isArray(value)) return value.map(conclusionText).filter(Boolean).join('、');
        if (isPlainObject(value)) {
            for (const key of ['value', 'statement', 'claim', 'text', 'content', 'summary', 'name', 'title']) {
                if (value[key] != null && value[key] !== '') return conclusionText(value[key]);
            }
            return Object.entries(value).filter(([, child]) => child != null && child !== '').map(([key, child]) => `${key}：${conclusionText(child)}`).join('；');
        }
        return text(value);
    }

    function evidenceLabel(item) {
        const refs = list(item?.evidence_refs).map((value) => text(isPlainObject(value) ? value.asset_id : value)).filter(Boolean);
        return refs.length ? `证据：${refs.join('、')}` : '未绑定证据';
    }

    function productProfileViewModel(structuredInput) {
        const structured = isPlainObject(structuredInput) ? structuredInput : {};
        const main = isPlainObject(structured.main_image_analysis) ? structured.main_image_analysis : {};
        const claims = list(structured.page_claims).filter(isPlainObject);
        const facts = list(structured.facts).filter(isPlainObject);
        const images = list(main.images).filter(isPlainObject);
        const product = isPlainObject(structured.product) ? structured.product : {};
        const batchSummary = conclusionText(structured.batch_summary)
            || conclusionText(main.content_summary)
            || '尚无本批分析摘要。';
        const content = conclusionText(main.content_summary)
            || conclusionText(images.map((item) => item.content_summary))
            || conclusionText(list(structured.assets).map((item) => item?.extracted_visuals))
            || batchSummary;
        const sellingPoints = conclusionText(main.selling_point_summary)
            || conclusionText(claims.slice(0, 3).map((item) => item.claim || item.text))
            || '本批未观察到可直接归纳的页面卖点。';
        const visual = isPlainObject(main.visual_style_summary) ? main.visual_style_summary : {};
        const visualStyle = conclusionText(visual.overall_impression)
            || [conclusionText(visual.palette), conclusionText(visual.lighting), conclusionText(visual.composition)]
                .filter(Boolean).join(' · ')
            || '本批尚未结构化提取视觉风格；需按主图重新分析。';
        const productBasics = conclusionText(main.product_basics_summary)
            || conclusionText(Object.values(product).slice(0, 4))
            || conclusionText(facts.slice(0, 3).map((item) => item.statement || item.value))
            || '本批未形成产品基础知识候选。';
        return {
            batchSummary,
            content,
            sellingPoints,
            visualStyle,
            productBasics,
            evidenceBoundary: conclusionText(main.evidence_boundary) || '页面可见文案仅为页面宣称；未经独立证据核验，不得视为已核验事实。',
            images,
            claims,
            facts,
            visual,
            hasMainImageAnalysis: Object.keys(main).length > 0
        };
    }

    function documentOverviewHtml(node) {
        if (!isDocumentNode(node)) return '';
        const documentData = clone(node.data?.document || {});
        const kind = normalizeDocumentKind(node.data?.documentKind || documentData.document_kind || node.stage);
        if (kind !== 'product-profile') return '';
        const structured = isPlainObject(documentData.structured) ? documentData.structured : {};
        const view = productProfileViewModel(structured);
        const visualRows = [
            ['配色', view.visual.palette], ['光感', view.visual.lighting], ['背景', view.visual.background],
            ['构图', view.visual.composition], ['产品占比', view.visual.product_ratio],
            ['字体层级', view.visual.typography], ['信息组件', view.visual.info_components]
        ].filter(([, value]) => conclusionText(value));
        const imageItems = view.images.length ? view.images : list(structured.assets).filter(isPlainObject).map((item) => ({
            asset_id: item.asset_id, asset_name: item.name, content_summary: conclusionText(item.extracted_visuals), limitations: item.limitations
        }));
        const listHtml = (items, renderer, emptyText) => items.length
            ? `<ul class="saima-conclusion-list">${items.slice(0, 20).map(renderer).join('')}</ul>`
            : `<p class="saima-conclusion-empty">${escapeHtml(emptyText)}</p>`;
        return `<section class="saima-document-overview" data-saima-document-overview="product-profile">
            <h3>本批赛马分析结论</h3>
            <p class="saima-document-overview-summary">${escapeHtml(view.batchSummary)}</p>
            <div class="saima-document-overview-grid">
                <article><h4>主图内容</h4><p>${escapeHtml(view.content)}</p>${listHtml(imageItems, (item) => `<li><strong>${escapeHtml(text(item.asset_name || item.asset_id) || '主图')}</strong><span>${escapeHtml(conclusionText(item.content_summary) || '未形成画面摘要')}</span><small>${escapeHtml(text(item.asset_id) ? `证据：${text(item.asset_id)}` : '未绑定证据')}</small></li>`, '本批没有逐图摘要。')}</article>
                <article><h4>页面卖点</h4><p>${escapeHtml(view.sellingPoints)}</p>${listHtml(view.claims, (item) => `<li><span>${escapeHtml(conclusionText(item.claim || item.text))}</span><small>页面宣称 · ${escapeHtml(evidenceLabel(item))}</small></li>`, '本批未观察到页面卖点。')}</article>
                <article><h4>视觉风格</h4><p>${escapeHtml(view.visualStyle)}</p>${listHtml(visualRows, ([label, value]) => `<li><strong>${escapeHtml(label)}</strong><span>${escapeHtml(conclusionText(value))}</span></li>`, '本批尚未结构化提取视觉风格。')}</article>
                <article><h4>产品基础知识</h4><p>${escapeHtml(view.productBasics)}</p>${listHtml(view.facts, (item) => `<li><span>${escapeHtml(conclusionText(item.statement || item.value))}</span><small>事实候选 · ${escapeHtml(evidenceLabel(item))}</small></li>`, '本批未形成产品基础知识候选。')}</article>
            </div>
            <div class="saima-evidence-boundary"><strong>证据边界</strong><span>${escapeHtml(view.evidenceBoundary)}</span></div>
        </section>`;
    }

    function renderDocumentOverview(node) {
        if (typeof document === 'undefined') return null;
        const html = documentOverviewHtml(node);
        if (!html) return null;
        const root = document.createElement('div');
        root.innerHTML = html;
        return root.firstElementChild;
    }
    function renderNodeBodyHtml(node) {
        const status = normalizeStatus(node?.status);
        const revision = Math.max(0, Number(node?.revision) || 0);
        if (isAssetNode(node)) {
            const asset = normalizeAssetRecord(node.data?.asset || node, null, {});
            const preview = asset.media_kind === 'image' ? safeMediaUrl(asset.url || asset.relative_path) : '';
            const tags = [...new Set(list(asset.tags || asset.metadata?.tags).map((item) => text(item)).filter(Boolean))];
            const tagsHtml = tags.slice(0, 6).map((tag) => `<span class="saima-asset-tag">${escapeHtml(tag)}</span>`).join('');
            const tagSummary = tags.length ? tags.slice(0, 2).join(' · ') : '未设置';
            const previewHtml = preview
                ? `<div class="saima-manual-preview"><img src="${escapeAttr(preview)}" alt="${escapeAttr(asset.name)}" draggable="false"></div>`
                : `<div class="saima-manual-file-icon" aria-hidden="true"><span>${escapeHtml(extensionOf(asset.name).toUpperCase() || 'FILE')}</span></div>`;
            return `<div class="saima-manual-card saima-manual-asset-card" data-manual-kind="asset">
                <div class="saima-node-meta"><span class="saima-stage-chip">${escapeHtml(fileTypeLabel(asset))}</span><span class="saima-status-chip saima-status--${escapeAttr(status)}">${escapeHtml(statusLabel(status))}</span><span class="saima-revision-chip">r${revision}</span></div>
                <div class="saima-asset-topline">
                    <div class="saima-asset-identity"><div class="saima-manual-file-name" title="${escapeAttr(asset.name)}">${escapeHtml(asset.name)}</div><div class="saima-manual-detail"><span>${escapeHtml(ownerLabel(asset.owner))}</span><span>${escapeHtml(asset.document_type || 'other')}</span></div></div>
                    <div class="saima-asset-quick-actions"><button type="button" class="saima-button saima-button--confirm" data-saima-manual-action="tags" title="${escapeAttr(tags.length ? tags.join('、') : '点击设置标签')}">标签：${escapeHtml(tagSummary)}</button><button type="button" class="saima-button saima-button--secondary" data-saima-manual-action="inspect">详情</button></div>
                </div>
                ${tagsHtml ? `<div class="saima-asset-tag-list">${tagsHtml}${tags.length > 6 ? `<span class="saima-asset-tag-more">+${tags.length - 6}</span>` : ''}</div>` : ''}
                ${previewHtml}
            </div>`;
        }        if (isDocumentNode(node)) {
            const document = clone(node.data?.document || {});
            const kind = normalizeDocumentKind(node.data?.documentKind || document.document_kind || node.stage);
            const meta = DOCUMENT_KIND_META[kind];
            const candidateCount = Array.isArray(node.data?.candidates) ? node.data.candidates.length : 0;
            const latestCandidate = candidateCount ? node.data.candidates[candidateCount - 1] : null;
            const latestCandidateId = text(latestCandidate?.candidate_id);
            const structured = isPlainObject(document.structured) ? document.structured : {};
            const profileView = kind === 'product-profile' ? productProfileViewModel(structured) : null;
            const snippet = profileView
                ? markdownSnippet(profileView.batchSummary, 180)
                : (markdownSnippet(document.markdown) || '尚无正文，请连接分析节点生成候选版本。');
            const profileHighlights = profileView ? `<div class="saima-document-highlight-grid">
                <div><span>产品基础</span><strong>${escapeHtml(markdownSnippet(profileView.productBasics, 118))}</strong></div>
                <div><span>主图与卖点</span><strong>${escapeHtml(markdownSnippet(`${profileView.content} ${profileView.sellingPoints}`, 118))}</strong></div>
                <div><span>视觉风格</span><strong>${escapeHtml(markdownSnippet(profileView.visualStyle, 118))}</strong></div>
            </div>` : '';
            const batchCount = list(structured.analysis_batches).length;
            const suggestionValue = list(structured.next_input_suggestions)[0];
            const suggestionText = markdownSnippet(
                isPlainObject(suggestionValue)
                    ? (suggestionValue.title || suggestionValue.suggestion || suggestionValue.material || suggestionValue.reason || JSON.stringify(suggestionValue))
                    : suggestionValue,
                110
            );
            const documentQuickActions = `<div class="saima-document-quick-actions"><button type="button" class="saima-button saima-button--secondary" data-saima-manual-action="inspect">阅读详情</button>${kind === 'product-profile' ? '<button type="button" class="saima-button saima-button--confirm" data-saima-manual-action="confirm">确认产品文档</button>' : ''}</div>`;
            return `<div class="saima-manual-card saima-manual-document-card" data-manual-kind="document">
                <div class="saima-node-meta"><span class="saima-stage-chip">${escapeHtml(meta.label)}</span><span class="saima-status-chip saima-status--${escapeAttr(status)}">${escapeHtml(statusLabel(status))}</span><span class="saima-revision-chip">r${revision}</span></div>
                ${documentQuickActions}
                <p class="saima-node-summary">${escapeHtml(snippet)}</p>
                ${profileHighlights}
                <div class="saima-node-metrics"><div class="saima-node-metric"><strong>${Number(document.version) || revision}</strong><span>文档版本</span></div><div class="saima-node-metric"><strong>${batchCount}</strong><span>已接受批次</span></div><div class="saima-node-metric"><strong>${list(document.evidence_refs).length}</strong><span>证据引用</span></div><div class="saima-node-metric"><strong>${candidateCount}</strong><span>待选候选</span></div></div>
                ${suggestionText ? `<div class="saima-manual-input-hint">下一步可选：${escapeHtml(suggestionText)}（不会自动执行）</div>` : ''}
                ${kind === 'product-profile' ? '<div class="saima-node-actions"><button type="button" class="saima-button saima-button--primary" data-saima-manual-action="enrich">根据连线补充</button></div>' : ''}
                ${candidateCount > 0 ? '<div class="saima-node-actions saima-manual-candidate-actions"><button type="button" class="saima-button saima-button--confirm" data-saima-manual-action="accept" data-candidate-id="' + escapeAttr(latestCandidateId) + '">查看差异/采用最新候选</button></div>' : ''}
            </div>`;
        }        if (isAnalysisNode(node)) {
            const operation = normalizeOperation(node.data?.manualOperation || node.operation);
            const meta = OPERATION_META[operation];
            const lastRun = isPlainObject(node.data?.lastRun) ? node.data.lastRun : {};
            const inputCount = Math.max(0, Number(lastRun.inputCount ?? node.data?.inputCount) || 0);
            const outputNodeId = text(lastRun.outputNodeId);
            const runLabel = status === 'running' ? '分析中…' : status === 'review' ? '重新解析' : '分析连线输入';
            const outputAction = status === 'review' && outputNodeId
                ? `<button type="button" class="saima-button saima-button--confirm" data-saima-manual-action="focus-output" data-output-node-id="${escapeAttr(outputNodeId)}">定位结果</button>`
                : '';
            const error = text(node.data?.error || lastRun.error);
            return `<div class="saima-manual-card saima-manual-analysis-card" data-manual-kind="analysis" data-operation="${escapeAttr(operation)}">
                <div class="saima-node-meta"><span class="saima-stage-chip">${escapeHtml(meta.shortLabel)}</span><span class="saima-status-chip saima-status--${escapeAttr(status)}">${escapeHtml(statusLabel(status))}</span><span class="saima-revision-chip">r${revision}</span></div>
                <p class="saima-node-summary">${escapeHtml(text(node.summary) || meta.inputHint)}</p>
                <div class="saima-manual-input-hint">每次只总结当前连线输入；采用候选后才累计到文档</div>
                <div class="saima-node-metrics"><div class="saima-node-metric"><strong>${inputCount}</strong><span>上次输入</span></div><div class="saima-node-metric"><strong>${Math.max(0, Number(lastRun.sourceCount) || 0)}</strong><span>解析来源</span></div></div>
                ${error ? `<div class="saima-inline-error">${escapeHtml(error)}</div>` : ''}
                <div class="saima-node-actions">${outputAction}<button type="button" class="saima-button saima-button--secondary" data-saima-manual-action="inspect">规则与设置</button><button type="button" class="saima-button saima-button--primary" data-saima-manual-action="run"${status === 'running' ? ' disabled' : ''}>${escapeHtml(runLabel)}</button></div>
            </div>`;
        }
        return '<div class="saima-manual-card"><p class="saima-node-summary">未识别的赛马手动节点。</p></div>';
    }

    function renderNodeBody(node, callbacks) {
        if (typeof document === 'undefined') throw new Error('renderNodeBody requires a browser DOM.');
        const actions = isPlainObject(callbacks) ? callbacks : {};
        const root = document.createElement('div');
        root.innerHTML = renderNodeBodyHtml(node).trim();
        const card = root.firstElementChild || root;
        card.querySelectorAll('[data-saima-manual-action]').forEach((button) => {
            const action = button.dataset.saimaManualAction;
            button.addEventListener('mousedown', (event) => event.stopPropagation());
            button.addEventListener('click', (event) => {
                event.preventDefault();
                event.stopPropagation();
                const callback = action === 'inspect' ? (actions.onInspect || actions.openInspector)
                    : action === 'run' ? actions.onRun
                        : action === 'enrich' ? actions.onEnrich
                            : action === 'accept' ? actions.onAccept
                                : action === 'focus-output' ? actions.onFocusOutput
                                    : actions.onAction;
                if (typeof callback === 'function') callback(node, event, action, { candidateId: text(button.dataset.candidateId), outputNodeId: text(button.dataset.outputNodeId) });
            });
        });
        return card;
    }

    function nodeIndex(nodes) {
        if (nodes instanceof Map) return nodes;
        const index = new Map();
        list(nodes).forEach((node) => {
            if (node && text(node.id)) index.set(text(node.id), node);
        });
        return index;
    }

    function legacyImageAsAsset(node) {
        return normalizeAssetRecord({
            asset_id: node.id,
            name: node.name || node.title || '图片素材',
            url: node.url,
            relative_path: node.url,
            mime: node.mime,
            media_kind: node.mediaKind || 'image',
            owner: node.owner || node.data?.owner || 'unclassified',
            reference_type: node.reference_type || node.data?.reference_type || 'unclassified',
            document_type: node.document_type || node.data?.document_type || inferDocumentType(node.name || node.title),
            classification: node.classification || node.data?.classification || 'unclassified',
            source: 'canvas-image-node',
            source_copy: true
        });
    }

    function flattenInputs(inputNodes, allNodes, options) {
        const opts = isPlainObject(options) ? options : {};
        const index = nodeIndex(allNodes || inputNodes);
        const flattened = [];
        const visitedNodes = new Set();
        const emitted = new Set();

        function emit(record) {
            const assetId = text(record.asset?.asset_id);
            const documentId = text(record.document?.document_id);
            const key = assetId ? `asset:${assetId}` : documentId ? `document:${documentId}` : `node:${record.id}`;
            if (emitted.has(key)) return;
            emitted.add(key);
            flattened.push(record);
        }

        function assetRecord(asset, node, groupId, suffix) {
            const normalized = normalizeAssetRecord(asset, null, {});
            const groupNode = index.get(text(groupId));
            const groupKind = text(groupNode?.saimaGroupKind || groupNode?.data?.saimaGroupKind || groupNode?.data?.groupKind).toLowerCase();
            const inferredOwner = /competitor|\u7ade\u54c1/.test(groupKind) ? 'competitor'
                : /market|search|visual|\u5e02\u573a|\u641c\u7d22|\u89c6\u89c9/.test(groupKind) ? 'market'
                    : /self|own|product|evidence|\u6211\u54c1|\u8bc1\u636e/.test(groupKind) ? 'self'
                        : '';
            if (inferredOwner && (!normalized.owner || normalized.owner === 'unclassified')) normalized.owner = inferredOwner;
            if (inferredOwner && (!normalized.classification || normalized.classification === 'unclassified')) normalized.classification = inferredOwner;
            emit({
                id: suffix ? `${text(node?.id) || normalized.asset_id}:${suffix}` : (text(node?.id) || normalized.asset_id),
                type: text(node?.type) || 'asset',
                title: text(node?.title || node?.name || normalized.name),
                data: clone(node?.data || {}),
                asset: normalized,
                document: null,
                source_group_id: text(groupId),
                source_group_kind: groupKind
            });
        }

        function visit(value, groupId) {
            const node = typeof value === 'string' ? index.get(value) : value;
            if (!node || typeof node !== 'object') return;
            const id = text(node.id);
            const visitKey = id || `anonymous:${flattened.length}`;
            if (id && visitedNodes.has(`${text(groupId)}:${visitKey}`)) return;
            if (id) visitedNodes.add(`${text(groupId)}:${visitKey}`);

            if (node.type === 'group' || node.type === 'promptGroup' || node.data?.manualKind === 'group') {
                const sourceGroupId = id || text(groupId);
                const children = Array.isArray(node.items) ? node.items
                    : Array.isArray(node.data?.items) ? node.data.items
                        : [];
                children.forEach((child) => visit(child, sourceGroupId));
                list(node.assets || node.data?.assets).forEach((asset, itemIndex) => assetRecord(asset, node, sourceGroupId, `asset-${itemIndex + 1}`));
                return;
            }

            if (isPlainObject(node.asset)) {
                assetRecord(node.asset, node, groupId || node.source_group_id);
                return;
            }
            if (isPlainObject(node.document) && !isDocumentNode(node)) {
                const document = clone(node.document);
                emit({
                    id: id || text(document.document_id) || uid('input-document'),
                    type: text(node.type) || FORM_NODE_TYPE,
                    title: text(node.title || document.title),
                    data: clone(node.data || {}),
                    asset: null,
                    document,
                    manualOverrides: clone(node.manualOverrides || node.data?.manualOverrides || {}),
                    revision: Math.max(0, Number(node.revision ?? document.version) || 0),
                    source_group_id: text(groupId || node.source_group_id)
                });
                return;
            }
            if (isAssetNode(node)) {
                assetRecord(node.data?.asset || node.asset || node, node, groupId);
                return;
            }
            if (isDocumentNode(node)) {
                const document = clone(node.data?.document || node.document || {});
                emit({
                    id: id || text(document.document_id) || uid('input-document'),
                    type: text(node.type) || FORM_NODE_TYPE,
                    title: text(node.title || document.title),
                    data: clone(node.data || {}),
                    asset: null,
                    document,
                    manualOverrides: clone(node.manualOverrides || node.data?.manualOverrides || {}),
                    revision: Math.max(0, Number(node.revision ?? document.version) || 0),
                    source_group_id: text(groupId)
                });
                return;
            }
            if (node.type === 'image' && (node.url || node.name)) {
                assetRecord(legacyImageAsAsset(node), node, groupId);
                return;
            }
            if (Array.isArray(node.data?.assets)) {
                node.data.assets.forEach((asset, itemIndex) => assetRecord(asset, node, groupId || id, `asset-${itemIndex + 1}`));
                return;
            }
            if (node.type === 'opportunity-card' && text(node.data?.opportunityKind) === 'note') {
                const content = text(node.data?.content);
                if (content) emit({
                    id: id || uid('manual-note'), type: 'manual_note', title: text(node.title) || '说明补充', data: clone(node.data || {}), asset: null,
                    document: {document_id: `manual-note-${id || uid('note')}`, document_kind: 'manual-note', title: text(node.title) || '说明补充', markdown: content, structured: {manual_note: content}, version: Math.max(0, Number(node.revision) || 0), evidence_refs: []},
                    revision: Math.max(0, Number(node.revision) || 0), source_group_id: text(groupId)
                });
                return;
            }
            if (opts.includeUnknown === true) {
                emit({ id: id || uid('input'), type: text(node.type), title: text(node.title), data: clone(node.data || node), asset: null, document: null, source_group_id: text(groupId) });
            }
        }

        list(inputNodes).forEach((node) => visit(node, ''));
        return flattened;
    }

    function incomingNodes(targetId, nodes, connections) {
        const index = nodeIndex(nodes);
        return list(connections)
            .filter((connection) => connection && text(connection.to) === text(targetId) && connection.disabled !== true)
            .map((connection) => index.get(text(connection.from)))
            .filter(Boolean);
    }

    function collectAnalysisInputs(analysisNode, nodes, connections, options) {
        if (!analysisNode) return [];
        return flattenInputs(incomingNodes(analysisNode.id, nodes, connections), nodes, options);
    }

    function ownerOfInput(input) {
        return text(input?.asset?.owner || input?.data?.owner || input?.data?.classification?.owner).toLowerCase();
    }

    function validateAnalysisInputs(operationInput, inputs) {
        const operation = normalizeOperation(operationInput);
        const errors = [];
        const warnings = [];
        if (!OPERATION_META[operation]) errors.push(`未知分析操作：${text(operationInput) || '空'}`);
        if (!Array.isArray(inputs) || !inputs.length) errors.push('没有连入可分析的素材或文档。');
        const competitorInputs = list(inputs).filter((input) => ownerOfInput(input) === 'competitor');
        if ((operation === 'product_profile' || operation === 'product_enrichment') && competitorInputs.length) {
            errors.push(`检测到 ${competitorInputs.length} 个竞品素材；竞品不得作为我品事实来源。`);
        }
        const unclassified = list(inputs).filter((input) => input?.asset && ['unclassified', ''].includes(ownerOfInput(input)));
        if (unclassified.length) warnings.push(`${unclassified.length} 个素材尚未分类，分析结果必须保持待复核。`);
        if (operation === 'product_enrichment' && !list(inputs).some((input) => input.document)) {
            warnings.push('未在输入中找到产品介绍文档，将由调用方提供的 current_document 作为基线。');
        }
        return { ok: errors.length === 0, errors, warnings, operation };
    }

    function currentDocumentPayload(input) {
        const source = isPlainObject(input) ? input : {};
        const document = isPlainObject(source.document) ? source.document
            : isPlainObject(source.data?.document) ? source.data.document
                : source;
        const structured = isPlainObject(document.structured) ? document.structured
            : isPlainObject(document.data) ? document.data
                : {};
        const manualOverrides = isPlainObject(source.manualOverrides) ? source.manualOverrides
            : isPlainObject(source.data?.manualOverrides) ? source.data.manualOverrides
                : isPlainObject(document.manualOverrides) ? document.manualOverrides
                    : {};
        return {
            data: clone(structured),
            markdown: text(document.markdown),
            manualOverrides: clone(manualOverrides),
            revision: Math.max(0, Number(source.revision ?? document.revision ?? document.version) || 0),
            document_id: text(document.document_id || document.documentId),
            document_kind: normalizeDocumentKind(document.document_kind || document.documentKind || source.data?.documentKind),
            title: text(document.title || source.title),
            evidence_refs: clone(document.evidence_refs || source.evidenceRefs || source.evidence_refs || []),
            conversion_records: clone(document.conversion_records || source.conversionRecords || source.conversion_records || [])
        };
    }

    function currentDocumentFromInputs(inputs) {
        const candidates = list(inputs).filter((input) => input?.document);
        const product = candidates.find((input) => normalizeDocumentKind(input.document.document_kind || input.data?.documentKind) === 'product-profile');
        const selected = product || candidates[0];
        return selected ? currentDocumentPayload(selected) : null;
    }

    function buildAnalysisRequest(analysisNode, inputsInput, options) {
        const opts = isPlainObject(options) ? options : {};
        const operation = normalizeOperation(opts.operation || analysisNode?.data?.manualOperation || analysisNode?.operation);
        const inputs = clone(Array.isArray(inputsInput) ? inputsInput : []);
        const validation = validateAnalysisInputs(operation, inputs);
        if (!validation.ok) throw new Error(validation.errors.join('；'));
        const currentDocumentCandidate = opts.current_document || opts.currentDocument || currentDocumentFromInputs(inputs);
        const currentDocument = isPlainObject(currentDocumentCandidate) ? clone(currentDocumentCandidate) : {};
        return {
            operation,
            inputs,
            current_document: currentDocument,
            node_id: text(analysisNode?.id || opts.node_id),
            revision: Math.max(0, Number(analysisNode?.revision ?? opts.revision) || 0),
            provider: text(opts.provider || analysisNode?.data?.provider),
            model: text(opts.model || analysisNode?.data?.model),
            instruction: text(opts.instruction || analysisNode?.data?.instruction) || operationInstruction(operation),
            input_role: text(opts.input_role || opts.inputRole || analysisNode?.data?.inputRole) || 'auto',
            warnings: validation.warnings
        };
    }

    async function responseError(response, fallback) {
        let body = null;
        try { body = await response.clone().json(); } catch (_) { /* use response text */ }
        if (body) return text(body.detail?.message || body.detail || body.error?.message || body.error || body.message) || fallback;
        try { return text(await response.text()) || fallback; } catch (_) { return fallback; }
    }

    async function requestAnalysis(payload, options) {
        const opts = isPlainObject(options) ? options : {};
        const fetchImpl = opts.fetch || global.fetch;
        if (typeof fetchImpl !== 'function') throw new Error('当前环境不支持网络请求。');
        const endpoint = text(opts.endpoint) || DEFAULT_ANALYSIS_ENDPOINT;
        const wirePayload = clone(payload || {});
        const timeoutMs = Math.max(30000, Number(opts.timeoutMs) || 180000);
        const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
        let timeoutId = null;
        let removeExternalAbort = null;
        if (controller && opts.signal) {
            const abort = () => controller.abort();
            if (opts.signal.aborted) abort();
            else if (typeof opts.signal.addEventListener === 'function') {
                opts.signal.addEventListener('abort', abort, { once: true });
                removeExternalAbort = () => opts.signal.removeEventListener?.('abort', abort);
            }
        }
        if (controller && typeof global.setTimeout === 'function') timeoutId = global.setTimeout(() => controller.abort(), timeoutMs);
        delete wirePayload.warnings;
        try {
            const response = await fetchImpl(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
                body: JSON.stringify(wirePayload),
                signal: controller?.signal || opts.signal
            });
            if (!response.ok) throw new Error(await responseError(response, `赛马分析失败（HTTP ${response.status}）`));
            let result;
            try { result = await response.json(); } catch (_) { throw new Error('赛马分析接口返回了无法解析的结果。'); }
            if (!isPlainObject(result)) throw new Error('赛马分析接口返回格式错误。');
            return result;
        } catch (error) {
            if (controller?.signal?.aborted && !opts.signal?.aborted) {
                throw new Error(`赛马分析超过 ${Math.round(timeoutMs / 1000)} 秒仍未返回。请检查网络或模型配置后重试。`);
            }
            throw error;
        } finally {
            if (timeoutId !== null) global.clearTimeout?.(timeoutId);
            removeExternalAbort?.();
        }
    }

    function analysisResultToDocumentData(resultInput, analysisNode, options) {
        const result = isPlainObject(resultInput) ? resultInput : {};
        const opts = isPlainObject(options) ? options : {};
        const operation = normalizeOperation(result.operation || analysisNode?.data?.manualOperation || opts.operation);
        const meta = OPERATION_META[operation];
        if (!meta) throw new Error(`无法识别分析结果 operation：${text(result.operation) || '空'}`);
        const previous = opts.previousDocument?.data?.document || opts.previousDocument || null;
        const previousVersion = Math.max(0, Number(previous?.version) || 0);
        const markdown = text(result.markdown || result.data?.markdown || result.data?.content);
        const structured = clone(result.data?.structured || result.data || {});
        if (isPlainObject(structured)) {
            delete structured.markdown;
            delete structured.content;
        }
        return {
            document_id: text(opts.documentId || previous?.document_id) || uid('document'),
            document_kind: meta.documentKind,
            title: text(result.title || result.data?.title || opts.title) || meta.documentTitle,
            markdown,
            structured,
            evidence_refs: clone(result.evidence_refs || result.evidenceRefs || []),
            conversion_records: clone(result.conversion_records || result.conversionRecords || []),
            warnings: [...list(result.warnings).map(text).filter(Boolean), ...list(opts.warnings).map(text).filter(Boolean)],
            version: Math.max(previousVersion + 1, Number(result.version) || 1),
            source_operation: operation,
            source_node_id: text(analysisNode?.id || opts.sourceNodeId),
            source_revision: Math.max(0, Number(analysisNode?.revision ?? opts.sourceRevision) || 0),
            provider: text(result.provider || opts.provider),
            model: text(result.model || opts.model),
            source_count: Math.max(0, Number(result.source_count || opts.sourceCount) || 0),
            result_status: text(result.status),
            analysis_revision: Math.max(0, Number(result.revision) || 0),
            image_count: Math.max(0, Number(result.image_count) || 0),
            requires_manual_acceptance: result.requires_manual_acceptance !== false,
            protected_manual_paths: clone(result.protected_manual_paths || result.protectedManualPaths || []),
            generated_at: text(result.generated_at || result.generatedAt) || nowIso(),
            diff: clone(result.diff || result.data?.diff || null)
        };
    }

    function analysisResultToDocumentNode(result, analysisNode, options) {
        const opts = isPlainObject(options) ? options : {};
        const documentData = analysisResultToDocumentData(result, analysisNode, opts);
        const sourceX = Number(analysisNode?.x) || 0;
        const sourceY = Number(analysisNode?.y) || 0;
        return createDocumentNode(documentData, {
            x: Number.isFinite(Number(opts.x)) ? Number(opts.x) : sourceX + (Number(analysisNode?.w) || 330) + 120,
            y: Number.isFinite(Number(opts.y)) ? Number(opts.y) : sourceY,
            status: 'review',
            sourceNodeId: analysisNode?.id,
            sourceRevision: analysisNode?.revision,
            operation: documentData.source_operation,
            provider: documentData.provider,
            model: documentData.model
        });
    }

    function attachDocumentCandidate(documentNodeInput, result, analysisNode, options) {
        const node = clone(documentNodeInput);
        if (!isDocumentNode(node)) throw new Error('目标节点不是赛马文档节点。');
        const candidateDocument = analysisResultToDocumentData(result, analysisNode, { ...options, previousDocument: node });
        const candidate = {
            candidate_id: uid('candidate'),
            status: 'review',
            created_at: nowIso(),
            parent_revision: Math.max(0, Number(node.revision) || 0),
            document: candidateDocument,
            diff: clone(candidateDocument.diff)
        };
        node.data = clone(node.data || {});
        node.data.candidates = [...list(node.data.candidates), candidate];
        node.status = 'review';
        node.updatedAt = nowIso();
        node.summary = `收到文档 v${candidateDocument.version} 候选，确认前不会替换当前版本。`;
        return { node, candidate };
    }

    function acceptDocumentCandidate(documentNodeInput, candidateId) {
        const node = clone(documentNodeInput);
        if (!isDocumentNode(node)) throw new Error('目标节点不是赛马文档节点。');
        const candidates = list(node.data?.candidates);
        const index = candidates.findIndex((candidate) => text(candidate?.candidate_id) === text(candidateId));
        if (index < 0) throw new Error('未找到待确认的文档候选。');
        const candidate = candidates[index];
        const before = clone(node.data?.document || null);
        node.history = [...list(node.history), {
            revision: Math.max(0, Number(node.revision) || 0),
            reason: 'before_accept_manual_candidate',
            createdAt: nowIso(),
            data: before
        }].slice(-50);
        node.data.document = clone(candidate.document);
        node.data.documentKind = normalizeDocumentKind(candidate.document?.document_kind);
        node.data.candidates = candidates.filter((_, itemIndex) => itemIndex !== index);
        node.evidenceRefs = clone(candidate.document?.evidence_refs || []);
        node.revision = Math.max(Number(node.revision) || 0, Number(candidate.document?.version) || 0) + 1;
        node.status = 'review';
        node.updatedAt = nowIso();
        node.summary = `已采用候选版本，当前 r${node.revision}，等待人工确认。`;
        return node;
    }

    function isManualGroup(node) {
        return Boolean(node && node.type === 'group' && (
            text(node.saimaGroupKind)
            || text(node.data?.saimaGroupKind)
            || node.data?.manualKind === 'group'
        ));
    }

    function isManualNode(node) {
        return isAssetNode(node) || isDocumentNode(node) || isAnalysisNode(node) || isManualGroup(node);
    }

    function isSemanticEndpoint(node) {
        return isManualNode(node);
    }

    function defaultRelation(fromNode, toNode) {
        if (isAnalysisNode(fromNode) && isDocumentNode(toNode)) return 'derives';
        if ((isAssetNode(fromNode) || isDocumentNode(fromNode) || isManualGroup(fromNode))
            && (isAnalysisNode(toNode) || isDocumentNode(toNode))) {
            return 'supports';
        }
        return 'leads_to';
    }

    function semanticConnection(fromId, toId, relation, options) {
        const opts = isPlainObject(options) ? options : {};
        const normalizedRelation = ['supports', 'contradicts', 'derives', 'requires', 'leads_to'].includes(text(relation)) ? text(relation) : 'supports';
        return {
            id: text(opts.id) || uid('saima-edge'),
            from: text(fromId),
            to: text(toId),
            channel: SEMANTIC_CHANNEL,
            relation: normalizedRelation,
            label: text(opts.label) || ({ supports: '支持', contradicts: '冲突', derives: '推导', requires: '依赖', leads_to: '流向' }[normalizedRelation])
        };
    }

    async function runAnalysis(analysisNode, context) {
        const ctx = isPlainObject(context) ? context : {};
        if (!isAnalysisNode(analysisNode)) throw new Error('当前节点不是赛马手动分析节点。');
        const inputs = Array.isArray(ctx.inputs)
            ? flattenInputs(ctx.inputs, ctx.nodes || ctx.inputs, ctx)
            : collectAnalysisInputs(analysisNode, ctx.nodes || [], ctx.connections || [], ctx);
        const request = buildAnalysisRequest(analysisNode, inputs, ctx);
        const result = await requestAnalysis(request, ctx);
        const documentNode = analysisResultToDocumentNode(result, analysisNode, {
            ...ctx,
            warnings: request.warnings,
            sourceCount: result.source_count ?? inputs.length
        });
        return {
            operation: request.operation,
            inputs,
            request,
            result,
            documentNode,
            connection: semanticConnection(analysisNode.id, documentNode.id, 'derives')
        };
    }

    async function runDocumentEnrichment(documentNode, context) {
        const ctx = isPlainObject(context) ? context : {};
        if (!isDocumentNode(documentNode)
            || normalizeDocumentKind(documentNode.data?.documentKind || documentNode.data?.document?.document_kind) !== 'product-profile') {
            throw new Error('\u53ea\u80fd\u5bf9\u6211\u54c1\u4ea7\u54c1\u4ecb\u7ecd\u6587\u6863\u6267\u884c\u8bc1\u636e\u8865\u5145\u3002');
        }
        const inputs = Array.isArray(ctx.inputs)
            ? flattenInputs(ctx.inputs, ctx.nodes || ctx.inputs, ctx)
            : flattenInputs(incomingNodes(documentNode.id, ctx.nodes || [], ctx.connections || []), ctx.nodes || [], ctx);
        const currentDocument = currentDocumentPayload(documentNode);
        const analysisNode = createProductEnrichmentNode({
            id: text(ctx.analysisNodeId) || (text(documentNode.id) + '-enrichment'),
            x: Number(documentNode.x) || 0,
            y: Number(documentNode.y) || 0,
            revision: Math.max(0, Number(documentNode.revision) || 0),
            data: { provider: text(ctx.provider), model: text(ctx.model) }
        });
        const request = buildAnalysisRequest(analysisNode, inputs, { ...ctx, currentDocument });
        const result = await requestAnalysis(request, ctx);
        const attached = attachDocumentCandidate(documentNode, result, analysisNode, {
            ...ctx,
            previousDocument: documentNode,
            warnings: request.warnings,
            sourceCount: result.source_count ?? inputs.length
        });
        return {
            operation: request.operation,
            inputs,
            request,
            result,
            documentNode: attached.node,
            candidate: attached.candidate
        };
    }
    function filesFromDataTransfer(dataTransfer) {
        if (!dataTransfer) return [];
        const direct = Array.from(dataTransfer.files || []).filter(Boolean);
        if (direct.length) return direct;
        return Array.from(dataTransfer.items || [])
            .filter((item) => item && item.kind === 'file')
            .map((item) => item.getAsFile?.())
            .filter(Boolean);
    }

    function splitSupportedFiles(files, maxFiles) {
        const limit = Math.max(1, Number(maxFiles) || DEFAULT_MAX_FILES);
        const all = list(files);
        const supported = [];
        const rejected = [];
        all.forEach((file) => {
            if (!isSupportedFile(file)) rejected.push({ file, reason: 'unsupported_type' });
            else if (supported.length >= limit) rejected.push({ file, reason: 'file_limit' });
            else supported.push(file);
        });
        return { supported, rejected };
    }

    function hasSupportedDrop(dataTransfer) {
        const files = filesFromDataTransfer(dataTransfer);
        if (files.length) return files.some(isSupportedFile);
        if (Array.from(dataTransfer?.types || []).includes('Files')) return true;
        return Array.from(dataTransfer?.items || []).some((item) => item?.kind === 'file' && (
            text(item.type).startsWith('image/') || /(?:pdf|word|excel|spreadsheet|csv|text|json)/i.test(text(item.type))
        ));
    }

    async function uploadDroppedFiles(filesInput, options) {
        const opts = isPlainObject(options) ? options : {};
        const fetchImpl = opts.fetch || global.fetch;
        if (typeof fetchImpl !== 'function') throw new Error('当前环境不支持文件上传。');
        const split = splitSupportedFiles(filesInput, opts.maxFiles);
        if (!split.supported.length) return { files: [], uploaded: [], assets: [], rejected: split.rejected, warnings: ['没有可导入的支持文件。'] };
        const form = new FormData();
        split.supported.forEach((file) => form.append('files', file));
        const response = await fetchImpl(text(opts.endpoint) || DEFAULT_UPLOAD_ENDPOINT, { method: 'POST', body: form, signal: opts.signal });
        if (!response.ok) throw new Error(await responseError(response, `素材上传失败（HTTP ${response.status}）`));
        let payload;
        try { payload = await response.json(); } catch (_) { throw new Error('素材上传接口返回了无法解析的结果。'); }
        const uploaded = Array.isArray(payload?.files) ? payload.files
            : Array.isArray(payload?.assets) ? payload.assets
                : Array.isArray(payload?.supplements) ? payload.supplements
                    : [];
        if (uploaded.length !== split.supported.length && opts.allowPartial !== true) {
            throw new Error(`素材上传返回数量不一致：提交 ${split.supported.length}，返回 ${uploaded.length}。`);
        }
        const assets = [];
        for (let index = 0; index < uploaded.length; index += 1) {
            const file = split.supported[index];
            const item = isPlainObject(uploaded[index]) ? clone(uploaded[index]) : {};
            if (!item.source_modified_at && Number(file?.lastModified)) item.source_modified_at = new Date(Number(file.lastModified)).toISOString();
            if (!item.source_relative_path && text(file?.webkitRelativePath)) item.source_relative_path = text(file.webkitRelativePath);
            if (!fingerprintValue(item.fingerprint || item.sha256)) item.fingerprint = await sha256File(file);
            assets.push(normalizeAssetRecord(item, file, opts.assetDefaults));
        }
        const warnings = clone(payload?.warnings || []);
        if (split.rejected.length) warnings.push(`${split.rejected.length} 个文件因类型不支持或超过数量上限未导入。`);
        return { files: split.supported, uploaded, assets, rejected: split.rejected, warnings, payload };
    }

    function createAssetNodesFromUpload(uploadResult, point, options) {
        const opts = isPlainObject(options) ? options : {};
        const assets = Array.isArray(uploadResult?.assets) ? uploadResult.assets : [];
        const origin = isPlainObject(point) ? point : { x: 0, y: 0 };
        const columns = Math.max(1, Math.min(4, Number(opts.columns) || Math.ceil(Math.sqrt(Math.max(1, assets.length)))));
        const gapX = Math.max(260, Number(opts.gapX) || 330);
        const gapY = Math.max(200, Number(opts.gapY) || 300);
        return assets.map((asset, index) => createAssetNode(asset, {
            ...opts.assetDefaults,
            x: Number(origin.x) + (index % columns) * gapX,
            y: Number(origin.y) + Math.floor(index / columns) * gapY
        }));
    }

    async function handleDrop(dataTransfer, point, options) {
        const opts = isPlainObject(options) ? options : {};
        const files = filesFromDataTransfer(dataTransfer);
        const uploadResult = await uploadDroppedFiles(files, opts);
        return { ...uploadResult, nodes: createAssetNodesFromUpload(uploadResult, point, opts) };
    }

    const api = {
        WORKFLOW,
        NODE_SCHEMA_VERSION,
        SEMANTIC_CHANNEL,
        FORM_NODE_TYPE,
        TRANSFORM_NODE_TYPE,
        LEGACY_ASSET_NODE_TYPE,
        LEGACY_DOCUMENT_NODE_TYPE,
        DEFAULT_ANALYSIS_ENDPOINT,
        DEFAULT_UPLOAD_ENDPOINT,
        DEFAULT_MAX_FILES,
        IMAGE_EXTENSIONS,
        PDF_EXTENSIONS,
        SPREADSHEET_EXTENSIONS,
        DOCUMENT_EXTENSIONS,
        SUPPORTED_EXTENSIONS,
        ACCEPT,
        OPERATION_META,
        DOCUMENT_KIND_META,
        escapeHtml,
        escapeAttr,
        extensionOf,
        fileKind,
        isSupportedFile,
        inferDocumentType,
        normalizeStatus,
        statusLabel,
        normalizeOperation,
        operationMeta,
        operationLabel,
        operationInstruction,
        selectChatProvider,
        selectChatConfig,
        normalizeAssetRecord,
        normalizeDocumentKind,
        isAssetNode,
        isManualGroup,
        isManualNode,
        isSemanticEndpoint,
        defaultRelation,
        isDocumentNode,
        isAnalysisNode,
        createAssetNode,
        createDocumentNode,
        createAnalysisNode,
        createProductProfileNode,
        createProductEnrichmentNode,
        createCompetitorAnalysisNode,
        createVisualStyleAnalysisNode,
        productProfileViewModel,
        documentOverviewHtml,
        renderDocumentOverview,
        renderNodeBodyHtml,
        renderNodeBody,
        flattenInputs,
        incomingNodes,
        collectAnalysisInputs,
        validateAnalysisInputs,
        currentDocumentFromInputs,
        currentDocumentPayload,
        buildAnalysisRequest,
        requestAnalysis,
        analysisResultToDocumentData,
        analysisResultToDocumentNode,
        attachDocumentCandidate,
        acceptDocumentCandidate,
        semanticConnection,
        runAnalysis,
        runDocumentEnrichment,
        filesFromDataTransfer,
        splitSupportedFiles,
        hasSupportedDrop,
        sha256File,
        uploadDroppedFiles,
        createAssetNodesFromUpload,
        handleDrop
    };

    global.SaimaManualWorkflow = Object.freeze(api);
})(typeof window !== 'undefined' ? window : globalThis);


