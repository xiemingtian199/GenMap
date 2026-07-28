(function initProductOpportunityWorkflow(global){
    'use strict';

    const WORKFLOW = 'product-opportunity-v1';
    const STATUS_LABELS = Object.freeze({draft:'草稿', waiting_input:'待输入', ready:'待运行', running:'运行中', waiting_data:'待补充数据', generated:'已生成', current:'当前版本', stale:'上游有新版本', old:'旧版本', blocked:'被阻断', failed:'失败', review:'待确认', confirmed:'已确认', completed:'已完成'});
    const KIND_META = Object.freeze({
        asset:{title:'素材卡', subtitle:'本机导入的文件、图片或数据表；可作为处理节点输入。'},
        text_asset:{title:'文字素材卡', subtitle:'录入背景、数据、判断或待补充信息的唯一纯人工输入方式。'},
        asset_group:{title:'素材组', subtitle:'将同一竞品、主题或资料包的素材归集到一起。'},
        product_profile:{title:'商品档案', subtitle:'当前画布唯一的标准商品档案；人工填写或确认的字段优先于素材提取建议。'},
        processor:{title:'处理节点', subtitle:'按节点模板、输入要求、提示词和输出结构运行。'},
        result:{title:'输出素材卡', subtitle:'一次运行的独立输出素材；可编辑并连接到下游节点。'},
        workflow_slot:{title:'工作流接口', subtitle:'工作流实例的可连接输入或输出槽位。'},        core_hypothesis:{title:'核心假设节点', subtitle:'七段式购买假设；锁定后才进入链接方向。'},
        link_direction:{title:'链接方向节点', subtitle:'一个核心假设对应一个链接，并确认其 SKU 组合。'},
        visual_direction:{title:'视觉方向节点', subtitle:'确认场景、颜色、光感、背景与信息组件。'},
        task_group:{title:'素材任务节点', subtitle:'按已确认的视觉方向拆分主图、SKU 图与详情图。'},
        image_task:{title:'生图节点', subtitle:'每张图片独立保存提示词、参考图与配置版本。'},
        note:{title:'说明补充', subtitle:'手动记录背景、人工判断或待验证事项；可连线进入分析输入。'}
    });
    const HYPOTHESIS_FIELDS = Object.freeze([
        ['audience', '某类人'], ['context', '在某种状态和场景下'], ['trigger', '因为某个触发事件'],
        ['job', '想完成某项任务'], ['risk', '但担心某种风险'], ['price', '因此愿意用某个价格'], ['solution', '购买某种解决方案']
    ]);
    let pendingCanvasId = '';

    function now(){ return new Date().toISOString(); }
    function text(value){ return String(value == null ? '' : value); }
    function nodeId(){ return `opp_${Math.random().toString(16).slice(2)}_${Date.now()}`; }
    function taskId(){ return `task_${Math.random().toString(16).slice(2)}_${Date.now()}`; }
    function normalizeStatus(value){ return Object.prototype.hasOwnProperty.call(STATUS_LABELS, value) ? value : 'draft'; }
    function statusLabel(value){ return STATUS_LABELS[normalizeStatus(value)] || '草稿'; }
    function isNode(node){ return node?.type === 'opportunity-card'; }
    function kindOf(node){ return text(node?.data?.opportunityKind || node?.opportunityKind || '').trim(); }
    function isProductOpportunityCanvas(canvas){ return text(canvas?.settings?.workflow) === WORKFLOW; }
    function dataFor(node){
        if(!node.data || typeof node.data !== 'object') node.data = {};
        return node.data;
    }
    function setPath(target, path, value){
        const parts = text(path).split('.').filter(Boolean);
        if(!parts.length) return;
        let cursor = target;
        parts.slice(0, -1).forEach(part => {
            if(!cursor[part] || typeof cursor[part] !== 'object') cursor[part] = {};
            cursor = cursor[part];
        });
        cursor[parts[parts.length - 1]] = value;
    }
    function getPath(target, path){
        return text(path).split('.').filter(Boolean).reduce((value, part) => value && typeof value === 'object' ? value[part] : '', target);
    }
    function defaultData(kind){
        if(kind === 'asset') return {opportunityKind:kind, asset:{name:'', url:'', media_kind:'file', tags:[], source:'canvas_local_copy', parse_status:'待解析'}};
        if(kind === 'text_asset') return {opportunityKind:kind, label:'补充信息', tags:[], content:'', imagePrompt:''};
        if(kind === 'asset_group') return {opportunityKind:kind, tags:[], description:'', memberNodeIds:[]};
        if(kind === 'product_profile') return {opportunityKind:kind, productProfileId:'product-profile-current', standard:true, basic:{brand:'',productName:'',category:'',internalCode:'',platform:'天猫',link:''}, specs:{packageForm:'',packageSpec:'',material:'',formula:'',specialProcess:'',color:'',size:''}, customFields:[], skus:[], assetNodeIds:'', suggestions:[], extractionSourceIds:[], extractionPendingSourceIds:[], extractionErrors:{}, confirmedFields:{}};
        if(kind === 'processor') return {opportunityKind:kind, templateId:'free-node', templateSnapshot:null, description:'', inputRequirements:[], prompt:'', outputRequirements:'', outputFields:[], model:'', parameters:{}, runHistory:[], currentResultId:'', gaps:[], workflowInstanceId:''};
        if(kind === 'result') return {opportunityKind:kind, parentNodeId:'', templateSnapshot:null, inputSnapshot:{}, content:'', outputFields:{}, outputVersion:1, current:true, workflowInstanceId:''};
        if(kind === 'workflow_slot') return {opportunityKind:kind, direction:'input', slotId:'', name:'接口', description:'', allowedTypes:[], required:false, multiple:true, workflowInstanceId:''};        if(kind === 'core_hypothesis') return {
            opportunityKind:kind, hypothesisId:'', candidateSource:'系统推荐候选', productDocumentConfirmed:false,
            hypothesis:{audience:'', context:'', trigger:'', job:'', risk:'', price:'', solution:''}
        };
        if(kind === 'link_direction') return {
            opportunityKind:kind, linkId:'', linkName:'', communication:'', skuCodes:'', sourceHypothesisId:'', hypothesisSummary:''
        };
        if(kind === 'visual_direction') return {
            opportunityKind:kind, linkId:'', scene:'', primaryColor:'', secondaryColor:'', lighting:'', background:'', infoComponents:''
        };
        if(kind === 'task_group') return {
            opportunityKind:kind, productProfileId:'', categoryType:'', linkId:'', skuCodes:'', mainCount:5, detailCount:6, createdTaskIds:[], v12Initialized:false, generatedSkuCodes:[]
        };
        if(kind === 'image_task') return {
            opportunityKind:kind, taskId:taskId(), taskType:'main_square', sequence:1, dimensions:'1440×1440',
            prompt:'', referenceNodeIds:'', ownProductReferenceIds:'', requiresOwnProductRef:true,
            model:'gpt-image-2', count:1, configVersion:1, configVersions:[], configDirty:true, resultVersions:[], reviewStatus:'待人工审核',
            parentTaskId:'', approvedSquareImageNodeId:'', annotation:null, imageReviews:{}
        };
        if(kind === 'note') return {opportunityKind:kind, content:''};
        return {opportunityKind:kind};
    }
    function createNode(kind, options){
        const meta = KIND_META[kind] || {title:'产品机会节点'};
        const opts = options && typeof options === 'object' ? options : {};
        const data = {...defaultData(kind), ...(opts.data && typeof opts.data === 'object' ? opts.data : {})};
        return {
            id:opts.id || nodeId(), type:'opportunity-card', title:opts.title || meta.title,
            x:Number.isFinite(opts.x) ? opts.x : 0, y:Number.isFinite(opts.y) ? opts.y : 0,
            w:Number(opts.w) || (kind === 'image_task' ? 420 : 390), h:Number(opts.h) || 0,
            status:normalizeStatus(opts.status || 'draft'), revision:Math.max(0, Number(opts.revision) || 0),
            createdAt:opts.createdAt || now(), updatedAt:opts.updatedAt || now(), data
        };
    }
    function ensureNode(node){
        if(!isNode(node)) return node;
        const kind = kindOf(node);
        node.title = node.title || KIND_META[kind]?.title || '产品机会节点';
        node.status = normalizeStatus(node.status);
        node.data = {...defaultData(kind), ...(node.data || {})};
        if(kind === 'core_hypothesis') {
            node.data.hypothesis = {...defaultData(kind).hypothesis, ...(node.data.hypothesis || {})};
            node.data.hypothesisId = text(node.data.hypothesisId || node.id);
        }
        if(kind === 'asset') {
            node.data.asset = {...defaultData(kind).asset, ...(node.data.asset || {})};
            node.data.asset.tags = Array.isArray(node.data.asset.tags) ? node.data.asset.tags : [];
        }
        if(kind === 'text_asset' || kind === 'asset_group') node.data.tags = Array.isArray(node.data.tags) ? node.data.tags : [];
        if(kind === 'product_profile') {
            node.data.productProfileId = text(node.data.productProfileId || 'product-profile-current');
            node.data.standard = true;
            node.data.basic = {...defaultData(kind).basic, ...(node.data.basic || {})};
            node.data.specs = {...defaultData(kind).specs, ...(node.data.specs || {})};
            node.data.customFields = Array.isArray(node.data.customFields) ? node.data.customFields : [];
            node.data.skus = Array.isArray(node.data.skus) ? node.data.skus : [];
            node.data.suggestions = Array.isArray(node.data.suggestions) ? node.data.suggestions : [];
            node.data.extractionSourceIds = Array.isArray(node.data.extractionSourceIds) ? node.data.extractionSourceIds : [];
            node.data.extractionPendingSourceIds = Array.isArray(node.data.extractionPendingSourceIds) ? node.data.extractionPendingSourceIds : [];
            node.data.extractionErrors = node.data.extractionErrors && typeof node.data.extractionErrors === 'object' ? node.data.extractionErrors : {};
            node.data.confirmedFields = node.data.confirmedFields && typeof node.data.confirmedFields === 'object' ? node.data.confirmedFields : {};
        }
        if(kind === 'processor') {
            node.data.inputRequirements = Array.isArray(node.data.inputRequirements) ? node.data.inputRequirements : [];
            node.data.outputFields = Array.isArray(node.data.outputFields) ? node.data.outputFields : [];
            node.data.runHistory = Array.isArray(node.data.runHistory) ? node.data.runHistory : [];
            node.data.gaps = Array.isArray(node.data.gaps) ? node.data.gaps : [];
        }
        if(kind === 'result') node.data.outputFields = node.data.outputFields && typeof node.data.outputFields === 'object' ? node.data.outputFields : {};
        if(kind === 'task_group') {
            node.data.createdTaskIds = Array.isArray(node.data.createdTaskIds) ? node.data.createdTaskIds : [];
            node.data.generatedSkuCodes = Array.isArray(node.data.generatedSkuCodes) ? node.data.generatedSkuCodes : [];
            node.data.v12Initialized = Boolean(node.data.v12Initialized);
        }
        if(kind === 'image_task') {
            node.data.configVersions = Array.isArray(node.data.configVersions) ? node.data.configVersions : [];
            node.data.configDirty = typeof node.data.configDirty === 'boolean' ? node.data.configDirty : node.data.configVersions.length === 0;
            node.data.resultVersions = Array.isArray(node.data.resultVersions) ? node.data.resultVersions : [];
            node.data.imageReviews = node.data.imageReviews && typeof node.data.imageReviews === 'object' ? node.data.imageReviews : {};
        }
        return node;
    }
    function removeBadge(){ document.getElementById('productOpportunityBadge')?.remove(); }
    function sync(canvas){
        if(!isProductOpportunityCanvas(canvas)){ removeBadge(); return; }
        const host = document.querySelector('.canvas-nav-meta');
        if(!host || !canvas?.id) return;
        let badge = document.getElementById('productOpportunityBadge');
        if(!badge){
            badge = document.createElement('button');
            badge.id = 'productOpportunityBadge'; badge.type = 'button';
            badge.title = '产品机会工作区：素材、分析和生图过程均保存在本机项目目录';
            badge.textContent = '产品机会 · 本地工作区';
            badge.style.cssText = 'margin-top:5px;border:1px solid #b8cdf0;border-radius:999px;background:#eef4ff;color:#1d4f91;font-size:11px;font-weight:800;padding:3px 8px;cursor:default;text-align:left';
            host.appendChild(badge);
        }
        if(pendingCanvasId === canvas.id) return;
        pendingCanvasId = canvas.id;
        fetch(`/api/opportunity/workspaces/${encodeURIComponent(canvas.id)}`)
            .then(response => response.ok ? response.json() : Promise.reject(new Error('workspace unavailable')))
            .then(data => {
                if(pendingCanvasId !== canvas.id) return;
                const count = Array.isArray(data?.workspace?.assets) ? data.workspace.assets.length : 0;
                badge.textContent = `产品机会 · 本地工作区 · ${count} 个素材`;
            })
            .catch(() => { if(pendingCanvasId === canvas.id) badge.textContent = '产品机会 · 本地工作区'; });
    }
    function styleCard(root){
        root.style.cssText = 'display:flex;flex-direction:column;gap:8px;font-size:12px;color:#344054;line-height:1.35';
        return root;
    }
    function chip(node){
        const el = document.createElement('span');
        const status = normalizeStatus(node.status);
        const colors = {draft:'#667085',review:'#8a5d00',confirmed:'#087443',blocked:'#b42318',ready:'#155eef',running:'#6941c6',completed:'#087443',failed:'#b42318'};
        el.textContent = statusLabel(status);
        el.style.cssText = `align-self:flex-start;border:1px solid ${colors[status] || '#667085'}33;border-radius:999px;background:${colors[status] || '#667085'}12;color:${colors[status] || '#667085'};padding:2px 7px;font-size:10px;font-weight:800`;
        return el;
    }
    function note(value, color='#475467'){
        const el = document.createElement('p'); el.textContent = value; el.style.cssText = `margin:0;color:${color};font-size:11px;line-height:1.45`; return el;
    }
    function field(root, node, label, path, options, actions){
        const opts = options && typeof options === 'object' ? options : {};
        const wrap = document.createElement('label');
        wrap.style.cssText = 'display:flex;flex-direction:column;gap:3px;font-size:11px;font-weight:700;color:#475467';
        const title = document.createElement('span'); title.textContent = label; wrap.appendChild(title);
        const value = getPath(dataFor(node), path);
        let control;
        if(opts.type === 'checkbox'){
            wrap.style.cssText = 'display:flex;flex-direction:row;align-items:center;gap:6px;font-size:11px;font-weight:700;color:#475467;cursor:pointer';
            control = document.createElement('input'); control.type = 'checkbox'; control.checked = Boolean(value);
            wrap.textContent = ''; wrap.appendChild(control); wrap.appendChild(title);
        } else if(opts.multiline){
            control = document.createElement('textarea'); control.rows = opts.rows || 2; control.value = text(value); control.placeholder = opts.placeholder || '';
            control.style.cssText = 'width:100%;resize:vertical;min-height:38px;border:1px solid #d0d5dd;border-radius:7px;padding:6px 7px;font:inherit;font-weight:500;color:#344054;background:#fff';
            wrap.appendChild(control);
        } else {
            control = document.createElement('input'); control.type = opts.type || 'text'; control.value = text(value); control.placeholder = opts.placeholder || '';
            control.style.cssText = 'width:100%;border:1px solid #d0d5dd;border-radius:7px;padding:6px 7px;font:inherit;font-weight:500;color:#344054;background:#fff';
            wrap.appendChild(control);
        }
        const change = () => {
            setPath(dataFor(node), path, opts.type === 'checkbox' ? control.checked : control.value);
            if(kindOf(node) === 'image_task' && ['model','dimensions','count','prompt','referenceNodeIds','ownProductReferenceIds','requiresOwnProductRef'].includes(path)) dataFor(node).configDirty = true;
            if(kindOf(node) === 'product_profile') dataFor(node).confirmedFields = {...(dataFor(node).confirmedFields || {}), [path]:'manual'};
            node.status = node.status === 'confirmed' ? 'review' : node.status;
            node.updatedAt = now();
            if(typeof actions?.onChange === 'function') actions.onChange(node, {path, value:getPath(dataFor(node), path)});
        };
        control.addEventListener(opts.type === 'checkbox' ? 'change' : 'input', change);
        root.appendChild(wrap);
        return control;
    }
    function button(label, tone, handler){
        const el = document.createElement('button'); el.type = 'button'; el.textContent = label;
        const palette = tone === 'primary' ? ['#175cd3','#fff'] : tone === 'warning' ? ['#b54708','#fff'] : ['#fff','#344054'];
        el.style.cssText = `border:1px solid ${tone === 'primary' ? '#175cd3' : tone === 'warning' ? '#b54708' : '#d0d5dd'};border-radius:7px;background:${palette[0]};color:${palette[1]};padding:6px 8px;font-size:11px;font-weight:800;cursor:pointer`;
        el.addEventListener('click', event => { event.preventDefault(); event.stopPropagation(); handler?.(event); });
        return el;
    }
    function actionsRow(){ const row = document.createElement('div'); row.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;padding-top:2px'; return row; }
    function validateForConfirm(node){
        const data = dataFor(node); const kind = kindOf(node);
        if(kind === 'core_hypothesis'){
            if(!data.productDocumentConfirmed) return '请先确认：我品产品文档已由人工核对。';
            const missing = HYPOTHESIS_FIELDS.filter(([key]) => !text(data.hypothesis?.[key]).trim()).map(([, label]) => label);
            return missing.length ? `请补全七段式核心假设：${missing.join('、')}` : '';
        }
        if(kind === 'link_direction'){
            if(!text(data.linkId).trim() || !text(data.linkName).trim()) return '请填写链接编号与链接名称。';
            if(!text(data.sourceHypothesisId).trim()) return '请填写或连线确认来源核心假设编号。';
            if(!text(data.skuCodes).trim()) return '请确认该链接包含的 SKU。';
            return '';
        }
        if(kind === 'visual_direction'){
            if(!text(data.linkId).trim()) return '请填写对应链接编号。';
            const missing = [['scene','场景'],['primaryColor','主色'],['secondaryColor','辅助色'],['lighting','光感'],['background','背景'],['infoComponents','信息组件']].filter(([key]) => !text(data[key]).trim()).map(([, label]) => label);
            return missing.length ? `请补全视觉方向：${missing.join('、')}` : '';
        }
        if(kind === 'image_task'){
            if(!text(data.prompt).trim()) return '请先补充该图的生图提示词。';
            if(data.requiresOwnProductRef && !text(data.ownProductReferenceIds).trim()) return '涉及产品或包装时必须绑定我品参考图节点。';
        }
        return '';
    }
    function markConfirmed(node, actions){
        const contextIssue = typeof actions?.validateContext === 'function' ? actions.validateContext(node) : '';
        const issue = contextIssue || validateForConfirm(node);
        if(issue){
            node.status = 'blocked';
            if(typeof actions?.onBlocked === 'function') actions.onBlocked(node, issue);
            else global.alert?.(issue);
            return false;
        }
        node.status = 'confirmed'; node.revision = Math.max(0, Number(node.revision) || 0) + 1; node.confirmedAt = now(); node.updatedAt = now();
        actions?.onConfirm?.(node);
        return true;
    }
    function candidateId(candidate, index){ return text(candidate?.id || candidate?.candidateId || `候选 ${index + 1}`); }
    function candidateSummary(kind, candidate){
        if(kind === 'core_hypothesis') return [candidate.audience, candidate.context, candidate.trigger, candidate.job, candidate.risk, candidate.price, candidate.solution].filter(Boolean).join('；');
        if(kind === 'link_direction') return [candidate.linkName || candidate.name, candidate.communication, candidate.hypothesisSummary].filter(Boolean).join('；');
        if(kind === 'visual_direction') return [candidate.scene, candidate.primaryColor, candidate.secondaryColor, candidate.lighting, candidate.background, candidate.infoComponents].filter(Boolean).join('；');
        return text(candidate?.summary || '');
    }
    function applyCandidate(node, candidate){
        const kind = kindOf(node); const data = dataFor(node); const chosen = candidate && typeof candidate === 'object' ? candidate : {};
        if(kind === 'core_hypothesis'){
            data.hypothesis = {...data.hypothesis, ...Object.fromEntries(HYPOTHESIS_FIELDS.map(([key]) => [key, text(chosen[key]) || text(chosen.hypothesis?.[key]) || data.hypothesis?.[key] || '']))};
        } else if(kind === 'link_direction'){
            data.linkId = text(chosen.linkId || chosen.id || data.linkId);
            data.linkName = text(chosen.linkName || chosen.name || data.linkName);
            data.communication = text(chosen.communication || data.communication);
            data.hypothesisSummary = text(chosen.hypothesisSummary || chosen.summary || data.hypothesisSummary);
            if(text(chosen.skuCodes || chosen.recommendedSkuCodes).trim()) data.skuCodes = text(chosen.skuCodes || chosen.recommendedSkuCodes);
        } else if(kind === 'visual_direction'){
            ['scene','primaryColor','secondaryColor','lighting','background','infoComponents'].forEach(key => { if(text(chosen[key]).trim()) data[key] = text(chosen[key]); });
            if(text(chosen.linkId).trim()) data.linkId = text(chosen.linkId);
        }
        data.selectedCandidateId = text(chosen.id || chosen.candidateId);
        node.status = 'draft'; node.updatedAt = now();
        return node;
    }
    function renderCandidates(node, root, actions){
        const candidates = Array.isArray(node.data?.candidates) ? node.data.candidates.filter(item => item && typeof item === 'object') : [];
        if(!candidates.length) return;
        const title = document.createElement('div'); title.textContent = `系统推荐 ${candidates.length} 条候选（采用后仍需人工确认）`; title.style.cssText = 'margin-top:2px;color:#155eef;font-size:11px;font-weight:800'; root.appendChild(title);
        const list = document.createElement('div'); list.style.cssText = 'display:flex;flex-direction:column;gap:6px';
        candidates.forEach((candidate, index) => {
            const item = document.createElement('div'); item.style.cssText = 'border:1px solid #c7d7fe;border-radius:8px;background:#f5f8ff;padding:7px;display:flex;flex-direction:column;gap:5px';
            const head = document.createElement('strong'); head.textContent = candidateId(candidate, index); head.style.cssText = 'font-size:11px;color:#1d4f91';
            const body = document.createElement('span'); body.textContent = candidateSummary(kindOf(node), candidate) || '候选内容为空，请改为手动填写。'; body.style.cssText = 'font-size:11px;color:#475467;line-height:1.4';
            const adopt = button('采用此候选', 'secondary', () => { applyCandidate(node, candidate); actions?.onApplyCandidate?.(node, candidate); });
            item.append(head, body, adopt); list.appendChild(item);
        });
        root.appendChild(list);
    }
    function taskSpecs(group){
        const data = dataFor(group);
        const mainCount = Math.max(1, Math.min(20, Number(data.mainCount) || 5));
        const detailCount = Math.max(1, Math.min(20, Number(data.detailCount) || 6));
        const skuCodes = text(data.skuCodes).split(/[，,\n]/).map(item => item.trim()).filter(Boolean);
        const tasks = [];
        for(let index = 1; index <= mainCount; index++) tasks.push({taskType:'main_square', sequence:index, title:`主图方图 ${index}/${mainCount}`, dimensions:'1440×1440', requiresOwnProductRef:true});
        skuCodes.forEach((sku, index) => tasks.push({taskType:'sku', sequence:index + 1, title:`SKU 图 ${sku}`, dimensions:'1440×1920', skuCode:sku, requiresOwnProductRef:true}));
        for(let index = 1; index <= detailCount; index++) tasks.push({taskType:'detail', sequence:index, title:`详情图 ${index}/${detailCount}`, dimensions:'1440×2880', requiresOwnProductRef:true});
        return tasks;
    }
    function createTaskNodes(group, options){
        const opts = options && typeof options === 'object' ? options : {};
        const source = taskSpecs(group);
        const baseX = Number.isFinite(opts.x) ? opts.x : (Number(group.x) || 0) + 460;
        const baseY = Number.isFinite(opts.y) ? opts.y : Number(group.y) || 0;
        const columns = 3;
        const created = source.map((spec, index) => createNode('image_task', {
            x:baseX + (index % columns) * 450, y:baseY + Math.floor(index / columns) * 525,
            title:spec.title,
            data:{...defaultData('image_task'), ...spec, linkId:text(group.data?.linkId), prompt:`【${spec.title}】\n参考图说明：\n画面描述：\n页面中需要带出的文字：`}
        }));
        group.data.createdTaskIds = created.map(node => node.id);
        group.status = 'ready'; group.updatedAt = now();
        return created;
    }
    function snapshotTaskConfig(node){
        const data = dataFor(node);
        return {version:Math.max(1, Number(data.configVersion) || 1), savedAt:now(), prompt:text(data.prompt), referenceNodeIds:text(data.referenceNodeIds), ownProductReferenceIds:text(data.ownProductReferenceIds), model:text(data.model), dimensions:text(data.dimensions), count:Math.max(1, Number(data.count) || 1)};
    }
    function saveTaskConfigVersion(node, actions){
        const data = dataFor(node);
        const version = Math.max(1, Number(data.configVersion) || 1);
        const snapshot = {...snapshotTaskConfig(node), reason:actions?.reason || 'manual_save'};
        data.configVersions = [...(Array.isArray(data.configVersions) ? data.configVersions : []), snapshot];
        data.configVersion = version + 1;
        data.configDirty = false;
        node.status = 'ready'; node.revision = Math.max(0, Number(node.revision) || 0) + 1; node.updatedAt = now();
        actions?.onSaveConfig?.(node, snapshot);
        return snapshot;
    }
    function renderCore(node, root, actions){
        const data = dataFor(node);
        root.append(chip(node), note(KIND_META.core_hypothesis.subtitle));
        root.appendChild(note(`核心假设编号：${data.hypothesisId || node.id}（链接方向必须与此卡直接连线）`, '#667085'));
        field(root, node, '候选来源', 'candidateSource', {placeholder:'系统推荐候选 / 人工新增'}, actions);
        field(root, node, '我已确认我品产品文档', 'productDocumentConfirmed', {type:'checkbox'}, actions);
        HYPOTHESIS_FIELDS.forEach(([key, label]) => field(root, node, label, `hypothesis.${key}`, {multiline:true, rows:2, placeholder:label}, actions));
        renderCandidates(node, root, actions);
        const row = actionsRow();
        row.appendChild(button('生成多条候选', 'secondary', () => actions?.onRunCandidates?.(node)));
        row.appendChild(button(node.status === 'confirmed' ? '已锁定' : '锁定核心假设', 'primary', () => markConfirmed(node, actions)));
        root.appendChild(row);
    }
    function renderLink(node, root, actions){
        root.append(chip(node), note(KIND_META.link_direction.subtitle));
        field(root, node, '链接编号（稳定 ID）', 'linkId', {placeholder:'例如 L01'}, actions);
        field(root, node, '链接名称', 'linkName', {placeholder:'例如 通勤便携方向'}, actions);
        field(root, node, '来源核心假设编号', 'sourceHypothesisId', {placeholder:'填写或通过连线确认'}, actions);
        field(root, node, '核心假设摘要', 'hypothesisSummary', {multiline:true, rows:3, placeholder:'仅作链接判断摘要，不改写七段式假设'}, actions);
        field(root, node, '链接传播方向', 'communication', {multiline:true, rows:3, placeholder:'系统推荐后由人工选择与改写'}, actions);
        field(root, node, '该链接包含的 SKU（逗号分隔）', 'skuCodes', {placeholder:'SKU-001, SKU-002'}, actions);
        renderCandidates(node, root, actions);
        const row = actionsRow();
        row.appendChild(button('生成多条候选', 'secondary', () => actions?.onRunCandidates?.(node)));
        row.appendChild(button(node.status === 'confirmed' ? '已确认链接' : '确认链接与 SKU', 'primary', () => markConfirmed(node, actions)));
        root.appendChild(row);
    }
    function renderVisual(node, root, actions){
        root.append(chip(node), note(KIND_META.visual_direction.subtitle));
        field(root, node, '对应链接编号', 'linkId', {placeholder:'例如 L01'}, actions);
        field(root, node, '场景', 'scene', {multiline:true, rows:2, placeholder:'使用场景、情绪和构图焦点'}, actions);
        field(root, node, '主色', 'primaryColor', {placeholder:'例如 雾蓝'}, actions);
        field(root, node, '辅助色', 'secondaryColor', {placeholder:'例如 暖白'}, actions);
        field(root, node, '光感', 'lighting', {placeholder:'例如 柔和侧逆光'}, actions);
        field(root, node, '背景', 'background', {placeholder:'例如 干净的通勤桌面'}, actions);
        field(root, node, '信息组件', 'infoComponents', {multiline:true, rows:2, placeholder:'例如 品牌、主卖点、规格区'}, actions);
        renderCandidates(node, root, actions);
        const row = actionsRow();
        row.appendChild(button('生成多条候选', 'secondary', () => actions?.onRunCandidates?.(node)));
        row.appendChild(button(node.status === 'confirmed' ? '已确认视觉方向' : '确认视觉方向', 'primary', () => markConfirmed(node, actions)));
        row.appendChild(button('创建整套素材任务', 'secondary', () => actions?.onCreateTaskGroup?.(node)));
        root.appendChild(row);
    }
    function profileFieldLabel(path){
        const labels={
            'basic.brand':'品牌','basic.productName':'产品名称','basic.category':'产品类别','basic.internalCode':'产品内部编码','basic.platform':'所属平台','basic.link':'原始链接',
            'specs.packageForm':'包装形式','specs.packageSpec':'包装规格','specs.material':'产品材质','specs.formula':'配方/成分','specs.specialProcess':'特殊工艺','specs.color':'颜色','specs.size':'尺寸',
            assetNodeIds:'已绑定素材卡'
        };
        return labels[path] || path;
    }
    function applyProfileSuggestion(node, suggestion, actions){
        const data=dataFor(node); const path=text(suggestion?.path); const value=text(suggestion?.value);
        if(!path || !value) return;
        if(path === 'assetNodeIds'){
            const ids=[...new Set(`${data.assetNodeIds || ''},${value}`.split(/[,，]/).map(item=>item.trim()).filter(Boolean))];
            data.assetNodeIds=ids.join(', ');
        }else setPath(data,path,value);
        data.confirmedFields={...(data.confirmedFields || {}),[path]:'adopted'};
        suggestion.status='adopted'; suggestion.adoptedAt=now(); node.updatedAt=now();
        actions?.onChange?.(node,{path,value,source:'suggestion'});
    }
    function ignoreProfileSuggestion(node, suggestion, actions){
        if(!suggestion)return;
        suggestion.status='ignored';suggestion.ignoredAt=now();node.updatedAt=now();actions?.onChange?.(node,{path:suggestion.path,source:'suggestion_ignored'});
    }
    function renderProductProfile(node, root, actions){
        const data=dataFor(node);
        root.classList.add('opportunity-product-profile-card');
        root.append(chip(node),note(KIND_META.product_profile.subtitle,'#155eef'));
        titleField(root,node,actions);
        root.appendChild(note('字段由人工填写或采用建议后即视为已确认；后续素材接入只会新增建议，不会覆盖已确认值。','#475467'));
        const basicTitle=document.createElement('strong');basicTitle.textContent='基础信息';basicTitle.style.cssText='font-size:12px;color:#1d2939;margin-top:2px';root.appendChild(basicTitle);
        ['brand','productName','category','internalCode','platform','link'].forEach(key=>field(root,node,profileFieldLabel(`basic.${key}`),`basic.${key}`,{placeholder:key==='platform'?'例如 天猫':key==='link'?'原始商品链接':''},actions));
        const specTitle=document.createElement('strong');specTitle.textContent='规格与参数';specTitle.style.cssText='font-size:12px;color:#1d2939;margin-top:4px';root.appendChild(specTitle);
        ['packageForm','packageSpec','material','formula','specialProcess','color','size'].forEach(key=>field(root,node,profileFieldLabel(`specs.${key}`),`specs.${key}`,{placeholder:'未填写'},actions));
        field(root,node,'已绑定素材卡 ID（逗号分隔）','assetNodeIds',{multiline:true,rows:2,placeholder:'图片、说明书、检测报告等素材接入本卡后会自动列入建议'},actions);
        const sourceRow=actionsRow();sourceRow.append(button('读取新增接入素材','secondary',()=>actions?.onExtractProfileSources?.(node)),button('从档案创建处理节点','primary',()=>actions?.onCreateProcessor?.(node)));root.appendChild(sourceRow);

        const customTitle=document.createElement('strong');customTitle.textContent='自定义参数';customTitle.style.cssText='font-size:12px;color:#1d2939;margin-top:4px';root.appendChild(customTitle);
        if(!data.customFields.length)root.appendChild(note('暂无自定义参数；可添加文本、数值、单选、多选或开关字段。','#667085'));
        data.customFields.forEach((item,index)=>{
            const row=document.createElement('div');row.style.cssText='border:1px solid #eaecf0;border-radius:8px;padding:7px;display:flex;flex-direction:column;gap:5px';
            const meta=document.createElement('small');meta.textContent=`${item.label || `自定义字段 ${index+1}`} · ${item.type || 'text'}`;meta.style.cssText='color:#667085;font-weight:700';row.appendChild(meta);
            root.appendChild(row);
            const mode=item.type==='switch'?{type:'checkbox'}:item.type==='number'?{type:'number'}:item.type==='multiselect'?{multiline:true,rows:2,placeholder:'多个选项用逗号分隔'}:{placeholder:'填写参数值'};
            field(row,node,item.label || `自定义字段 ${index+1}`,`customFields.${index}.value`,mode,actions);
            const controls=actionsRow();controls.appendChild(button('删除参数','secondary',()=>{data.customFields.splice(index,1);node.updatedAt=now();actions?.onChange?.(node,{path:'customFields',source:'manual'});actions?.onRefresh?.();}));row.appendChild(controls);
        });
        const addCustom=actionsRow();addCustom.appendChild(button('新增自定义参数','secondary',()=>{const label=text(global.prompt?.('参数名称','')).trim();if(!label)return;const kind=text(global.prompt?.('字段类型：text / number / select / multiselect / switch','text')).trim().toLowerCase();const type=['text','number','select','multiselect','switch'].includes(kind)?kind:'text';data.customFields.push({id:`field_${Date.now()}_${Math.random().toString(16).slice(2,6)}`,label,type,value:type==='switch'?false:''});node.updatedAt=now();actions?.onChange?.(node,{path:'customFields',source:'manual'});actions?.onRefresh?.();}));root.appendChild(addCustom);

        const skuTitle=document.createElement('strong');skuTitle.textContent='SKU 与已通过预览';skuTitle.style.cssText='font-size:12px;color:#1d2939;margin-top:4px';root.appendChild(skuTitle);
        if(!data.skus.length)root.appendChild(note('暂无 SKU。新增 SKU 后，可同步生成对应 SKU 图任务；其通过版本会进入右侧商品页预览。','#667085'));
        data.skus.forEach((sku,index)=>{
            const row=document.createElement('div');row.style.cssText='border:1px solid #d0d5dd;border-radius:9px;background:#f8fafc;padding:8px;display:flex;flex-direction:column;gap:6px';
            const heading=document.createElement('strong');heading.textContent=`SKU ${index+1}`;heading.style.cssText='font-size:11px;color:#344054';row.appendChild(heading);
            field(row,node,'SKU 编码',`skus.${index}.code`,{placeholder:'例如 SKU-001'},actions);
            field(row,node,'SKU 名称',`skus.${index}.name`,{placeholder:'例如 120g 单支装'},actions);
            field(row,node,'规格',`skus.${index}.spec`,{placeholder:'容量、颜色、尺寸等'},actions);
            field(row,node,'价格',`skus.${index}.price`,{type:'number',placeholder:'可选'},actions);
            field(row,node,'SKU 自定义参数',`skus.${index}.params`,{multiline:true,rows:2,placeholder:'例如 颜色=蓝，规格=120g'},actions);
            field(row,node,'SKU 专属图片素材卡 ID',`skus.${index}.imageNodeIds`,{placeholder:'可选，逗号分隔'},actions);
            const controls=actionsRow();controls.appendChild(button('删除 SKU','secondary',()=>{data.skus.splice(index,1);node.updatedAt=now();actions?.onChange?.(node,{path:'skus',source:'manual'});actions?.onRefresh?.();}));row.appendChild(controls);root.appendChild(row);
        });
        const skuActions=actionsRow();skuActions.appendChild(button('新增 SKU','secondary',()=>{data.skus.push({id:`sku_${Date.now()}_${Math.random().toString(16).slice(2,6)}`,code:'',name:'',spec:'',price:'',params:'',imageNodeIds:''});node.updatedAt=now();actions?.onChange?.(node,{path:'skus',source:'manual'});actions?.onRefresh?.();}));skuActions.appendChild(button('同步商品任务区','primary',()=>actions?.onSyncProfileTasks?.(node)));root.appendChild(skuActions);

        const suggestions=data.suggestions.filter(item=>item && item.status!=='adopted' && item.status!=='ignored');
        if(suggestions.length){
            const title=document.createElement('strong');title.textContent=`待人工确认建议（${suggestions.length}）`;title.style.cssText='font-size:12px;color:#155eef;margin-top:4px';root.appendChild(title);
            suggestions.forEach(suggestion=>{const card=document.createElement('div');card.style.cssText='border:1px solid #b2ddff;border-radius:8px;background:#eff8ff;padding:7px;display:flex;flex-direction:column;gap:4px';const line=document.createElement('span');line.textContent=`${profileFieldLabel(suggestion.path)}：${suggestion.value || '（未识别到可采用值）'}`;line.style.cssText='color:#175cd3;font-weight:800;font-size:11px';const noteEl=document.createElement('small');noteEl.textContent=`来源：${suggestion.sourceTitle || suggestion.sourceId || '接入素材'}${suggestion.evidence ? `；证据：${suggestion.evidence}` : ''}${suggestion.current ? `；当前：${suggestion.current}` : ''}`;noteEl.style.cssText='color:#475467';const controls=actionsRow();controls.append(button('采用','primary',()=>{applyProfileSuggestion(node,suggestion,actions);actions?.onRefresh?.();}),button('忽略','secondary',()=>{ignoreProfileSuggestion(node,suggestion,actions);actions?.onRefresh?.();}));card.append(line,noteEl,controls);root.appendChild(card);});
        }
    }    function renderProductTaskCategory(node, root, actions){
        const data=dataFor(node);const labels={main:'主图任务',sku:'SKU 图任务',detail:'详情图任务'};const descriptions={main:'用于创建首屏主图、卖点主图或长图任务。',sku:'按需为某个 SKU 创建专属展示任务。',detail:'用于创建详情页中的任意模块图片任务。'};const created=Array.isArray(data.createdTaskIds)?data.createdTaskIds.length:0;
        root.append(chip(node),note(descriptions[data.categoryType] || KIND_META.task_group.subtitle));
        root.appendChild(note(`任务类别：${labels[data.categoryType] || '未分类'} · 已创建 ${created} 张具体图片任务。`, '#155eef'));
        if(data.categoryType==='sku')root.appendChild(note('SKU 由商品档案维护。新建图片任务时可选择对应 SKU；不限制任务数量。','#667085'));
        else root.appendChild(note('此卡只代表任务类别，不预设数量；按需要逐张新建图片任务。','#667085'));
        const row=actionsRow();row.appendChild(button('新建图片任务','primary',()=>actions?.onAddImageTask?.(node)));if(created)row.appendChild(button('管理任务顺序','secondary',()=>actions?.onManageTaskOrder?.(node)));root.appendChild(row);
    }    function renderTaskGroup(node, root, actions){
        if(node.data?.categoryType){renderProductTaskCategory(node,root,actions);return;}
        const created = Array.isArray(node.data?.createdTaskIds) ? node.data.createdTaskIds.length : 0;
        root.append(chip(node), note(KIND_META.task_group.subtitle));
        if(node.data?.productProfileId) root.appendChild(note('已绑定标准商品档案；SKU 由商品档案同步，任务可单独增删和调整顺序。','#155eef'));
        field(root, node, '对应链接编号', 'linkId', {placeholder:'例如 L01'}, actions);
        field(root, node, 'SKU（逗号分隔，每个 SKU 生成一张 SKU 图）', 'skuCodes', {placeholder:'SKU-001, SKU-002'}, actions);
        field(root, node, '主图方图数量', 'mainCount', {type:'number'}, actions);
        field(root, node, '详情图数量', 'detailCount', {type:'number'}, actions);
        root.appendChild(note(created ? `已创建 ${created} 张独立任务卡。再次创建会新增一套任务卡，不会覆盖已有任务。` : '确认视觉方向后，在此创建整套独立任务卡。'));
        const row = actionsRow();
        row.appendChild(button('创建标准任务卡', 'primary', () => actions?.onCreateTasks?.(node)));
        if(created) row.appendChild(button('管理任务顺序', 'secondary', () => actions?.onManageTaskOrder?.(node)));
        root.appendChild(row);
    }
    function renderNote(node, root, actions){
        root.append(chip(node), note(KIND_META.note.subtitle));
        field(root, node, '说明内容', 'content', {multiline:true, rows:8, placeholder:'补充背景、人工判断、待验证信息，或明确本轮分析的边界。'}, actions);
        root.appendChild(note('该卡可直接连线到分析节点；只有点击“分析连线输入”时才会进入本轮固定输入快照。', '#667085'));
    }
    function renderImageTask(node, root, actions){
        const data = dataFor(node);
        root.append(chip(node), note(`${data.taskType || 'image'} · ${data.dimensions || '尺寸待定'} · ${data.configDirty ? '配置待保存' : '当前配置已固化'} · 配置版本 v${Math.max(1, Number(data.configVersion) || 1)} · ${data.reviewStatus || '待人工审核'}`, data.configDirty ? '#b54708' : '#475467'));
        if(data.skuCode) root.appendChild(note(`SKU：${data.skuCode}`, '#155eef'));
        if(data.taskType === 'annotation_edit'){
            const marks = Array.isArray(data.annotation?.annotations) ? data.annotation.annotations.length : 0;
            root.appendChild(note(`圈选修改任务：已保留原图、标注辅助图和 ${marks} 个标注区域；可先修改提示词与参考图，再手动创建生图链路。`, '#8a5d00'));
        }        root.appendChild(note('生图模型：GPT-Image-2（当前画布统一维护，不支持单卡覆盖）', '#155eef'));
        field(root, node, '尺寸', 'dimensions', {placeholder:'1440×1440'}, actions);
        field(root, node, '单次生成数量', 'count', {type:'number'}, actions);
        field(root, node, '生图提示词', 'prompt', {multiline:true, rows:7, placeholder:'参考图说明、画面描述、页面中需要带出的文字'}, actions);
        if(data.referenceRecommendation?.note) root.appendChild(note(`系统参考图建议：${data.referenceRecommendation.note}`, '#155eef'));
        const referenceIds = [...new Set(`${data.referenceNodeIds || ''},${data.ownProductReferenceIds || ''}`.split(',').map((item) => item.trim()).filter(Boolean))];
        const referenceRow = actionsRow();
        referenceRow.appendChild(button(`从画布选择参考图${referenceIds.length ? `（已选 ${referenceIds.length}）` : ''}`, 'secondary', () => actions?.onPickReferences?.(node)));
        root.appendChild(referenceRow);
        field(root, node, '一般参考图节点 ID（逗号分隔）', 'referenceNodeIds', {placeholder:'img_xxx, img_yyy'}, actions);
        field(root, node, '涉及产品 / 包装', 'requiresOwnProductRef', {type:'checkbox'}, actions);
        if(data.requiresOwnProductRef) field(root, node, '我品参考图节点 ID（必填）', 'ownProductReferenceIds', {placeholder:'img_product_xxx'}, actions);
        if(data.queueStatus){
            root.appendChild(note(`批量队列：${data.queueStatus}`, data.queueStatus.includes('失败') ? '#b42318' : data.queueStatus.includes('运行') ? '#6941c6' : '#087443'));
        }        const taskInfo = typeof actions?.taskInfo === 'function' ? (actions.taskInfo(node) || {}) : {};
        root.appendChild(note(`已保存 ${Array.isArray(data.configVersions) ? data.configVersions.length : 0} 个历史配置 · ${Number(taskInfo.chainCount) || 0} 条生图链路 · 当前 ${Number(taskInfo.resultCount) || 0} 张输出。`, '#667085'));
        const results = typeof actions?.taskResults === 'function' ? (actions.taskResults(node) || []) : [];
        if(results.length){
            const title = document.createElement('div'); title.textContent = `逐张人工审核（${results.length} 张）`; title.style.cssText = 'margin-top:2px;color:#475467;font-size:11px;font-weight:800'; root.appendChild(title);
            const list = document.createElement('div'); list.style.cssText = 'display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px';
            results.forEach((result, index) => {
                const review = data.imageReviews?.[result.url] || {}; const state = review.status || '待人工审核';
                const item = document.createElement('div'); item.style.cssText = 'border:1px solid #d0d5dd;border-radius:8px;background:#fff;padding:6px;display:flex;flex-direction:column;gap:5px';
                const image = document.createElement('img'); image.src = result.url; image.alt = `结果 ${index + 1}`; image.style.cssText = 'width:100%;height:86px;object-fit:cover;border-radius:5px;background:#f2f4f7'; item.appendChild(image);
                const status = document.createElement('small'); status.textContent = `结果 ${index + 1}：${state}`; status.style.cssText = `color:${state === '通过' ? '#087443' : state === '需要修改' ? '#8a5d00' : state === '拒绝' ? '#b42318' : '#667085'};font-weight:800;font-size:10px`; item.appendChild(status);
                const controls = document.createElement('div'); controls.style.cssText = 'display:flex;gap:4px;flex-wrap:wrap';
                controls.append(
                    button('通过', 'primary', () => actions?.onReviewImage?.(node, result.url, '通过')),
                    button('修改', 'warning', () => actions?.onReviewImage?.(node, result.url, '需要修改')),
                    button('淘汰', 'secondary', () => actions?.onReviewImage?.(node, result.url, '拒绝'))
                );
                item.appendChild(controls); list.appendChild(item);
            });
            root.appendChild(list);
        }        const row = actionsRow();
        row.appendChild(button('保存新的配置版本', 'primary', () => saveTaskConfigVersion(node, actions)));
        row.appendChild(button('创建生图链路', 'secondary', () => actions?.onMaterialize?.(node)));
        row.appendChild(button('高亮整条链路', 'secondary', () => actions?.onHighlight?.(node)));
        root.appendChild(row);
        const review = actionsRow();
        review.appendChild(button('全部通过', 'primary', () => actions?.onReview?.(node, '通过')));
        review.appendChild(button('全部需修改', 'warning', () => actions?.onReview?.(node, '需要修改')));
        review.appendChild(button('全部淘汰', 'secondary', () => actions?.onReview?.(node, '拒绝')));
        root.appendChild(review);
        if(data.taskType === 'main_square' && data.reviewStatus === '通过'){
            const longTask = actionsRow();
            longTask.appendChild(button('以此定稿创建长图任务', 'primary', () => actions?.onCreateMainLong?.(node)));
            root.appendChild(longTask);
        }    }
    function titleField(root, node, actions){
        const wrap = document.createElement('label'); wrap.style.cssText='display:flex;flex-direction:column;gap:3px;font-size:11px;font-weight:700;color:#475467';
        const label = document.createElement('span'); label.textContent='名称';
        const input = document.createElement('input'); input.value=text(node.title); input.maxLength=120; input.style.cssText='border:1px solid #d0d5dd;border-radius:7px;padding:6px 7px;font:inherit;font-weight:500;color:#344054;background:#fff';
        input.oninput=event=>{node.title=text(event.target.value).slice(0,120);node.updatedAt=now();actions?.onChange?.();}; wrap.append(label,input);root.appendChild(wrap);
    }
    function tagsField(root, node, path, actions){ field(root,node,'标签（逗号分隔）',path,{placeholder:'例如 竞品, 视觉参考'},actions); const data=dataFor(node); const current=getPath(data,path); if(Array.isArray(current)) setPath(data,path,current.join(', ')); }
    function normaliseTags(node, path){ const data=dataFor(node); const raw=getPath(data,path); if(typeof raw === 'string') setPath(data,path,[...new Set(raw.split(/[,，]/).map(item=>item.trim()).filter(Boolean))]); }
    function assetPreviewUrl(asset){
        const value=text(asset?.thumbnail_url || asset?.preview_url || asset?.url || asset?.relative_path).trim();
        return /^(?:https?:|\/|blob:|data:image\/)/i.test(value) ? value : '';
    }
    function assetFileExtension(asset){
        const value=text(asset?.name || asset?.url).split(/[?#]/,1)[0];
        const match=value.match(/\.([a-z0-9]{1,10})$/i); return match ? match[1].toUpperCase() : text(asset?.media_kind || 'FILE').toUpperCase();
    }
    function isMarkdownAsset(asset){
        const value=text(asset?.name || asset?.url || asset?.relative_path).split(/[?#]/,1)[0];
        return /\.(?:md|markdown)$/i.test(value) || /(?:^|\/)markdown(?:;|$)/i.test(text(asset?.mime));
    }
    function renderMarkdownAssetPreview(node, root, asset, actions){
        const state=actions?.getMarkdownPreview?.(asset) || {status:'idle', markdown:''};
        const preview=document.createElement('button');preview.type='button';preview.className='opportunity-markdown-asset-preview';preview.title='双击在右侧阅读 Markdown 富文本';preview.setAttribute('aria-label',`${asset.name || node.title || 'Markdown 素材'}：双击阅读富文本`);
        const head=document.createElement('span');head.className='opportunity-markdown-asset-preview-head';head.textContent='MARKDOWN · 双击阅读';
        const content=document.createElement('div');content.className='opportunity-markdown-asset-preview-content';
        if(state.status==='ready' && text(state.markdown).trim()){
            if(typeof actions?.renderMarkdownPreview==='function') actions.renderMarkdownPreview(state.markdown,content);
            else content.textContent=text(state.markdown).trim();
        }else if(state.status==='error'){
            content.classList.add('is-error');content.textContent='无法读取 Markdown 预览；可双击后重试。';
        }else{
            content.classList.add('is-loading');content.textContent=state.status==='loading'?'正在生成 Markdown 预览…':'准备读取 Markdown 预览…';
        }
        preview.append(head,content);preview.addEventListener('dblclick',event=>{event.preventDefault();event.stopPropagation();actions?.onOpenMarkdownAssetReader?.(node);});root.appendChild(preview);root.appendChild(note('卡内展示 Markdown 预览；双击预览可在右侧阅读完整富文本。','#667085'));
    }
    function renderAsset(node, root, actions){
        const asset=dataFor(node).asset || {}; const mediaKind=text(asset.media_kind || 'file').toLowerCase(); const previewUrl=assetPreviewUrl(asset);
        root.classList.add('saima-manual-asset-card'); root.append(chip(node),note(KIND_META.asset.subtitle)); titleField(root,node,actions);
        root.appendChild(note(`${mediaKind || 'file'} · ${asset.name || node.title || '未命名素材'}${asset.sheet ? ` · ${asset.sheet}${asset.row ? ` 第 ${asset.row} 行` : ''}` : ''}`, '#475467'));
        if(mediaKind === 'image' && previewUrl){
            const preview=document.createElement('a'); preview.className='saima-manual-preview opportunity-asset-preview'; preview.href=previewUrl; preview.target='_blank'; preview.rel='noopener'; preview.title='打开原图';
            const image=document.createElement('img'); image.src=previewUrl; image.alt=asset.name || node.title || '素材缩略图'; image.draggable=false;
            image.addEventListener('error',()=>{ preview.replaceChildren(); const fallback=document.createElement('div'); fallback.className='saima-manual-file-icon'; const label=document.createElement('span'); label.textContent=assetFileExtension(asset); fallback.appendChild(label); preview.appendChild(fallback); });
            preview.appendChild(image); root.appendChild(preview);
        } else if(isMarkdownAsset(asset)) {
            renderMarkdownAssetPreview(node,root,asset,actions);
        } else {
            const file=document.createElement('div'); file.className='saima-manual-file-icon'; const label=document.createElement('span'); label.textContent=assetFileExtension(asset); file.appendChild(label); root.appendChild(file);
        }
        if(previewUrl){ const link=document.createElement('a');link.href=previewUrl;link.target='_blank';link.rel='noopener';link.textContent=mediaKind === 'image' ? '打开原图' : '打开本地素材';link.style.cssText='font-size:11px;color:#175cd3;font-weight:800';root.appendChild(link); }
        tagsField(root,node,'asset.tags',actions);
        const row=actionsRow(); row.appendChild(button('从此素材创建节点','primary',()=>{normaliseTags(node,'asset.tags');actions?.onCreateProcessor?.(node);})); row.appendChild(button('加入素材组','secondary',()=>actions?.onAddToGroup?.(node))); root.appendChild(row);
    }
    function renderTextAsset(node, root, actions){
        root.append(chip(node),note(KIND_META.text_asset.subtitle));titleField(root,node,actions);field(root,node,'用途说明','label',{placeholder:'例如 市场边界 / 人工判断'},actions);tagsField(root,node,'tags',actions);field(root,node,'内容','content',{multiline:true,rows:9,placeholder:'录入背景、数据、判断或待补充信息。'},actions);field(root,node,'生图提示词（可选，优先使用）','imagePrompt',{multiline:true,rows:6,placeholder:'只填写要传给 API 生图节点的画面、构图、风格、光线与限制。'},actions);root.appendChild(note('接入 API 生图节点时：优先使用本字段；若留空，只提取内容中标注为“生图提示词 / Prompt / 正向提示词 / 视觉描述”的段落。', '#175cd3'));
        const row=actionsRow();row.appendChild(button('从此文字素材创建节点','primary',()=>{normaliseTags(node,'tags');actions?.onCreateProcessor?.(node);}));root.appendChild(row);
    }
    function renderFolderAssetGroup(node, root, actions){
        const data=dataFor(node);const summary=data.folderSummary && typeof data.folderSummary==='object'?data.folderSummary:{};
        const categories=Array.isArray(summary.categories)?summary.categories:[];const total=Number(summary.total || data.memberNodeIds?.length || 0);
        const collapsed=data.folderCollapsed!==false;
        root.classList.add('opportunity-folder-group-card');root.style.maxWidth='340px';
        root.append(chip(node),note('文件夹素材组：组内文件默认折叠，连接本卡时会递归带入全部成员。','#175cd3'));titleField(root,node,actions);
        const path=note(`来源文件夹：${data.folderName || node.title || '未命名文件夹'} · ${total} 个支持文件`,'#475467');path.style.marginTop='1px';root.appendChild(path);
        const grid=document.createElement('div');grid.style.cssText='display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;margin-top:2px';
        categories.slice(0,6).forEach(category=>{
            const item=document.createElement('div');item.style.cssText='min-height:58px;border:1px solid #d0d5dd;border-radius:8px;background:#f8fafc;padding:6px;display:flex;gap:6px;align-items:center;overflow:hidden';
            const previews=Array.isArray(category?.previews)?category.previews:[];
            if(previews.length){
                const thumb=document.createElement('div');thumb.style.cssText='width:42px;height:42px;display:flex;gap:2px;flex:0 0 42px;overflow:hidden;border-radius:5px;background:#e4e7ec';
                previews.slice(0,3).forEach(preview=>{const image=document.createElement('img');image.src=text(preview?.url);image.alt=text(preview?.name || '图片缩略图');image.draggable=false;image.style.cssText='width:100%;height:100%;min-width:0;object-fit:cover';thumb.appendChild(image);});item.appendChild(thumb);
            }else{
                const icon=document.createElement('span');icon.textContent=text(category?.kind || 'file').toUpperCase();icon.style.cssText='font-size:9px;font-weight:900;color:#175cd3;border:1px solid #b2ddff;background:#eff8ff;border-radius:5px;padding:4px;flex:0 0 auto';item.appendChild(icon);
            }
            const copy=document.createElement('div');copy.style.cssText='display:flex;min-width:0;flex:1;flex-direction:column;gap:2px';const label=document.createElement('strong');label.textContent=`${text(category?.label || '文件')} · ${Number(category?.count || 0)}`;label.style.cssText='font-size:11px;color:#344054;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';const names=document.createElement('span');names.textContent=(Array.isArray(category?.names)?category.names:[]).filter(Boolean).join(' · ') || '已归集';names.style.cssText='font-size:10px;color:#667085;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';copy.append(label,names);item.appendChild(copy);grid.appendChild(item);
        });
        if(categories.length) root.appendChild(grid);
        root.appendChild(note('运行分析时，图片会作为视觉输入；表格、PDF、Word、Markdown 等会按文件类型解析并与同组素材一起传入。','#475467'));
        const row=actionsRow();row.appendChild(button(collapsed?`展开 ${total} 个素材`:'收起成员素材','secondary',()=>actions?.onToggleFolderGroup?.(node)));row.appendChild(button('从此素材组创建节点','primary',()=>{normaliseTags(node,'tags');actions?.onCreateProcessor?.(node);}));root.appendChild(row);
    }
    function renderAssetGroup(node, root, actions){
        const data=dataFor(node);
        if(data.folderImport===true){renderFolderAssetGroup(node,root,actions);return;}
        root.append(chip(node),note(KIND_META.asset_group.subtitle));titleField(root,node,actions);tagsField(root,node,'tags',actions);field(root,node,'分组说明','description',{multiline:true,rows:4,placeholder:'例如 竞品 A / 某个主题 / 一组资料'},actions);
        const count=(data.memberNodeIds || []).length;root.appendChild(note(`已归集 ${count} 个素材卡。可把素材卡连线到本组，或在素材卡中点击“加入素材组”。`, '#667085'));
        const row=actionsRow();row.appendChild(button('从此素材组创建节点','primary',()=>{normaliseTags(node,'tags');actions?.onCreateProcessor?.(node);}));root.appendChild(row);
    }    function processorInputSummary(data){
        const inputs=Array.isArray(data.inputRequirements)?data.inputRequirements:[];
        if(!inputs.length)return '未设置显式输入要求；可按需要连接上游素材卡。';
        return inputs.map(item=>`${item.required?'必填':'可选'}：${item.name || '输入'}${item.multiple?'（多份）':''}`).join('；');
    }
    function renderProcessor(node, root, actions){
        const data=dataFor(node);root.append(chip(node),note(KIND_META.processor.subtitle));titleField(root,node,actions);field(root,node,'用途说明','description',{multiline:true,rows:2,placeholder:'说明此节点要解决的问题'},actions);
        const templateName=text(data.templateSnapshot?.name || data.templateId || '自由节点');root.appendChild(note(`模板：${templateName}${data.templateSnapshot?.version ? ` · v${data.templateSnapshot.version}` : ''}`, '#155eef'));
        root.appendChild(note('运行模型：gpt-5.6-terra（当前画布统一维护）', '#155eef'));
        root.appendChild(note(`输入要求：${processorInputSummary(data)}`, data.gaps?.length ? '#b42318' : '#667085'));
        if(data.gaps?.length) root.appendChild(note(`数据缺口：${data.gaps.join('；')}`, '#b42318'));
        const tableProfiles=Array.isArray(data.lastTableProfiles)?data.lastTableProfiles:[];
        if(tableProfiles.length){
            const rows=tableProfiles.reduce((sum,item)=>sum+Number(item?.rows_analyzed || 0),0);
            const truncated=tableProfiles.some(item=>item?.source_truncated);
            root.appendChild(note(`上次本地表格统计：已完整统计 ${rows} 行${truncated?'（源表内容已截断，请缩小范围后重试）':''}。`, truncated?'#b54708':'#155eef'));
        }
        if(data.lastRunError) root.appendChild(note(`最近一次运行失败：${data.lastRunError}`, '#b42318'));
        if(data.templateUpgradeNotice) root.appendChild(note(data.templateUpgradeNotice, '#b54708'));
        field(root,node,'分析提示词要求','prompt',{multiline:true,rows:6,placeholder:'描述需要分析、整理、比较或推导的问题。'},actions);
        field(root,node,'输出格式要求','outputRequirements',{multiline:true,rows:5,placeholder:'描述输出字段、段落、候选形式和质量边界。'},actions);
        field(root,node,'稳定输出字段（逗号分隔）','outputFieldsText',{placeholder:'例如 summary, gaps, prompt_draft'},actions);
        const row=actionsRow();const run=button(node.status==='running'?'运行中…':'运行','primary',()=>{data.outputFields=String(data.outputFieldsText || (data.outputFields||[]).join(',')).split(/[,，]/).map(item=>item.trim()).filter(Boolean);actions?.onRunProcessor?.(node);});run.dataset.opportunityRun='true';run.dataset.nodeId=node.id;row.appendChild(run);row.appendChild(button('选择节点模板','secondary',()=>actions?.onSelectTemplate?.(node)));row.appendChild(button('保存为模板','secondary',()=>actions?.onSaveAsTemplate?.(node)));root.appendChild(row);
    }
    function renderResult(node, root, actions){
        const data=dataFor(node);root.append(chip(node),note(KIND_META.result.subtitle));titleField(root,node,actions);root.appendChild(note(`父节点：${data.parentNodeId || '—'} · 输出版本 v${Math.max(1,Number(data.outputVersion)||1)}${data.templateSnapshot?.name ? ` · ${data.templateSnapshot.name}` : ''}`, '#667085'));
        const content=field(root,node,'结果正文','content',{multiline:true,rows:12,placeholder:'运行结果'},actions);content.title='双击在右侧阅读 Markdown 富文本';content.addEventListener('dblclick',event=>{event.preventDefault();event.stopPropagation();actions?.onOpenResultReader?.(node);});root.appendChild(note('双击结果正文，可在右侧以 Markdown 富文本阅读。','#667085'));const row=actionsRow();row.appendChild(button(data.current===false?'设为当前版本':'当前版本','primary',()=>actions?.onSetCurrentResult?.(node)));row.appendChild(button('另存为文字素材','secondary',()=>actions?.onPromoteResult?.(node)));root.appendChild(row);
    }    function renderWorkflowSlot(node, root, actions){
        const data=dataFor(node);root.append(chip(node),note(KIND_META.workflow_slot.subtitle));titleField(root,node,actions);root.appendChild(note(`${data.direction==='output'?'输出':'输入'}槽位 · ${data.required?'必填':'可选'}${data.multiple?' · 支持多份输入':''}`, '#155eef'));field(root,node,'接口说明','description',{multiline:true,rows:4,placeholder:'说明此接口需要什么信息'},actions);root.appendChild(note(`允许素材：${(data.allowedTypes || []).join('、') || '任意'}。通过连线填充；一键运行前会校验必填输入。`, '#667085'));
    }
    function renderNodeBody(node, callbacks){
        ensureNode(node);
        const actions = callbacks && typeof callbacks === 'object' ? callbacks : {};
        const root = styleCard(document.createElement('section'));
        root.className = `opportunity-card opportunity-card--${kindOf(node)}`;
        const kind = kindOf(node);
        if(kind === 'asset') renderAsset(node, root, actions);
        else if(kind === 'text_asset') renderTextAsset(node, root, actions);
        else if(kind === 'product_profile') renderProductProfile(node, root, actions);
        else if(kind === 'asset_group') renderAssetGroup(node, root, actions);
        else if(kind === 'processor') renderProcessor(node, root, actions);
        else if(kind === 'result') renderResult(node, root, actions);
        else if(kind === 'workflow_slot') renderWorkflowSlot(node, root, actions);
        else if(kind === 'core_hypothesis') renderCore(node, root, actions);
        else if(kind === 'link_direction') renderLink(node, root, actions);
        else if(kind === 'visual_direction') renderVisual(node, root, actions);
        else if(kind === 'task_group') renderTaskGroup(node, root, actions);
        else if(kind === 'image_task') renderImageTask(node, root, actions);
        else if(kind === 'note') renderNote(node, root, actions);
        else root.append(chip(node), note('未识别的产品机会节点。'));
        return root;
    }

    let templateCache = null;
    function clone(value){ return JSON.parse(JSON.stringify(value || {})); }
    function builtinTemplateInstruction(templateId){
        const operation = global.SaimaManualWorkflow?.operationMeta?.(templateId);
        if(operation?.instruction) return text(operation.instruction);
        return KIND_META[templateId]?.subtitle || '';
    }
    function templateDisplayName(templateId, entry){
        return text(entry?.name) || KIND_META[templateId]?.title || global.SaimaManualWorkflow?.operationMeta?.(templateId)?.label || templateId;
    }
    async function loadTemplates(force){
        if(templateCache && !force) return clone(templateCache);
        const response = await fetch('/api/opportunity/templates', {headers:{Accept:'application/json'}});
        if(!response.ok) throw new Error('无法读取产品机会模板设置。');
        const payload = await response.json();
        templateCache = payload && typeof payload === 'object' ? payload : {version:'1.0', templates:{}};
        templateCache.templates = templateCache.templates && typeof templateCache.templates === 'object' ? templateCache.templates : {};
        return clone(templateCache);
    }
    let templateLibraryCache = null;
    async function loadTemplateLibrary(force){
        if(templateLibraryCache && !force) return clone(templateLibraryCache);
        const response = await fetch('/api/opportunity/template-library', {headers:{Accept:'application/json'}});
        if(!response.ok) throw new Error('无法读取 v1.1 模板库。');
        const payload = await response.json();
        templateLibraryCache = payload && typeof payload === 'object' ? payload : {node_templates:{},workflow_templates:{}};
        templateLibraryCache.node_templates = templateLibraryCache.node_templates && typeof templateLibraryCache.node_templates === 'object' ? templateLibraryCache.node_templates : {};
        templateLibraryCache.workflow_templates = templateLibraryCache.workflow_templates && typeof templateLibraryCache.workflow_templates === 'object' ? templateLibraryCache.workflow_templates : {};
        return clone(templateLibraryCache);
    }
    function templateSnapshot(template){
        const value=template && typeof template==='object' ? template : {};
        return {templateId:text(value.id),name:text(value.name),version:Math.max(1,Number(value.version)||1),source:text(value.source||'user'),inputRequirements:clone(value.input_requirements || []),prompt:text(value.prompt),outputRequirements:text(value.output_requirements),outputFields:clone(value.output_fields || []),exampleOutput:text(value.example_output)};
    }
    function applyNodeTemplate(node, template){
        if(!node || !template) return node;
        const data=dataFor(node); const snapshot=templateSnapshot(template);
        node.title=snapshot.name || node.title || '处理节点';
        data.templateId=snapshot.templateId; data.templateSnapshot=snapshot;
        data.inputRequirements=clone(snapshot.inputRequirements); data.prompt=snapshot.prompt; data.outputRequirements=snapshot.outputRequirements; data.outputFields=clone(snapshot.outputFields); data.outputFieldsText=(snapshot.outputFields || []).join(', ');
        node.status='ready'; node.updatedAt=now(); return node;
    }
    function createProcessorFromTemplate(template, options){
        const node=createNode('processor',options || {});
        if(template) applyNodeTemplate(node,template);
        return node;
    }
    function createTextAsset(options){ return createNode('text_asset',options || {}); }
    function createResult(options){ return createNode('result',options || {}); }
    async function applyAnalysisTemplate(node){
        if(!node || node.data?.templateSnapshot) return node?.data?.templateSnapshot || null;
        const templateId = text(node.data?.manualOperation || node.operation).trim();
        if(!templateId) return null;
        try {
            const payload = await loadTemplates(false);
            const entry = payload.templates?.[templateId] || {};
            const mode = text(entry.mode || 'builtin') === 'custom' ? 'custom' : 'builtin';
            const instruction = mode === 'custom' && text(entry.instruction).trim() ? text(entry.instruction) : builtinTemplateInstruction(templateId);
            node.data = {...(node.data || {}), instruction, templateSnapshot:{templateId, name:templateDisplayName(templateId, entry), mode, instruction, appliedAt:now()}};
            return node.data.templateSnapshot;
        } catch (_) {
            return null;
        }
    }
    async function reusableCustomAnalysisTemplates(){
        const payload=await loadTemplates(false);
        return Object.entries(payload.templates || {}).filter(([templateId, entry]) => text(entry?.mode) === 'custom' && text(entry?.baseOperation || '').trim()).map(([templateId, entry]) => ({templateId, ...clone(entry)}));
    }
    async function saveReusableCustomAnalysisTemplate(entry){
        const source=entry && typeof entry === 'object' ? entry : {};
        const name=text(source.name); const instruction=text(source.instruction); const baseOperation=text(source.baseOperation);
        if(!name || !instruction || !baseOperation) throw new Error('可复用模板需要名称、基础分析类型和规则。');
        const payload=await loadTemplates(true); const templates={...(payload.templates || {})};
        const templateId=`custom_${Date.now()}_${Math.random().toString(16).slice(2,8)}`;
        templates[templateId]={name,mode:'custom',instruction,baseOperation,updatedAt:now()};
        const response=await fetch('/api/opportunity/templates',{method:'PUT',headers:{'Content-Type':'application/json',Accept:'application/json'},body:JSON.stringify({templates})});
        if(!response.ok) throw new Error('保存可复用模板失败。');
        templateCache=await response.json(); return {templateId,...templates[templateId]};
    }
    function templateRow(templateId, entry, onDirty){
        const wrap = document.createElement('article');
        wrap.style.cssText = 'border:1px solid #d0d5dd;border-radius:10px;padding:12px;display:flex;flex-direction:column;gap:8px;background:#fff';
        const title = document.createElement('strong'); title.textContent = templateDisplayName(templateId, entry); title.style.cssText = 'font-size:13px;color:#1d2939';
        const id = document.createElement('small'); id.textContent = templateId; id.style.cssText = 'color:#667085;font-size:10px';
        const name = document.createElement('input'); name.value = templateDisplayName(templateId, entry); name.placeholder = '模板名称'; name.style.cssText = 'border:1px solid #d0d5dd;border-radius:7px;padding:7px;font:inherit';
        const mode = document.createElement('select'); mode.style.cssText = 'border:1px solid #d0d5dd;border-radius:7px;padding:7px;font:inherit';
        [['builtin','内置赛马模板'],['custom','自定义模板']].forEach(([value,label]) => { const option = document.createElement('option'); option.value = value; option.textContent = label; option.selected = (text(entry.mode || 'builtin') === value); mode.appendChild(option); });
        const instruction = document.createElement('textarea'); instruction.rows = 7; instruction.placeholder = '内置模板会在首次分析时使用其固定规则；切换为自定义后，可在这里维护新的规则。'; instruction.value = text(entry.instruction) || builtinTemplateInstruction(templateId); instruction.style.cssText = 'width:100%;resize:vertical;border:1px solid #d0d5dd;border-radius:7px;padding:7px;font:12px/1.5 Microsoft YaHei,system-ui,sans-serif;color:#344054';
        const label = document.createElement('label'); label.textContent = '分析 / 生成规则'; label.style.cssText = 'display:flex;flex-direction:column;gap:4px;color:#475467;font-size:11px;font-weight:800'; label.appendChild(instruction);
        const activateCustom = () => { if(mode.value !== 'custom') mode.value = 'custom'; onDirty(); };
        name.addEventListener('input', onDirty); mode.addEventListener('change', onDirty); instruction.addEventListener('input', activateCustom);
        wrap.append(title, id, name, mode, label);
        return {wrap, read:() => ({name:text(name.value).trim() || templateId, mode:mode.value === 'custom' ? 'custom' : 'builtin', instruction:text(instruction.value).trim(), ...(text(entry.baseOperation) ? {baseOperation:text(entry.baseOperation)} : {})})};
    }
    async function openTemplateSettings(){
        let payload;
        try { payload = await loadTemplates(true); } catch(error) { global.alert?.(error.message || String(error)); return; }
        document.getElementById('opportunityTemplateSettings')?.remove();
        const layer = document.createElement('div'); layer.id = 'opportunityTemplateSettings'; layer.style.cssText = 'position:fixed;inset:0;z-index:10050;display:flex;align-items:center;justify-content:center;padding:24px;background:rgba(16,24,40,.46)';
        const panel = document.createElement('section'); panel.style.cssText = 'width:min(900px,96vw);max-height:88vh;overflow:auto;border-radius:16px;background:#f9fafb;box-shadow:0 24px 56px rgba(16,24,40,.3);padding:20px;font-family:Microsoft YaHei,system-ui,sans-serif';
        const header = document.createElement('header'); header.style.cssText = 'display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:14px';
        const copy = document.createElement('div'); copy.innerHTML = '<h2 style="margin:0;color:#101828;font-size:20px">赛马计划模板设置</h2><p style="margin:6px 0 0;color:#667085;font-size:12px;line-height:1.5">默认使用内置规则。切换为自定义后，只影响之后首次执行的分析；已运行节点会保留当次规则快照。</p>';
        const close = button('关闭', 'secondary', () => layer.remove()); header.append(copy, close); panel.appendChild(header);
        const list = document.createElement('div'); list.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:10px';
        const rows = Object.entries(payload.templates || {}).map(([templateId, entry]) => { const row = templateRow(templateId, entry || {}, () => { save.disabled = false; }); list.appendChild(row.wrap); return [templateId, row]; });
        panel.appendChild(list);
        const footer = document.createElement('footer'); footer.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;margin-top:16px';
        const save = button('保存全局模板', 'primary', async () => {
            const templates = {}; rows.forEach(([templateId, row]) => { templates[templateId] = row.read(); });
            save.disabled = true; save.textContent = '保存中…';
            try {
                const response = await fetch('/api/opportunity/templates', {method:'PUT', headers:{'Content-Type':'application/json',Accept:'application/json'}, body:JSON.stringify({templates})});
                if(!response.ok) throw new Error('模板保存失败。');
                templateCache = await response.json(); save.textContent = '已保存';
                setTimeout(() => { if(layer.isConnected) save.textContent = '保存全局模板'; }, 900);
            } catch(error) { save.disabled = false; save.textContent = '保存全局模板'; global.alert?.(error.message || String(error)); }
        });
        save.disabled = true; footer.append(close.cloneNode(true), save); footer.firstChild.addEventListener('click', () => layer.remove()); panel.appendChild(footer);
        layer.appendChild(panel); layer.addEventListener('mousedown', event => { if(event.target === layer) layer.remove(); }); document.body.appendChild(layer);
    }

    global.ProductOpportunityWorkflow = {
        WORKFLOW, KIND_META, HYPOTHESIS_FIELDS, isNode, kindOf, ensureNode, createNode, createTaskNodes, profileFieldLabel,
        validateForConfirm, markConfirmed, applyCandidate, saveTaskConfigVersion, renderNodeBody, statusLabel, sync,
        loadTemplates, applyAnalysisTemplate, openTemplateSettings, reusableCustomAnalysisTemplates, saveReusableCustomAnalysisTemplate, loadTemplateLibrary, templateSnapshot, applyNodeTemplate, createProcessorFromTemplate, createTextAsset, createResult
    };
})(window);
















