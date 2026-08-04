// 后台嗅探：很多站点的视频/音频是通过 XHR/fetch 加载的，DOM 里看不到。
// 这里用 webRequest 监听媒体请求，按标签页记录，供 popup 扫描时取用。

// 整段可下载的媒体文件
const MEDIA_EXT = /\.(mp4|webm|mov|m4v|flv|mkv|avi|mp3|m4a|wav|ogg|flac|aac)(?:[?#]|$)/i;
// 流媒体清单（HLS/DASH）
const STREAM_EXT = /\.(m3u8|mpd)(?:[?#]|$)/i;
// 切片文件——数量巨大且单独无意义，忽略
const SEGMENT_EXT = /\.(ts|m4s|cmf[vat])(?:[?#]|$)/i;
const MEDIA_CT = /^(?:video\/|audio\/|application\/(?:vnd\.apple\.mpegurl|x-mpegurl|dash\+xml))/i;

const MAX_PER_TAB = 120;
const byTab = new Map(); // tabId -> Map(url -> {url, contentType, kind})

function kindFor(url, ct){
  if(STREAM_EXT.test(url) || /mpegurl|dash/i.test(ct || '')) return 'stream';
  if(/^audio\//i.test(ct || '') || /\.(mp3|m4a|wav|ogg|flac|aac)(?:[?#]|$)/i.test(url)) return 'audio';
  return 'video';
}

function record(tabId, url, contentType){
  if(typeof tabId !== 'number' || tabId < 0 || !url) return;
  if(url.startsWith('data:') || url.startsWith('blob:')) return;
  let map = byTab.get(tabId);
  if(!map){ map = new Map(); byTab.set(tabId, map); }
  if(map.has(url) || map.size >= MAX_PER_TAB) return;
  map.set(url, {url, contentType: contentType || '', kind: kindFor(url, contentType)});
}

chrome.webRequest.onHeadersReceived.addListener(
  details => {
    // 主文档导航 = 翻到新页面，清空上一页记录
    if(details.type === 'main_frame'){
      byTab.delete(details.tabId);
      return;
    }
    if(SEGMENT_EXT.test(details.url)) return;
    const ctHeader = (details.responseHeaders || [])
      .find(h => (h.name || '').toLowerCase() === 'content-type');
    const ct = (ctHeader?.value || '').split(';', 1)[0].trim();
    if(/mp2t/i.test(ct)) return; // HLS 切片的 content-type，忽略
    if(MEDIA_CT.test(ct) || MEDIA_EXT.test(details.url) || STREAM_EXT.test(details.url)){
      record(details.tabId, details.url, ct);
    }
  },
  {urls: ['<all_urls>']},
  ['responseHeaders']
);

chrome.tabs.onRemoved.addListener(tabId => byTab.delete(tabId));

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if(message?.type === 'ic-get-media'){
    const map = byTab.get(message.tabId);
    sendResponse({items: map ? [...map.values()] : []});
  }
  return true;
});


// Gemini Web handoff: local-only. It injects the selected images and prompt,
// never reads cookies/account data, and never triggers Gemini Generate/Send.
const GEMINI_HANDOFF_SEEN = new Map();
const GEMINI_HANDOFF_BRIDGE_VERSION = '1.1.10';

function bytesToBase64(bytes){
  const chunks = [];
  const step = 0x8000;
  for(let offset = 0; offset < bytes.length; offset += step){
    chunks.push(String.fromCharCode(...bytes.subarray(offset, Math.min(offset + step, bytes.length))));
  }
  return btoa(chunks.join(''));
}

async function loadGeminiReferencePayloads(references){
  const payloads = [];
  for(const reference of references || []){
    const response = await fetch(reference.download_url, {credentials:'omit', cache:'no-store'});
    if(!response.ok) throw new Error(`Unable to load reference: ${reference.name || 'image'}`);
    const blob = await response.blob();
    if(!blob.size) throw new Error(`Reference is empty: ${reference.name || 'image'}`);
    if(blob.size > 15 * 1024 * 1024) throw new Error(`Reference is too large for browser handoff: ${reference.name || 'image'}`);
    payloads.push({
      name: String(reference.name || 'reference.png'),
      mimeType: blob.type || 'image/png',
      base64: bytesToBase64(new Uint8Array(await blob.arrayBuffer()))
    });
  }
  return payloads;
}

function parseGeminiHandoff(urlText){
  try {
    const url = new URL(urlText || '');
    if(url.hostname !== 'gemini.google.com') return null;
    const params = new URLSearchParams((url.hash || '').replace(/^#/, ''));
    const id = params.get('genmapHandoff') || '';
    const token = params.get('token') || '';
    const server = params.get('server') || '';
    if(!id || !token || !server) return null;
    return {id, token, server};
  } catch { return null; }
}

function localHandoffServer(value){
  try {
    const url = new URL(value);
    if(!/^https?:$/.test(url.protocol)) return '';
    const host = (url.hostname || '').toLowerCase();
    const isPrivateV4 = /^10\./.test(host) || /^192\.168\./.test(host) || /^172\.(1[6-9]|2\d|3[01])\./.test(host);
    if(host === 'localhost' || host === '127.0.0.1' || host === '::1' || isPrivateV4) return url.origin;
  } catch {}
  return '';
}

function handoffAssetUrl(server, relativePath){ return new URL(relativePath, `${server}/`).href; }

function geminiDownloadName(reference, index){
  const rawName = String(reference?.name || `reference-${index + 1}.png`).replace(/[\\/:*?"<>|]+/g, '_');
  return `GenMap Gemini/${String(index + 1).padStart(2, '0')}_${rawName || `reference-${index + 1}.png`}`;
}

async function downloadGeminiReferences(references){
  const ids = [];
  for(let index = 0; index < (references || []).length; index += 1){
    const reference = references[index];
    const downloadId = await chrome.downloads.download({
      url: reference.download_url,
      filename: geminiDownloadName(reference, index),
      conflictAction: 'uniquify',
      saveAs: false
    });
    ids.push(downloadId);
  }
  return ids;
}

function readGeminiHandoffMarker(){
  return document.documentElement?.getAttribute('data-genmap-gemini-handoff') || '';
}

async function updateGeminiHandoff(server, id, token, status, detail){
  try {
    await fetch(`${server}/api/gemini-web-handoffs/${encodeURIComponent(id)}/status`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({token, status, detail:String(detail || '').slice(0, 580)})
    });
  } catch {}
}

async function injectGeminiHandoff(task){
  const writeMarker = marker => {
    try { document.documentElement?.setAttribute('data-genmap-gemini-handoff', JSON.stringify(marker)); } catch {}
  };
  try {
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const visible = element => Boolean(element && (element.offsetParent || element.getClientRects().length));
  const deepElements = selector => {
    const results = [];
    const roots = [document];
    while(roots.length){
      const root = roots.pop();
      for(const element of root.querySelectorAll(selector)) results.push(element);
      for(const host of root.querySelectorAll('*')) if(host.shadowRoot) roots.push(host.shadowRoot);
    }
    return results;
  };
  const waitFor = async (finder, timeout=15000) => {
    const started = Date.now();
    while(Date.now() - started < timeout){
      const found = finder();
      if(found) return found;
      await wait(250);
    }
    return null;
  };
  const initialDelay = Math.min(12000, Math.max(0, Number(task.readyDelayMs || 0)));
  if(initialDelay) await wait(initialDelay);
  const composer = await waitFor(() => {
    for(const selector of ['[contenteditable="true"][role="textbox"]', 'textarea[aria-label]', 'textarea', '[contenteditable="true"]']){
      const found = deepElements(selector).find(visible);
      if(found) return found;
    }
    return null;
  });
  if(!composer) throw new Error('Gemini composer was not found. Sign in and open a new chat first.');

  const fillPrompt = () => {
    composer.focus();
    if(composer instanceof HTMLTextAreaElement || composer instanceof HTMLInputElement){
      const valueSetter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(composer), 'value')?.set;
      if(valueSetter) valueSetter.call(composer, task.prompt || '');
      else composer.value = task.prompt || '';
    } else {
      const prompt = String(task.prompt || '');
      composer.textContent = '';
      try { document.execCommand('insertText', false, prompt); } catch {}
      if(String(composer.textContent || '').trim() !== prompt.trim()) composer.textContent = prompt;
    }
    try {
      composer.dispatchEvent(new InputEvent('input', {bubbles:true, inputType:'insertText', data:task.prompt || ''}));
    } catch { composer.dispatchEvent(new Event('input', {bubbles:true})); }
    composer.dispatchEvent(new Event('change', {bubbles:true}));
  };
  fillPrompt();

  let fileInput = task.references?.length ? await waitFor(() => {
    const inputs = deepElements('input[type="file"]');
    return inputs.find(input => /image|png|jpg|jpeg|webp/i.test(String(input.accept || ''))) || inputs[0] || null;
  }, 1500) : null;
  if(task.references?.length && !fileInput){
    const uploadPattern = /upload|image|photo|file|attach|media|\u4e0a\u4f20|\u56fe\u7247|\u7167\u7247|\u6587\u4ef6|\u9644\u4ef6|\u6dfb\u52a0/i;
    const buttons = deepElements('button,[role="button"]').filter(visible);
    const trigger = buttons.find(element => {
      const label = [element.getAttribute('aria-label'), element.getAttribute('title'), element.getAttribute('data-tooltip'), element.textContent]
        .filter(Boolean).join(' ');
      return uploadPattern.test(label);
    }) || buttons.find(element => {
      const rect = element.getBoundingClientRect();
      const composerRect = composer.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 &&
        rect.left >= composerRect.left - 20 && rect.right <= composerRect.left + 96 &&
        rect.top >= composerRect.top - 18 && rect.bottom <= composerRect.bottom + 18;
    });
    if(trigger){
      trigger.click();
      fileInput = await waitFor(() => {
        const inputs = deepElements('input[type="file"]');
        return inputs.find(input => /image|png|jpg|jpeg|webp/i.test(String(input.accept || ''))) || inputs[0] || null;
      }, 6000);
    }
  }
  if(task.references?.length && !fileInput) throw new Error('Gemini image upload control was not found. Upload references manually.');

  const files = [];
  for(const reference of task.references || []){
    const base64 = String(reference.base64 || '').replace(/^data:[^,]+,/, '');
    if(!base64) throw new Error(`Reference payload is missing: ${reference.name || 'image'}`);
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for(let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    const rawName = String(reference.name || 'reference.png').replace(/[\\/:*?"<>|]+/g, '_');
    files.push(new File([bytes], rawName || 'reference.png', {type:reference.mimeType || 'image/png'}));
  }
  if(fileInput && files.length){
    const transfer = new DataTransfer();
    files.forEach(file => transfer.items.add(file));
    const filesSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'files')?.set;
    if(!filesSetter) throw new Error('This browser does not allow image upload injection.');
    filesSetter.call(fileInput, transfer.files);
    fileInput.dispatchEvent(new Event('input', {bubbles:true}));
    fileInput.dispatchEvent(new Event('change', {bubbles:true}));
    await wait(500);
  }

  // Let Gemini finish processing its native events before recording a marker
  // in the shared DOM. MAIN-world script results are optional in Chrome, so
  // the extension reads this marker back from its isolated world instead.
  await wait(1200);
  const inputFileCount = fileInput ? Number(fileInput.files?.length || 0) : 0;
  const composerValue = composer instanceof HTMLTextAreaElement || composer instanceof HTMLInputElement
    ? String(composer.value || '')
    : String(composer.textContent || '');
  const marker = {
    bridgeVersion: String(task.bridgeVersion || ''),
    attachmentCount: files.length,
    inputFileCount,
    promptLength: composerValue.trim().length,
    createdAt: Date.now()
  };
  writeMarker(marker);
  // Never click a send/generate element. The user performs the final action.
  return marker;
  } catch(error) {
    const failure = {
      bridgeVersion: String(task?.bridgeVersion || ''),
      error: String(error?.message || error || 'Gemini page script failed').slice(0, 420),
      createdAt: Date.now()
    };
    writeMarker(failure);
    return failure;
  }
}

async function runGeminiHandoff(tabId, handoff){
  const server = localHandoffServer(handoff.server);
  if(!server) return;
  const key = `${handoff.id}:${handoff.token}`;
  if(GEMINI_HANDOFF_SEEN.get(tabId) === key) return;
  GEMINI_HANDOFF_SEEN.set(tabId, key);
  await updateGeminiHandoff(server, handoff.id, handoff.token, 'preparing', `Chrome bridge ${GEMINI_HANDOFF_BRIDGE_VERSION} is preparing the Gemini page.`);
  try {
    const response = await fetch(`${server}/api/gemini-web-handoffs/${encodeURIComponent(handoff.id)}?token=${encodeURIComponent(handoff.token)}`, {credentials:'omit'});
    if(!response.ok) throw new Error('The handoff task expired or could not be read.');
    const task = await response.json();
    const remoteReferences = (task.references || []).map(reference => ({...reference, download_url:handoffAssetUrl(server, reference.download_path)}));
    // Download through the extension service worker, then inject the image
    // bytes into Gemini. This avoids an HTTPS Gemini page trying to fetch a
    // local HTTP URL, which browsers can block as mixed content.
    task.references = await loadGeminiReferencePayloads(remoteReferences);
    task.bridgeVersion = GEMINI_HANDOFF_BRIDGE_VERSION;
    task.readyDelayMs = 2500;
    // Gemini's uploader is controlled by page-world event listeners. Running
    // in MAIN lets those listeners observe the native input/change events;
    // the older isolated-world injection could silently return no result and
    // left the task falsely marked ready with zero attachments.
    await chrome.scripting.executeScript({
      target:{tabId, allFrames:false},
      world:'MAIN',
      func:injectGeminiHandoff,
      args:[task]
    });
    const markerResults = await chrome.scripting.executeScript({
      target:{tabId, allFrames:false},
      world:'ISOLATED',
      func:readGeminiHandoffMarker
    });
    const markerText = markerResults?.find(item => item.frameId === 0)?.result || '';
    let marker = null;
    try { marker = markerText ? JSON.parse(markerText) : null; } catch {}
    const expectedCount = Array.isArray(task.references) ? task.references.length : 0;
    if(marker?.error){
      if(String(marker.error).includes('Gemini image upload control was not found')){
        const downloadIds = await downloadGeminiReferences(remoteReferences);
        await updateGeminiHandoff(server, handoff.id, handoff.token, 'ready', `Chrome bridge ${GEMINI_HANDOFF_BRIDGE_VERSION}: prompt inserted. Gemini does not expose an upload control to the extension, so ${downloadIds.length} reference images were saved in Downloads/GenMap Gemini. Click + in Gemini and select those files, then Generate manually.`);
        return;
      }
      throw new Error(`Gemini page script: ${marker.error}`);
    }
    const attachmentCount = Number(marker?.attachmentCount ?? -1);
    const inputFileCount = Number(marker?.inputFileCount ?? -1);
    const promptLength = Number(marker?.promptLength ?? 0);
    if(!marker || marker.bridgeVersion !== GEMINI_HANDOFF_BRIDGE_VERSION || attachmentCount !== expectedCount || inputFileCount !== expectedCount || !promptLength){
      throw new Error(`Gemini page injection was not confirmed (expected ${expectedCount}, marker attachments ${attachmentCount}, input ${inputFileCount}, prompt ${promptLength}).`);
    }
    await updateGeminiHandoff(server, handoff.id, handoff.token, 'ready', `Chrome bridge ${GEMINI_HANDOFF_BRIDGE_VERSION}: Gemini page confirmed ${attachmentCount} reference images and a ${promptLength}-character prompt. Review, then click Generate manually.`);
  } catch(error) {
    const detail = `Chrome bridge ${GEMINI_HANDOFF_BRIDGE_VERSION}: ${error?.message || String(error || 'Gemini browser handoff failed')}`;
    await updateGeminiHandoff(server, handoff.id, handoff.token, 'failed', detail);
    console.warn('[GenMap Gemini handoff]', detail);
  }
}

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const handoff = parseGeminiHandoff(changeInfo.url || tab?.url || '');
  if(handoff) void runGeminiHandoff(tabId, handoff);
});
chrome.tabs.onRemoved.addListener(tabId => GEMINI_HANDOFF_SEEN.delete(tabId));
