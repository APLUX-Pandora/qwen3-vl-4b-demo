'use strict';
const $ = id => document.getElementById(id);
const HISTORY = 60;
let info = null, mode = 'periodic', running = false, stats = null, last = null, timer = null, sse = null;
let periodicItems = [];  // 1..4 items: {type, value, label, lang: 'en'|'zh', prompt, customPrompt, busy}
let yoloItems = [];
let liveLogs = [];
let zoomedIdx = 0;
let videoParams = {};
let hist = {cpu: [], mem: []};
let startedAt = 0, hideTimer = null;

function setStatus(text, error = false) {
  $('status').textContent = text;
  $('status').classList.toggle('error', error);
}
const gb = b => (b / 1024 ** 3).toFixed(1);
const fmtMmSs = s => {
  const n = Math.max(0, Math.floor(s || 0));
  return `${String(Math.floor(n / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`;
};
function rtspUrl(mount) { return `rtsp://${location.hostname}:${info?.rtsp_port || 8554}/${mount}`; }
function calcDelay(win, k) {
  const w = Number(win), n = Math.max(1, Number(k));
  const base = info?.delay_formula?.base ?? 3.0;
  const per = info?.delay_formula?.per_stream ?? 0.5;
  return (w + base + per * (n - 1)).toFixed(1);
}

function buildVideoControls() {
  const vp = info?.video_preprocess;
  const box = $('video-controls');
  if (!vp || !box) return;
  $('video-mode-tag').textContent = vp.label || 'Video Preprocessing';
  videoParams = {...(vp.defaults || {})};
  const fields = [
    ['sample_fps', 'Sample FPS', v => `${v} fps`],
    ['max_frames', 'Max frames', v => `${v}`],
    ['max_new_tokens', 'Max tokens', v => `${v}`],
  ];
  box.replaceChildren();
  for (const [key, label, fmt] of fields) {
    const opts = vp.options?.[key] || [];
    const wrap = document.createElement('label');
    wrap.className = 'ctrl-select';
    wrap.append(document.createTextNode(label + ' '));
    const sel = document.createElement('select');
    sel.id = `vp-${key}`;
    sel.dataset.vpKey = key;
    for (const v of opts) sel.append(new Option(fmt(v), String(v)));
    sel.value = String(videoParams[key]);
    sel.onchange = () => {
      videoParams[key] = Number(sel.value);
      updateVideoEstimate();
    };
    wrap.append(sel);
    box.append(wrap);
  }
  updateVideoEstimate();
}

function updateVideoEstimate() {
  const vp = info?.video_preprocess;
  const el = $('video-est');
  if (!vp || !el) return;
  const win = Number($('window-sec').value || info?.default_window || 8);
  const fps = Number(videoParams.sample_fps || 1.5);
  const maxF = Number(videoParams.max_frames || 16);
  let frames = Math.min(maxF, Math.max(2, Math.round(win * fps)));
  if (frames % 2 === 1 && frames < maxF) frames += 1;
  const visTok = Math.ceil(frames / 2) * 196;
  el.textContent = `${frames} frames · ~${visTok.toLocaleString()} vis tok / ${win}s`;
}

function defaultPromptFor(type, value, lang = 'en') {
  if (type === 'sample' && info?.sample_prompts?.[value]) {
    const entry = info.sample_prompts[value];
    if (typeof entry === 'object') return entry[lang] || entry.en;
    return entry;
  }
  return info?.default_prompts?.[lang] || info?.default_prompt || 'In one short sentence (under 20 words), describe what is happening right now.';
}

function makeItem(type, value, lang = 'en') {
  return {type, value, label: '', lang, prompt: defaultPromptFor(type, value, lang), customPrompt: false, busy: false};
}

function activeItems() { return mode === 'yolo_trigger' ? yoloItems : periodicItems; }
function setActiveItems(arr) { if (mode === 'yolo_trigger') yoloItems = arr; else periodicItems = arr; }
function validItems() { return activeItems().filter(s => s.type && s.value && !s.busy); }

function updateDelayPreview() {
  const k = Math.max(1, periodicItems.length);
  const w = Number($('window-sec').value || info?.default_window || 5);
  $('delay-preview').textContent = `${calcDelay(w, k)} s`;
}

function updateOutputBarLayout(n) {
  const single = n <= 1;
  $('outputs').classList.toggle('single', single);
  $('card-zoom').hidden = single;
  $('lbl-overview').textContent = single ? 'Live' : 'Overview';
  $('o-overview').textContent = single
    ? (mode === 'yolo_trigger' ? 'YOLOv5s person boxes + VLM subtitles' : 'Native HD stream with synced subtitles')
    : `${n} streams in one HD grid`;
}

function showLoading(title, note) {
  $('loading-title').textContent = title;
  $('loading-note').textContent = note;
  clearTimeout(hideTimer); startedAt = performance.now(); $('loading').hidden = false;
}
function hideLoading() {
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => { $('loading').hidden = true; }, Math.max(0, 450 - (performance.now() - startedAt)));
}

function copyText(text, btn) {
  if (!text || !text.startsWith('rtsp://')) return;
  const done = label => { btn.textContent = label; setTimeout(() => { btn.textContent = 'Copy'; }, 1400); };
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(() => done('Copied')).catch(() => done('Select'));
  } else {
    const ta = document.createElement('textarea'); ta.value = text; document.body.append(ta);
    ta.select(); document.execCommand('copy'); ta.remove(); done('Copied');
  }
}

// ---- mode switch --------------------------------------------------------------------------------
function setMode(nextMode) {
  if (running) return;
  mode = nextMode;
  $('tab-periodic').setAttribute('aria-current', mode === 'periodic' ? 'page' : 'false');
  $('tab-yolo').setAttribute('aria-current', mode === 'yolo_trigger' ? 'page' : 'false');
  $('sync-wrap').hidden = mode !== 'periodic';
  $('yolo-score-wrap').hidden = mode !== 'yolo_trigger';
  $('yolo-pill').hidden = mode !== 'yolo_trigger';
  $('m-mode-label').textContent = mode === 'yolo_trigger' ? 'YOLO STATE' : 'SYNC DELAY';

  const defaultWin = mode === 'yolo_trigger' ? (info?.yolo_window || 5) : (info?.default_window || 5);
  if ([...$('window-sec').options].some(o => Number(o.value) === Number(defaultWin))) {
    $('window-sec').value = String(defaultWin);
  }

  if (mode === 'yolo_trigger') {
    $('section-note').textContent = 'Single-process YOLOv5s w8a8 + VLM (1–4 streams): green person boxes, sleeps at 0% NPU when empty';
    $('yolo-banner').hidden = Boolean(info?.yolo?.available);
    const n = yoloItems.length;
    setStatus(
      info?.yolo?.available
        ? `YOLO Trigger ready (${n} stream${n > 1 ? 's' : ''} · YOLOv5s w8a8). Click Start.`
        : (info?.yolo?.reason || 'YOLOv5s w8a8 is not installed.'),
      !info?.yolo?.available
    );
  } else {
    $('yolo-banner').hidden = true;
    $('section-note').textContent = 'Each stream has its own EN/ZH prompt; click Zoom on any card to focus it on /zoom';
    const n = periodicItems.length;
    setStatus(`${n} stream${n > 1 ? 's' : ''} configured. Click Start.`);
  }
  renderCards();
  refreshControls();
}

// ---- stream cards (Input + Zoom + EN/ZH Prompt + Scrollable Live Transcript) --------------------
function sourceOptions() {
  return [
    ...(info?.samples || []).map(n => [`sample:${n}`, n]),
    ['upload', 'Upload MP4…'],
    ['url', 'RTSP stream URL…'],
  ];
}

function buildStreamCard(item, i) {
  const items = activeItems();
  const isMulti = items.length > 1;
  const card = document.createElement('div');
  card.className = 's-card' + (running ? ' active' : '') + (running && isMulti && i === zoomedIdx ? ' zoomed' : '');
  card.dataset.idx = String(i);

  const head = document.createElement('div'); head.className = 's-head';
  const num = document.createElement('span'); num.className = 's-num';
  num.textContent = mode === 'yolo_trigger' ? `YOLO #${i + 1}` : `#${i + 1}`;

  const sel = document.createElement('select'); sel.className = 's-source';
  sel.disabled = running || item.busy;
  sel.setAttribute('aria-label', `Stream ${i + 1} source`);
  for (const [val, text] of sourceOptions()) {
    const o = document.createElement('option'); o.value = val; o.textContent = text; sel.append(o);
  }
  sel.value = item.type === 'sample' ? `sample:${item.value}` : item.type;
  sel.onchange = () => chooseSource(item, sel.value);

  const badge = document.createElement('span'); badge.className = 's-badge';
  badge.textContent = running ? 'STARTING' : 'READY';

  const zoomBtn = document.createElement('button'); zoomBtn.type = 'button'; zoomBtn.className = 's-zoom';
  zoomBtn.textContent = (i === zoomedIdx) ? 'Zooming' : 'Zoom';
  zoomBtn.title = 'Show this stream on /zoom';
  zoomBtn.hidden = !running || !isMulti;
  zoomBtn.onclick = () => selectZoom(i);

  const trig = document.createElement('button'); trig.type = 'button'; trig.className = 's-trig';
  trig.textContent = 'Trigger'; trig.title = 'Trigger one analysis window now';
  trig.hidden = !running || mode !== 'yolo_trigger';
  trig.onclick = () => triggerStream(i);

  const rem = document.createElement('button'); rem.type = 'button'; rem.className = 's-remove';
  rem.textContent = '×'; rem.title = 'Remove stream';
  rem.hidden = running || items.length <= 1;
  rem.onclick = () => { items.splice(i, 1); renderCards(); refreshControls(); };

  head.append(num, sel, badge, zoomBtn, trig, rem);
  card.append(head);

  const extra = document.createElement('div'); extra.className = 's-extra';
  if (item.type === 'url') {
    const inp = document.createElement('input');
    inp.type = 'text'; inp.placeholder = 'rtsp://host:port/stream';
    inp.value = item.value || ''; inp.disabled = running; inp.spellcheck = false;
    inp.oninput = () => { item.value = inp.value.trim(); refreshControls(); };
    extra.append(inp);
  } else if (item.type === 'upload') {
    const note = document.createElement('span'); note.className = 'upload-note';
    note.textContent = item.label || 'Select an H.264 .mp4 file…';
    extra.append(note);
  } else {
    extra.hidden = true;
  }
  card.append(extra);

  // Per-stream Prompt row with sleek built-in [ EN | 中文 ] pill toggle!
  const prRow = document.createElement('div'); prRow.className = 's-prompt';
  const langWrap = document.createElement('div'); langWrap.className = 'lang-toggle';
  const btnEn = document.createElement('button'); btnEn.type = 'button';
  btnEn.className = 'lang-btn' + (item.lang !== 'zh' ? ' active' : ''); btnEn.textContent = 'EN';
  const btnZh = document.createElement('button'); btnZh.type = 'button';
  btnZh.className = 'lang-btn' + (item.lang === 'zh' ? ' active' : ''); btnZh.textContent = '中文';

  const prInp = document.createElement('input');
  prInp.type = 'text'; prInp.value = item.prompt || '';
  prInp.placeholder = 'Prompt for this stream…';
  prInp.setAttribute('aria-label', `Prompt for stream ${i + 1}`);
  prInp.oninput = () => { item.prompt = prInp.value; item.customPrompt = true; };
  prInp.onkeydown = e => { if (e.key === 'Enter' && running) applyStreamPrompt(i); };

  const setLang = nextLang => {
    item.lang = nextLang;
    item.customPrompt = false;
    item.prompt = defaultPromptFor(item.type, item.value, nextLang);
    prInp.value = item.prompt;
    btnEn.classList.toggle('active', nextLang !== 'zh');
    btnZh.classList.toggle('active', nextLang === 'zh');
    if (running) applyStreamPrompt(i);
  };
  btnEn.onclick = () => setLang('en');
  btnZh.onclick = () => setLang('zh');
  langWrap.append(btnEn, btnZh);

  const prApply = document.createElement('button'); prApply.type = 'button'; prApply.className = 'pr-apply';
  prApply.textContent = 'Apply'; prApply.hidden = !running;
  prApply.onclick = () => applyStreamPrompt(i);
  prRow.append(langWrap, prInp, prApply);
  card.append(prRow);

  // Compact stream telemetry line
  const rtspMeta = document.createElement('div'); rtspMeta.className = 's-rtsp-meta';
  rtspMeta.innerHTML = `<span class="s-stream-rate">${running ? 'Initializing…' : 'Ready'}</span><span class="s-stream-clients"></span>`;
  card.append(rtspMeta);

  // Scrollable live transcript window
  const tr = document.createElement('div'); tr.className = 's-transcript';
  tr.innerHTML = `<div class="s-transcript-head"><span class="s-tr-title">${mode === 'yolo_trigger' ? 'YOLO Events & VLM Transcript' : 'Live Transcript (all rounds)'}</span><span class="s-tr-count">0 rounds</span></div>
    <div class="s-transcript-body"><div class="log-empty">${running ? (mode === 'yolo_trigger' ? 'No person detected · VLM sleeping (0% NPU)' : 'Waiting for first segment…') : 'Start a session to stream per-segment outputs and timestamps here.'}</div></div>`;
  card.append(tr);

  return card;
}

function renderCards() {
  const box = $('stream-cards');
  const items = activeItems();
  box.className = 'stream-cards' + (items.length === 1 ? ' single' : '');
  box.replaceChildren(...items.map((item, i) => buildStreamCard(item, i)));
  $('section-title').textContent = `${mode === 'yolo_trigger' ? 'YOLO Trigger Streams' : 'Streams'} (${items.length} / ${info?.max_streams || 4})`;
  updateOutputBarLayout(items.length);
}

function renderStreamTranscript(sid) {
  const card = document.querySelector(`.s-card[data-idx="${sid}"]`);
  const st = liveLogs[sid];
  if (!card || !st) return;
  const body = card.querySelector('.s-transcript-body');
  const cntEl = card.querySelector('.s-tr-count');
  const summaryCount = st.log.filter(e => e.kind === 'summary').length;
  cntEl.textContent = `${summaryCount} round${summaryCount === 1 ? '' : 's'}`;

  const rows = [];
  if (st.delta) {
    const row = document.createElement('div');
    row.className = 'log-row streaming';
    row.innerHTML = `<div class="log-meta"><span class="log-seg">SEG ${st.delta_seg || 'LIVE'}</span><span>Streaming…</span></div><div class="log-text"></div>`;
    row.querySelector('.log-text').textContent = st.delta;
    rows.push(row);
  }
  for (const item of st.log) {
    const row = document.createElement('div');
    if (item.kind === 'summary') {
      row.className = 'log-row';
      const perf = item.ttft_ms ? `${item.ttft_ms} ms · ${item.tok_s} tok/s` : '';
      row.innerHTML = `<div class="log-meta"><span class="log-seg">SEG ${item.seg}</span><span>${perf}</span></div><div class="log-text"></div>`;
      row.querySelector('.log-text').textContent = item.text;
    } else {
      row.className = `log-row yolo-${item.kind}`;
      row.innerHTML = `<div class="log-meta"><span class="log-seg">${item.seg}</span><span>YOLO</span></div><div class="log-text"></div>`;
      row.querySelector('.log-text').textContent = item.text;
    }
    rows.push(row);
  }
  if (!rows.length) {
    body.innerHTML = `<div class="log-empty">${mode === 'yolo_trigger' ? 'No person detected · VLM sleeping (0% NPU)' : 'Waiting for first segment…'}</div>`;
  } else {
    body.replaceChildren(...rows);
  }
}

function chooseSource(item, value) {
  if (value === 'upload') {
    const picker = document.createElement('input'); picker.type = 'file'; picker.accept = 'video/mp4,.mp4';
    picker.onchange = () => { if (picker.files[0]) uploadFile(item, picker.files[0]); else renderCards(); };
    picker.click();
    Object.assign(item, {type: 'upload', value: '', label: 'Select an .mp4 file…'});
    if (!item.customPrompt) item.prompt = defaultPromptFor('upload', '', item.lang);
  } else if (value === 'url') {
    Object.assign(item, {type: 'url', value: '', label: ''});
    if (!item.customPrompt) item.prompt = defaultPromptFor('url', '', item.lang);
  } else if (value.startsWith('sample:')) {
    const name = value.slice(7);
    Object.assign(item, {type: 'sample', value: name, label: ''});
    if (!item.customPrompt) item.prompt = defaultPromptFor('sample', name, item.lang);
  }
  renderCards();
  refreshControls();
}

async function uploadFile(item, file) {
  Object.assign(item, {type: 'upload', value: '', label: `Uploading ${file.name}…`, busy: true});
  renderCards(); refreshControls();
  try {
    const res = await fetch(`/api/upload?name=${encodeURIComponent(file.name)}`, {
      method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `Upload failed (${res.status})`);
    Object.assign(item, {value: data.id, label: `${data.name} · ${(data.bytes / 1e6).toFixed(1)} MB`, busy: false});
    setStatus(`Uploaded ${data.name}.`);
  } catch (err) {
    const fallback = (info?.samples || [])[0] || '';
    Object.assign(item, fallback ? makeItem('sample', fallback, item.lang) : {type: '', value: '', label: '', busy: false});
    setStatus(err.message, true);
  }
  renderCards(); refreshControls();
}

function samplePoolForMode() {
  const samples = info?.samples || [];
  if (mode === 'yolo_trigger') {
    const first = samples.includes('person_intermittent.mp4') ? ['person_intermittent.mp4'] : [];
    const rest = samples.filter(s => s !== 'person_intermittent.mp4');
    return [...first, ...rest];
  }
  const preferred = ['home_security_nvr.mp4', 'retail_store_nvr.mp4', 'store_aisle.mp4'].filter(s => samples.includes(s));
  const rest = samples.filter(s => !preferred.includes(s) && s !== 'person_intermittent.mp4');
  const pool = [...preferred, ...rest];
  return pool.length ? pool : samples;
}

function setStreamPreset(count) {
  const pool = samplePoolForMode();
  if (!pool.length) return;
  const list = Array.from({length: count}, (_, i) => makeItem('sample', mode === 'yolo_trigger' ? pool[0] : pool[i % pool.length]));
  setActiveItems(list);
  renderCards(); refreshControls();
}

function addStream() {
  const maxS = info?.max_streams || 4;
  const items = activeItems();
  if (running || items.length >= maxS) return;
  const pool = samplePoolForMode();
  const nextSample = mode === 'yolo_trigger' ? (pool[0] || '') : (pool[items.length % Math.max(1, pool.length)] || '');
  items.push(nextSample ? makeItem('sample', nextSample) : makeItem('url', ''));
  renderCards(); refreshControls();
}

function refreshControls() {
  const n = validItems().length;
  const yoloOk = mode !== 'yolo_trigger' || Boolean(info?.yolo?.available);
  $('start').disabled = running || !info?.available || n === 0 || !yoloOk;
  $('start').hidden = running;
  $('stop').hidden = !running;
  $('tab-periodic').disabled = $('tab-yolo').disabled = running;
  $('window-sec').disabled = running;
  $('sync-delay').disabled = running;
  $('yolo-score').disabled = running;
  document.querySelectorAll('#video-controls select').forEach(s => { s.disabled = running; });
  $('add-stream').disabled = running || activeItems().length >= (info?.max_streams || 4);
  for (const id of ['preset-1', 'preset-2', 'preset-4']) $(id).disabled = running;
  updateDelayPreview();
  updateVideoEstimate();
}

// ---- SSE real-time token streaming --------------------------------------------------------------
function openSse() {
  closeSse();
  sse = new EventSource('/api/events');
  sse.onmessage = e => {
    let ev;
    try { ev = JSON.parse(e.data); } catch { return; }
    if (ev.type === 'delta') {
      const st = liveLogs[ev.stream];
      if (st) {
        st.delta = ev.text || '';
        st.delta_seg = ev.seg || '';
        renderStreamTranscript(ev.stream);
      }
    } else if (ev.type === 'result') {
      const st = liveLogs[ev.stream];
      if (st && ev.entry) {
        st.delta = '';
        st.delta_seg = '';
        if (!st.log.length || st.log[0].seq !== ev.entry.seq || st.log[0].kind !== 'summary') {
          st.log.unshift(ev.entry);
          st.log = st.log.slice(0, 50);
        }
        renderStreamTranscript(ev.stream);
      }
    } else if (ev.type === 'yolo') {
      const st = liveLogs[ev.stream];
      if (st && ev.entry) {
        st.log.unshift(ev.entry);
        st.log = st.log.slice(0, 50);
        renderStreamTranscript(ev.stream);
      }
    } else if (ev.type === 'ready') {
      hideLoading();
    }
  };
}
function closeSse() { if (sse) { sse.close(); sse = null; } }

// ---- session control ----------------------------------------------------------------------------
async function startSession() {
  const inputs = validItems().map(s => ({
    type: s.type,
    value: s.value,
    prompt: (s.prompt || '').trim() || defaultPromptFor(s.type, s.value, s.lang),
  }));
  const win = Number($('window-sec').value);
  const syncDelay = mode === 'periodic' && $('sync-delay').checked;
  setStatus(`Starting ${mode === 'yolo_trigger' ? `YOLO Trigger (${inputs.length} stream${inputs.length > 1 ? 's' : ''})` : `${inputs.length} stream${inputs.length > 1 ? 's' : ''}`}…`);
  $('start').disabled = true;
  showLoading(
    mode === 'yolo_trigger' ? `Loading YOLOv5s w8a8 + ${info.short_title} (${inputs.length})` : `Loading ${info.short_title} (${inputs.length} stream${inputs.length > 1 ? 's' : ''})`,
    'Initializing NPU runtime and GStreamer pipeline…'
  );
  try {
    const res = await fetch('/api/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        mode, inputs, window_seconds: win, sync_delay: syncDelay,
        yolo_score: Number($('yolo-score').value),
        video_params: videoParams,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `Start failed (${res.status})`);
    beginSession(inputs.length);
  } catch (err) {
    hideLoading(); setStatus(err.message, true); refreshControls();
  }
}

function beginSession(numStreams) {
  running = true; last = null; zoomedIdx = 0; hist = {cpu: [], mem: []};
  liveLogs = Array.from({length: numStreams}, () => ({delta: '', delta_seg: '', log: []}));
  updateOutputBarLayout(numStreams);
  $('url-overview').textContent = rtspUrl(numStreams <= 1 ? 'live' : 'overview');
  $('url-zoom').textContent = rtspUrl('zoom');
  renderCards(); refreshControls(); openSse(); poll();
}

async function stopSession() {
  $('stop').disabled = true;
  try { await fetch('/api/stop', {method: 'POST'}); } catch {}
  $('stop').disabled = false;
  endSession('Stopped.');
}

function endSession(message, error = false) {
  running = false; clearTimeout(timer); closeSse(); hideLoading(); stats = null; liveLogs = [];
  for (const id of ['url-overview', 'url-zoom']) $(id).textContent = '—';
  for (const id of ['s-overview', 's-zoom']) $(id).textContent = 'Start a session to open in VLC or ffplay.';
  for (const id of ['m-streams', 'm-decoded', 'm-ttft', 'm-tok', 'm-mode-val', 'm-summaries']) $(id).textContent = '—';
  $('m-clients').textContent = '0';
  $('cpu').textContent = '—'; $('mem').textContent = '—';
  $('mem-note').textContent = 'Worker RSS appears while running.';
  renderCards(); refreshControls(); setStatus(message, error);
}

async function selectZoom(i) {
  const res = await fetch('/api/zoom', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({index: i}),
  });
  if (res.ok) {
    zoomedIdx = i;
    document.querySelectorAll('.s-card').forEach((card, idx) => {
      card.classList.toggle('zoomed', idx === zoomedIdx);
      const b = card.querySelector('.s-zoom');
      if (b) b.textContent = (idx === zoomedIdx) ? 'Zooming' : 'Zoom';
    });
    setStatus(`Zoom switched to Stream #${i + 1}.`);
  }
}

async function applyStreamPrompt(i) {
  const item = activeItems()[i];
  const text = (item?.prompt || '').trim();
  if (!text || !running) return;
  const res = await fetch('/api/prompt', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({stream: i, prompt: text}),
  });
  setStatus(res.ok ? `Updated prompt for Stream #${i + 1}.` : `Failed to update prompt for Stream #${i + 1}.`, !res.ok);
}

async function triggerStream(i) {
  const text = (activeItems()[i]?.prompt || '').trim();
  const res = await fetch('/api/trigger', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({stream: i, prompt: text}),
  });
  setStatus(res.ok ? `Triggered VLM analysis on Stream #${i + 1}.` : `Stream #${i + 1} is busy; trigger dropped.`, !res.ok);
}

// ---- live updates -------------------------------------------------------------------------------
function updateCardsLive(dt) {
  const streams = stats.streams || [];
  if (typeof stats.zoom === 'number') zoomedIdx = stats.zoom;
  const cards = document.querySelectorAll('.s-card');
  streams.forEach((s, i) => {
    const card = cards[i];
    if (!card) return;
    card.classList.toggle('zoomed', streams.length > 1 && i === zoomedIdx);
    const zbtn = card.querySelector('.s-zoom');
    if (zbtn) zbtn.textContent = (i === zoomedIdx) ? 'Zooming' : 'Zoom';

    const badge = card.querySelector('.s-badge');
    const st = s.state || 'LIVE';
    const prefix = st === 'IDLE' ? 'IDLE' : (stats.delay_s > 0 ? (st === 'WARMUP' ? 'SYNC' : 'PLAY') : st);
    badge.textContent = `${prefix} ${fmtMmSs(s.play_t)}`;
    badge.className = 's-badge ' + (st === 'IDLE' ? 'idle' : (st === 'CAPTURING' || st === 'GENERATING' || st === 'WARMUP' ? 'busy' : 'live'));

    let rateTxt = `${s.fps || 0} fps`;
    if (mode === 'yolo_trigger') {
      rateTxt += s.yolo_present ? ` · ${s.yolo_objects} person${s.yolo_objects === 1 ? '' : 's'} detected` : ' · empty (VLM sleeping)';
    } else if (stats.delay_s > 0) {
      rateTxt += ` · synced (${stats.delay_s.toFixed(1)} s delay)`;
    }
    card.querySelector('.s-stream-rate').textContent = rateTxt;
    card.querySelector('.s-stream-clients').textContent = s.latest_seg ? `Latest: SEG ${s.latest_seg}` : '';

    if (!liveLogs[i]) liveLogs[i] = {delta: '', delta_seg: '', log: []};
    if (s.log && s.log.length > liveLogs[i].log.length) {
      liveLogs[i].log = s.log.slice();
      renderStreamTranscript(i);
    }
  });

  // Update Overview + Zoom RTSP stats
  if (last?.outputs && stats.outputs && dt > 0) {
    for (const name of ['overview', 'zoom']) {
      const o = stats.outputs[name], p = last.outputs[name];
      if (!o || !p) continue;
      const fps = Math.max(0, (o.frames - p.frames) / dt);
      const mbit = Math.max(0, (o.bytes - p.bytes) * 8 / dt / 1e6);
      const sz = stats.overview_size || [1920, 1080];
      const what = name === 'overview' ? `${sz[0]}×${sz[1]}` : `Stream #${zoomedIdx + 1} (1920×1080)`;
      $(`s-${name}`).textContent = `${what} · ${fps.toFixed(0)} fps · ${mbit.toFixed(1)} Mbit/s · ${o.clients} player${o.clients === 1 ? '' : 's'}`;
    }
  }
  const z = streams[zoomedIdx];
  $('o-zoom').textContent = z ? `Stream #${zoomedIdx + 1}: ${z.name.split('/').pop()}` : 'Click Zoom on any stream below';
}

function drawSpark(canvas, values, max, color) {
  const g = canvas.getContext('2d'), w = canvas.width, h = canvas.height;
  g.clearRect(0, 0, w, h);
  g.strokeStyle = '#ececf3'; g.lineWidth = 1;
  for (const f of [0.33, 0.66]) { g.beginPath(); g.moveTo(0, h * f); g.lineTo(w, h * f); g.stroke(); }
  if (values.length < 2) return;
  const x = i => (w * (HISTORY - values.length + i)) / (HISTORY - 1), y = v => h - (h * Math.min(v, max)) / max;
  g.beginPath(); g.moveTo(x(0), h);
  values.forEach((v, i) => g.lineTo(x(i), y(v)));
  g.lineTo(x(values.length - 1), h); g.closePath(); g.fillStyle = color + '22'; g.fill();
  g.beginPath(); values.forEach((v, i) => (i ? g.lineTo(x(i), y(v)) : g.moveTo(x(i), y(v))));
  g.strokeStyle = color; g.lineWidth = 2; g.stroke();
}

function drawTelemetry() {
  const m = stats.memory || {total: 1, used: 0, worker: 0};
  hist.cpu.push(stats.cpu || 0);
  hist.mem.push((m.used / Math.max(1, m.total)) * 100);
  for (const k of ['cpu', 'mem']) if (hist[k].length > HISTORY) hist[k].shift();
  $('cpu').textContent = `${stats.cpu || 0}%`;
  $('mem').textContent = `${gb(m.used)} / ${gb(m.total)} GB`;
  $('mem-note').textContent = `Worker RSS: ${gb(m.worker)} GB (hardware video & NPU buffers count in system total)`;
  drawSpark($('cpu-chart'), hist.cpu, 100, '#5e50d8');
  drawSpark($('mem-chart'), hist.mem, 100, '#2e9e8f');
  $('cores').replaceChildren(...(stats.cores || []).map((v, i) => {
    const c = document.createElement('div'); c.className = 'core'; c.title = `Core ${i}: ${v}%`;
    const b = document.createElement('span'); b.style.height = `${Math.max(2, v)}%`;
    const l = document.createElement('small'); l.textContent = `${v}`;
    c.append(b, l); return c;
  }));
}

async function poll() {
  try {
    stats = await (await fetch('/api/stats')).json();
    if (stats.state === 'idle') { endSession('Session ended.'); return; }
    if (stats.state === 'error') {
      await fetch('/api/stop', {method: 'POST'});
      endSession(`Pipeline error: ${stats.error}`, true); return;
    }
    if (stats.state === 'playing' && !$('loading').hidden) hideLoading();

    const now = performance.now();
    const dt = last ? Math.max(0.2, (now - last.t) / 1000) : 0;
    updateCardsLive(dt);
    drawTelemetry();
    last = {t: now, outputs: stats.outputs};

    const totalFps = (stats.streams || []).reduce((a, s) => a + (s.fps || 0), 0);
    $('m-streams').textContent = (stats.streams || []).length;
    $('m-decoded').textContent = totalFps;
    $('m-ttft').textContent = stats.avg_ttft_ms ? `${stats.avg_ttft_ms} ms` : '—';
    $('m-tok').textContent = stats.avg_tok_s ? `${stats.avg_tok_s} tok/s` : '—';
    $('m-mode-val').textContent = stats.mode === 'yolo_trigger'
      ? (stats.yolo_present ? `ACTIVE (${stats.yolo_objects})` : 'IDLE')
      : (stats.delay_s > 0 ? `${stats.delay_s.toFixed(1)} s` : '0 s (live)');
    $('m-summaries').textContent = stats.completions;
    $('m-clients').textContent = stats.clients;
    $('pipeline').textContent = stats.pipeline || 'Starting…';

    if (stats.state === 'playing' && !$('status').classList.contains('error') && $('status').textContent.startsWith('Starting')) {
      setStatus('Running. Open /overview or /zoom in VLC; click Zoom on any stream card to switch.');
    }
  } catch {
    setStatus('Cannot reach the Demo server.', true);
  }
  if (running) timer = setTimeout(poll, 1000);
}

// ---- init ---------------------------------------------------------------------------------------
async function init() {
  $('tab-periodic').onclick = () => setMode('periodic');
  $('tab-yolo').onclick = () => setMode('yolo_trigger');
  $('window-sec').onchange = () => { updateDelayPreview(); updateVideoEstimate(); };
  $('yolo-score').oninput = () => { $('yolo-score-value').textContent = Number($('yolo-score').value).toFixed(2); };
  $('add-stream').onclick = addStream;
  $('preset-1').onclick = () => setStreamPreset(1);
  $('preset-2').onclick = () => setStreamPreset(2);
  $('preset-4').onclick = () => setStreamPreset(4);
  $('start').onclick = startSession;
  $('stop').onclick = stopSession;
  for (const btn of document.querySelectorAll('.copy')) {
    btn.onclick = () => copyText($(btn.dataset.target).textContent, btn);
  }

  try {
    info = await (await fetch('/api/info')).json();
    document.title = `${info.short_title} · Video streams`;
    $('page-title').textContent = info.short_title;
    $('window-sec').replaceChildren(...info.window_options.map(w => new Option(`${w} s`, String(w))));
    $('window-sec').value = String(info.default_window);
    buildVideoControls();

    const pill = $('yolo-pill');
    if (info.yolo?.available) {
      pill.textContent = `YOLOv5s · w8a8 ready (${info.yolo.soc})`;
      pill.classList.remove('missing');
    } else {
      pill.textContent = 'YOLOv5s w8a8 missing';
      pill.classList.add('missing');
      $('yolo-banner').innerHTML = `<strong>YOLOv5s w8a8 setup (via Pandora):</strong> ${info.yolo?.reason || ''}<br>1) Clone <code>APLUX-Pandora/YOLOv5</code> and download <code>yolov5s</code> (<code>w8a8</code> for <code>${info.yolo?.soc || 'qcs8550'}</code>).<br>2) Start with <code>YOLO_ROOT=/path/to/yolov5 bash demo/gstreamer/run.sh ...</code>`;
    }

    const samples = info.samples || [];
    const defaultYolo = samples.includes('person_intermittent.mp4') ? 'person_intermittent.mp4' : (samples[0] || '');
    yoloItems = [defaultYolo ? makeItem('sample', defaultYolo) : makeItem('url', '')];
    mode = 'periodic';
    setStreamPreset(Math.min(2, samples.length || 2));

    $('indicator').classList.add('ready');
    $('connection').textContent = 'Ready';
    if (info.running) {
      const s = await (await fetch('/api/stats')).json();
      mode = s.mode || info.mode || 'periodic';
      if (s.streams?.length) {
        setActiveItems(s.streams.map(st => ({
          type: 'sample', value: st.name, label: '',
          lang: /[\u4e00-\u9fff]/.test(st.prompt || '') ? 'zh' : 'en',
          prompt: st.prompt || defaultPromptFor('sample', st.name, 'en'), customPrompt: true, busy: false,
        })));
      }
      $('tab-periodic').setAttribute('aria-current', mode === 'periodic' ? 'page' : 'false');
      $('tab-yolo').setAttribute('aria-current', mode === 'yolo_trigger' ? 'page' : 'false');
      $('sync-wrap').hidden = mode !== 'periodic';
      $('yolo-score-wrap').hidden = mode !== 'yolo_trigger';
      $('yolo-pill').hidden = mode !== 'yolo_trigger';
      beginSession(s.streams?.length || 1);
    } else {
      setMode('periodic');
    }
  } catch {
    $('connection').textContent = 'Offline';
    setStatus('Cannot reach the Demo server.', true);
  }
}
init();
