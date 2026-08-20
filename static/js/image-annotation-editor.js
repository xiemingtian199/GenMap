/*
 * Local annotation editor shared by the normal and smart canvases.
 * The source image, a rendered annotation guide, and a region mask are sent
 * together so providers that support image edits can keep unmarked pixels.
 */
(function(){
  'use strict';
  if(window.ImageAnnotationEditor) return;

  const state = {
    open:false, source:null, options:null, annotations:[], selectedId:'', drag:null,
    sourceWidth:0, sourceHeight:0, uploading:false, running:false
  };
  const q = (selector) => document.querySelector(selector);
  const byId = (id) => document.getElementById(id);
  const esc = (value) => String(value || '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const uid = () => `annotation_${Date.now().toString(36)}_${Math.random().toString(36).slice(2,8)}`;
  const sourceImage = () => byId('annotationSourceImage');
  const overlay = () => byId('annotationOverlay');
  const modal = () => byId('annotationEditModal');
  const stage = () => byId('annotationStage');
  const stageWrap = () => byId('annotationStageWrap');
  const runBtn = () => byId('annotationRunBtn');
  const isTextReplace = () => state.options?.mode === 'text_replace';
  const modeCopy = () => isTextReplace() ? {
    title:'AI 识别改字',
    subtitle:'圈选含文字的区域并填写替换内容。系统只替换选区文字，保留原字体、字号、颜色、字距、阴影、透视和周边画面。',
    listTitle:'文字替换区域', add:'＋ 添加文字区域', promptLabel:'文字替换约束',
    promptPlaceholder:'例如：保持原有排版、对齐、字数层级；未选区不得变化。',
    fieldPlaceholder:'输入替换后的完整文字（仅替换选区原文字）', run:'识别并修改文字',
    running:'正在识别文字并创建修改任务…', empty:'在左侧图片上拖拽圈选含文字的完整区域。<br>圈选后在这里填写替换后的文字。',
    card:'文字区域', overlayEmpty:'拖拽圈选需要替换的文字区域', overlayMissing:'填写替换文字'
  } : {
    title:'局部标注修改', subtitle:'在图片上拖拽圈选区域；每个标注可写修改说明并附一张参考图。',
    listTitle:'标注清单', add:'＋ 添加区域', promptLabel:'整体修改提示词',
    promptPlaceholder:'例如：将圈选处的腕托改为黑色透气网布，保留产品角度、手部、文字和背景不变。',
    fieldPlaceholder:'描述这个区域要如何修改', run:'运行局部修改', running:'正在上传标注并调用 API…',
    empty:'在左侧图片上拖拽即可圈选。<br>圈选后在这里填写要修改的内容。',
    card:'标注', overlayEmpty:'拖拽圈选需要修改的区域', overlayMissing:'填写修改说明'
  };

  function ensureDom(){
    if(byId('annotationEditModal')) return;
    document.body.insertAdjacentHTML('beforeend', `
      <div id="annotationEditModal" class="annotation-edit-modal" role="dialog" aria-modal="true" aria-label="局部标注修改">
        <div class="annotation-edit-panel" role="document">
          <div class="annotation-edit-head">
            <div><div id="annotationEditTitle" class="annotation-edit-title">局部标注修改</div><div id="annotationEditSub" class="annotation-edit-sub">在图片上拖拽圈选区域；每个标注可写修改说明并附一张参考图。</div></div>
            <button id="annotationCloseBtn" class="annotation-edit-close" type="button" title="关闭" aria-label="关闭">✕</button>
          </div>
          <div class="annotation-edit-main">
            <div id="annotationStageWrap" class="annotation-stage-wrap">
              <div id="annotationStage" class="annotation-stage">
                <img id="annotationSourceImage" alt="待修改图片">
                <svg id="annotationOverlay" class="annotation-overlay" xmlns="http://www.w3.org/2000/svg"></svg>
              </div>
            </div>
            <aside class="annotation-sidebar">
              <div class="annotation-side-heading"><span id="annotationListTitle">标注清单</span><button id="annotationAddBtn" class="annotation-add-btn" type="button">+ 添加区域</button></div>
              <div id="annotationList"></div>
            </aside>
          </div>
          <div class="annotation-edit-foot">
            <div class="annotation-prompt-wrap">
              <label for="annotationPrompt"><span id="annotationPromptLabel">整体修改提示词</span><span class="annotation-preserve-note">● 未标注区域默认保持不变</span></label>
              <textarea id="annotationPrompt" placeholder="例如：将圈选处的腕托改为黑色透气网布，保留产品角度、手部、文字和背景不变。"></textarea>
            </div>
            <button id="annotationRunBtn" class="annotation-run-btn" type="button">运行局部修改</button>
          </div>
        </div>
      </div>`);
    byId('annotationCloseBtn').addEventListener('click', close);
    modal().addEventListener('click', event => { if(event.target === modal()) close(); });
    byId('annotationAddBtn').addEventListener('click', () => addAnnotation(true));
    runBtn().addEventListener('click', run);
    overlay().addEventListener('pointerdown', beginPointer);
    window.addEventListener('pointermove', movePointer);
    window.addEventListener('pointerup', endPointer);
    window.addEventListener('resize', layoutStage);
  }
  function syncModeCopy(){
    const copy=modeCopy();
    modal()?.setAttribute('aria-label',copy.title);
    const title=byId('annotationEditTitle'); if(title) title.textContent=copy.title;
    const subtitle=byId('annotationEditSub'); if(subtitle) subtitle.textContent=copy.subtitle;
    const listTitle=byId('annotationListTitle'); if(listTitle) listTitle.textContent=copy.listTitle;
    const add=byId('annotationAddBtn'); if(add) add.textContent=copy.add;
    const label=byId('annotationPromptLabel'); if(label) label.textContent=copy.promptLabel;
    const prompt=byId('annotationPrompt'); if(prompt) prompt.placeholder=copy.promptPlaceholder;
    if(runBtn() && !state.running) runBtn().textContent=copy.run;
  }

  function annotationById(id){ return state.annotations.find(item => item.id === id) || null; }
function select(id, refreshList=true){
    state.selectedId = id || '';
    renderOverlay();
    if(refreshList) renderList();
  }
  function newAnnotation(x, y, w, h){
    const item = {id:uid(), x:Math.round(x), y:Math.round(y), w:Math.max(16,Math.round(w)), h:Math.max(16,Math.round(h)), text:'', reference:null};
    state.annotations.push(item); state.selectedId = item.id; return item;
  }
  function addAnnotation(shouldFocus){
    if(!state.sourceWidth || !state.sourceHeight) return;
    const item = newAnnotation(state.sourceWidth * .32, state.sourceHeight * .32, state.sourceWidth * .36, state.sourceHeight * .26);
    render();
    if(shouldFocus) requestAnimationFrame(() => byId(`annotationText_${item.id}`)?.focus());
  }
  function clampItem(item){
    item.w = Math.max(16, Math.min(state.sourceWidth, item.w));
    item.h = Math.max(16, Math.min(state.sourceHeight, item.h));
    item.x = Math.max(0, Math.min(state.sourceWidth - item.w, item.x));
    item.y = Math.max(0, Math.min(state.sourceHeight - item.h, item.y));
  }
  function pointForEvent(event){
    const rect = overlay().getBoundingClientRect();
    return {
      x:Math.max(0, Math.min(state.sourceWidth, (event.clientX - rect.left) * state.sourceWidth / Math.max(1,rect.width))),
      y:Math.max(0, Math.min(state.sourceHeight, (event.clientY - rect.top) * state.sourceHeight / Math.max(1,rect.height)))
    };
  }
  function beginPointer(event){
    if(!state.open || state.running || event.button !== 0) return;
    const target = event.target;
    const annotationId = target.dataset.annotationId || '';
    const handle = target.dataset.annotationHandle || '';
    const p = pointForEvent(event);
    event.preventDefault();
    if(annotationId){
      const item = annotationById(annotationId); if(!item) return;
      select(annotationId);
      state.drag = {mode:handle ? 'resize' : 'move', handle, itemId:annotationId, start:p, before:{x:item.x,y:item.y,w:item.w,h:item.h}, pointerId:event.pointerId};
    }else{
      const item = newAnnotation(p.x,p.y,2,2);
      state.drag = {mode:'create', itemId:item.id, start:p, pointerId:event.pointerId};
      render();
    }
    overlay().setPointerCapture?.(event.pointerId);
  }
  function movePointer(event){
    const drag = state.drag; if(!drag || event.pointerId !== drag.pointerId) return;
    const item = annotationById(drag.itemId); if(!item) return;
    const p = pointForEvent(event);
    if(drag.mode === 'create'){
      item.x = Math.min(drag.start.x,p.x); item.y = Math.min(drag.start.y,p.y);
      item.w = Math.max(2,Math.abs(p.x-drag.start.x)); item.h = Math.max(2,Math.abs(p.y-drag.start.y));
    } else if(drag.mode === 'move') {
      item.x = drag.before.x + p.x - drag.start.x; item.y = drag.before.y + p.y - drag.start.y;
    } else {
      const dx = p.x-drag.start.x, dy = p.y-drag.start.y, before = drag.before;
      if(drag.handle === 'nw'){ item.x=before.x+dx; item.y=before.y+dy; item.w=before.w-dx; item.h=before.h-dy; }
      if(drag.handle === 'ne'){ item.y=before.y+dy; item.w=before.w+dx; item.h=before.h-dy; }
      if(drag.handle === 'sw'){ item.x=before.x+dx; item.w=before.w-dx; item.h=before.h+dy; }
      if(drag.handle === 'se'){ item.w=before.w+dx; item.h=before.h+dy; }
      if(item.w < 16){ item.x = drag.handle.includes('w') ? before.x + before.w - 16 : item.x; item.w = 16; }
      if(item.h < 16){ item.y = drag.handle.includes('n') ? before.y + before.h - 16 : item.y; item.h = 16; }
    }
    clampItem(item); renderOverlay(); renderList();
  }
  function endPointer(event){
    const drag = state.drag; if(!drag || (event?.pointerId != null && event.pointerId !== drag.pointerId)) return;
    const item = annotationById(drag.itemId);
    if(drag.mode === 'create' && item && (item.w < 18 || item.h < 18)){
      item.x = Math.max(0,item.x - state.sourceWidth*.12); item.y = Math.max(0,item.y - state.sourceHeight*.12);
      item.w = Math.min(state.sourceWidth*.24,state.sourceWidth-item.x); item.h = Math.min(state.sourceHeight*.20,state.sourceHeight-item.y);
    }
    overlay().releasePointerCapture?.(drag.pointerId); state.drag = null; render();
  }
  function renderOverlay(){
    const svg = overlay(); if(!svg) return;
    svg.setAttribute('viewBox', `0 0 ${state.sourceWidth || 1} ${state.sourceHeight || 1}`);
    svg.innerHTML = state.annotations.map((item,index) => {
      const selected = item.id === state.selectedId;
      const label = `${index+1}${item.text ? ` · ${item.text}` : ` · ${modeCopy().overlayMissing}`}`;
      const labelW = Math.min(Math.max(120, label.length * 15), Math.max(150,state.sourceWidth*.7));
      const labelY = Math.max(0,item.y - 29);
      return `<g data-annotation-id="${esc(item.id)}">
        <rect data-annotation-id="${esc(item.id)}" class="annotation-box${selected?' is-selected':''}" x="${item.x}" y="${item.y}" width="${item.w}" height="${item.h}" rx="5"/>
        <rect class="annotation-label-bg" x="${item.x}" y="${labelY}" width="${labelW}" height="25" rx="5"/>
        <text class="annotation-label" x="${item.x+8}" y="${labelY+13}">${esc(label.slice(0,68))}</text>
        ${selected ? [['nw',item.x,item.y],['ne',item.x+item.w,item.y],['sw',item.x,item.y+item.h],['se',item.x+item.w,item.y+item.h]].map(([name,x,y]) => `<circle data-annotation-id="${esc(item.id)}" data-annotation-handle="${name}" class="annotation-handle" cx="${x}" cy="${y}" r="7"/>`).join('') : ''}
      </g>`;
    }).join('') || `<text class="annotation-create-hint" x="${Math.max(16,state.sourceWidth*.04)}" y="${Math.max(38,state.sourceHeight*.08)}">${esc(modeCopy().overlayEmpty)}</text>`;
  }
  function renderList(){
    const list = byId('annotationList'); if(!list) return;
    const copy=modeCopy();
    if(!state.annotations.length){ list.innerHTML = `<div class="annotation-empty">${copy.empty}</div>`; return; }
    list.innerHTML = state.annotations.map((item,index) => `<div class="annotation-card${item.id===state.selectedId?' selected':''}" data-annotation-card="${esc(item.id)}">
      <div class="annotation-card-head"><span>${copy.card} ${index+1}</span><button class="annotation-card-delete" type="button" data-annotation-delete="${esc(item.id)}" title="删除">✕</button></div>
      <textarea id="annotationText_${esc(item.id)}" data-annotation-text="${esc(item.id)}" placeholder="${esc(copy.fieldPlaceholder)}">${esc(item.text)}</textarea>
      ${isTextReplace() ? '' : `<div class="annotation-reference-row">
        <label title="为此标注上传一张参考图"><span>＋ 参考图</span><input type="file" accept="image/*" data-annotation-reference="${esc(item.id)}"></label>
        ${item.reference ? `<span class="annotation-reference-name" title="${esc(item.reference.name)}">${esc(item.reference.name)}</span><button type="button" class="annotation-reference-remove" data-annotation-reference-remove="${esc(item.id)}" title="移除参考图">✕</button>` : '<span class="annotation-reference-name">未添加</span>'}
      </div>`}
    </div>`).join('');
    list.querySelectorAll('[data-annotation-card]').forEach(el => el.addEventListener('click', event => {
      if(event.target.closest('textarea,input,button,label')) return; select(el.dataset.annotationCard);
    }));
    list.querySelectorAll('[data-annotation-text]').forEach(el => {
// 聚焦时不能重建整个列表，否则 textarea 会刚拿到焦点就被替换，表现为无法输入。
      el.addEventListener('focus', () => select(el.dataset.annotationText, false));
      el.addEventListener('input', () => { const item=annotationById(el.dataset.annotationText); if(item){ item.text=el.value; renderOverlay(); } });
    });
    list.querySelectorAll('[data-annotation-delete]').forEach(el => el.addEventListener('click', event => {
      event.stopPropagation(); state.annotations=state.annotations.filter(item=>item.id!==el.dataset.annotationDelete); if(state.selectedId===el.dataset.annotationDelete) state.selectedId=state.annotations[0]?.id||''; render();
    }));
    list.querySelectorAll('[data-annotation-reference]').forEach(el => el.addEventListener('change', event => uploadReference(el.dataset.annotationReference,event.target.files?.[0])));
    list.querySelectorAll('[data-annotation-reference-remove]').forEach(el => el.addEventListener('click', event => { event.stopPropagation(); const item=annotationById(el.dataset.annotationReferenceRemove); if(item){ item.reference=null; renderList(); } }));
  }
  function render(){ renderOverlay(); renderList(); }
  function layoutStage(){
    if(!state.open || !state.sourceWidth || !state.sourceHeight) return;
    const wrap=stageWrap(); const image=sourceImage(); const host=stage(); if(!wrap||!image||!host) return;
    const maxW=Math.max(180,wrap.clientWidth-48), maxH=Math.max(180,wrap.clientHeight-48);
    const scale=Math.min(1,maxW/state.sourceWidth,maxH/state.sourceHeight);
    const w=Math.max(1,Math.round(state.sourceWidth*scale)), h=Math.max(1,Math.round(state.sourceHeight*scale));
    host.style.width=`${w}px`; host.style.height=`${h}px`; image.style.width=`${w}px`; image.style.height=`${h}px`;
  }
  function fileBaseName(){ return String(state.source?.name || 'image').replace(/\.[^.]+$/,'').replace(/[^\w\-\u4e00-\u9fff]+/g,'_').slice(0,60)||'image'; }
  async function parseJsonResponse(response){
    const text=await response.text(); let data={}; try{data=text?JSON.parse(text):{};}catch(e){data={detail:text};}
    if(!response.ok) throw new Error(data.detail||data.error?.message||data.message||`请求失败（HTTP ${response.status}）`);
    return data;
  }
  async function uploadBlob(blob,name){
    const form=new FormData(); form.append('files',blob,name);
    const data=await parseJsonResponse(await fetch('/api/ai/upload',{method:'POST',body:form}));
    const file=data.files?.[0]; if(!file?.url) throw new Error('上传未返回可用文件地址'); return file;
  }
  async function uploadReference(id,file){
    if(!file || state.uploading) return;
    if(!String(file.type||'').startsWith('image/')){ alert('参考图仅支持图片文件。'); return; }
    if(file.size>50*1024*1024){ alert('参考图不能超过 50MB。'); return; }
    const item=annotationById(id); if(!item) return;
    state.uploading=true; renderList();
    try{ const uploaded=await uploadBlob(file,file.name||`${fileBaseName()}_reference.png`); item.reference={url:uploaded.url,name:uploaded.name||file.name||'参考图',mime:uploaded.mime||file.type||'image/png'}; renderList(); }
    catch(error){ alert(`参考图上传失败：${error.message||error}`); }
    finally{state.uploading=false;}
  }
  function guideCanvas(maskOnly){
    const canvas=document.createElement('canvas'); canvas.width=state.sourceWidth; canvas.height=state.sourceHeight;
    const ctx=canvas.getContext('2d');
    if(maskOnly){
      // Image edit APIs use transparent pixels as the editable area.
      ctx.fillStyle='rgba(0,0,0,1)'; ctx.fillRect(0,0,canvas.width,canvas.height);
      state.annotations.forEach(item=>ctx.clearRect(item.x,item.y,item.w,item.h));
      return canvas;
    }
    ctx.drawImage(sourceImage(),0,0,canvas.width,canvas.height);
    const size=Math.max(18,Math.round(Math.min(canvas.width,canvas.height)*.028));
    state.annotations.forEach((item,index)=>{
      ctx.save(); ctx.strokeStyle='#ff2d55'; ctx.fillStyle='rgba(255,45,85,.12)'; ctx.lineWidth=Math.max(3,Math.round(size*.16));
      ctx.fillRect(item.x,item.y,item.w,item.h); ctx.strokeRect(item.x,item.y,item.w,item.h);
      const text=`${index+1}. ${item.text||'修改此区域'}`; ctx.font=`700 ${size}px Arial, sans-serif`;
      const maxW=Math.max(size*8,canvas.width-item.x-size); const width=Math.min(maxW,ctx.measureText(text).width+size);
      const y=Math.max(0,item.y-size*1.55); ctx.fillStyle='#ff2d55'; ctx.fillRect(item.x,y,width,size*1.35);
      ctx.fillStyle='#fff'; ctx.textBaseline='middle'; ctx.fillText(text,item.x+size*.32,y+size*.69,maxW-size*.6); ctx.restore();
    });
    return canvas;
  }
  function toBlob(canvas){ return new Promise((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(new Error('无法导出标注图，请使用本地上传或画布生成的图片。')),'image/png')); }
  function effectivePrompt(userPrompt){
    if(isTextReplace()){
      const lines=state.annotations.map((item,index)=>`文字区域 ${index+1}（x=${Math.round(item.x)}, y=${Math.round(item.y)}, w=${Math.round(item.w)}, h=${Math.round(item.h)}）：识别该框中现有文字，并逐字替换为「${String(item.text || '').trim()}」。`);
      return [
        'Text-localization editing task. The transparent pixels in the supplied PNG mask are the only editable area; opaque pixels are locked.',
        'The first reference image is the original. The annotation guide is for local review only and is not an uploaded reference image.',
        'Only replace the original text inside each selected rectangle with the exact target text supplied below. Do not alter, add, remove, translate, paraphrase, or invent any other text.',
        'Match the original typography as closely as possible: font family and weight, font size, line wrapping, character spacing, kerning, alignment, color, gradient, opacity, stroke, shadow, texture, perspective and local background blending. Keep the target text inside its selected rectangle.',
        'Everything outside the selected rectangles is locked: preserve composition, people, products, logos, all other text, background, lighting, texture, framing and canvas size. Do not crop, redraw, restyle, move or regenerate any unselected area.',
        '这是一次仅改字任务。只识别并替换选区内的原有文字；字体、颜色、字号、字距、描边、阴影、透视与排版需与原图协调一致，任何未选区都不得改动。',
        lines.join('\n'),
        `额外约束：${String(userPrompt||'保持原文字的视觉样式与周边画面完全协调。').trim()}`
      ].filter(Boolean).join('\n\n');
    }
    const lines=state.annotations.map((item,index)=>`标注 ${index+1}（区域 x=${Math.round(item.x)}, y=${Math.round(item.y)}, w=${Math.round(item.w)}, h=${Math.round(item.h)}）：${item.text||'按标注意图修改此处'}${item.reference?`；参考图「${item.reference.name}」仅用于此标注。`:''}`);
    return [
      'Mask semantics: transparent pixels in the supplied PNG mask are the only editable area.',
      'The annotation guide is retained locally for review only and is not an uploaded reference image. Ignore any wording about a second reference image or a white mask.',
      'Only the transparent pixels in the PNG mask may be edited. Opaque pixels are locked and must remain unchanged.',
      '这是一次局部图片编辑。第 1 张参考图是原图；第 2 张是带文字标注的说明图；黑白遮罩中的白色区域为允许编辑区域。',
      '严格只修改白色遮罩和标注框内的内容。除标注区域外，必须保持所有像素内容、构图、主体、文字、背景、光线、镜头和画布尺寸不变；不要裁切、重绘、风格化或移动任何未标注区域。',
      lines.join('\n'),
      `用户整体要求：${String(userPrompt||'按各区域标注执行修改。').trim()}`
    ].filter(Boolean).join('\n\n');
  }
  async function run(){
    if(state.running || state.uploading) return;
    if(!state.annotations.length){ alert('请先在图片上拖拽圈选至少一个需要修改的区域。'); return; }
    if(isTextReplace() && state.annotations.some(item=>!String(item.text||'').trim())){ alert('请为每个文字区域填写替换后的完整文字。'); return; }
    const promptInput=byId('annotationPrompt'); const oldText=runBtn().textContent;
    state.running=true; runBtn().disabled=true; runBtn().textContent=modeCopy().running;
    try{
      const base=fileBaseName();
      const [guideFile,maskFile]=await Promise.all([
        toBlob(guideCanvas(false)).then(blob=>uploadBlob(blob,`${base}_annotation_guide.png`)),
        toBlob(guideCanvas(true)).then(blob=>uploadBlob(blob,`${base}_annotation_mask.png`))
      ]);
      const localReferences=isTextReplace() ? [] : state.annotations.map(item=>item.reference).filter(Boolean).slice(0,4).map((ref,index)=>({url:ref.url,name:ref.name||`标注参考图 ${index+1}`,role:'annotation_reference',kind:'image',mime:ref.mime||''}));
      const payload={
        prompt:effectivePrompt(promptInput.value),
        provider_id:state.options?.providerId||'comfly', model:state.options?.model||'', size:state.options?.size||'1024x1024', quality:state.options?.quality||'auto', n:1,
        edit_mode:isTextReplace() ? 'text_replace' : 'annotation_edit',
        source_url:state.source.url,
        text_regions:isTextReplace() ? state.annotations.map(item=>({x:item.x,y:item.y,w:item.w,h:item.h,text:String(item.text||'').trim()})) : [],
        reference_images:[
          {url:state.source.url,name:state.source.name||'原图',role:'source',kind:'image'},
          {url:guideFile.url,name:guideFile.name||`${base}_annotation_guide.png`,role:'annotation_guide',kind:'image',mime:guideFile.mime||'image/png'},
          {url:maskFile.url,name:maskFile.name||`${base}_annotation_mask.png`,role:'mask',kind:'image',mime:maskFile.mime||'image/png'},
          ...localReferences
        ]
      };
      const context={source:state.source,options:state.options,annotations:state.annotations.map(item=>({...item})),payload,guide:guideFile,mask:maskFile};
      // 画布适配器会把任务提交到可追踪的 API 队列，并在原图右侧创建独立分支。
      if(typeof state.options?.queueApiEdit === 'function'){
        runBtn().textContent='正在创建 API 生图分支…';
        await state.options.queueApiEdit(payload, context);
        close(true);
        return;
      }
      runBtn().textContent='正在生成局部修改结果…';
      const result=await parseJsonResponse(await fetch('/api/online-image',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}));
      if(!result.images?.length) throw new Error('API 未返回图片结果');
      if(typeof state.options?.onComplete==='function') await state.options.onComplete(result,context);
      close(true);
    }catch(error){ alert(`局部修改失败：${error.message||error}`); }
    finally{state.running=false; if(runBtn()){runBtn().disabled=false;runBtn().textContent=oldText;}}
  }
  function close(force=false){
    if(state.running && !force) return;
    modal()?.classList.remove('open'); state.open=false; state.drag=null;
    const img=sourceImage(); if(img){img.onload=null;img.onerror=null;img.removeAttribute('src');}
  }
  function open(options){
    if(!options?.url) return false;
    ensureDom(); close();
    state.open=true; state.source={url:options.url,name:options.name||'原图'}; state.options=options; state.annotations=[]; state.selectedId=''; state.sourceWidth=0; state.sourceHeight=0; state.uploading=false; state.running=false;
    syncModeCopy(); byId('annotationPrompt').value=String(options.initialPrompt||''); modal().classList.add('open');
    const img=sourceImage(); img.onload=()=>{ state.sourceWidth=img.naturalWidth||img.width; state.sourceHeight=img.naturalHeight||img.height; layoutStage(); render(); requestAnimationFrame(layoutStage); };
    img.onerror=()=>{ alert('无法加载这张图片，请先将它保存为画布本地素材后重试。'); close(); };
    img.crossOrigin='anonymous'; img.src=options.url;
    return true;
  }
  window.ImageAnnotationEditor={open,close,isOpen:()=>Boolean(state.open),getState:()=>state};
})();
