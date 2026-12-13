"use strict";

// ---------------------------------------------------------------------------
// Basics
// ---------------------------------------------------------------------------
const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

async function api(path, opts = {}) {
  const res = await fetch("/api/" + path, {
    ...opts,
    headers: { "X-Token": TOKEN, ...(opts.json ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) },
    body: opts.json ? JSON.stringify(opts.json) : opts.body,
  });
  if (opts.raw) {
    if (!res.ok) throw new Error("불러오기 실패 (" + res.status + ")");
    return res;
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "요청 실패 (" + res.status + ")");
  return data;
}

let toastTimer;
function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("err", isErr);
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), isErr ? 7000 : 3500);
}

function fmtTime(s) {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return m + ":" + String(sec).padStart(2, "0");
}
function fmtLong(s) {
  s = Math.max(0, Math.round(s));
  if (s < 60) return s + "초";
  const m = Math.floor(s / 60);
  if (m < 60) return m + "분" + (s % 60 && m < 10 ? " " + (s % 60) + "초" : "");
  return Math.floor(m / 60) + "시간 " + (m % 60) + "분";
}
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function show(view) {
  $$(".view").forEach((v) => v.classList.add("hidden"));
  $("#view-" + view).classList.remove("hidden");
  if (view !== "editor" && mixer) mixer.pause();
  if (view === "home") $("#crumb").textContent = "";
}

// ---------------------------------------------------------------------------
// App state
// ---------------------------------------------------------------------------
let info = null;
let current = null;   // project meta
let mixer = null;
let jobTimer = null;
const options = { crowd: "on", instruments: "6", quality: "high" };

async function init() {
  if (!TOKEN) {
    document.body.innerHTML = "<p style='padding:40px'>MR Studio 프로그램에서 열어 주세요.</p>";
    return;
  }
  setInterval(() => api("heartbeat", { method: "POST" }).catch(() => {}), 10000);
  api("heartbeat", { method: "POST" }).catch(() => {});
  info = await api("info");
  $("#format").innerHTML = info.formats.map((f) => `<option value="${f.key}">${esc(f.label)}</option>`).join("");
  pollDevice();
  bindHome();
  bindSetup();
  bindProgress();
  bindEditor();

  // If a separation is still running (e.g. the page was reloaded), go back to it.
  const job = await api("job");
  if (job && job.state === "running") {
    current = await api("projects/" + job.project);
    showProgress();
  } else {
    goHome();
  }
}

async function pollDevice() {
  const i = await api("info");
  info.device = i.device;
  const el = $("#device");
  el.textContent = i.device.label;
  el.classList.toggle("gpu", i.device.kind === "cuda" || i.device.kind === "mps");
  if (i.device.kind === "checking") setTimeout(pollDevice, 1500);
  else if (!$("#view-setup").classList.contains("hidden")) updateEstimate();
}

// ---------------------------------------------------------------------------
// Home
// ---------------------------------------------------------------------------
function bindHome() {
  $("#go-home").onclick = goHome;
  $("#file-input").onchange = (e) => e.target.files[0] && upload(e.target.files[0]);
  const dz = $("#dropzone");
  ["dragenter", "dragover"].forEach((ev) =>
    document.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("drag"); }));
  ["dragleave", "drop"].forEach((ev) =>
    document.addEventListener(ev, (e) => { e.preventDefault(); if (ev === "drop" || e.target === document.documentElement) dz.classList.remove("drag"); }));
  document.addEventListener("drop", (e) => {
    const f = e.dataTransfer && e.dataTransfer.files[0];
    if (!f) return;
    if (mixer && !$("#view-editor").classList.contains("hidden")) mixer.pause();
    if (jobRunning()) return toast("지금 분리 중인 곡이 끝난 뒤에 새 곡을 올려 주세요.", true);
    upload(f);
  });
}

function jobRunning() {
  return !$("#view-progress").classList.contains("hidden") && !$("#prog-cancel").classList.contains("hidden");
}

async function goHome() {
  if (jobRunning()) return;
  stopJobPolling();
  show("home");
  const list = await api("projects");
  const ul = $("#recent-list");
  ul.innerHTML = "";
  $("#recent-empty").classList.toggle("hidden", list.length > 0);
  for (const p of list) {
    const li = document.createElement("li");
    const date = new Date(p.created * 1000).toLocaleString("ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    const status = p.status === "ready" ? '<span class="pill ready">분리 완료</span>' :
      p.status === "processing" ? '<span class="pill">분리 중</span>' : '<span class="pill">분리 전</span>';
    li.innerHTML = `<span class="r-name">${esc(p.name)}</span>${status}
      <span class="r-meta">${p.duration ? fmtTime(p.duration) + " · " : ""}${date}</span>
      <button class="del" title="삭제">×</button>`;
    li.onclick = () => openProject(p.id);
    li.querySelector(".del").onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`'${p.name}' 작업을 삭제할까요?\n(저장해 둔 결과 파일은 지워지지 않아요)`)) return;
      try { await api(`projects/${p.id}/delete`, { method: "POST" }); goHome(); } catch (err) { toast(err.message, true); }
    };
    ul.appendChild(li);
  }
}

function upload(file) {
  const bar = $("#upload-bar");
  bar.classList.remove("hidden");
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/projects?name=" + encodeURIComponent(file.name));
  xhr.setRequestHeader("X-Token", TOKEN);
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) bar.firstElementChild.style.width = (100 * e.loaded / e.total) + "%"; };
  xhr.onload = () => {
    bar.classList.add("hidden");
    bar.firstElementChild.style.width = "0";
    $("#file-input").value = "";
    let data = {};
    try { data = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
    if (xhr.status !== 200) return toast(data.error || "파일을 올리지 못했어요.", true);
    current = data;
    showSetup();
  };
  xhr.onerror = () => { bar.classList.add("hidden"); toast("파일을 올리지 못했어요.", true); };
  xhr.send(file);
}

async function openProject(id) {
  try {
    current = await api("projects/" + id);
  } catch (e) { return toast(e.message, true); }
  if (current.status === "ready") return showEditor();
  const job = await api("job");
  if (job && job.project === id && job.state === "running") return showProgress();
  showSetup();
}

// ---------------------------------------------------------------------------
// Setup
// ---------------------------------------------------------------------------
function bindSetup() {
  $$(".seg").forEach((seg) => {
    seg.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        seg.querySelectorAll("button").forEach((x) => x.classList.remove("on"));
        b.classList.add("on");
        options[seg.dataset.opt] = b.dataset.v;
        updateEstimate();
      };
    });
  });
  $("#setup-cancel").onclick = goHome;
  $("#start").onclick = startSeparation;
}

function showSetup() {
  show("setup");
  $("#crumb").textContent = current.name;
  $("#setup-name").textContent = current.name;
  const bits = [];
  if (current.duration) bits.push(fmtTime(current.duration));
  if (current.sample_rate) bits.push((current.sample_rate / 1000).toFixed(1).replace(".0", "") + " kHz");
  if (current.channels) bits.push(current.channels === 1 ? "모노" : "스테레오");
  $("#setup-meta").textContent = bits.join(" · ");
  if (current.options) {
    Object.assign(options, current.options);
    $$(".seg").forEach((seg) => seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", options[seg.dataset.opt] === b.dataset.v)));
  }
  updateEstimate();
}

// Rough speed of each step, in seconds of work per second of music (measured on a 4-core CPU).
const COST = {
  crowd: { on: 2.7, off: 0 },
  vocals: { high: 6.5, fast: 0.6 },
  instruments: { "6": { high: 0.6, fast: 0.3 }, "4": { high: 3.0, fast: 1.5 }, none: { high: 0, fast: 0 } },
};

async function updateEstimate() {
  const el = $("#estimate");
  const dev = (info && info.device) || { kind: "checking" };
  let cost = COST.crowd[options.crowd] + COST.vocals[options.quality] + COST.instruments[options.instruments][options.quality];
  const lines = [];
  if (current.duration) {
    let secs;
    if (dev.kind === "cuda") secs = current.duration * cost / 25;
    else if (dev.kind === "mps") secs = current.duration * cost / 6;
    else secs = current.duration * cost * Math.min(2, 4 / Math.max(2, navigator.hardwareConcurrency || 4));
    secs += 10;
    lines.push(`예상 시간: <b>약 ${fmtLong(secs)}</b> <span>(${esc(dev.label || "")})</span>`);
    if (dev.kind === "cpu" && secs > 600) lines.push("그래픽카드 가속이 없어서 시간이 걸려요. 미리 들어보려면 '빠르게'를 골라 보세요.");
  }
  try {
    const q = new URLSearchParams(options).toString();
    const { mb } = await api("download-size?" + q);
    if (mb > 0) lines.push(`처음 한 번만 분리 모델 약 <b>${mb >= 1000 ? (mb / 1000).toFixed(1) + " GB" : mb + " MB"}</b>를 내려받아요 (인터넷 필요, 이후엔 오프라인 가능).`);
  } catch (e) { /* ignore */ }
  el.innerHTML = lines.join("<br>") || "선택한 설정으로 분리해요.";
}

async function startSeparation() {
  try {
    await api(`projects/${current.id}/separate`, { method: "POST", json: options });
    current.options = { ...options };
    showProgress();
  } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------------------
// Progress
// ---------------------------------------------------------------------------
function bindProgress() {
  $("#prog-cancel").onclick = async () => {
    if (!confirm("분리를 취소할까요?")) return;
    await api("job/cancel", { method: "POST" });
    stopJobPolling();
    showSetup();
  };
  $("#prog-retry").onclick = () => showSetup();
}

function showProgress() {
  show("progress");
  $("#crumb").textContent = current.name;
  $("#prog-name").textContent = current.name;
  $("#prog-error").classList.add("hidden");
  $("#prog-retry").classList.add("hidden");
  $("#prog-cancel").classList.remove("hidden");
  stopJobPolling();
  pollJob();
  jobTimer = setInterval(pollJob, 700);
}
function stopJobPolling() { clearInterval(jobTimer); jobTimer = null; }

async function pollJob() {
  let job;
  try { job = await api("job"); } catch (e) { return; }
  if (!job) return;
  const ol = $("#stages");
  ol.innerHTML = job.stages.map((s, i) => {
    let cls = "", pct = "";
    if (job.state === "done" || i < job.stage_index) { cls = "done"; }
    else if (i === job.stage_index && job.state === "running") { cls = "active"; pct = job.stage_progress > 0 ? Math.round(job.stage_progress * 100) + "%" : ""; }
    return `<li class="${cls}"><span class="dot">${cls === "done" ? "✓" : ""}</span>${esc(s.label)}<span class="pct">${pct}</span></li>`;
  }).join("");
  const pct = Math.round(job.overall * 100);
  $("#bigbar-fill").style.width = pct + "%";
  $("#prog-pct").textContent = pct + "%";
  let t = "경과 " + fmtLong(job.elapsed);
  if (job.state === "running" && job.overall > 0.04 && !job.download) {
    t += " · 남은 시간 약 " + fmtLong(job.elapsed / job.overall * (1 - job.overall));
  }
  $("#prog-time").textContent = t;
  $("#prog-detail").textContent = job.download
    ? `분리 모델 내려받는 중 (처음 한 번만) — ${job.download.done_mb} / ${job.download.total_mb || "?"} MB`
    : "";

  if (job.state === "done") {
    stopJobPolling();
    current = await api("projects/" + job.project);
    showEditor();
  } else if (job.state === "error") {
    stopJobPolling();
    $("#prog-error").textContent = job.error || "알 수 없는 오류";
    $("#prog-error").classList.remove("hidden");
    $("#prog-cancel").classList.add("hidden");
    $("#prog-retry").classList.remove("hidden");
  } else if (job.state === "cancelled") {
    stopJobPolling();
  }
}

// ---------------------------------------------------------------------------
// Mixer (Web Audio)
//
// The tracks add up to the original exactly, so any mix can be played two ways:
//   additive:     sum of the tracks that are on
//   subtractive:  original minus the tracks that are off
// The player picks whichever needs fewer tracks in memory (an MR is just
// original - vocals - applause: 3 buffers instead of 7) and loads tracks only
// when needed. Gains glide over ~12 ms so muting never clicks.
// ---------------------------------------------------------------------------
const ORIG = "__orig";
const MEMORY_LIMIT = 1.2e9;  // bytes of decoded audio to keep before dropping unused tracks

class Mixer {
  constructor(meta) {
    try { this.ctx = new AudioContext({ sampleRate: meta.sample_rate, latencyHint: "playback" }); }
    catch (e) { this.ctx = new AudioContext({ latencyHint: "playback" }); }
    this.pid = meta.id;
    this.master = this.ctx.createGain();
    this.master.gain.value = 1 / (meta.preview_scale || 1);  // previews share one level; undo it here
    this.master.connect(this.ctx.destination);
    this.tracks = {};
    for (const k of [ORIG, ...meta.stems.map((s) => s.key)]) {
      const gain = this.ctx.createGain();
      gain.gain.value = 0;
      gain.connect(this.master);
      this.tracks[k] = { gain, buf: null, loading: null, source: null };
    }
    this.duration = meta.duration;
    this.target = null;
    this.playing = false;
    this.offset = 0;
    this.startedAt = 0;
    this.onbusy = null;
    this.onerror = null;
    this.closed = false;
  }
  load(key) {
    const t = this.tracks[key];
    if (t.buf) return Promise.resolve();
    if (t.loading) return t.loading;
    const name = key === ORIG ? "original" : key;
    t.loading = api(`projects/${this.pid}/audio/${name}`, { raw: true })
      .then((res) => res.arrayBuffer())
      .then((ab) => this.ctx.decodeAudioData(ab))
      .then((buf) => {
        t.loading = null;
        if (this.closed) return;
        t.buf = buf;
        if (this.playing) this.startSource(key, this.ctx.currentTime + 0.03);
        this.update();
      })
      .catch((e) => { t.loading = null; this.onerror && this.onerror(e); });
    return t.loading;
  }
  plan(g) {
    const keys = Object.keys(g);
    const has = (k) => !!this.tracks[k].buf;
    const add = keys.filter((k) => g[k] !== 0);
    const sub = [ORIG, ...keys.filter((k) => g[k] !== 1)];
    const cost = (set) => [set.filter((k) => !has(k)).length, set.length];
    const [am, at] = cost(add), [sm, st] = cost(sub);
    const useAdd = am < sm || (am === sm && at <= st);
    const coef = {};
    coef[ORIG] = useAdd ? 0 : 1;
    for (const k of keys) coef[k] = useAdd ? g[k] : g[k] - 1;
    return { coef, need: Object.keys(coef).filter((k) => coef[k] !== 0) };
  }
  setGains(g, instant = false) {
    this.target = { ...g };
    this.instantNext = instant;
    this.update();
  }
  update() {
    if (!this.target || this.closed) return;
    const { coef, need } = this.plan(this.target);
    const missing = need.filter((k) => !this.tracks[k].buf);
    if (missing.length) {          // keep the current sound until the new tracks are ready
      this.onbusy && this.onbusy(true);
      missing.forEach((k) => this.load(k));
      return;
    }
    this.onbusy && this.onbusy(false);
    const now = this.ctx.currentTime;
    for (const [k, t] of Object.entries(this.tracks)) {
      const g = t.gain.gain;
      const v = coef[k] || 0;
      g.cancelScheduledValues(now);
      if (this.instantNext || !this.playing) g.setValueAtTime(v, now);
      else { g.setValueAtTime(g.value, now); g.setTargetAtTime(v, now, 0.012); }
    }
    this.instantNext = false;
    this.ready = true;
    clearTimeout(this.evictTimer);
    this.evictTimer = setTimeout(() => this.evict(need), 300);
  }
  evict(need) {
    const bytes = (t) => (t.buf ? t.buf.length * t.buf.numberOfChannels * 4 : 0);
    let total = Object.values(this.tracks).reduce((a, t) => a + bytes(t), 0);
    for (const [k, t] of Object.entries(this.tracks)) {
      if (total <= MEMORY_LIMIT) break;
      if (t.buf && !need.includes(k)) {
        total -= bytes(t);
        this.stopSource(k);
        t.buf = null;
      }
    }
  }
  get time() {
    return this.playing ? Math.min(this.duration, this.offset + this.ctx.currentTime - this.startedAt) : this.offset;
  }
  startSource(key, when) {
    const t = this.tracks[key];
    if (!t.buf) return;
    this.stopSource(key);
    const s = this.ctx.createBufferSource();
    s.buffer = t.buf;
    s.connect(t.gain);
    // Same timeline position for every track, so they stay sample-aligned.
    const pos = this.offset + (when - this.startedAt);
    s.start(when, Math.max(0, pos));
    t.source = s;
  }
  stopSource(key) {
    const t = this.tracks[key];
    if (t.source) { try { t.source.stop(); } catch (e) { /* not started */ } t.source.disconnect(); t.source = null; }
  }
  async play() {
    if (this.playing) return;
    await this.ctx.resume();
    if (this.offset >= this.duration - 0.05) this.offset = 0;
    const when = this.ctx.currentTime + 0.05;
    this.startedAt = when;
    this.playing = true;
    for (const k of Object.keys(this.tracks)) this.startSource(k, when);
    this.update();
  }
  pause() {
    if (!this.playing) return;
    this.offset = this.time;
    for (const k of Object.keys(this.tracks)) this.stopSource(k);
    this.playing = false;
  }
  seek(t) {
    const was = this.playing;
    this.pause();
    this.offset = Math.max(0, Math.min(this.duration, t));
    if (was) this.play();
  }
  close() {
    this.closed = true;
    for (const k of Object.keys(this.tracks)) this.stopSource(k);
    this.ctx.close();
  }
}

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------
let trackState = {};   // key -> {mute, solo, vol}
let abOriginal = false;

function bindEditor() {
  $("#play").onclick = togglePlay;
  $("#rewind").onclick = () => mixer && mixer.seek(0);
  $("#ab").onclick = () => { abOriginal = !abOriginal; $("#ab").classList.toggle("on", abOriginal); applyGains(); };
  $$("[data-preset]").forEach((b) => (b.onclick = () => preset(b.dataset.preset)));
  $("#export-mix").onclick = () => doExport("mix");
  $("#export-stems").onclick = () => doExport("stems");
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !$("#view-editor").classList.contains("hidden") && !["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) {
      e.preventDefault();
      togglePlay();
    }
  });
  window.addEventListener("resize", () => { if (current && current.peaks) drawAll(); });
  const seekFromEvent = (e, el) => {
    if (!mixer) return;
    const r = el.getBoundingClientRect();
    mixer.seek(((e.clientX - r.left) / r.width) * mixer.duration);
  };
  $("#ruler").onclick = (e) => seekFromEvent(e, $("#ruler"));
  $("#track-rows").addEventListener("click", (e) => { if (e.target.classList.contains("wave")) seekFromEvent(e, e.target); });
  requestAnimationFrame(tick);
}

function togglePlay() {
  if (!mixer) return;
  if (mixer.playing) mixer.pause(); else mixer.play().then(updatePlayButton);
  updatePlayButton();
}
function updatePlayButton() {
  const p = mixer && mixer.playing;
  $("#play .i-play").classList.toggle("hidden", !!p);
  $("#play .i-pause").classList.toggle("hidden", !p);
}

async function showEditor() {
  show("editor");
  $("#crumb").textContent = current.name;
  $("#export-result").classList.add("hidden");
  abOriginal = false;
  $("#ab").classList.remove("on");
  if (mixer) { mixer.close(); mixer = null; }
  trackState = {};
  current.stems.forEach((s) => (trackState[s.key] = { mute: false, solo: false, vol: 1 }));
  buildTracks();
  drawAll();
  $("#t-total").textContent = fmtTime(current.duration);
  $("#t-now").textContent = "0:00";

  const loading = $("#loading");
  $("#loading-text").textContent = "소리 불러오는 중…";
  loading.classList.remove("hidden");
  mixer = new Mixer(current);
  let first = true;
  mixer.onbusy = (busy) => {
    if (first && !busy) { first = false; loading.classList.add("hidden"); }
    $("#busy").classList.toggle("hidden", !busy || first);
  };
  mixer.onerror = (e) => { loading.classList.add("hidden"); toast("소리를 불러오지 못했어요: " + e.message, true); };
  updatePlayButton();
  preset("mr");  // MR is what people come for, so start there
}

function buildTracks() {
  const rows = $("#track-rows");
  rows.innerHTML = "";
  for (const s of current.stems) {
    const row = document.createElement("div");
    row.className = "track";
    row.dataset.key = s.key;
    row.innerHTML = `
      <div class="ctrl">
        <div class="swatch" style="background:${s.color}"></div>
        <div class="tname"><b>${esc(s.label)}</b>
          <div class="vol"><input type="range" min="0" max="150" value="100" step="1"><span>100%</span></div>
        </div>
        <div class="ms">
          <button class="mute" title="음소거">M</button>
          <button class="solo" title="이 트랙만 듣기">S</button>
        </div>
      </div>
      <canvas class="wave"></canvas>`;
    const st = trackState[s.key];
    row.querySelector(".mute").onclick = () => { st.mute = !st.mute; applyGains(); };
    row.querySelector(".solo").onclick = () => { st.solo = !st.solo; applyGains(); };
    const range = row.querySelector("input");
    range.oninput = () => { st.vol = range.value / 100; if (st.vol > 0) st.mute = false; applyGains(); };
    range.ondblclick = () => { range.value = 100; range.oninput(); };
    rows.appendChild(row);
  }
}

function effectiveGains() {
  const anySolo = Object.values(trackState).some((t) => t.solo);
  const out = {};
  for (const [k, t] of Object.entries(trackState)) {
    if (abOriginal) out[k] = 1;
    else if (anySolo) out[k] = t.solo ? t.vol : 0;
    else out[k] = t.mute ? 0 : t.vol;
  }
  return out;
}

function applyGains(instant = false) {
  const g = effectiveGains();
  for (const s of current.stems) {
    const st = trackState[s.key];
    const row = $(`.track[data-key="${s.key}"]`);
    if (!row) continue;
    row.classList.toggle("off", g[s.key] === 0);
    row.querySelector(".mute").classList.toggle("on", st.mute);
    row.querySelector(".solo").classList.toggle("on", st.solo);
    row.querySelector("input").value = Math.round(st.vol * 100);
    row.querySelector(".vol span").textContent = Math.round(st.vol * 100) + "%";
  }
  if (mixer) mixer.setGains(g, instant);
  describeMix();
}

function preset(name) {
  for (const [k, t] of Object.entries(trackState)) {
    t.solo = false;
    t.vol = 1;
    if (name === "mr") t.mute = k === "vocals" || k === "crowd";
    else if (name === "noclap") t.mute = k === "crowd";
    else if (name === "vocal") { t.mute = false; t.solo = k === "vocals"; }
    else t.mute = false;
  }
  abOriginal = false;
  $("#ab").classList.remove("on");
  applyGains();
}

function describeMix() {
  const g = effectiveGains();
  const off = current.stems.filter((s) => g[s.key] === 0).map((s) => s.label);
  const on = current.stems.filter((s) => g[s.key] > 0);
  let text;
  if (abOriginal) text = "원본 비교 중이에요. 저장하면 아래 트랙 설정대로 저장돼요.";
  else if (!on.length) text = "모든 트랙이 꺼져 있어요.";
  else if (!off.length) text = "모든 소리가 켜져 있어요 (원본과 같아요).";
  else text = off.join(", ") + " 빼고 저장해요.";
  $("#export-desc").textContent = text;
}

// Waveforms -----------------------------------------------------------------
function drawAll() {
  if (!current || !current.peaks) return;
  // One shared scale so you can see which tracks are loud and which are quiet.
  let maxAbs = 1e-6;
  for (const p of Object.values(current.peaks)) for (const v of p) maxAbs = Math.max(maxAbs, Math.abs(v));
  for (const s of current.stems) {
    const canvas = $(`.track[data-key="${s.key}"] canvas`);
    if (canvas) drawWave(canvas, current.peaks[s.key] || [], s.color, maxAbs);
  }
  drawRuler();
}

function drawWave(canvas, peaks, color, maxAbs) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = Math.max(1, Math.round(w * dpr));
  canvas.height = Math.max(1, Math.round(h * dpr));
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const n = peaks.length / 2;
  if (!n) return;
  const mid = h / 2, amp = h / 2 - 4;
  const shape = (v) => Math.sign(v) * Math.pow(Math.abs(v) / maxAbs, 0.65);
  ctx.fillStyle = color;
  ctx.beginPath();
  for (let x = 0; x < w; x++) {
    const a = Math.floor((x / w) * n), b = Math.max(a + 1, Math.floor(((x + 1) / w) * n));
    let lo = 0, hi = 0;
    for (let i = a; i < b && i < n; i++) { lo = Math.min(lo, peaks[2 * i]); hi = Math.max(hi, peaks[2 * i + 1]); }
    const y1 = mid - shape(hi) * amp, y2 = mid - shape(lo) * amp;
    ctx.rect(x, y1, 1, Math.max(1, y2 - y1));
  }
  ctx.fill();
}

function drawRuler() {
  const canvas = $("#ruler");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w * dpr; canvas.height = h * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const dur = current.duration || 1;
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300];
  const step = steps.find((s) => (w / dur) * s > 70) || 600;
  ctx.fillStyle = "#9097a6";
  ctx.strokeStyle = "#3a4050";
  ctx.font = "11px system-ui";
  for (let t = 0; t <= dur; t += step) {
    const x = Math.round((t / dur) * w) + 0.5;
    ctx.beginPath(); ctx.moveTo(x, h - 8); ctx.lineTo(x, h); ctx.stroke();
    ctx.fillText(fmtTime(t), x + 3, 14);
  }
}

function tick() {
  if (mixer && current && !$("#view-editor").classList.contains("hidden")) {
    if (mixer.playing && mixer.time >= mixer.duration - 0.02) { mixer.pause(); mixer.offset = 0; updatePlayButton(); }
    const t = mixer.time;
    $("#t-now").textContent = fmtTime(t);
    const ruler = $("#ruler");
    const tracks = $("#tracks");
    const left = ruler.getBoundingClientRect().left - tracks.getBoundingClientRect().left;
    const frac = mixer.duration ? t / mixer.duration : 0;
    $("#playhead").style.left = left + frac * ruler.clientWidth - 1 + "px";
  }
  requestAnimationFrame(tick);
}

// Export ----------------------------------------------------------------------
async function doExport(mode) {
  const btns = [$("#export-mix"), $("#export-stems")];
  btns.forEach((b) => (b.disabled = true));
  const label = mode === "mix" ? $("#export-mix") : $("#export-stems");
  const old = label.textContent;
  label.textContent = "저장 중…";
  try {
    const g = effectiveGains();
    if (mode === "mix" && abOriginal) Object.keys(g).forEach((k) => (g[k] = trackState[k].mute ? 0 : trackState[k].vol));
    const res = await api(`projects/${current.id}/export`, { method: "POST", json: { gains: g, format: $("#format").value, mode } });
    const box = $("#export-result");
    const what = mode === "mix" ? esc(res.files[0]) : `${res.files.length}개 트랙 → ${esc(res.folder)}`;
    box.innerHTML = `<span>✓ 저장했어요</span><span class="path">${what}</span><button class="btn" id="open-folder">폴더 열기</button>` +
      (res.gain_db < -0.05 ? `<div class="warn">소리가 찢어지지 않도록 전체 음량을 ${Math.abs(res.gain_db).toFixed(1)} dB 낮춰서 저장했어요. 음질에는 영향이 없어요.</div>` : "");
    box.classList.remove("hidden");
    $("#open-folder").onclick = () => api("open", { method: "POST", json: { path: res.folder } }).catch((e) => toast(e.message, true));
  } catch (e) {
    toast(e.message, true);
  } finally {
    btns.forEach((b) => (b.disabled = false));
    label.textContent = old;
  }
}

init().catch((e) => toast(e.message, true));
