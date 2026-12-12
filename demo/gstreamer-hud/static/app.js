let appInfo = null;
let curLang = "en";
let isRunning = false;
let streamDrafts = [];

const $ = (id) => document.getElementById(id);

function buildDrafts(n) {
  const samples = (appInfo && appInfo.samples) || [];
  const next = [];
  for (let i = 0; i < n; i++) {
    const prev = streamDrafts[i];
    const samp = samples.length ? samples[i % samples.length] : null;
    if (prev && prev.value) {
      next.push(prev);
    } else if (samp) {
      next.push({ type: "sample", value: samp.file, prompt: samp.prompts[curLang] || "" });
    } else {
      next.push({ type: "rtsp", value: "", prompt: "" });
    }
  }
  streamDrafts = next;
  renderStreamEditors();
}

function renderStreamEditors() {
  const list = $("streams-list");
  const samples = (appInfo && appInfo.samples) || [];
  list.innerHTML = "";
  streamDrafts.forEach((d, idx) => {
    const row = document.createElement("div");
    row.className = "stream-row";
    const opts = samples
      .map((s) => `<option value="${s.file}" ${d.value === s.file ? "selected" : ""}>${s.file} (${curLang === "zh" ? s.label_zh : s.label_en})</option>`)
      .join("");
    row.innerHTML = `
      <div class="stream-top">
        <span class="tag">#${idx + 1}</span>
        <select data-idx="${idx}" class="inp-src">${opts}</select>
        <button class="btn sm inp-trig" data-idx="${idx}" ${isRunning ? "" : "disabled"}>Trigger</button>
      </div>
      <div class="stream-bot">
        <input type="text" data-idx="${idx}" class="inp-prompt" value="${(d.prompt || "").replace(/"/g, "&quot;")}" />
        <button class="btn sm inp-apply" data-idx="${idx}" ${isRunning ? "" : "disabled"}>Apply</button>
      </div>
    `;
    list.appendChild(row);
  });

  list.querySelectorAll(".inp-src").forEach((sel) => {
    sel.onchange = () => {
      const i = Number(sel.dataset.idx);
      const s = samples.find((x) => x.file === sel.value);
      streamDrafts[i].value = sel.value;
      if (s) {
        streamDrafts[i].prompt = s.prompts[curLang] || "";
        renderStreamEditors();
      }
    };
  });
  list.querySelectorAll(".inp-prompt").forEach((inp) => {
    inp.oninput = () => {
      streamDrafts[Number(inp.dataset.idx)].prompt = inp.value;
    };
  });
  list.querySelectorAll(".inp-apply").forEach((btn) => {
    btn.onclick = async () => {
      const i = Number(btn.dataset.idx);
      await fetch("/api/prompt", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stream: i, prompt: streamDrafts[i].prompt }),
      });
    };
  });
  list.querySelectorAll(".inp-trig").forEach((btn) => {
    btn.onclick = async () => {
      const i = Number(btn.dataset.idx);
      await fetch("/api/trigger", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stream: i, prompt: streamDrafts[i].prompt }),
      });
    };
  });
}

async function setLanguage(lang) {
  curLang = lang;
  $("lang-en").classList.toggle("active", lang === "en");
  $("lang-zh").classList.toggle("active", lang === "zh");
  const samples = (appInfo && appInfo.samples) || [];
  streamDrafts.forEach((d) => {
    const s = samples.find((x) => x.file === d.value);
    if (s) d.prompt = s.prompts[lang] || d.prompt;
  });
  renderStreamEditors();
  if (isRunning) {
    await fetch("/api/lang", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang, sync_prompts: true }),
    });
  }
}

async function startSession() {
  $("error-banner").classList.add("hidden");
  const body = {
    lang: curLang,
    mode: $("sel-mode").value,
    window_seconds: Number($("sel-window").value),
    sample_fps: Number($("sel-sample-fps").value),
    max_frames: Number($("sel-max-frames").value),
    sync_delay: $("chk-sync").checked,
    inputs: streamDrafts,
  };
  const r = await fetch("/api/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const j = await r.json();
  if (!j.ok) {
    $("error-banner").textContent = j.error || "Failed to start session";
    $("error-banner").classList.remove("hidden");
  }
}

async function stopSession() {
  await fetch("/api/stop", { method: "POST" });
}

async function pollStats() {
  try {
    const st = await (await fetch("/api/stats")).json();
    const nextRunning = st.state === "playing" || st.state === "starting";
    if (nextRunning !== isRunning) {
      isRunning = nextRunning;
      document.querySelectorAll(".inp-trig, .inp-apply").forEach((btn) => {
        btn.disabled = !isRunning;
      });
    }
    const pill = $("state-pill");
    pill.textContent = (st.state || "idle").toUpperCase();
    pill.className = "pill " + (st.state || "idle");
    $("btn-start").disabled = isRunning;
    $("btn-stop").disabled = !isRunning;
    $("rtsp-url").textContent = st.rtsp_url || "";
    $("k-frames").textContent = (st.outputs && st.outputs.overview ? st.outputs.overview.frames : 0);
    $("k-comp").textContent = `${st.completions || 0} / ${st.triggers_dropped || 0}`;
    $("k-cpu").textContent = `${Math.round(st.cpu || 0)}%`;
    const mem = st.memory || {};
    $("k-mem").textContent = mem.total ? `${(mem.used / 1073741824).toFixed(2)} / ${(mem.total / 1073741824).toFixed(1)}G` : "--";
    if (st.error) {
      $("error-banner").textContent = st.error;
      $("error-banner").classList.remove("hidden");
    }
    const grid = $("live-grid");
    grid.innerHTML = (st.streams || []).map((s) => `
      <div class="live-card">
        <div class="live-head">
          <span>#${s.id + 1} ${curLang === "zh" ? s.label_zh : s.label_en}</span>
          <span class="badges">
            <span class="pill ${s.state === "LIVE" ? "playing" : "starting"}">${s.state === "LIVE" ? `${s.fps} fps` : s.state}</span>
            <span class="pill soft">${s.tok_s ? `${s.tok_s} tok/s` : "--"}</span>
            <span class="pill soft">${s.ttft_ms ? `TTFT ${Math.round(s.ttft_ms)}ms` : "TTFT --"}</span>
          </span>
        </div>
        <div class="live-text">${s.latest_seg ? `<strong>[${s.latest_seg}]</strong> ` : ""}${s.latest_text || "<span class='muted'>Waiting for first segment...</span>"}</div>
      </div>
    `).join("");
  } catch (_e) {}
}

async function init() {
  appInfo = await (await fetch("/api/info")).json();
  $("hw-badge").textContent = appInfo.hw ? appInfo.hw.subtitle : "Pandora NPU";
  $("rtsp-url").textContent = appInfo.rtsp_url;
  buildDrafts(appInfo.default_streams || 4);

  $("sel-streams").onchange = (e) => {
    const n = Number(e.target.value);
    $("btn-start").textContent = `Start ${n}-Stream HUD`;
    buildDrafts(n);
  };
  $("lang-en").onclick = () => setLanguage("en");
  $("lang-zh").onclick = () => setLanguage("zh");
  $("btn-start").onclick = startSession;
  $("btn-stop").onclick = stopSession;
  $("btn-copy-rtsp").onclick = () => navigator.clipboard.writeText($("rtsp-url").textContent);
  $("btn-copy-ffplay").onclick = () => navigator.clipboard.writeText(`ffplay -rtsp_transport tcp ${$("rtsp-url").textContent}`);

  await pollStats();
  setInterval(pollStats, 1000);
}

init();
