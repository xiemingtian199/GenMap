/**
 * Infinite Canvas - Saima workflow frontend domain/UI helper.
 *
 * This file intentionally has no dependency on canvas.js globals. Integration contract:
 *
 * 1. Load this script and saima-workflow.css on the classic canvas page.
 * 2. Create a workflow with SaimaWorkflow.createTemplate(options), append its nodes and
 *    connections, and merge template.settings into canvas.settings.
 * 3. Treat node types "saima-form" and "saima-transform" as normal draggable nodes.
 *    Render their body with renderNodeBody(node, callbacks). The returned value is a DOM node.
 * 4. Connections whose channel is "saima" are semantic-only. Keep them during save/load and
 *    rendering, but exclude them from generator input collection and ordinary cascade execution.
 * 5. Open the structured editor with openInspector(node, context). context may provide:
 *      nodes, connections, validateNode(candidate, meta), onChange(node, meta),
 *      onConfirm(node, meta), onStatusChange(node, meta), onStale(ids, meta),
 *      onClose(node), render(), scheduleSave(), closeOnSave and historyLimit.
 * 6. Before image generation call extractGeneratorPayload(taskNode, context). Never fall back
 *    to unreferenced generation when result.ok is false. context accepts task/taskId, assets,
 *    references, links/link, gates, productId, provider, model and promptContext.
 *
 * All stored Saima nodes share these stable fields:
 * schemaVersion, stage, status, data, evidenceRefs, manualOverrides, revision,
 * upstreamRevisions and history.
 */
(function initSaimaWorkflow(global) {
    'use strict';

    const WORKFLOW = 'saima-v1';
    const WORKFLOW_VERSION = '1.0';
    const NODE_SCHEMA_VERSION = '1.0';
    const SEMANTIC_CHANNEL = 'saima';
    const NODE_TYPES = Object.freeze({ FORM: 'saima-form', TRANSFORM: 'saima-transform' });

    const STATUS_META = Object.freeze({
        empty: Object.freeze({ label: '空白', tone: 'neutral' }),
        draft: Object.freeze({ label: '草稿', tone: 'info' }),
        review: Object.freeze({ label: '待复核', tone: 'warning' }),
        confirmed: Object.freeze({ label: '已确认', tone: 'success' }),
        stale: Object.freeze({ label: '已过期', tone: 'danger' }),
        running: Object.freeze({ label: '运行中', tone: 'running' }),
        failed: Object.freeze({ label: '失败', tone: 'danger' }),
        completed: Object.freeze({ label: '已完成', tone: 'success' })
    });

    const STATUS_ALIASES = Object.freeze({
        blank: 'empty',
        pending: 'review',
        pending_review: 'review',
        confirmed: 'confirmed',
        approved: 'confirmed',
        outdated: 'stale',
        complete: 'completed',
        done: 'completed',
        completed: 'completed',
        error: 'failed'
    });

    const RELATION_META = Object.freeze({
        supports: Object.freeze({ label: '支持', description: '上游证据支持下游判断' }),
        contradicts: Object.freeze({ label: '冲突', description: '上游证据与下游判断冲突' }),
        derives: Object.freeze({ label: '推导', description: '下游结果由上游内容推导' }),
        requires: Object.freeze({ label: '依赖', description: '下游执行前必须满足上游条件' }),
        leads_to: Object.freeze({ label: '流向', description: '流程从上游进入下游' })
    });

    const STAGE_LABELS = Object.freeze({
        materials: '素材输入',
        material_parse: '素材解析',
        product_facts: '产品事实',
        hypothesis_synthesis: '假设生成',
        link_hypotheses: '链接核心假设',
        selling_visual_synthesis: '卖点与视觉生成',
        selling_visual: '卖点与视觉方向',
        task_compilation: '页面任务规划',
        page_tasks: '页面任务',
        generation_tasks: '\u6587\u6848\u4e0e\u63d0\u793a\u8bcd',
        prompt_compilation: '提示词编译'
    });
    const OPERATION_ALIASES = Object.freeze({
        parse_assets: 'parse_assets',
        material_parse: 'parse_assets',
        extract_facts: 'extract_facts',
        fact_extract: 'extract_facts',
        generate_hypotheses: 'generate_hypotheses',
        hypothesis_generate: 'generate_hypotheses',
        generate_selling_visual: 'generate_selling_visual',
        visual_summarize: 'generate_selling_visual',
        compile_tasks: 'compile_tasks',
        task_plan: 'compile_tasks',
        compile_prompts: 'compile_prompts',
        copy_prompt_generate: 'compile_prompts'
    });

    const STAGE_ALIAS_LABELS = Object.freeze({
        'material-parse': STAGE_LABELS.material_parse,
        'fact-extract': '\u4e8b\u5b9e\u63d0\u53d6', fact_extract: '\u4e8b\u5b9e\u63d0\u53d6'
    });

    const UNSAFE_JSON_KEYS = new Set(['__proto__', 'prototype', 'constructor']);
    let activeInspector = null;

    function isPlainObject(value) {
        if (!value || Object.prototype.toString.call(value) !== '[object Object]') return false;
        const proto = Object.getPrototypeOf(value);
        return proto === Object.prototype || proto === null;
    }

    function clone(value) {
        if (Array.isArray(value)) return value.map(clone);
        if (isPlainObject(value)) {
            const result = {};
            Object.keys(value).forEach((key) => { result[key] = clone(value[key]); });
            return result;
        }
        return value;
    }

    function stableValue(value) {
        if (Array.isArray(value)) return value.map(stableValue);
        if (isPlainObject(value)) {
            const result = {};
            Object.keys(value).sort().forEach((key) => { result[key] = stableValue(value[key]); });
            return result;
        }
        return value;
    }

    function stableStringify(value, spacing) {
        return JSON.stringify(stableValue(value), null, spacing);
    }

    function valuesEqual(left, right) {
        return stableStringify(left) === stableStringify(right);
    }

    function text(value) {
        return value == null ? '' : String(value).trim();
    }

    function list(value) {
        if (Array.isArray(value)) return value;
        if (value == null || value === '') return [];
        return [value];
    }

    function uniqueStrings(values) {
        const seen = new Set();
        const result = [];
        list(values).forEach((value) => {
            const item = text(value);
            if (!item || seen.has(item)) return;
            seen.add(item);
            result.push(item);
        });
        return result;
    }

    function nowIso() {
        return new Date().toISOString();
    }

    function normalizeStatus(value) {
        const key = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        if (STATUS_META[key]) return key;
        return STATUS_ALIASES[key] || 'empty';
    }

    function statusLabel(value) {
        return STATUS_META[normalizeStatus(value)].label;
    }

    function statusClass(value) {
        return `saima-status--${normalizeStatus(value)}`;
    }

    function normalizeRelation(value) {
        const key = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        return RELATION_META[key] ? key : 'leads_to';
    }

    function normalizeOperation(value) {
        const key = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        return OPERATION_ALIASES[key] || key;
    }

    function relationLabel(value) {
        return RELATION_META[normalizeRelation(value)].label;
    }

    function relationClass(value) {
        return `saima-relation--${normalizeRelation(value)}`;
    }

    function isSemanticConnection(connection) {
        return Boolean(connection && (connection.channel === SEMANTIC_CHANNEL || connection.channel === 'semantic'));
    }

    function composeHypothesis(input) {
        const hypothesis = isPlainObject(input) ? input : {};
        const persona = text(hypothesis.persona) || '某类人';
        const state = text(hypothesis.state) || '某种状态';
        const scene = text(hypothesis.scene) || '某种场景';
        const trigger = text(hypothesis.trigger) || '某个触发事件';
        const job = text(hypothesis.job) || '某项任务';
        const risk = text(hypothesis.risk) || '某种风险';
        const price = text(hypothesis.acceptable_price || hypothesis.acceptablePrice) || '某个价格';
        const solution = text(hypothesis.solution) || '某种解决方案';
        return `${persona}，在${state}和${scene}下，因为${trigger}，想完成${job}，但担心${risk}，因此愿意用${price}购买${solution}。`;
    }

    function emptyHypothesis() {
        const hypothesis = {
            persona: '',
            state: '',
            scene: '',
            trigger: '',
            job: '',
            risk: '',
            acceptable_price: '',
            solution: ''
        };
        return { ...hypothesis, sentence: composeHypothesis(hypothesis), evidenceRefs: [], gaps: [] };
    }


    function syncHypothesisSentences(data) {
        if (!isPlainObject(data) || !Array.isArray(data.links)) return data;
        data.links.forEach((link) => {
            if (!isPlainObject(link) || !isPlainObject(link.hypothesis)) return;
            const sentence = composeHypothesis(link.hypothesis);
            link.hypothesis.sentence = sentence;
            link.hypothesis_sentence = sentence;
        });
        return data;
    }
    function safeIdentifier(value, fallback) {
        const normalized = text(value)
            .replace(/[^\p{L}\p{N}_-]+/gu, '-')
            .replace(/^-+|-+$/g, '')
            .slice(0, 80);
        return normalized || fallback;
    }

    function nodeBase(options) {
        const source = isPlainObject(options) ? options : {};
        const type = source.type === NODE_TYPES.TRANSFORM ? NODE_TYPES.TRANSFORM : NODE_TYPES.FORM;
        const data = isPlainObject(source.data) ? clone(source.data) : {};
        return {
            id: text(source.id),
            type,
            x: Number.isFinite(Number(source.x)) ? Number(source.x) : 0,
            y: Number.isFinite(Number(source.y)) ? Number(source.y) : 0,
            w: Number.isFinite(Number(source.w)) ? Number(source.w) : (type === NODE_TYPES.TRANSFORM ? 310 : 340),
            h: Number.isFinite(Number(source.h)) ? Number(source.h) : (type === NODE_TYPES.TRANSFORM ? 238 : 276),
            title: text(source.title) || (type === NODE_TYPES.TRANSFORM ? '赛马处理' : '赛马表单'),
            summary: text(source.summary),
            schemaVersion: text(source.schemaVersion) || NODE_SCHEMA_VERSION,
            stage: text(source.stage) || 'materials',
            status: normalizeStatus(source.status),
            data,
            evidenceRefs: Array.isArray(source.evidenceRefs) ? clone(source.evidenceRefs) : [],
            manualOverrides: isPlainObject(source.manualOverrides) ? clone(source.manualOverrides) : {},
            revision: Math.max(0, Number(source.revision) || 0),
            upstreamRevisions: isPlainObject(source.upstreamRevisions) ? clone(source.upstreamRevisions) : {},
            history: Array.isArray(source.history) ? clone(source.history) : [],
            staleInfo: isPlainObject(source.staleInfo) ? clone(source.staleInfo) : null,
            createdAt: text(source.createdAt) || nowIso(),
            updatedAt: text(source.updatedAt) || text(source.createdAt) || nowIso()
        };
    }

    function normalizeNode(node) {
        const normalized = nodeBase(node);
        Object.keys(node || {}).forEach((key) => {
            if (!(key in normalized)) normalized[key] = clone(node[key]);
        });
        return normalized;
    }

    function ensureNodeSchema(node) {
        if (!isPlainObject(node)) throw new TypeError('Saima node must be an object.');
        const normalized = normalizeNode(node);
        Object.keys(normalized).forEach((key) => { node[key] = normalized[key]; });
        return node;
    }

    function createFormNode(options) {
        return nodeBase({ ...(isPlainObject(options) ? options : {}), type: NODE_TYPES.FORM });
    }

    function createTransformNode(options) {
        return nodeBase({ ...(isPlainObject(options) ? options : {}), type: NODE_TYPES.TRANSFORM });
    }

    function createTemplate(options) {
        const opts = isPlainObject(options) ? options : {};
        const origin = isPlainObject(opts.origin) ? opts.origin : {};
        const originX = Number.isFinite(Number(origin.x)) ? Number(origin.x) : 360;
        const originY = Number.isFinite(Number(origin.y)) ? Number(origin.y) : 760;
        const gap = Number.isFinite(Number(opts.columnGap)) ? Math.max(300, Number(opts.columnGap)) : 380;
        const prefix = safeIdentifier(opts.idPrefix || 'saima', 'saima');
        const productId = text(opts.productId || opts.product_id);
        const linkSeeds = Array.isArray(opts.links) && opts.links.length
            ? opts.links
            : Array.from({ length: Math.max(1, Math.min(12, Number(opts.linkCount) || 1)) }, (_, index) => ({
                link_id: `L${String(index + 1).padStart(2, '0')}`,
                order: index + 1,
                name: `链接${index + 1}`
            }));

        const links = linkSeeds.map((seed, index) => {
            const rawHypothesis = isPlainObject(seed.hypothesis) ? clone(seed.hypothesis) : emptyHypothesis();
            rawHypothesis.sentence = composeHypothesis(rawHypothesis);
            return {
                link_id: text(seed.link_id || seed.linkId) || `L${String(index + 1).padStart(2, '0')}`,
                order: Number(seed.order) || index + 1,
                name: text(seed.name) || `链接${index + 1}`,
                direction: text(seed.direction),
                hypothesis: rawHypothesis,
                hypothesis_sentence: composeHypothesis(rawHypothesis),
                evidenceRefs: Array.isArray(seed.evidenceRefs) ? clone(seed.evidenceRefs) : [],
                gaps: Array.isArray(seed.gaps) ? clone(seed.gaps) : []
            };
        });

        const visualLinks = links.map((link) => ({
            link_id: link.link_id,
            core_claim_ids: [],
            supporting_claim_ids: [],
            selling_points: [],
            visual_direction: {
                atmosphere: '',
                primary_color: '',
                secondary_color: '',
                lighting: '',
                background_elements: [],
                information_components: []
            }
        }));

        const idFor = (slug, type, index) => {
            if (typeof opts.idFactory === 'function') {
                const custom = opts.idFactory({ slug, type, index, prefix });
                if (text(custom)) return text(custom);
            }
            return `${prefix}-${slug}`;
        };

        const specs = [
            {
                slug: 'materials', type: NODE_TYPES.FORM, stage: 'materials', title: '01 素材输入',
                summary: '扫描产品目录并完成我品、竞品、平台素材分类。',
                data: {
                    productRoot: '', assets: [], conversions: [],
                    gate: { id: 'gate-1', label: '素材分类确认', status: 'review', confirmedAt: null }
                }
            },
            {
                slug: 'material-parse', type: NODE_TYPES.TRANSFORM, stage: 'material_parse', title: '02 素材解析',
                summary: '建立指纹与转换记录，PDF 优先 MinerU，Excel 读取完整行。',
                data: { operation: 'parse_assets', inputStages: ['materials'], outputStage: 'product_facts', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'fact-extract', type: NODE_TYPES.TRANSFORM, stage: 'fact-extract', title: '02B \u4e8b\u5b9e\u63d0\u53d6',
                summary: '\u4ece\u6211\u54c1\u8bc1\u636e\u4e2d\u63d0\u53d6\u53ef\u6838\u9a8c\u4e8b\u5b9e\uff0c\u7ade\u54c1\u4ec5\u4fdd\u7559\u53c2\u8003\u7ed3\u6784\u3002',
                data: { operation: 'extract_facts', inputStages: ['material_parse'], outputStage: 'product_facts', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'product-facts', type: NODE_TYPES.FORM, stage: 'product_facts', title: '03 产品基础信息',
                summary: '逐字段绑定我品证据，分开产品事实与消费者卖点。',
                data: {
                    product: { product_id: productId, brand: '', name: '', category: '', is_medical_device: false, primary_skus: [] },
                    facts: [], claims: [],
                    gate: { id: 'gate-2', label: '产品事实与证据确认', status: 'review', confirmedAt: null }
                }
            },
            {
                slug: 'hypothesis-synthesis', type: NODE_TYPES.TRANSFORM, stage: 'hypothesis_synthesis', title: '04 假设生成',
                summary: '按人群、状态、场景、触发、任务、风险、价格和方案生成候选。',
                data: { operation: 'generate_hypotheses', inputStages: ['product_facts'], outputStage: 'link_hypotheses', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'link-hypotheses', type: NODE_TYPES.FORM, stage: 'link_hypotheses', title: '05 链接核心假设',
                summary: '每条链接只保留一个核心假设，并记录证据和缺口。',
                data: {
                    links,
                    gate: { id: 'gate-3', label: '链接策略确认', status: 'review', confirmedAt: null }
                }
            },
            {
                slug: 'selling-visual-synthesis', type: NODE_TYPES.TRANSFORM, stage: 'selling_visual_synthesis', title: '06 卖点与视觉生成',
                summary: '为各链接生成可区分的卖点组合与视觉方向候选。',
                data: { operation: 'generate_selling_visual', inputStages: ['product_facts', 'link_hypotheses'], outputStage: 'selling_visual', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'selling-visual', type: NODE_TYPES.FORM, stage: 'selling_visual', title: '07 卖点与视觉方向',
                summary: '人工确认每条链接的场景、色彩、光感和信息组件。',
                data: {
                    links: visualLinks,
                    gate: { id: 'gate-3', label: '链接策略确认', status: 'review', confirmedAt: null }
                }
            },
            {
                slug: 'task-compilation', type: NODE_TYPES.TRANSFORM, stage: 'task_compilation', title: '08 页面任务规划',
                summary: '编排五张主图、按颜色拆分的 SKU 图和详情页地图。',
                data: { operation: 'compile_tasks', inputStages: ['product_facts', 'link_hypotheses', 'selling_visual'], outputStage: 'page_tasks', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'page-tasks', type: NODE_TYPES.FORM, stage: 'page_tasks', title: '09 页面任务',
                summary: '逐任务核对身份图、证据图、文案、尺寸与风险。',
                data: {
                    product_id: productId,
                    tasks: [],
                    defaults: { main_count: 5, main_size: '1440x1440', detail_size: '1440x1920', sku_split_by_color: true },
                    gate: { id: 'gate-4', label: '页面任务与参考图确认', status: 'review', confirmedAt: null }
                }
            },
            {
                slug: 'prompt-compilation', type: NODE_TYPES.TRANSFORM, stage: 'prompt_compilation', title: '10 提示词编译',
                summary: '确定性合并结构化字段，输出参考图、提示词和生成预览。',
                data: { operation: 'compile_prompts', inputStages: ['page_tasks', 'selling_visual'], outputStage: 'generation_tasks', lastRun: null, diff: null, error: null }
            },
            {
                slug: 'generation-tasks', type: NODE_TYPES.FORM, stage: 'generation_tasks', title: '11 \u6587\u6848\u4e0e\u63d0\u793a\u8bcd',
                summary: '\u9010\u4efb\u52a1\u786e\u8ba4\u53ef\u89c1\u6587\u6848\u3001\u63d0\u793a\u8bcd\u589e\u91cf\u3001\u6a21\u578b\u4e0e\u7248\u672c\u3002',
                data: {
                    product_id: productId,
                    handoff_source: 'phase1_handoff.json',
                    tasks: [],
                    prompt_schema: { visible_copy: true, prompt_delta: true, deterministic_composition: true },
                    gate: { id: 'gate-4', label: '\u6587\u6848\u4e0e\u63d0\u793a\u8bcd\u786e\u8ba4', status: 'review', confirmedAt: null }
                }
            }
        ];

        const nodes = specs.map((spec, index) => {
            const factory = spec.type === NODE_TYPES.TRANSFORM ? createTransformNode : createFormNode;
            return factory({
                ...spec,
                id: idFor(spec.slug, spec.type, index),
                x: originX + (index * gap),
                y: originY + (spec.type === NODE_TYPES.TRANSFORM ? 34 : 0),
                status: index === 0 ? 'empty' : 'empty'
            });
        });

        const bySlug = new Map(specs.map((spec, index) => [spec.slug, nodes[index].id]));
        const edgeSpecs = [
            ['materials', 'material-parse', 'leads_to'],
            ['material-parse', 'fact-extract', 'leads_to'],
            ['fact-extract', 'product-facts', 'derives'],
            ['product-facts', 'hypothesis-synthesis', 'supports'],
            ['hypothesis-synthesis', 'link-hypotheses', 'derives'],
            ['product-facts', 'selling-visual-synthesis', 'supports'],
            ['link-hypotheses', 'selling-visual-synthesis', 'requires'],
            ['selling-visual-synthesis', 'selling-visual', 'derives'],
            ['product-facts', 'task-compilation', 'supports'],
            ['link-hypotheses', 'task-compilation', 'requires'],
            ['selling-visual', 'task-compilation', 'requires'],
            ['task-compilation', 'page-tasks', 'derives'],
            ['selling-visual', 'prompt-compilation', 'supports'],
            ['page-tasks', 'prompt-compilation', 'requires'],
            ['prompt-compilation', 'generation-tasks', 'derives']
        ];
        const connections = edgeSpecs.map(([from, to, relation], index) => ({
            id: `${prefix}-semantic-${String(index + 1).padStart(2, '0')}`,
            from: bySlug.get(from),
            to: bySlug.get(to),
            channel: SEMANTIC_CHANNEL,
            relation,
            label: relationLabel(relation)
        }));

        return {
            settings: {
                workflow: WORKFLOW,
                workflowVersion: WORKFLOW_VERSION,
                productId,
                productRoot: text(opts.productRoot),
                createdAt: nowIso()
            },
            nodes,
            connections,
            viewport: { x: -Math.max(0, originX - 260), y: -Math.max(0, originY - 300), scale: 0.82 }
        };
    }

    function stageLabel(stage) {
        const aliasLabel = STAGE_ALIAS_LABELS[text(stage)];
        if (aliasLabel) return aliasLabel;
        return STAGE_LABELS[text(stage)] || text(stage) || '赛马节点';
    }

    function gateForNode(node) {
        return isPlainObject(node && node.data && node.data.gate) ? node.data.gate : null;
    }

    function nodeItemCount(node) {
        const data = isPlainObject(node && node.data) ? node.data : {};
        const candidates = [data.assets, data.facts, data.links, data.tasks, data.claims, data.conversions];
        const first = candidates.find(Array.isArray);
        return first ? first.length : 0;
    }

    function nodeSummary(node) {
        const normalized = normalizeNode(node || {});
        const gate = gateForNode(normalized);
        return {
            stage: stageLabel(normalized.stage),
            status: normalizeStatus(normalized.status),
            statusLabel: statusLabel(normalized.status),
            revision: normalized.revision,
            summary: normalized.summary || '尚未填写节点摘要。',
            itemCount: nodeItemCount(normalized),
            evidenceCount: normalized.evidenceRefs.length,
            gate: gate ? { id: text(gate.id), label: text(gate.label) || '确认门', status: normalizeStatus(gate.status) } : null,
            staleInfo: normalized.staleInfo
        };
    }

    function el(tag, className, content) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        if (content != null) element.textContent = String(content);
        return element;
    }

    function stopPointer(event) {
        event.stopPropagation();
    }

    function renderNodeBody(node, callbacks) {
        if (typeof document === 'undefined') throw new Error('renderNodeBody requires a browser DOM.');
        ensureNodeSchema(node);
        const actions = isPlainObject(callbacks) ? callbacks : {};
        const info = nodeSummary(node);
        const root = el('div', 'saima-node-body');
        root.dataset.stage = node.stage;
        root.dataset.status = info.status;

        const meta = el('div', 'saima-node-meta');
        const stage = el('span', 'saima-stage-chip', info.stage);
        const status = el('span', `saima-status-chip ${statusClass(info.status)}`, info.statusLabel);
        const revision = el('span', 'saima-revision-chip', `r${info.revision}`);
        meta.append(stage, status, revision);
        root.appendChild(meta);

        root.appendChild(el('p', 'saima-node-summary', info.summary));

        const metrics = el('div', 'saima-node-metrics');
        const itemMetric = el('div', 'saima-node-metric');
        itemMetric.append(el('strong', '', String(info.itemCount)), el('span', '', '结构项'));
        const evidenceMetric = el('div', 'saima-node-metric');
        evidenceMetric.append(el('strong', '', String(info.evidenceCount)), el('span', '', '证据引用'));
        metrics.append(itemMetric, evidenceMetric);
        root.appendChild(metrics);

        if (info.gate) {
            const gate = el('div', 'saima-gate-line');
            gate.append(el('span', 'saima-gate-label', info.gate.label));
            gate.append(el('span', `saima-status-chip ${statusClass(info.gate.status)}`, statusLabel(info.gate.status)));
            root.appendChild(gate);
        }

        if (info.status === 'stale' || info.staleInfo) {
            const stale = el('div', 'saima-stale-note');
            stale.appendChild(el('strong', '', '上游已变化'));
            stale.appendChild(el('span', '', text(info.staleInfo && info.staleInfo.reason) || '请复核并生成新版本，旧版本不会被自动覆盖。'));
            root.appendChild(stale);
        }

        if (text(node.data && node.data.error)) {
            root.appendChild(el('div', 'saima-inline-error', text(node.data.error)));
        }

        const buttons = el('div', 'saima-node-actions');
        const inspect = el('button', 'saima-button saima-button--secondary', info.status === 'empty' ? '填写' : '查看与调整');
        inspect.type = 'button';
        inspect.addEventListener('mousedown', stopPointer);
        inspect.addEventListener('click', (event) => {
            event.stopPropagation();
            if (typeof actions.onInspect === 'function') actions.onInspect(node, event);
            else if (typeof actions.openInspector === 'function') actions.openInspector(node, event);
            else openInspector(node, actions.inspectorContext || actions);
        });
        buttons.appendChild(inspect);

        if (node.type === NODE_TYPES.TRANSFORM && typeof actions.onRun === 'function') {
            const run = el('button', 'saima-button saima-button--primary', info.status === 'running' ? '运行中…' : '生成新版本');
            run.type = 'button';
            run.disabled = info.status === 'running';
            run.addEventListener('mousedown', stopPointer);
            run.addEventListener('click', (event) => { event.stopPropagation(); actions.onRun(node, event); });
            buttons.appendChild(run);
        }

        if (info.status !== 'confirmed' && info.status !== 'completed' && typeof actions.onConfirm === 'function') {
            const confirm = el('button', 'saima-button saima-button--confirm', '确认');
            confirm.type = 'button';
            confirm.addEventListener('mousedown', stopPointer);
            confirm.addEventListener('click', (event) => { event.stopPropagation(); actions.onConfirm(node, event); });
            buttons.appendChild(confirm);
        }
        root.appendChild(buttons);
        return root;
    }

    function assertSafeJson(value, path) {
        if (Array.isArray(value)) {
            value.forEach((item, index) => assertSafeJson(item, `${path}[${index}]`));
            return;
        }
        if (!isPlainObject(value)) return;
        Object.keys(value).forEach((key) => {
            if (UNSAFE_JSON_KEYS.has(key)) throw new Error(`${path} 含有不安全字段 “${key}”`);
            assertSafeJson(value[key], `${path}.${key}`);
        });
    }

    function parseJsonEditor(value, label, shape) {
        const source = String(value || '').trim();
        if (source.length > 1024 * 1024) throw new Error(`${label} 超过 1 MB，无法保存`);
        let parsed;
        try {
            parsed = source ? JSON.parse(source) : (shape === 'array' ? [] : {});
        } catch (error) {
            throw new Error(`${label} JSON 格式错误：${error.message}`);
        }
        if (shape === 'array' && !Array.isArray(parsed)) throw new Error(`${label} 必须是 JSON 数组`);
        if (shape === 'object' && !isPlainObject(parsed)) throw new Error(`${label} 必须是 JSON 对象`);
        assertSafeJson(parsed, label);
        return parsed;
    }

    function collectChangedPaths(before, after, prefix, output) {
        const result = output || [];
        if (valuesEqual(before, after)) return result;
        if (isPlainObject(before) && isPlainObject(after)) {
            const keys = new Set([...Object.keys(before), ...Object.keys(after)]);
            keys.forEach((key) => collectChangedPaths(before[key], after[key], prefix ? `${prefix}.${key}` : key, result));
            return result;
        }
        result.push(prefix || 'value');
        return result;
    }

    function pathValue(source, path) {
        const normalized = text(path);
        if (!normalized) return source;
        const parts = normalized.split('.');
        let current = source;
        for (const part of parts) {
            if (current == null || !Object.prototype.hasOwnProperty.call(Object(current), part)) return null;
            current = current[part];
        }
        return clone(current == null ? null : current);
    }

    function snapshotNode(node) {
        return {
            revision: Math.max(0, Number(node.revision) || 0),
            status: normalizeStatus(node.status),
            title: text(node.title),
            summary: text(node.summary),
            data: clone(node.data || {}),
            evidenceRefs: clone(node.evidenceRefs || []),
            upstreamRevisions: clone(node.upstreamRevisions || {}),
            capturedAt: nowIso()
        };
    }

    function validationMessages(result) {
        if (!result) return [];
        if (Array.isArray(result)) return result.map((item) => text(item && item.message ? item.message : item)).filter(Boolean);
        if (result === true) return [];
        if (result === false) return ['节点未通过确认校验'];
        if (Array.isArray(result.errors)) return validationMessages(result.errors);
        if (text(result.message)) return [text(result.message)];
        return [];
    }

    function closeInspector() {
        if (activeInspector) activeInspector.close();
    }

    function openInspector(node, context) {
        if (typeof document === 'undefined') throw new Error('openInspector requires a browser DOM.');
        ensureNodeSchema(node);
        const ctx = isPlainObject(context) ? context : {};
        if (activeInspector) activeInspector.close();

        const layer = el('div', 'saima-inspector-layer');
        const scrim = el('button', 'saima-inspector-scrim');
        scrim.type = 'button';
        scrim.setAttribute('aria-label', '关闭赛马节点编辑器');
        const drawer = el('aside', 'saima-inspector');
        drawer.setAttribute('role', 'dialog');
        drawer.setAttribute('aria-modal', 'true');
        drawer.setAttribute('aria-label', `${node.title} 编辑器`);

        const header = el('header', 'saima-inspector-header');
        const headerCopy = el('div', 'saima-inspector-heading');
        headerCopy.append(el('span', 'saima-inspector-kicker', stageLabel(node.stage)), el('h2', '', node.title));
        const closeButton = el('button', 'saima-inspector-close', '×');
        closeButton.type = 'button';
        closeButton.setAttribute('aria-label', '关闭');
        header.append(headerCopy, closeButton);
        drawer.appendChild(header);

        const body = el('div', 'saima-inspector-body');
        const form = el('form', 'saima-inspector-form');
        form.noValidate = true;

        const errorBox = el('div', 'saima-inspector-error');
        errorBox.hidden = true;
        form.appendChild(errorBox);

        const isDocumentReader = Boolean(node.data?.manualKind === 'document' && typeof ctx.renderOverview === 'function');
        if (isDocumentReader) drawer.classList.add('saima-inspector--document-reader');

        const field = (labelText, control, hint) => {
            const wrapper = el('label', 'saima-field');
            wrapper.appendChild(el('span', 'saima-field-label', labelText));
            wrapper.appendChild(control);
            if (hint) wrapper.appendChild(el('small', 'saima-field-hint', hint));
            return wrapper;
        };

        let basicEditor = null;
        if (isDocumentReader) {
            const readerIntro = el('section', 'saima-document-reader-intro');
            readerIntro.append(
                el('h3', '', '阅读版产品文档'),
                el('p', '', '先阅读本批结论与证据边界；需要修改标题、状态或结构化字段时，再展开下方编辑区。')
            );
            form.appendChild(readerIntro);
            const renderedOverview = ctx.renderOverview(node);
            if (typeof renderedOverview === 'string' && renderedOverview.trim()) {
                const overviewRoot = el('div', 'saima-overview-host');
                overviewRoot.innerHTML = renderedOverview;
                form.appendChild(overviewRoot);
            } else if (renderedOverview && typeof renderedOverview.nodeType === 'number') {
                form.appendChild(renderedOverview);
            }
            basicEditor = el('details', 'saima-inspector-basic-edit');
            basicEditor.appendChild(el('summary', '', '修改标题、状态与摘要'));
            form.appendChild(basicEditor);
        }
        const appendBasicField = (control) => (basicEditor || form).appendChild(control);

        const titleInput = el('input', 'saima-input');
        titleInput.type = 'text';
        titleInput.value = node.title;
        titleInput.maxLength = 120;
        appendBasicField(field('节点标题', titleInput));

        const statusSelect = el('select', 'saima-select');
        Object.keys(STATUS_META).forEach((key) => {
            const option = el('option', '', STATUS_META[key].label);
            option.value = key;
            option.selected = key === normalizeStatus(node.status);
            statusSelect.appendChild(option);
        });
        appendBasicField(field('节点状态', statusSelect, 'AI 结果默认保持草稿；正式生成前必须完成对应确认门。'));

        const summaryInput = el('textarea', 'saima-textarea saima-textarea--summary');
        summaryInput.value = node.summary;
        summaryInput.rows = 3;
        appendBasicField(field('摘要', summaryInput));

        if (!isDocumentReader && typeof ctx.renderOverview === 'function') {
            const renderedOverview = ctx.renderOverview(node);
            if (typeof renderedOverview === 'string' && renderedOverview.trim()) {
                const overviewRoot = el('div', 'saima-overview-host');
                overviewRoot.innerHTML = renderedOverview;
                form.appendChild(overviewRoot);
            } else if (renderedOverview && typeof renderedOverview.nodeType === 'number') {
                form.appendChild(renderedOverview);
            }
        }
        const advanced = el('details', 'saima-inspector-advanced');
        const advancedSummary = el('summary', '', '高级编辑：结构化 JSON、证据与上游版本');
        advanced.appendChild(advancedSummary);

        const dataInput = el('textarea', 'saima-textarea saima-json-editor');
        dataInput.value = stableStringify(node.data, 2);
        dataInput.rows = 18;
        dataInput.spellcheck = false;
        advanced.appendChild(field('结构化数据', dataInput, '只接受 JSON 对象；保存前会校验格式和危险字段。'));

        const evidenceInput = el('textarea', 'saima-textarea saima-json-editor');
        evidenceInput.value = stableStringify(node.evidenceRefs, 2);
        evidenceInput.rows = 7;
        evidenceInput.spellcheck = false;
        advanced.appendChild(field('证据引用', evidenceInput, '使用稳定资产 ID；竞品证据不能转成我品事实。'));

        const upstreamInput = el('textarea', 'saima-textarea saima-json-editor');
        upstreamInput.value = stableStringify(node.upstreamRevisions, 2);
        upstreamInput.rows = 5;
        upstreamInput.spellcheck = false;
        advanced.appendChild(field('上游修订版本', upstreamInput, '用于判断本节点是否仍基于当前上游版本。'));

        const audit = el('section', 'saima-audit-card');
        audit.append(el('h3', '', '人工保护与版本历史'));
        audit.append(el('p', '', `当前修订 r${node.revision} · ${Object.keys(node.manualOverrides || {}).length} 个人工保护字段 · ${(node.history || []).length} 个历史版本`));
        advanced.appendChild(audit);
        form.appendChild(advanced);

        body.appendChild(form);
        drawer.appendChild(body);

        const footer = el('footer', 'saima-inspector-footer');
        const cancel = el('button', 'saima-button saima-button--secondary', '取消');
        cancel.type = 'button';
        const save = el('button', 'saima-button saima-button--primary', '保存修订');
        save.type = 'submit';
        const confirm = el('button', 'saima-button saima-button--confirm', '保存并确认');
        confirm.type = 'button';
        footer.append(cancel, save, confirm);
        drawer.appendChild(footer);
        layer.append(scrim, drawer);
        (ctx.container && typeof ctx.container.appendChild === 'function' ? ctx.container : document.body).appendChild(layer);

        let closed = false;
        const close = () => {
            if (closed) return;
            closed = true;
            document.removeEventListener('keydown', onKeyDown, true);
            layer.remove();
            if (activeInspector && activeInspector.element === layer) activeInspector = null;
            if (typeof ctx.onClose === 'function') ctx.onClose(node);
        };

        const showError = (messages) => {
            const items = validationMessages(messages);
            errorBox.hidden = !items.length;
            errorBox.textContent = items.join('；');
            if (items.length) body.scrollTop = 0;
        };

        const commit = (forcedStatus) => {
            showError([]);
            try {
                const previous = snapshotNode(node);
                const nextData = parseJsonEditor(dataInput.value, '结构化数据', 'object');
                const nextEvidence = parseJsonEditor(evidenceInput.value, '证据引用', 'array');
                const nextUpstream = parseJsonEditor(upstreamInput.value, '上游修订版本', 'object');
                const nextStatus = normalizeStatus(forcedStatus || statusSelect.value);
                const timestamp = nowIso();

                if (nextStatus === 'confirmed' && isPlainObject(nextData.gate)) {
                    nextData.gate.status = 'confirmed';
                    nextData.gate.confirmedAt = timestamp;
                }
                if (node.stage === 'link_hypotheses') syncHypothesisSentences(nextData);

                const candidate = normalizeNode({
                    ...node,
                    title: text(titleInput.value) || node.title,
                    summary: text(summaryInput.value),
                    status: nextStatus,
                    data: nextData,
                    evidenceRefs: nextEvidence,
                    upstreamRevisions: nextUpstream
                });

                if (typeof ctx.validateNode === 'function') {
                    const errors = validationMessages(ctx.validateNode(candidate, { action: forcedStatus === 'confirmed' ? 'confirm' : 'save', previous }));
                    if (errors.length) {
                        showError(errors);
                        return false;
                    }
                }

                const changedFields = [];
                collectChangedPaths(previous.title, candidate.title, 'title', changedFields);
                collectChangedPaths(previous.summary, candidate.summary, 'summary', changedFields);
                collectChangedPaths(previous.data, candidate.data, 'data', changedFields);
                collectChangedPaths(previous.evidenceRefs, candidate.evidenceRefs, 'evidenceRefs', changedFields);
                collectChangedPaths(previous.upstreamRevisions, candidate.upstreamRevisions, 'upstreamRevisions', changedFields);
                collectChangedPaths(previous.status, candidate.status, 'status', changedFields);

                if (!changedFields.length) {
                    showError(['没有检测到可保存的变更']);
                    return false;
                }

                const contentChanges = changedFields.filter((path) => path !== 'status' && !path.startsWith('upstreamRevisions'));
                const revision = previous.revision + 1;
                const history = Array.isArray(node.history) ? clone(node.history) : [];
                history.push({ ...previous, changedFields: clone(changedFields), replacedAt: timestamp, source: 'manual' });
                const historyLimit = Math.max(1, Math.min(200, Number(ctx.historyLimit) || 50));
                while (history.length > historyLimit) history.shift();

                const manualOverrides = isPlainObject(node.manualOverrides) ? clone(node.manualOverrides) : {};
                contentChanges.forEach((path) => {
                    manualOverrides[path] = {
                        source: 'manual',
                        revision,
                        updatedAt: timestamp,
                        value: pathValue(candidate, path)
                    };
                });

                Object.assign(node, candidate, {
                    revision,
                    history,
                    manualOverrides,
                    updatedAt: timestamp,
                    confirmedAt: nextStatus === 'confirmed' ? timestamp : node.confirmedAt
                });
                if (nextStatus !== 'stale') node.staleInfo = null;

                let staleNodeIds = [];
                if (contentChanges.length && Array.isArray(ctx.nodes) && Array.isArray(ctx.connections)) {
                    staleNodeIds = markDownstreamStale(
                        ctx.nodes,
                        ctx.connections,
                        node.id,
                        `上游“${node.title}”已人工修订至 r${revision}`
                    );
                    const downstreamReason = `\u4e0a\u6e38\u201c${node.title}\u201d\u5df2\u4eba\u5de5\u4fee\u8ba2\u81f3 r${revision}`;
                    if (staleNodeIds.length && typeof ctx.onStale === 'function') {
                        ctx.onStale(staleNodeIds, { sourceId: node.id, reason: downstreamReason, changedFields });
                    }
                }

                const meta = { previous, changedFields, contentChanges, staleNodeIds, confirmed: nextStatus === 'confirmed' };
                if (previous.status !== nextStatus && typeof ctx.onStatusChange === 'function') ctx.onStatusChange(node, meta);
                if (typeof ctx.onChange === 'function') ctx.onChange(node, meta);
                if (typeof ctx.onSave === 'function') ctx.onSave(node, meta);
                if (nextStatus === 'confirmed' && typeof ctx.onConfirm === 'function') ctx.onConfirm(node, meta);
                if (typeof ctx.render === 'function') ctx.render();
                if (typeof ctx.scheduleSave === 'function') ctx.scheduleSave();
                if (ctx.closeOnSave !== false) close();
                else {
                    statusSelect.value = node.status;
                    audit.querySelector('p').textContent = `当前修订 r${node.revision} · ${Object.keys(node.manualOverrides || {}).length} 个人工保护字段 · ${(node.history || []).length} 个历史版本`;
                }
                return true;
            } catch (error) {
                showError([error && error.message ? error.message : String(error)]);
                return false;
            }
        };

        const onKeyDown = (event) => {
            if (event.key === 'Escape') {
                event.preventDefault();
                close();
            }
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
                event.preventDefault();
                commit();
            }
        };

        form.addEventListener('submit', (event) => { event.preventDefault(); commit(); });
        confirm.addEventListener('click', () => commit('confirmed'));
        closeButton.addEventListener('click', close);
        cancel.addEventListener('click', close);
        scrim.addEventListener('click', close);
        drawer.addEventListener('mousedown', stopPointer);
        document.addEventListener('keydown', onKeyDown, true);

        activeInspector = { element: layer, drawer, close, save: () => commit(), confirm: () => commit('confirmed') };
        requestAnimationFrame(() => {
            layer.classList.add('open');
            if (isDocumentReader) closeButton.focus({ preventScroll: true });
            else {
                titleInput.focus();
                titleInput.select();
            }
        });
        return activeInspector;
    }

    function markDownstreamStale(nodes, connections, sourceId, reason) {
        if (!Array.isArray(nodes) || !Array.isArray(connections) || !text(sourceId)) return [];
        const byId = new Map(nodes.filter(Boolean).map((node) => [node.id, node]));
        if (!byId.has(sourceId)) return [];
        const outgoing = new Map();
        connections.filter(isSemanticConnection).forEach((connection) => {
            if (!outgoing.has(connection.from)) outgoing.set(connection.from, []);
            outgoing.get(connection.from).push(connection.to);
        });
        const source = byId.get(sourceId);
        const queue = [...(outgoing.get(sourceId) || [])];
        const visited = new Set([sourceId]);
        const affected = [];
        const timestamp = nowIso();
        const staleReason = text(reason) || `上游节点 ${sourceId} 已修改`;

        while (queue.length) {
            const id = queue.shift();
            if (visited.has(id)) continue;
            visited.add(id);
            const node = byId.get(id);
            if (!node) continue;
            ensureNodeSchema(node);
            const previousStatus = normalizeStatus(node.status);
            const existingReasons = Array.isArray(node.staleReasons) ? clone(node.staleReasons) : [];
            if (!existingReasons.some((item) => item && item.sourceId === sourceId && item.reason === staleReason)) {
                existingReasons.push({ sourceId, reason: staleReason, at: timestamp, sourceRevision: Number(source.revision) || 0 });
            }
            node.status = 'stale';
            node.staleInfo = {
                sourceId,
                sourceRevision: Number(source.revision) || 0,
                reason: staleReason,
                at: timestamp,
                previousStatus: previousStatus === 'stale' && node.staleInfo ? node.staleInfo.previousStatus : previousStatus
            };
            node.staleReasons = existingReasons.slice(-20);
            node.upstreamRevisions = isPlainObject(node.upstreamRevisions) ? node.upstreamRevisions : {};
            // Keep the revision this node was actually built from. Staleness
            // metadata carries the new source revision; overwriting this
            // snapshot would make the dependency appear current.
            if (!Object.prototype.hasOwnProperty.call(node.upstreamRevisions, sourceId)) {
                node.upstreamRevisions[sourceId] = Math.max(0, (Number(source.revision) || 0) - 1);
            }
            node.updatedAt = timestamp;
            affected.push(id);
            (outgoing.get(id) || []).forEach((nextId) => { if (!visited.has(nextId)) queue.push(nextId); });
        }
        return affected;
    }

    function valueFrom(object, keys) {
        if (!object) return undefined;
        for (const key of keys) {
            if (object[key] != null && object[key] !== '') return object[key];
        }
        return undefined;
    }

    function normalizeDimensions(value) {
        if (isPlainObject(value)) {
            const width = Number(value.width || value.w);
            const height = Number(value.height || value.h);
            if (Number.isInteger(width) && Number.isInteger(height) && width > 0 && height > 0) return `${width}x${height}`;
            return '';
        }
        const match = text(value).match(/^(\d{2,5})\s*[x×]\s*(\d{2,5})$/i);
        if (!match) return '';
        const width = Number(match[1]);
        const height = Number(match[2]);
        if (width < 64 || height < 64) return '';
        return `${width}x${height}`;
    }

    function visualDirectionText(direction) {
        if (!direction) return '';
        if (typeof direction === 'string') return text(direction);
        if (!isPlainObject(direction)) return '';
        const parts = [];
        const atmosphere = text(valueFrom(direction, ['atmosphere', 'scene_atmosphere', 'scene']));
        const primary = text(valueFrom(direction, ['primary_color', 'primaryColor']));
        const secondary = text(valueFrom(direction, ['secondary_color', 'secondaryColor']));
        const lighting = text(valueFrom(direction, ['lighting', 'light']));
        const backgrounds = uniqueStrings(valueFrom(direction, ['background_elements', 'backgroundElements']));
        const components = uniqueStrings(valueFrom(direction, ['information_components', 'informationComponents']));
        if (atmosphere) parts.push(`场景氛围：${atmosphere}`);
        if (primary || secondary) parts.push(`色彩：${[primary, secondary].filter(Boolean).join('搭配')}`);
        if (lighting) parts.push(`光感：${lighting}`);
        if (backgrounds.length) parts.push(`背景元素：${backgrounds.join('、')}`);
        if (components.length) parts.push(`信息组件：${components.join('、')}`);
        return parts.join('；');
    }

    function assetId(asset) {
        return text(valueFrom(asset || {}, ['asset_id', 'assetId', 'id']));
    }

    function referenceLocation(asset) {
        return text(valueFrom(asset || {}, ['url', 'absolute_path', 'absolutePath', 'path', 'src']));
    }

    function ownerOf(asset) {
        return text(valueFrom(asset || {}, ['owner', 'asset_owner', 'source_owner'])).toLowerCase();
    }

    function referenceTypeOf(asset) {
        return text(valueFrom(asset || {}, ['reference_type', 'referenceType', 'type'])).toLowerCase();
    }

    function isCompetitorReference(asset) {
        const owner = ownerOf(asset);
        const category = text(valueFrom(asset || {}, ['category', 'classification', 'source_type', 'sourceType'])).toLowerCase();
        const location = referenceLocation(asset);
        return owner === 'competitor'
            || category === 'competitor'
            || /(^|[\\/])(?:\u7ade\u54c1[^\\/]*|\u7ade\u4e89\u54c1[^\\/]*|competitors?[^\\/]*)(?:[\\/]|$)/i.test(location)
            || category === '竞品'
            || /(^|[\\/])(?:竞品|竞争品|competitors?)(?:[\\/]|$)/i.test(location);
    }

    function isSelfReference(asset) {
        return ['self', 'own', 'product', '我品'].includes(ownerOf(asset));
    }

    function approvalStatus(value) {
        const status = text(value).toLowerCase().replace(/[\s-]+/g, '_');
        if (['confirmed', 'complete', 'completed', 'approved', 'verified', '已确认', '已完成', '已核验'].includes(status)) return 'confirmed';
        if (['rejected', 'denied', '已否定'].includes(status)) return 'rejected';
        return status || 'unknown';
    }

    function isReferenceApproved(asset, context) {
        if (asset && asset.approved === true) return true;
        const status = approvalStatus(valueFrom(asset || {}, ['approval_status', 'approvalStatus', 'classification_status', 'classificationStatus', 'verification_status', 'verificationStatus', 'status']));
        if (status === 'confirmed') return true;
        const ctx = context || {};
        const handoffConfirmed = approvalStatus(ctx.handoffStatus || (ctx.handoff && ctx.handoff.status)) === 'confirmed';
        const materialGateConfirmed = ctx.assetGateConfirmed === true || approvalStatus(ctx.assetGateStatus) === 'confirmed';
        return Boolean((handoffConfirmed || materialGateConfirmed) && isSelfReference(asset) && asset.upload_to_image_api === true);
    }

    function resolveTask(node, context) {
        const ctx = isPlainObject(context) ? context : {};
        if (isPlainObject(ctx.task)) return ctx.task;
        if (isPlainObject(node && node.task)) return node.task;
        const data = isPlainObject(node && node.data) ? node.data : {};
        if (isPlainObject(data.task)) return data.task;
        if (Array.isArray(data.tasks)) {
            const taskId = text(ctx.taskId || ctx.task_id);
            if (taskId) return data.tasks.find((task) => text(task && (task.task_id || task.taskId || task.id)) === taskId) || null;
            if (data.tasks.length === 1) return data.tasks[0];
            return null;
        }
        if (text(data.task_id || data.taskId) || data.visible_copy || data.prompt_delta) return data;
        return null;
    }

    function resolveLink(task, context) {
        const ctx = context || {};
        if (isPlainObject(ctx.link)) return ctx.link;
        const linkId = text(valueFrom(task || {}, ['link_id', 'linkId']));
        const links = Array.isArray(ctx.links) ? ctx.links : [];
        return links.find((link) => text(valueFrom(link || {}, ['link_id', 'linkId', 'id'])) === linkId) || null;
    }

    function resolveTaskReferences(task, context) {
        const ctx = isPlainObject(context) ? context : {};
        const direct = Array.isArray(ctx.references) ? ctx.references
            : Array.isArray(ctx.refs) ? ctx.refs
                : Array.isArray(task && task.references) ? task.references
                    : Array.isArray(task && task.reference_assets) ? task.reference_assets
                        : null;
        const bindings = Array.isArray(task && task.reference_bindings) ? task.reference_bindings
            : Array.isArray(task && task.referenceBindings) ? task.referenceBindings
                : [];
        const assets = Array.isArray(ctx.assets) ? ctx.assets : [];
        const byId = new Map(assets.map((asset) => [assetId(asset), asset]));

        if (direct) {
            return direct.map((asset, index) => {
                const raw = typeof asset === 'string' ? { url: asset } : clone(asset || {});
                const binding = bindings[index] || {};
                return { ...raw, binding: clone(binding), order: index };
            }).filter((asset) => !(asset.binding && asset.binding.include_in_api === false));
        }

        if (bindings.length) {
            return bindings.filter((binding) => binding && binding.include_in_api !== false).map((binding, index) => {
                const id = text(binding.asset_id || binding.assetId);
                const asset = clone(byId.get(id) || { asset_id: id });
                return { ...asset, binding: clone(binding), order: index };
            });
        }

        const ids = Array.isArray(task && task.reference_asset_ids) ? task.reference_asset_ids
            : Array.isArray(task && task.referenceAssetIds) ? task.referenceAssetIds
                : [];
        return ids.map((id, index) => ({ ...clone(byId.get(text(id)) || { asset_id: text(id) }), order: index }));
    }

    function referenceInstruction(task, context) {
        const refs = resolveTaskReferences(task, context);
        if (!refs.length) return '未配置参考图';
        return refs.map((ref, index) => {
            const purpose = text(ref.binding && ref.binding.purpose) || text(ref.summary) || (index === 0 ? '产品身份基准' : '当前页视觉证据');
            if (index === 0) return `第一张作为我品身份基准，锁定产品外形、包装结构、Logo、印刷位置和规格；用途：${purpose}`;
            if (referenceTypeOf(ref) === 'fixed_asset') return `第${index + 1}张作为不可改写资料，画框展示并保持文字、编号、印章与版式原样；用途：${purpose}`;
            return `第${index + 1}张仅用于${purpose}`;
        }).join('。');
    }

    function compilePrompt(taskInput, context) {
        const task = isPlainObject(taskInput) ? taskInput : {};
        const ctx = isPlainObject(context) ? context : {};
        const link = resolveLink(task, ctx);
        const visible = isPlainObject(task.visible_copy) ? task.visible_copy
            : isPlainObject(task.visibleCopy) ? task.visibleCopy
                : {};
        const delta = isPlainObject(task.prompt_delta) ? task.prompt_delta
            : isPlainObject(task.promptDelta) ? task.promptDelta
                : {};
        const dimensions = normalizeDimensions(valueFrom(task, ['dimensions', 'outputSize', 'output_size', 'size'])) || '未设置';
        const descriptionParts = [];
        const visualBrief = text(valueFrom(task, ['visual_brief', 'visualBrief']));
        const direction = visualDirectionText(valueFrom(task, ['visual_direction', 'visualDirection']) || (link && valueFrom(link, ['visual_direction', 'visualDirection'])));
        const composition = text(delta.composition);
        const visualEvidence = uniqueStrings(valueFrom(delta, ['visual_evidence', 'visualEvidence']));
        if (visualBrief) descriptionParts.push(visualBrief);
        if (direction) descriptionParts.push(direction);
        if (composition) descriptionParts.push(composition);
        if (visualEvidence.length) descriptionParts.push(`视觉证据：${visualEvidence.join('、')}`);
        const description = descriptionParts.join('；') || '按已确认的当前页面任务展示我品产品、页面主标题与必要信息组件。';
        const cards = uniqueStrings(visible.cards);

        return [
            `参考图：${referenceInstruction(task, ctx)}`,
            `画面规格：${dimensions}`,
            `画面描述：${description}`,
            '页面中需要带出的文字：',
            `主标题：${text(visible.headline)}`,
            `副标题：${text(visible.subtitle)}`,
            `辅助信息：${cards.join('；')}`,
            `底部条：${text(visible.footer)}`
        ].join('\n');
    }

    function issue(code, message, details) {
        return { code, message, ...(details ? { details } : {}) };
    }

    function gateStateFrom(value) {
        if (value === true) return 'confirmed';
        if (value === false) return 'review';
        if (typeof value === 'string') return approvalStatus(value);
        if (isPlainObject(value)) return approvalStatus(value.status || value.state || value.confirmationStatus);
        return 'unknown';
    }

    function gateState(node, task, context) {
        const ctx = context || {};
        const gateId = text(ctx.requiredGateId || task.required_gate_id || task.requiredGateId || 'gate-4');
        const gates = ctx.gates;
        let explicit;
        if (isPlainObject(gates)) explicit = gates[gateId] != null ? gates[gateId] : gates[gateId.replace('-', '')];
        if (Array.isArray(gates)) explicit = gates.find((gate) => text(gate && gate.id) === gateId);
        if (explicit == null && ctx.gateConfirmed != null) explicit = ctx.gateConfirmed;
        if (explicit == null && task.gate_status != null) explicit = task.gate_status;
        if (explicit == null && task.gateStatus != null) explicit = task.gateStatus;
        if (explicit == null && isPlainObject(node && node.data && node.data.gate)) explicit = node.data.gate;
        return { id: gateId, state: gateStateFrom(explicit), explicit: explicit != null };
    }

    function taskStatus(node, task) {
        const nodeState = approvalStatus(node && node.status);
        if (nodeState && nodeState !== 'unknown' && nodeState !== 'confirmed' && nodeState !== 'completed') return nodeState;
        const taskState = valueFrom(task || {}, ['confirmation_status', 'confirmationStatus', 'status']);
        if (taskState != null) return approvalStatus(taskState);
        return nodeState;
    }

    function validateGeneratorTask(taskNode, context) {
        const ctx = isPlainObject(context) ? context : {};
        const errors = [];
        const warnings = [];
        const task = resolveTask(taskNode, ctx);
        if (!task) {
            errors.push(issue('TASK_MISSING', '没有找到待生成任务；多任务节点必须显式提供 taskId。'));
            return { ok: false, errors, warnings, task: null, references: [], dimensions: '' };
        }

        const state = taskStatus(taskNode, task);
        if (state !== 'confirmed' && state !== 'completed') {
            errors.push(issue('TASK_UNCONFIRMED', '页面任务尚未确认，禁止进入正式生图。', { status: state }));
        }

        const gate = gateState(taskNode, task, ctx);
        if (gate.state !== 'confirmed') {
            errors.push(issue('GATE_UNCONFIRMED', `${gate.id} 尚未确认，禁止进入正式生图。`, gate));
        }

        const dimensions = normalizeDimensions(valueFrom(task, ['dimensions', 'outputSize', 'output_size', 'size']));
        if (!dimensions) errors.push(issue('SIZE_MISSING', '任务缺少明确的成图尺寸（例如 1440x1440）。'));

        const refs = resolveTaskReferences(task, ctx);
        if (!refs.length) {
            errors.push(issue('REFERENCE_MISSING', '任务缺少正式生图参考图。'));
        }

        refs.forEach((ref, index) => {
            const id = assetId(ref) || `reference-${index + 1}`;
            const location = referenceLocation(ref);
            if (isCompetitorReference(ref)) {
                errors.push(issue('COMPETITOR_REFERENCE', `参考图 ${id} 被识别为竞品素材，禁止上传。`, { assetId: id, index }));
            }
            if (!ownerOf(ref)) {
                errors.push(issue('REFERENCE_UNCLASSIFIED', `参考图 ${id} 尚未标明素材归属。`, { assetId: id, index }));
            }
            if (!isReferenceApproved(ref, ctx)) {
                errors.push(issue('REFERENCE_UNAPPROVED', `参考图 ${id} 尚未通过素材分类确认。`, { assetId: id, index }));
            }
            if (ref.upload_to_image_api === false) {
                errors.push(issue('REFERENCE_UPLOAD_FORBIDDEN', `参考图 ${id} 被标记为禁止上传。`, { assetId: id, index }));
            }
            if (!location) {
                errors.push(issue('REFERENCE_PATH_MISSING', `参考图 ${id} 缺少可用路径或 URL。`, { assetId: id, index }));
            }
        });

        const first = refs[0];
        if (first && (!isSelfReference(first) || referenceTypeOf(first) !== 'identity')) {
            errors.push(issue('IDENTITY_FIRST', '第一参考图必须是匹配当前产品形态的我品 identity 身份图。', { assetId: assetId(first) }));
        }

        if (first) {
            const requiredForm = text(valueFrom(task, ['product_form', 'productForm', 'package_form', 'packageForm', 'identity_form', 'identityForm']));
            const actualForm = text(valueFrom(first, ['product_form', 'productForm', 'package_form', 'packageForm', 'identity_form', 'identityForm', 'shape']));
            if (requiredForm && actualForm && requiredForm !== actualForm) {
                errors.push(issue('IDENTITY_SHAPE_MISMATCH', `第一身份图形态“${actualForm}”与任务要求“${requiredForm}”不一致。`, { requiredForm, actualForm }));
            }
            if (requiredForm && !actualForm) {
                warnings.push(issue('IDENTITY_SHAPE_UNVERIFIED', `第一身份图未记录产品形态，无法自动核对“${requiredForm}”。`));
            }
        }

        return { ok: errors.length === 0, errors, warnings, task, references: refs, dimensions, gate };
    }

    function extractGeneratorPayload(taskNode, context) {
        const ctx = isPlainObject(context) ? context : {};
        const validation = validateGeneratorTask(taskNode, ctx);
        if (!validation.ok) return { ...validation, payload: null };
        const task = validation.task;
        const promptContext = {
            ...ctx,
            ...(isPlainObject(ctx.promptContext) ? ctx.promptContext : {}),
            references: validation.references
        };
        const prompt = compilePrompt(task, promptContext);
        const taskId = text(valueFrom(task, ['task_id', 'taskId', 'id']));
        const productId = text(valueFrom(task, ['product_id', 'productId']))
            || text(ctx.productId || ctx.product_id)
            || text(taskNode && taskNode.data && (taskNode.data.product_id || taskNode.data.productId));
        const linkId = text(valueFrom(task, ['link_id', 'linkId']));
        const promptRevision = Math.max(0, Number(valueFrom(task, ['prompt_revision', 'promptRevision'])) || Number(taskNode && taskNode.revision) || 0);
        const references = validation.references.map((ref, index) => ({
            url: referenceLocation(ref),
            name: text(valueFrom(ref, ['name', 'filename'])) || assetId(ref) || `reference-${index + 1}`,
            asset_id: assetId(ref),
            reference_type: referenceTypeOf(ref),
            owner: ownerOf(ref),
            purpose: text(ref.binding && ref.binding.purpose)
        }));
        const payload = {
            prompt,
            size: validation.dimensions,
            reference_images: references,
            product_id: productId,
            link_id: linkId,
            task_id: taskId,
            prompt_revision: promptRevision,
            provider: text(ctx.provider || task.provider),
            model: text(ctx.model || task.model),
            metadata: {
                workflow: WORKFLOW,
                product_id: productId,
                link_id: linkId,
                task_id: taskId,
                prompt_revision: promptRevision,
                reference_asset_ids: references.map((ref) => ref.asset_id).filter(Boolean)
            }
        };
        return { ...validation, payload };
    }

    const api = {
        WORKFLOW,
        WORKFLOW_VERSION,
        NODE_SCHEMA_VERSION,
        SEMANTIC_CHANNEL,
        NODE_TYPES,
        STATUS_META,
        RELATION_META,
        STAGE_LABELS,
        normalizeStatus,
        statusLabel,
        statusClass,
        normalizeRelation,
        relationLabel,
        relationClass,
        isSemanticConnection,
        OPERATION_ALIASES,
        normalizeOperation,
        composeHypothesis,
        compilePrompt,
        createFormNode,
        createTransformNode,
        normalizeNode,
        ensureNodeSchema,
        createTemplate,
        nodeSummary,
        syncHypothesisSentences,
        renderNodeBody,
        openInspector,
        closeInspector,
        markDownstreamStale,
        normalizeDimensions,
        resolveTaskReferences,
        validateGeneratorTask,
        extractGeneratorPayload,
        buildGeneratorPayload: extractGeneratorPayload
    };

    global.SaimaWorkflow = Object.freeze(api);
})(typeof window !== 'undefined' ? window : globalThis);
