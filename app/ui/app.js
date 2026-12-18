/* GöyAlma TTS interface */
"use strict";

const qs = new URLSearchParams(location.search);
const TOKEN = (location.hash || "").slice(1) || sessionStorage.getItem("t") || "";
sessionStorage.setItem("t", TOKEN);
if (location.hash) history.replaceState(null, "", location.pathname + location.search);
const PLATFORM = qs.get("platform") || (navigator.platform.toLowerCase().includes("mac") ? "mac" : "win");
document.documentElement.classList.add("platform-" + PLATFORM);
const MOD = PLATFORM === "mac" ? "⌘" : "Ctrl";

const $ = (id) => document.getElementById(id);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const api = {
  async get(path) {
    const r = await fetch(path, { headers: { "X-Token": TOKEN }, cache: "no-store" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw apiError(r, j);
    return j;
  },
  async post(path, body, headers) {
    const isJson = !(body instanceof Blob || body instanceof ArrayBuffer);
    const r = await fetch(path, {
      method: "POST", cache: "no-store",
      headers: Object.assign({ "X-Token": TOKEN }, isJson ? { "Content-Type": "application/json" } : {}, headers || {}),
      body: isJson ? JSON.stringify(body || {}) : body,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw apiError(r, j);
    return j;
  },
};
function apiError(r, j) {
  const e = new Error(j.error || r.statusText);
  e.status = r.status; e.gone = !!j.gone || r.status === 410;
  return e;
}
const fileUrl = (item, kind, download) =>
  `/api/audio?item=${encodeURIComponent(item)}&kind=${kind}&t=${encodeURIComponent(TOKEN)}${download ? "&download=1" : ""}`;

let state = null, settings = null, voices = [], items = [];
const MODES = [
  { id: "high", name: "Yüksək keyfiyyət", desc: "Ən təbii səs" },
  { id: "normal", name: "Normal", desc: "Keyfiyyət və sürət balansı" },
  { id: "fast", name: "Sürətli", desc: "Ən tez nəticə" },
];
const modeName = (id) => (MODES.find((m) => m.id === id) || MODES[1]).name;
/* Seconds to voice `chars` characters in a mode on this computer (mirrors Perf.estimate on the server). */
function estimate(chars, mode, loaded, speed) {
  const p = state && state.perf;
  if (!p || !chars) return null;
  const speech = chars / p.cps / (speed || (settings && +$("speed").value) || 1);
  const rtf = p.per_step * (p.modes[mode] || 16);
  if (loaded == null) loaded = state.engine.state === "ready";
  return speech * rtf + 1 + 0.03 * speech + (loaded ? 0 : p.load_seconds);
}
let lastJobStatus = null, lastJobId = null, pollTimer = null, saveTimer = null;
const player = $("player");
let playing = { id: null, kind: null };

/* ------------------------------------------------------------ toast */
let toastTimer;
function toast(msg, isError) {
  const t = $("toast");
  t.textContent = msg; t.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), isError ? 6000 : 3200);
}

/* ------------------------------------------------------------ formatting */
const fmtTime = (s) => {
  if (s == null || !isFinite(s)) return "";
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60), r = s % 60;
  return m ? `${m}:${String(r).padStart(2, "0")}` : `0:${String(r).padStart(2, "0")}`;
};
const fmtEta = (s) => {
  if (s == null) return "";
  if (s < 60) return `≈ ${Math.max(5, Math.round(s / 5) * 5)} san. qalıb`;
  const m = Math.round(s / 60);
  return m < 60 ? `≈ ${m} dəq. qalıb` : `≈ ${Math.floor(m / 60)} saat ${m % 60} dəq. qalıb`;
};
const fmtDur = (s) => {
  if (s == null || !isFinite(s)) return "";
  s = Math.max(1, s);
  if (s < 60) return `≈ ${Math.max(5, Math.round(s / 5) * 5)} san`;
  const m = Math.floor(s / 60), r = Math.round((s - m * 60) / 10) * 10;
  if (m < 10) return r && r < 60 ? `≈ ${m} dəq ${r} san` : `≈ ${r >= 60 ? m + 1 : m} dəq`;
  if (m < 60) return `≈ ${Math.round(s / 60)} dəq`;
  return `≈ ${Math.floor(m / 60)} saat ${m % 60} dəq`;
};
const MONTHS = ["yan", "fev", "mar", "apr", "may", "iyn", "iyl", "avq", "sen", "okt", "noy", "dek"];
const fmtDate = (iso) => {
  const d = new Date(iso), now = new Date();
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (d.toDateString() === now.toDateString()) return `Bu gün, ${hm}`;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `Dünən, ${hm}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() !== now.getFullYear() ? " " + d.getFullYear() : ""}, ${hm}`;
};

/* ------------------------------------------------------------ state polling */
async function refresh() {
  try {
    state = await api.get("/api/state");
  } catch (e) {
    return schedule(2000);
  }
  render();
  if (mainInit && state.history_rev !== undefined && state.history_rev !== historyRev && historyRev !== null) {
    historyRev = state.history_rev;
    loadHistory().catch(() => {});
  }
  const busy = state.setup.state === "running" || (state.job && state.job.status === "running");
  schedule(busy ? 700 : 3000);
}
let historyRev = null;
window.addEventListener("focus", () => refresh());
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
function schedule(ms) { clearTimeout(pollTimer); pollTimer = setTimeout(refresh, ms); }

function render() {
  $("app").classList.remove("booting");
  const s = state, ready = s.ready && s.setup.state !== "running";
  const welcome = ready && s.welcome;
  $("setupView").classList.toggle("hidden", ready);
  $("welcomeView").classList.toggle("hidden", !welcome);
  $("mainView").classList.toggle("hidden", !ready || welcome);
  $("actionBar").classList.toggle("hidden", !ready || welcome);

  const chip = $("deviceChip");
  const label = s.engine.label || s.hardware.accelerator_label || "";
  chip.classList.toggle("ready", s.engine.state === "ready");
  chip.classList.toggle("busy", s.engine.state === "loading" || s.setup.state === "running");
  $("deviceText").textContent = s.engine.state === "ready" ? `Lokal · ${label}` :
    s.engine.state === "loading" ? "Model yüklənir…" : `Lokal · ${label}`;

  if (s.update) {
    $("updateBanner").classList.remove("hidden");
    $("updateText").textContent = `Yeni versiya mövcuddur: GöyAlma TTS ${s.update.version}. ${s.update.notes || ""}`;
  }
  if (!ready) renderSetup();
  else if (welcome) renderWelcome();
  else { onReady(); renderJob(); renderModes(); }
}

/* ------------------------------------------------------------ speed check + greeting */
let benchRequested = false, greetSpan = null, greetAutoPlayed = false, recheck = false;
const welcomePlayer = new Audio();
welcomePlayer.preload = "auto";
const PLAY_ICON = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>';
const PAUSE_ICON = '<svg viewBox="0 0 24 24"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
function renderWelcome() {
  const s = state, b = s.bench || { state: "idle" };
  if (b.state === "idle" && !benchRequested) {
    benchRequested = true;
    api.post("/api/bench/start").then(() => schedule(200)).catch((e) => toast(e.message, true));
  }
  const order = ["prepare", "probe", "greeting"];
  const titles = { prepare: "Səs modeli işə salınır", probe: "Kompüterin sürəti ölçülür",
    greeting: "GöyAlma salamlaması hazırlanır" };
  const cur = b.state === "done" ? order.length : Math.max(0, order.indexOf(b.stage));
  $("wSteps").innerHTML = order.map((id, i) => {
    const st = b.state === "done" || i < cur ? "done" : i === cur ? (b.state === "failed" ? "failed" : b.state === "running" ? "running" : "pending") : "pending";
    let d = "";
    if (id === "prepare" && st === "done" && s.engine.label) d = s.engine.label;
    if (id === "greeting" && b.mode && (st === "running" || st === "done")) d = `«${modeName(b.mode)}» rejimində`;
    return `<li class="step ${st}"><span class="icon"></span><div><div class="t">${titles[id]}</div>${d ? `<div class="d">${esc(d)}</div>` : ""}</div><span class="pct"></span></li>`;
  }).join("");

  let prog = b.progress || 0;
  if (b.stage === "greeting" && b.state === "running" && b.eta_seconds != null) {
    if (greetSpan == null || b.eta_seconds > greetSpan) greetSpan = Math.max(1, b.eta_seconds);
    prog = 0.5 + 0.48 * (1 - b.eta_seconds / greetSpan);
  }
  const running = b.state === "running", done = b.state === "done", failed = b.state === "failed";
  $("wProgress").classList.toggle("hidden", done);
  $("wFill").style.width = `${Math.round(prog * 100)}%`;
  $("wPct").textContent = `${Math.round(prog * 100)}%`;
  $("wLabel").textContent = failed ? "Yoxlama tamamlanmadı" : running ? (titles[b.stage] || "Başlayır") + "…" : "Başlayır…";
  $("wSub").textContent = !running ? "" : b.stage === "prepare" ? "Model yaddaşa yüklənir. Zəif kompüterdə bir neçə dəqiqə çəkə bilər." :
    b.stage === "probe" ? "Qısa bir cümlə səsləndirilir və vaxtı ölçülür…" :
    `Salamlama hazırlanır${b.eta_seconds != null ? ` · ${fmtEta(b.eta_seconds)}` : ""}`;

  $("wTitle").textContent = done ? "Hər şey hazırdır!" : recheck ? "Kompüteriniz yenidən yoxlanılır" : "Son addım: kompüteriniz yoxlanılır";
  $("wLead").textContent = done ? "Kompüterinizin sürəti ölçüldü və sizin üçün ən uyğun rejim seçildi. Salamlamanı dinləyin — bu, seçilən rejimdə hazırlanıb." :
    "Proqram səsi kompüterinizdə ilk dəfə yaradır və sürətini ölçür. Nəticəyə görə sizin üçün ən uyğun rejim avtomatik seçiləcək. Bu, bir dəfə edilir.";

  const greet = done && b.greeting;
  $("wGreeting").classList.toggle("hidden", !greet);
  if (greet) {
    $("wGreetText").textContent = `«${s.greeting}»`;
    if (!welcomePlayer.src) welcomePlayer.src = `/api/welcome-audio?t=${encodeURIComponent(TOKEN)}&v=${encodeURIComponent(b.started || "")}`;
    if (!greetAutoPlayed) {
      greetAutoPlayed = true;
      welcomePlayer.play().catch(() => $("wPlay").classList.add("attention"));
    }
    $("wPlay").innerHTML = welcomePlayer.paused ? PLAY_ICON : PAUSE_ICON;
  }
  $("wResult").classList.toggle("hidden", !(done && s.perf));
  if (done && s.perf) {
    const minute = 60 * s.perf.cps;
    $("wModes").innerHTML = MODES.map((m) => modeCard(m, s.perf.recommended, s.perf.recommended,
      fmtDur(estimate(minute, m.id, true, 1)), true)).join("");
  }
  $("wError").classList.toggle("hidden", !failed);
  $("wError").textContent = failed ? `${b.error || "Naməlum xəta"}\n\nYenidən yoxlaya və ya bu addımı keçə bilərsiniz (keçsəniz, vaxt təxminləri təqribi olacaq).` : "";
  $("wRetry").classList.toggle("hidden", !failed);
  $("wSkip").classList.toggle("hidden", !failed);
  $("wContinue").classList.toggle("hidden", !done);
}
function modeCard(m, selected, recommended, sub, readonly) {
  return `<${readonly ? "div" : "button"} class="mode${m.id === selected ? " selected" : ""}" data-v="${m.id}">
    <div class="mode-top"><span class="mode-name">${esc(m.name)}</span>${m.id === recommended ? '<span class="badge">Tövsiyə olunan</span>' : ""}</div>
    <div class="mode-desc">${esc(m.desc)}</div>
    <div class="mode-eta">${esc(sub || "")}</div></${readonly ? "div" : "button"}>`;
}
$("wPlay").addEventListener("click", () => {
  $("wPlay").classList.remove("attention");
  welcomePlayer.paused ? welcomePlayer.play().catch(() => {}) : welcomePlayer.pause();
});
for (const ev of ["play", "pause", "ended"]) welcomePlayer.addEventListener(ev, () => {
  $("wPlay").innerHTML = welcomePlayer.paused ? PLAY_ICON : PAUSE_ICON;
});
welcomePlayer.addEventListener("timeupdate", () => {
  if (isFinite(welcomePlayer.duration)) $("wSeek").firstElementChild.style.width = `${(welcomePlayer.currentTime / welcomePlayer.duration) * 100}%`;
});
$("wSeek").addEventListener("click", (e) => {
  const r = $("wSeek").getBoundingClientRect();
  if (isFinite(welcomePlayer.duration)) { welcomePlayer.currentTime = ((e.clientX - r.left) / r.width) * welcomePlayer.duration; welcomePlayer.play().catch(() => {}); }
});
$("wContinue").addEventListener("click", async () => {
  welcomePlayer.pause();
  try {
    await api.post("/api/bench/ack");
    if (mainInit) await loadSettings();
    schedule(50);
  } catch (e) { toast(e.message, true); }
});
$("wRetry").addEventListener("click", () => {
  greetSpan = null;
  api.post("/api/bench/start").then(() => schedule(100)).catch((e) => toast(e.message, true));
});
$("wSkip").addEventListener("click", async () => {
  try { await api.post("/api/bench/skip"); if (mainInit) await loadSettings(); schedule(50); } catch (e) { toast(e.message, true); }
});

/* mode picker (main view) */
let modesHtml = "";
function renderModes() {
  if (!settings || !state) return;
  const chars = $("text").value.trim().length;
  const p = state.perf, rec = p ? p.recommended : null;
  const busy = isBusy();
  const html = MODES.map((m) => {
    let sub = "";
    if (p) sub = chars ? fmtDur(estimate(chars, m.id)) : `1 dəq. mətn ${fmtDur(estimate(60 * p.cps, m.id, true, 1))}`;
    return modeCard(m, settings.quality, rec, sub, false);
  }).join("");
  if (html !== modesHtml) { $("modeList").innerHTML = html; modesHtml = html; }
  for (const b of $("modeList").querySelectorAll("button")) b.disabled = busy;
  const cpu = (state.engine.device || state.hardware.accelerator) === "cpu";
  const note = state.on_battery && cpu && settings.quality !== "fast"
    ? "Noutbuk batareyadan işləyir: «Sürətli» rejim daha tez bitir və enerjiyə qənaət edir." : "";
  $("modeNote").textContent = note;
  $("modeNote").classList.toggle("hidden", !note);
}
$("modeList").addEventListener("click", (e) => {
  const b = e.target.closest("button.mode");
  if (b && !isBusy()) setQuality(b.dataset.v);
});

/* ------------------------------------------------------------ setup view */
let autoStarted = false;
function renderSetup() {
  const s = state, su = s.setup, hw = s.hardware;
  $("hwGrid").innerHTML = [
    ["Sistem", `${hw.os} ${hw.os_version ? hw.os_version.split(".").slice(0, 2).join(".") : ""}`],
    ["Hesablama", hw.accelerator === "cuda" ? "NVIDIA GPU" : hw.accelerator === "mps" ? "Apple GPU" : "CPU"],
    ["Yaddaş (RAM)", hw.ram_gb ? `${Math.round(hw.ram_gb)} GB` : "—"],
    ["Boş disk", `${Math.round(hw.free_disk_gb)} GB`],
  ].map(([k, v]) => `<div class="hw"><div class="k">${k}</div><div class="v" title="${esc(v)}">${esc(v)}</div></div>`).join("");
  const warn = [];
  if (!hw.supported) warn.push(hw.unsupported_reason);
  if (hw.low_ram) warn.push(`Kompüterdə ${Math.round(hw.ram_gb)} GB RAM var. Rahat iş üçün 8 GB və ya daha çox tövsiyə olunur; proqram işləyəcək, amma yavaş ola bilər.`);
  if (hw.supported && hw.accelerator === "cpu" && hw.os === "Windows")
    warn.push("NVIDIA ekran kartı tapılmadı: səsləndirmə prosessorda (CPU) aparılacaq. İşləyir, amma GPU ilə müqayisədə xeyli yavaşdır.");
  $("hwWarn").classList.toggle("hidden", !warn.length);
  $("hwWarn").textContent = warn.join("\n\n");

  $("steps").innerHTML = su.steps.map((st) => {
    const pct = st.status === "running" && st.progress > 0 ? `${Math.round(st.progress * 100)}%` : "";
    const showBar = st.status === "running" && (st.id === "model" || st.id === "torch" || st.id === "libs");
    return `<li class="step ${st.status}"><span class="icon"></span>
      <div><div class="t">${esc(st.title)}</div>${st.detail ? `<div class="d">${esc(st.detail)}</div>` : ""}
      ${showBar ? `<div class="bar"><div class="fill" style="width:${Math.round(st.progress * 100)}%"></div></div>` : ""}</div>
      <span class="pct">${st.status === "skipped" ? "hazırdır" : pct}</span></li>`;
  }).join("");

  const pct = Math.round(su.overall * 100);
  $("overallFill").style.width = pct + "%";
  $("overallPct").textContent = pct + "%";
  const running = su.state === "running";
  $("overallLabel").textContent = running ? "Quraşdırılır…" : su.state === "failed" ? "Quraşdırma tamamlanmadı" :
    su.state === "cancelled" ? "Dayandırıldı" : su.state === "done" ? "Hazırdır" : "Quraşdırmaya hazırdır";
  if (running) {
    const gb = (b) => (b / 1e9).toFixed(2);
    let sub = "Proqramı bağlamayın. Yükləmə kəsilsə, növbəti açılışda qaldığı yerdən davam edəcək.";
    if (su.model_total && su.model_bytes) sub = `Model: ${gb(su.model_bytes)} / ${gb(su.model_total)} GB` +
      (su.eta_seconds ? ` · ${fmtEta(su.eta_seconds)}` : "") + ". " + sub;
    $("overallSub").textContent = sub;
  }
  $("setupError").classList.toggle("hidden", !(su.error && (su.state === "failed" || su.state === "cancelled")));
  $("setupError").textContent = su.error || "";
  $("setupError").className = "notice " + (su.state === "cancelled" ? "warn" : "error") + (su.error ? "" : " hidden");
  $("setupStart").classList.toggle("hidden", running);
  $("setupStart").disabled = !hw.supported;
  $("setupStart").textContent = su.state === "failed" || su.state === "cancelled" ? "Yenidən cəhd et" : "Quraşdırmanı başlat";
  $("setupCancel").classList.toggle("hidden", !running);

  if (!autoStarted && su.state === "idle" && hw.supported) {
    autoStarted = true;
    startSetup();
  }
  if (su.state === "done" && s.ready) onReady();
}
async function startSetup() {
  try { await api.post("/api/setup/start"); schedule(200); } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------ main view */
let mainInit = false;
async function onReady() {
  if (mainInit) return;
  mainInit = true;
  await Promise.all([loadSettings(), loadVoices(), loadHistory()]);
  render();
}

async function loadSettings() {
  settings = await api.get("/api/settings");
  const t = $("text");
  if (!t.value) t.value = settings.draft || "";
  for (const k of ["speed", "pause", "para_pause", "max_pause"]) $(k).value = settings[k];
  $("numbers").checked = !!settings.numbers;
  $("mp3").checked = !!settings.mp3;
  $("intonation").checked = settings.intonation !== false;
  $("notify").checked = settings.notify !== false;
  setQuality(MODES.some((m) => m.id === settings.quality) ? settings.quality : "normal", false);
  updateOutputs(); updateStats();
}
function saveSettings(immediate) {
  clearTimeout(saveTimer);
  const run = () => {
    const body = {
      speed: +$("speed").value, pause: +$("pause").value, para_pause: +$("para_pause").value, max_pause: +$("max_pause").value,
      numbers: $("numbers").checked, mp3: $("mp3").checked, quality: settings.quality, voice: settings.voice, draft: $("text").value,
      intonation: $("intonation").checked, notify: $("notify").checked,
    };
    api.post("/api/settings", body).catch(() => {});
  };
  immediate ? run() : (saveTimer = setTimeout(run, 600));
}
function updateOutputs() {
  const f = (v, u) => `${(+v).toFixed(2)}${u}`;
  $("speedOut").textContent = f($("speed").value, "×");
  $("pauseOut").textContent = f($("pause").value, " s");
  $("para_pauseOut").textContent = f($("para_pause").value, " s");
  $("max_pauseOut").textContent = +$("max_pause").value === 0 ? "sönülü" : f($("max_pause").value, " s");
  const q = settings ? modeName(settings.quality) : "";
  $("settingsSummary").textContent = `${f($("speed").value, "×")} · ${q}${$("numbers").checked ? " · rəqəmlər sözlə" : ""}`;
}
function setQuality(v, save = true) {
  settings.quality = v;
  updateOutputs();
  renderModes();
  if (save) saveSettings();
}
function updateStats() {
  const text = $("text").value.trim();
  const chars = text.length, words = text ? text.split(/\s+/).length : 0;
  const secs = chars / ((state && state.perf && state.perf.cps) || 14.5) / (+$("speed").value || 1);
  $("textStats").textContent = chars ? `${chars.toLocaleString("az")} simvol · ${words} söz · ≈ ${fmtTime(secs)} səs` : "0 simvol";
  renderJob();
  renderModes();
}

/* voices */
async function loadVoices() {
  voices = (await api.get("/api/voices")).voices;
  if (!voices.find((v) => v.id === settings.voice)) settings.voice = "goyalma";
  renderVoices();
}
function renderVoices() {
  const list = $("voiceList");
  list.innerHTML = "";
  for (const v of voices) {
    const card = el("div", "voice" + (v.id === settings.voice ? " selected" : ""));
    card.innerHTML = `<div class="avatar">${v.builtin ? '<img src="logo.svg" alt="">' :
      '<svg viewBox="0 0 24 24"><path d="M12 3a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM5 11a7 7 0 0 0 14 0M12 18v3"/></svg>'}</div>
      <div style="min-width:0"><div class="name">${esc(v.name)}</div><div class="sub">${v.builtin ? "Standart" : (v.styles || []).length ? "İntonasiyalı səs" : "Öz səsiniz"}</div></div>
      <button class="mini" data-act="listen" title="Nümunəni dinlə"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></button>
      ${v.builtin ? "" : `<button class="mini" data-act="tone" title="${(v.styles || []).length ? "İntonasiya nümunələrini yenidən yaz" : "Sual və nida intonasiyası əlavə et"}"><svg viewBox="0 0 24 24"><path d="M9 9a3 3 0 1 1 4 2.8c-.6.3-1 .9-1 1.6V15M12 19h.01"/></svg></button>`}
      ${v.builtin ? "" : '<button class="mini" data-act="del" title="Səsi sil"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>'}`;
    card.addEventListener("click", (e) => {
      const act = e.target.closest("button")?.dataset.act;
      if (act === "listen") return playSample(v.id);
      if (act === "del") return deleteVoice(v);
      if (act === "tone") return isBusy() ? toast("Səsləndirmə bitəndən sonra yazın.", true) : openVoiceDialog(v);
      if (isBusy()) return;
      settings.voice = v.id; renderVoices(); saveSettings();
    });
    list.appendChild(card);
  }
  const add = el("div", "voice add", `<div class="avatar"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></div><div class="name">Səs əlavə et</div>`);
  add.addEventListener("click", () => openVoiceDialog());
  list.appendChild(add);
}
function playSample(id) {
  const key = "sample:" + id;
  if (playing.id === key && !player.paused) return stopPlayer();
  playUrl(`/api/voice-sample?id=${encodeURIComponent(id)}&t=${encodeURIComponent(TOKEN)}`, key, "sample");
}
async function deleteVoice(v) {
  if (!confirm(`«${v.name}» səsi silinsin?`)) return;
  try {
    await api.post("/api/voices/delete", { id: v.id });
    if (settings.voice === v.id) settings.voice = "goyalma";
    await loadVoices(); saveSettings();
  } catch (e) { toast(e.message, true); }
}

/* voice dialog */
/* Guided recording: the app shows short everyday sentences, the user reads each one, and the takes are joined
   into one reference of at most ~14.5 s (the engine uses only the first 15 s). The transcript is therefore exact. */
/* Ten takes: four plain sentences become the main sample (the cleanest that fit in ~14.5 s), then two of each
   intonation type become that type's own sample, used for questions and exclamations (textplan.sentence_style). */
const REC_GROUPS = {
  main: { name: "Nəqli cümlə", count: 4, hint: "Adi danışığınızla, sakit və aydın oxuyun.", pool: [
    "Bu gün sənə çox maraqlı bir şey göstərmək istəyirəm.",
    "Hər səhər bir fincan çay içib işə başlayıram.",
    "Yeni proqramı yoxladım, nəticə gözlədiyimdən yaxşı çıxdı.",
    "Qışda Bakının küləyi adamı lap üşüdür.",
    "Gəl bunu birlikdə, yavaş-yavaş öyrənək.",
    "Kompüter özü yazır, biz isə sadəcə yoxlayırıq.",
    "Dostum dünən mənə gözəl bir məsləhət verdi.",
    "Bu üsul həm sürətlidir, həm də çox rahatdır.",
    "Axşam evə qayıdanda yolda xeyli tıxac olur.",
    "Şəkildəki rənglər həyatdakından daha parlaq görünür.",
    "Mən bu işi ilk dəfə edəndə çox həyəcanlanmışdım.",
    "Sənin fikrin mənim üçün həmişə önəmlidir.",
  ] },
  yn: { name: "Bəli/xeyr sualı", count: 2, hint: "Həqiqətən soruşurmuş kimi oxuyun: səs sonda, «-mı, -mi» hissəciyində qalxır.", pool: [
    "Bu proqramı artıq özün yoxlamısanmı?",
    "Sabah axşam bizə gələ biləcəksənmi?",
    "Bu səs sənə tanış gəlirmi?",
    "Bütün bunları özün hazırlamısanmı?",
    "Yeni versiyanı artıq yükləmisənmi?",
    "Bu fikir sənə də maraqlı gəlirmi?",
  ] },
  wh: { name: "Xüsusi sual", count: 2, hint: "Sual sözünü vurğulayıb təbii soruşun: səs sonda enir.", pool: [
    "Bəs bu proqram necə işləyir?",
    "Niyə hamı bu barədə danışır?",
    "Sən bunu harada öyrənmisən?",
    "Bu nəticə nə qədər vaxt apardı?",
    "Hansı variant sənə daha çox xoş gəlir?",
    "Bu fikir sənin ağlına nə vaxt gəldi?",
  ] },
  ex: { name: "Nida", count: 2, hint: "Təəccüb və ya sevinclə, canlı oxuyun.", pool: [
    "Bu, həqiqətən möhtəşəm bir nəticədir!",
    "Vay, buna heç inana bilmirəm!",
    "Bu dəfə hər şey əla alındı!",
    "Nə gözəl iş görmüsən, afərin!",
    "Gəl, indi bunu özün də sına!",
    "Bu qədər sürətli olacağını heç gözləmirdim!",
  ] },
};
const REC_MAX_TOTAL = 14.5, REC_MAX_TAKE = 15, REC_GAP = 0.3, REC_STYLE_MIN = 2.5;
const rec = { list: [], pool: {}, clips: [], idx: 0, live: null, audio: null };
const groupName = (g) => REC_GROUPS[g].name;
let vMode = "rec";

const fmtSec = (s) => s.toFixed(1).replace(".", ",") + " s";
function vError(m, warn) {
  const box = $("vError");
  box.textContent = m || ""; box.classList.toggle("hidden", !m); box.classList.toggle("warn", !!warn); box.classList.toggle("error", !warn);
}
function setVMode(mode) {
  if (rec.live) stopTake(true);
  if (mode !== "rec") closeMic();
  vMode = mode;
  for (const b of document.querySelectorAll("[data-vmode]")) b.classList.toggle("on", b.dataset.vmode === mode);
  $("vRecPane").classList.toggle("hidden", mode !== "rec");
  $("vFilePane").classList.toggle("hidden", mode !== "file");
  vError("");
  updateSaveButton();
}
for (const b of document.querySelectorAll("[data-vmode]")) b.addEventListener("click", () => setVMode(b.dataset.vmode));

const INTRO_NEW = "Sakit otaqda 10 qısa cümlə oxuyun: 4 nəqli cümlə, sonra suallar və nidalar. Mətni yazmaq lazım deyil. " +
  "Sual və nida nümunələri sayəsində belə cümlələr sizin intonasiyanızla səslənir.";
/* With `target` (an existing custom voice) only the question and exclamation takes are recorded and added to it. */
function openVoiceDialog(target) {
  rec.target = target && target.id ? target : null;
  $("vName").value = ""; $("vText").value = ""; $("vFile").value = ""; $("vConsent").checked = false;
  $("vPreview").classList.add("hidden");
  $("vTitle").textContent = rec.target ? `İntonasiya nümunələri: ${rec.target.name}` : "Yeni səs əlavə et";
  $("vSeg").classList.toggle("hidden", !!rec.target);
  $("vNameField").classList.toggle("hidden", !!rec.target);
  $("rIntro").textContent = rec.target
    ? "6 qısa cümlə oxuyun: 2 bəli/xeyr sualı, 2 xüsusi sual və 2 nida. Səsi əlavə etdiyiniz otaqda və eyni mikrofonla yazın, onda tembr eyni qalır."
    : INTRO_NEW;
  rec.list = []; rec.pool = {};
  for (const [g, def] of Object.entries(REC_GROUPS)) {
    if (rec.target && g === "main") continue;
    const shuffled = def.pool.slice().sort(() => Math.random() - 0.5);
    rec.list.push(...shuffled.slice(0, def.count).map((text) => ({ text, group: g })));
    rec.pool[g] = shuffled.slice(def.count);
  }
  rec.clips = []; rec.idx = 0;
  setVMode("rec");
  renderRec();
  $("rMicResult").textContent = ""; $("rMicResult").className = "mic-result";
  refreshMics();
  $("voiceDialog").showModal();
  // open the microphone now: it is warm and the room sound is known before the first take
  ensureMic().catch((e) => vError(e.message));
}
$("voiceDialog").addEventListener("close", () => { if (rec.live) stopTake(true); stopClip(); closeMic(); });

const mainDone = () => rec.list.every((it, i) => it.group !== "main" || rec.clips[i]?.ok);
const firstOpen = () => { const i = rec.list.findIndex((_, k) => !rec.clips[k]?.ok); return i < 0 ? rec.list.length - 1 : i; };
function renderRec() {
  const clip = rec.clips[rec.idx], live = !!rec.live, item = rec.list[rec.idx], open = firstOpen();
  $("rSteps").innerHTML = "";
  rec.list.forEach((it, i) => {
    if (i && it.group !== rec.list[i - 1].group) $("rSteps").appendChild(el("span", "rec-sep"));
    const c = rec.clips[i];
    const dot = el("button", "rec-step" + (i === rec.idx ? " current" : "") + (c?.ok ? " done" : c ? " bad" : ""),
      c?.ok ? "✓" : String(i + 1));
    dot.type = "button"; dot.title = groupName(it.group);
    dot.disabled = live || i > open;
    dot.addEventListener("click", () => { stopClip(); rec.idx = i; vError(""); renderRec(); });
    $("rSteps").appendChild(dot);
  });
  const inGroup = rec.list.filter((it) => it.group === item.group);
  const pos = rec.list.slice(0, rec.idx + 1).filter((it) => it.group === item.group).length;
  $("rLabel").textContent = `${groupName(item.group)} · ${pos} / ${inGroup.length}  —  ümumi ${rec.idx + 1} / ${rec.list.length}`;
  $("rGroupHint").textContent = REC_GROUPS[item.group].hint;
  $("rSentence").textContent = item.text;
  $("rSwap").disabled = live || !(rec.pool[item.group] || []).length;
  $("rBtn").classList.toggle("on", live);
  $("rBtn").setAttribute("aria-label", live ? "Dayandır" : "Yazmağa başla");
  $("rPlay").disabled = live || !clip;
  $("rRedo").disabled = live || !clip;
  const last = rec.idx === rec.list.length - 1;
  $("rNext").classList.toggle("hidden", last);
  $("rNext").disabled = live || !clip?.ok;
  const next = rec.list[rec.idx + 1];
  $("rNext").textContent = next && next.group !== item.group ? `Növbəti: ${groupName(next.group).toLowerCase()}` : "Növbəti cümlə";
  if (!live) {
    $("rTime").textContent = clip ? fmtSec(clip.seconds) : "0,0 s";
    $("rMeter").style.width = "0%";
    let hint = "Düyməni basın, cümləni oxuyun, sonra yenə basın.";
    if (clip && !clip.ok) hint = "Bu yazını yenidən yazın.";
    else if (clip && last) hint = "Hazırdır. Aşağıdan «Əlavə et» düyməsini basın.";
    else if (clip && next.group !== item.group && item.group === "main")
      hint = "Əsas nümunə hazırdır. İndi sual və nida cümlələri: onlar sualların düzgün intonasiyası üçündür.";
    else if (clip) hint = "Yaxşıdır. Növbəti cümləyə keçin.";
    $("rHint").textContent = hint;
    $("rHint").className = "rec-hint" + (clip ? (clip.ok ? " ok" : " bad") : "");
    if (clip) vError(clip.problem || clip.note || "", !clip.problem);
  }
  updateSaveButton();
}
function updateSaveButton() {
  const save = $("vSave");
  if (vMode !== "rec") { save.disabled = false; save.textContent = "Əlavə et"; return; }
  const all = rec.list.length && rec.list.every((_, i) => rec.clips[i]?.ok);
  if (rec.target) {
    save.disabled = !!rec.live || !Object.keys(REC_GROUPS).some((g) => g !== "main" && (referenceOf(g)?.seconds || 0) >= REC_STYLE_MIN);
    save.textContent = "Əlavə et"; return;
  }
  save.disabled = !mainDone() || !!rec.live;
  save.textContent = mainDone() && !all ? "İntonasiyasız əlavə et" : "Əlavə et";
}

$("rSwap").addEventListener("click", () => {
  const item = rec.list[rec.idx], pool = rec.pool[item.group];
  if (!pool?.length) return;
  pool.push(item.text);
  rec.list[rec.idx] = { text: pool.shift(), group: item.group };
  rec.clips[rec.idx] = undefined;
  vError(""); renderRec();
});
$("rBtn").addEventListener("click", () => (rec.live ? stopTake(false) : startTake()));
$("rRedo").addEventListener("click", () => { stopClip(); rec.clips[rec.idx] = undefined; vError(""); renderRec(); startTake(); });
$("rNext").addEventListener("click", () => { stopClip(); rec.idx = Math.min(rec.idx + 1, rec.list.length - 1); vError(""); renderRec(); });
$("rPlay").addEventListener("click", () => {
  const clip = rec.clips[rec.idx];
  if (!clip) return;
  if (rec.audio) return stopClip();
  if (!player.paused) player.pause();
  rec.audio = new Audio(URL.createObjectURL(wavBlob([clip.samples], clip.sr, 0)));
  rec.audio.onended = stopClip;
  rec.audio.play().catch(stopClip);
  $("rPlay").textContent = "Dayandır";
});
function stopClip() {
  if (rec.audio) { rec.audio.pause(); URL.revokeObjectURL(rec.audio.src); rec.audio = null; }
  $("rPlay").textContent = "Dinlə";
}

/* Microphone: the chosen input (remembered), raw signal without the browser's gain control, which would pump
   the level inside a sentence. Takes are levelled in the app instead (levelTake). */
const MIC_KEY = "goyalma-tts.mic";
const TARGET_DB = -20, MAX_GAIN_DB = 45, MIN_SNR_DB = 15;   // capture is 32-bit float, so a big gain loses nothing
function micError(e) {
  const denied = e && (e.name === "NotAllowedError" || e.name === "SecurityError");
  return denied ? (PLATFORM === "mac"
    ? "Mikrofona icazə verilməyib. Sistem Ayarları → Məxfilik və Təhlükəsizlik → Mikrofon bölməsində GöyAlma TTS-i aktiv edin, sonra proqramı yenidən açın."
    : "Mikrofona icazə verilməyib. Windows Ayarları → Məxfilik → Mikrofon bölməsində masaüstü proqramlarına icazə verin və pəncərənin yuxarısındakı icazə sualına «İcazə ver» deyin.")
    : "Mikrofon tapılmadı. Mikrofonun qoşulu olduğunu yoxlayın.";
}
async function openMic() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("Bu pəncərədə mikrofon dəstəklənmir. «Fayl yüklə» rejimindən istifadə edin.");
  const base = { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false };
  const id = localStorage.getItem(MIC_KEY);
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: id ? { ...base, deviceId: { exact: id } } : base });
  } catch (e) {
    if (id && e && e.name === "OverconstrainedError") {      // the remembered microphone is gone
      localStorage.removeItem(MIC_KEY);
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: base }); } catch (e2) { throw new Error(micError(e2)); }
    } else throw new Error(micError(e));
  }
  refreshMics(stream);
  return stream;
}
async function refreshMics(stream) {
  if (!navigator.mediaDevices?.enumerateDevices) return;
  const sel = $("rMic");
  const devs = (await navigator.mediaDevices.enumerateDevices().catch(() => [])).filter((d) => d.kind === "audioinput");
  const current = stream?.getAudioTracks()[0]?.getSettings?.().deviceId || localStorage.getItem(MIC_KEY) || "";
  sel.innerHTML = "";
  const labelled = devs.filter((d) => d.label);
  if (!labelled.length) {
    sel.appendChild(el("option", "", "Sistemin mikrofonu")); sel.disabled = true; return;
  }
  for (const d of labelled) {
    const o = el("option", "", esc(d.label.replace(/\s*\([0-9a-f]{4}:[0-9a-f]{4}\)$/i, "")));
    o.value = d.deviceId;
    if (d.deviceId === current) o.selected = true;
    sel.appendChild(o);
  }
  sel.disabled = !!rec.live;
}
$("rMic").addEventListener("change", () => {
  localStorage.setItem(MIC_KEY, $("rMic").value);
  closeMic();
  $("rMicResult").textContent = ""; $("rMicResult").className = "mic-result";
});

/* The microphone is opened once (first take or check) and stays open until the dialog closes or another
   microphone is picked. Re-opening it for every take made each take start differently: the Mac input warms
   up for a moment after it opens, so the first syllable came out weak or cut. While no take is running, the
   last second is kept as room sound: the noise level is measured there (before the user speaks), not from
   the gaps inside the take, and each take starts 0.3 s before the click so no syllable is lost. */
const mic = { stream: null, ctx: null, src: null, node: null, want: null, sink: null, ring: [], ringLen: 0 };
const PRE_ROLL = 0.3, ROOM_SECONDS = 1.0;
function closeMic() {
  if (!mic.stream) return;
  try { mic.src.disconnect(); mic.node.disconnect(); } catch (_) {}
  mic.stream.getTracks().forEach((t) => t.stop());
  mic.ctx.close().catch(() => {});
  Object.assign(mic, { stream: null, ctx: null, src: null, node: null, sink: null, ring: [], ringLen: 0 });
}
async function ensureMic() {
  const want = localStorage.getItem(MIC_KEY) || "";
  const track = mic.stream?.getAudioTracks()[0];
  if (track && track.readyState === "live" && mic.want === want && mic.ctx.state !== "closed") {
    await mic.ctx.resume().catch(() => {});
    return mic;
  }
  closeMic();
  const stream = await openMic();
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  await ctx.resume().catch(() => {});
  const src = ctx.createMediaStreamSource(stream);
  const node = ctx.createScriptProcessor(2048, 1, 1);
  node.onaudioprocess = (ev) => {
    const d = new Float32Array(ev.inputBuffer.getChannelData(0));
    if (mic.sink) return mic.sink(d);
    mic.ring.push(d); mic.ringLen += d.length;                       // room sound between takes
    while (mic.ring.length > 1 && mic.ringLen - mic.ring[0].length >= ctx.sampleRate * ROOM_SECONDS) mic.ringLen -= mic.ring.shift().length;
  };
  src.connect(node); node.connect(ctx.destination);
  Object.assign(mic, { stream, ctx, src, node, want, sink: null, ring: [], ringLen: 0, opened: performance.now() });
  return mic;
}
/* The browser must not process the voice (echo cancelling, noise suppression and gain control change the
   level inside a sentence); a WebView may switch them on by itself, so it is checked before every take. */
async function rawSettings(track) {
  const s = track.getSettings ? track.getSettings() : {};
  if (s.echoCancellation || s.noiseSuppression || s.autoGainControl)
    await track.applyConstraints({ echoCancellation: false, noiseSuppression: false, autoGainControl: false }).catch(() => {});
  return track.getSettings ? track.getSettings() : {};
}
const joinChunks = (list) => {
  let n = 0;
  for (const c of list) n += c.length;
  const all = new Float32Array(n);
  n = 0;
  for (const c of list) { all.set(c, n); n += c.length; }
  return all;
};
/* One take from the open microphone, drawn on the level meter. finish() → {samples, room, sr, settings}. */
async function capture(onTick) {
  const m = await ensureMic();
  const track = m.stream.getAudioTracks()[0];
  const settings = await rawSettings(track);
  const sr = m.ctx.sampleRate;
  const room = joinChunks(m.ring);
  const warmMs = Math.round(performance.now() - m.opened);
  const pre = room.slice(Math.max(0, room.length - Math.round(sr * PRE_ROLL)));
  const live = { chunks: [pre], t0: performance.now(), timer: 0 };
  m.sink = (d) => {
    live.chunks.push(d);
    let sum = 0, peak = 0;
    for (let i = 0; i < d.length; i++) { sum += d[i] * d[i]; peak = Math.max(peak, Math.abs(d[i])); }
    const db = 10 * Math.log10(sum / d.length + 1e-12);
    $("rMeter").style.width = Math.max(0, Math.min(100, (db + 60) * 100 / 54)).toFixed(0) + "%";
    $("rMeter").classList.toggle("hot", peak > 0.98);
  };
  live.timer = setInterval(() => onTick((performance.now() - live.t0) / 1000), 100);
  live.finish = () => {
    clearInterval(live.timer);
    m.sink = null; m.ring = []; m.ringLen = 0;
    $("rMeter").style.width = "0%"; $("rMeter").classList.remove("hot");
    return { samples: joinChunks(live.chunks), room: room.length >= sr * 0.3 ? room : null, sr, settings, warmMs,
             label: track.label || "" };
  };
  return live;
}
const roomDb = (room, sr) => {
  if (!room) return null;
  const hop = Math.round(sr * 0.02), f = [];
  for (let i = 0; i + hop <= room.length; i += hop) {
    let s = 0;
    for (let j = i; j < i + hop; j++) s += room[j] * room[j];
    f.push(10 * Math.log10(s / hop + 1e-12));
  }
  f.sort((a, b) => a - b);
  return f.length ? f[Math.floor(f.length * 0.5)] : null;
};
/* What each take looked like, in the app log (no audio): lets a recording problem be traced afterwards. */
function logTake(kind, cap, clip, extra) {
  api.post("/api/diag", Object.assign({
    kind, platform: PLATFORM, sr: cap.sr, mic: cap.label, warm_ms: cap.warmMs, settings: cap.settings,
    room_db: cap.room ? +roomDb(cap.room, cap.sr).toFixed(1) : null,
  }, clip ? { ok: clip.ok, problem: clip.problem, note: clip.note, snr: +clip.snr.toFixed(1), level_db: +(clip.rawLevel ?? -100).toFixed(1),
              floor_db: +(clip.floor ?? -100).toFixed(1), seconds: +clip.seconds.toFixed(2), group: clip.group } : {}, extra || {})).catch(() => {});
}

async function startTake() {
  stopClip(); vError("");
  if (!player.paused) player.pause();
  let live;
  try {
    live = await capture((s) => { $("rTime").textContent = fmtSec(s); if (s >= REC_MAX_TAKE) stopTake(false); });
  } catch (e) { return vError(e.message); }
  rec.live = live;
  $("rHint").className = "rec-hint live"; $("rHint").textContent = "Yazılır… Cümləni oxuyun, bitəndə düyməni basın.";
  $("rMic").disabled = true; $("rMicTest").disabled = true;
  renderRec();
}
function stopTake(discard) {
  const live = rec.live;
  if (!live) return;
  rec.live = null;
  const cap = live.finish();
  $("rMic").disabled = false; $("rMicTest").disabled = false;
  if (discard) return;
  const clip = analyseTake(cap.samples, cap.sr, rec.list[rec.idx].text, roomDb(cap.room, cap.sr));
  clip.group = rec.list[rec.idx].group;
  rec.clips[rec.idx] = clip;
  logTake("take", cap, clip, { index: rec.idx + 1 });
  renderRec();
}

/* Microphone check: one second of silence (room noise), then a few words (speech level). */
$("rMicTest").addEventListener("click", async () => {
  if (rec.live) return;
  stopClip(); vError("");
  const out = $("rMicResult");
  let live;
  try {
    live = await capture((s) => {
      out.textContent = s < 1.2 ? "Susun… otağın səsi ölçülür" : "İndi adi səslə deyin: «Salam, bu mənim səsimdir»";
      if (s >= 4.5) finish();
    });
  } catch (e) { out.className = "mic-result bad"; out.textContent = e.message; return; }
  $("rMicTest").disabled = true; $("rBtn").disabled = true; $("rMic").disabled = true;
  out.className = "mic-result live";
  let done = false;
  function finish() {
    if (done) return;
    done = true;
    const cap = live.finish();
    $("rMicTest").disabled = false; $("rBtn").disabled = false; $("rMic").disabled = false;
    const m = measure(cap.samples, cap.sr, Math.round(cap.sr * (1.2 + PRE_ROLL)));
    const fix = PLATFORM === "mac" ? "Sistem Ayarları → Səs → Giriş bölməsində səviyyəni 70–80%-ə qaldırın"
      : "Windows Ayarları → Səs → Giriş → Mikrofonun xüsusiyyətləri bölməsində səviyyəni 70–80%-ə qaldırın";
    let cls = "ok", msg;
    if (m.speech < m.noise + 8) { cls = "bad"; msg = "Danışıq eşidilmədi. Siyahıdan düzgün mikrofonu seçin və yenidən yoxlayın."; }
    else if (m.peak >= 0.99) { cls = "bad"; msg = "Səs kəsilir, çox gurdur. Mikrofondan bir az uzaqlaşın və ya giriş səviyyəsini azaldın."; }
    else if (m.speech - m.noise < MIN_SNR_DB) { cls = "bad"; msg = `Səs fondan zor seçilir (fərq ${Math.round(m.speech - m.noise)} dB). Mikrofona yaxınlaşın, otağı sakitləşdirin.`; }
    else if (m.speech < -45) { cls = "warn"; msg = `Mikrofon çox zəif yazır. ${fix} və ya mikrofona 20–30 sm yaxınlaşın.`; }
    else if (m.speech - m.noise < 25) { cls = "warn"; msg = "Yararlıdır, amma otaqda səs-küy var. Daha sakit yerdə nəticə daha təmiz olar."; }
    else msg = "Mikrofon yaxşıdır. Eyni məsafədə qalıb cümlələri oxuyun.";
    out.className = "mic-result " + cls;
    out.textContent = `${msg}  (danışıq ${Math.round(m.speech)} dB, fon ${Math.round(m.noise)} dB)`;
    logTake("check", cap, null, { speech_db: +m.speech.toFixed(1), noise_db: +m.noise.toFixed(1), verdict: cls });
  }
});

/* Level of speech and of the room: median of loud frames after `skip` samples, and the quiet 10 % overall. */
function measure(x, sr, skip) {
  const hop = Math.round(sr * 0.02), frames = [];
  let peak = 0;
  for (let i = 0; i + hop <= x.length; i += hop) {
    let s = 0;
    for (let j = i; j < i + hop; j++) { s += x[j] * x[j]; if (Math.abs(x[j]) > peak) peak = Math.abs(x[j]); }
    frames.push({ i, db: 10 * Math.log10(s / hop + 1e-12) });
  }
  const all = frames.map((f) => f.db).sort((a, b) => a - b);
  const noise = all.length ? all[Math.floor(all.length * 0.1)] : -100;
  const late = frames.filter((f) => f.i >= (skip || 0)).map((f) => f.db).sort((a, b) => b - a);
  const loud = late.slice(0, Math.max(1, Math.floor(late.length * 0.3)));
  return { noise, speech: loud.length ? loud[Math.floor(loud.length / 2)] : -100, peak };
}

/* Bring a take to TARGET_DB and lift short dips (head turned away, a fading word ending) by at most 6 dB;
   loud parts are never turned down, so the emphasis of questions and exclamations stays. */
function levelTake(y, frames, hop, gate, level) {
  const gain = Math.min(MAX_GAIN_DB, TARGET_DB - level);
  const env = new Float32Array(frames.length);
  for (let k = 0; k < frames.length; k++) {
    let s = 0, n = 0;
    for (let j = Math.max(0, k - 7); j <= Math.min(frames.length - 1, k + 7); j++) if (frames[j] > gate) { s += frames[j]; n++; }
    env[k] = n ? s / n : level;
  }
  const lift = new Float32Array(frames.length);
  for (let k = 0; k < frames.length; k++) lift[k] = Math.max(0, Math.min(6, level - 3 - env[k]));
  const smooth = new Float32Array(frames.length);
  for (let k = 0; k < frames.length; k++) {
    let s = 0, n = 0;
    for (let j = Math.max(0, k - 5); j <= Math.min(frames.length - 1, k + 5); j++) { s += lift[j]; n++; }
    smooth[k] = s / n;
  }
  const out = new Float32Array(y.length);
  let peak = 0;
  for (let i = 0; i < y.length; i++) {
    const f = Math.min(frames.length - 1, Math.floor(i / hop));
    const g = Math.pow(10, (gain + smooth[f]) / 20);
    out[i] = y[i] * g;
    if (Math.abs(out[i]) > peak) peak = Math.abs(out[i]);
  }
  if (peak > 0.95) for (let i = 0; i < out.length; i++) out[i] *= 0.95 / peak;
  return { samples: out, gain };
}

/* Trim the silence around one take, judge it by how clearly the voice stands out from the room (not by its raw
   loudness: quiet but clean takes are fine), then level it so every take sounds alike. */
function analyseTake(x, sr, text, room) {
  const hop = Math.round(sr * 0.02), frames = [];
  for (let i = 0; i + hop <= x.length; i += hop) {
    let s = 0;
    for (let j = i; j < i + hop; j++) s += x[j] * x[j];
    frames.push(10 * Math.log10(s / hop + 1e-12));
  }
  const clip = { samples: new Float32Array(0), sr, text, seconds: 0, ok: false, problem: "", note: "", snr: 0 };
  if (frames.length < 10) { clip.problem = "Yazı çox qısadır. Düyməni basıb cümləni tam oxuyun."; return clip; }
  const sorted = frames.slice().sort((a, b) => a - b);
  // room sound measured before the click when there is one; the take's own gaps are a fallback (a take with
  // little silence would make the speech itself look like noise)
  const own = sorted[Math.floor(sorted.length * 0.1)], top = sorted[sorted.length - 1];
  const floor = room != null ? Math.min(own, room) : own;
  const gate = Math.max(floor + 10, top - 38);
  let a = frames.findIndex((f) => f > gate), b = frames.length - 1;
  while (b > a && frames[b] <= gate) b--;
  const fa = Math.max(0, a - 6), fb = Math.min(frames.length, b + 11);          // 0.12 s before, 0.2 s after
  const y = x.slice(fa * hop, Math.min(x.length, fb * hop));
  let peak = 0;
  for (let i = 0; i < y.length; i++) peak = Math.max(peak, Math.abs(y[i]));
  const speech = frames.slice(a, b + 1).filter((f) => f > gate).sort((p, q) => p - q);
  const level = speech.length ? speech[Math.floor(speech.length / 2)] : -100;
  const snr = level - floor;
  const voiced = (b - a + 1) * hop / sr;
  const rate = text.replace(/\s/g, "").length / Math.max(voiced, 0.1);
  const fix = PLATFORM === "mac" ? "Sistem Ayarları → Səs → Giriş bölməsində səviyyəni qaldırın" : "Windows səs ayarlarında mikrofonun səviyyəsini qaldırın";
  clip.snr = snr; clip.rawLevel = level; clip.floor = floor;
  if (a < 0 || top - floor < 12 || voiced < 1.0) clip.problem = floor > -60
    ? "Danışıq fondakı səs-küydən seçilmir. Mikrofona yaxınlaşın və ya daha sakit yerdə oxuyun."
    : "Səs eşidilmədi. Siyahıdan düzgün mikrofonu seçin və cümləni yenidən oxuyun.";
  else if (peak >= 0.99) clip.problem = "Səs çox ucadır, kəsilir. Mikrofondan bir az uzaqlaşın və ya daha sakit danışın.";
  else if (snr < MIN_SNR_DB) clip.problem = "Səs fondan zor seçilir. Mikrofona yaxınlaşın və ya daha sakit yerdə oxuyun.";
  else if (TARGET_DB - level > MAX_GAIN_DB) clip.problem = `Mikrofon həddindən artıq zəif yazır. ${fix} və ya mikrofona yaxınlaşın.`;
  else if (rate > 24) clip.problem = "Cümlə tam oxunmayıb kimi görünür. Cümləni əvvəldən axıra qədər oxuyun.";
  else if (rate < 6) clip.problem = "Yazıda uzun fasilə və ya artıq danışıq var. Yalnız ekrandakı cümləni oxuyun.";
  else if (snr < 25) clip.note = "Arxa fonda səs-küy eşidilir. Mümkünsə daha sakit yerdə yazın, nəticə daha təmiz olar.";
  else if (TARGET_DB - level > 18) clip.note = `Səs zəif yazılıb, proqram onu avtomatik gücləndirdi. Daha təmiz nəticə üçün: ${fix}.`;
  clip.ok = !clip.problem;
  if (clip.ok) {
    const lv = levelTake(y, frames.slice(fa, fb), hop, gate, level);
    clip.samples = lv.samples;
  } else clip.samples = y;
  clip.seconds = clip.samples.length / sr;
  return clip;
}

/* 16-bit mono WAV of the given takes, joined with `gap` seconds of silence. */
function wavBlob(parts, sr, gap) {
  const pad = Math.round(sr * gap);
  const total = parts.reduce((n, p) => n + p.length, 0) + pad * Math.max(0, parts.length - 1);
  const buf = new ArrayBuffer(44 + total * 2), v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, "RIFF"); v.setUint32(4, 36 + total * 2, true); str(8, "WAVE"); str(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true);
  v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, "data"); v.setUint32(40, total * 2, true);
  let o = 44;
  parts.forEach((p, k) => {
    if (k) o += pad * 2;
    for (let i = 0; i < p.length; i++, o += 2) v.setInt16(o, Math.max(-1, Math.min(1, p[i])) * 32767, true);
  });
  return new Blob([buf], { type: "audio/wav" });
}
/* One reference from takes of a group: the cleanest takes that fit in REC_MAX_TOTAL seconds, kept in reading
   order, with their exact text. */
function referenceOf(group) {
  const takes = rec.list.map((it, i) => ({ it, c: rec.clips[i], i })).filter((t) => t.it.group === group && t.c?.ok);
  const score = (c) => (c.note ? 10 : 0) - c.snr / 5;           // clean takes first
  const use = [];
  let seconds = 0;
  for (const t of takes.slice().sort((a, b) => score(a.c) - score(b.c))) {
    const next = seconds + (use.length ? REC_GAP : 0) + t.c.seconds;
    if (use.length && next > REC_MAX_TOTAL) continue;
    use.push(t); seconds = next;
  }
  if (!use.length) return null;
  use.sort((a, b) => a.i - b.i);
  return { blob: wavBlob(use.map((t) => t.c.samples), use[0].c.sr, REC_GAP), text: use.map((t) => t.c.text).join(" "), seconds };
}

async function uploadStyles(vid) {
  let styled = 0;
  for (const g of Object.keys(REC_GROUPS).filter((g) => g !== "main")) {
    const ref = referenceOf(g);
    if (!ref || ref.seconds < REC_STYLE_MIN) continue;
    try {
      await api.post("/api/voices/style", ref.blob, { "Content-Type": "application/octet-stream",
        "X-Voice-Id": vid, "X-Voice-Style": g, "X-Voice-Text": encodeURIComponent(ref.text) });
      styled++;
    } catch (ex) { toast(`${groupName(g)} nümunəsi saxlanmadı: ${ex.message}`, true); }
  }
  return styled;
}

$("vFile").addEventListener("change", () => {
  const f = $("vFile").files[0];
  if (!f) return;
  $("vPreview").src = URL.createObjectURL(f);
  $("vPreview").classList.remove("hidden");
  if (!$("vName").value) $("vName").value = f.name.replace(/\.[^.]+$/, "").slice(0, 60);
});
$("vSave").addEventListener("click", async (e) => {
  e.preventDefault();
  const err = (m) => vError(m);
  let body, filename, text;
  if (vMode === "rec" && rec.target) {
    if (rec.live) return err("Əvvəlcə yazını dayandırın.");
    if (!$("vConsent").checked) return err("Davam etmək üçün razılıq qutusunu işarələyin.");
    $("vSave").disabled = true;
    try {
      const styled = await uploadStyles(rec.target.id);
      if (!styled) return err("Heç bir intonasiya nümunəsi saxlanmadı.");
      await loadVoices();
      $("voiceDialog").close();
      toast(`«${rec.target.name}» səsinə ${styled} intonasiya nümunəsi əlavə olundu.`);
    } catch (ex) { err(ex.message); } finally { updateSaveButton(); }
    return;
  }
  if (vMode === "rec") {
    if (rec.live) return err("Əvvəlcə yazını dayandırın.");
    if (!mainDone()) return err("Əvvəlcə dörd nəqli cümlənin hamısını oxuyun.");
    const voice = referenceOf("main");
    body = voice.blob; filename = "recorded.wav"; text = voice.text;
    if (!$("vName").value.trim()) $("vName").value = "Mənim səsim";
  } else {
    const f = $("vFile").files[0];
    if (!f) return err("Səs faylını seçin.");
    if ($("vText").value.trim().split(/\s+/).length < 3) return err("Nümunədə deyilən sözləri tam yazın.");
    if (f.size > 40 * 2 ** 20) return err("Fayl çox böyükdür (maksimum 40 MB). 5–15 saniyəlik nümunə kifayətdir.");
    body = f; filename = f.name; text = $("vText").value.trim();
  }
  if (!$("vConsent").checked) return err("Davam etmək üçün razılıq qutusunu işarələyin.");
  $("vSave").disabled = true;
  try {
    const res = await api.post("/api/voices/upload", body, {
      "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(filename),
      "X-Voice-Name": encodeURIComponent($("vName").value.trim()), "X-Voice-Text": encodeURIComponent(text),
    });
    const styled = vMode === "rec" ? await uploadStyles(res.id) : 0;
    settings.voice = res.id;
    await loadVoices(); saveSettings();
    $("voiceDialog").close();
    toast(styled ? `Səs ${styled} intonasiya nümunəsi ilə əlavə olundu. İlk səsləndirmədə nümunələr yoxlanılacaq.`
      : "Səs əlavə olundu. İlk səsləndirmədə nümunə yoxlanılacaq.");
  } catch (ex) { err(ex.message); } finally { updateSaveButton(); }
});

/* history */
const PLAY_SVG = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>';
const PAUSE_SVG = '<svg viewBox="0 0 24 24"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
async function loadHistory() {
  const rev = state ? state.history_rev : null;
  items = (await api.get("/api/history")).items;
  historyRev = rev ?? "";
  if (playing.id && !items.some((i) => i.id === playing.id)) stopPlayer();   // its files are gone
  renderHistory();
}
// A card whose files were removed outside the window (Finder, Explorer): say so and resync the list.
async function itemGone(ex, it) {
  if (playing.id === it.id) stopPlayer();
  toast(ex.message || "Bu səs artıq kompüterdə yoxdur. Siyahı yeniləndi.", true);
  await loadHistory().catch(() => {});
}
function renderHistory(freshId) {
  const list = $("historyList");
  $("historyCount").textContent = items.length ? `${items.length}` : "";
  if (!items.length) {
    list.innerHTML = `<div class="empty"><img src="logo.svg" alt=""><div>Hələ səs yaradılmayıb.</div>
      <div class="small">Mətni yazın və <b>Səsləndir</b> düyməsini sıxın (${MOD} + Enter).</div></div>`;
    return;
  }
  list.innerHTML = "";
  for (const it of items) {
    const card = el("div", "item" + (playing.id === it.id ? " playing" : "") + (it.id === freshId ? " fresh" : ""));
    card.dataset.id = it.id;
    const isPlaying = playing.id === it.id && !player.paused;
    card.innerHTML = `
      <div class="item-top">
        <button class="play" data-act="play" data-state="${isPlaying}" title="Dinlə">${isPlaying ? PAUSE_SVG : PLAY_SVG}</button>
        <div class="item-meta">
          <div class="item-title">${esc(fmtDate(it.date))} <span class="dur">${fmtTime(it.seconds)}</span></div>
          <div class="item-sub">${esc(it.voice || "")}${it.suspect && it.suspect.length ? ` · <span class="warn-tag">yoxlayın: hissə ${it.suspect.join(", ")}</span>` : ""}</div>
        </div>
      </div>
      <div class="item-text">${esc(it.preview)}</div>
      <div class="seek" data-act="seek"><div class="fill"></div></div>
      <div class="item-actions">
        <button class="btn" data-act="raw" title="Emaldan əvvəlki xam səs (müqayisə üçün)">Xam səs</button>
        <button class="btn" data-act="reveal">${PLATFORM === "mac" ? "Finder-də göstər" : "Qovluqda göstər"}</button>
        <button class="btn" data-act="save" title="${it.mp3 ? "MP3 faylını yüklə" : "WAV faylını yüklə"}">Yüklə</button>
        <button class="btn" data-act="reuse">Mətni götür</button>
        <div class="spacer"></div>
        <button class="btn danger" data-act="delete" title="Kompüterdən birdəfəlik sil">Sil</button>
      </div>`;
    if (playing.id === it.id && playing.kind === "raw") card.querySelector('[data-act="raw"]').classList.add("on");
    card.addEventListener("click", (e) => onItemAction(e, it, card));
    list.appendChild(card);
  }
}
async function onItemAction(e, it, card) {
  const target = e.target.closest("[data-act]");
  if (!target) return;
  const act = target.dataset.act;
  try {
    if (act === "play") {
      if (playing.id === it.id && playing.kind === "voice") { if (player.paused) player.play().catch(() => {}); else player.pause(); return; }
      return playUrl(fileUrl(it.id, it.has_voice ? "voice" : "raw"), it.id, "voice");
    }
    if (act === "raw") {
      if (playing.id === it.id && playing.kind === "raw") return stopPlayer();
      return playUrl(fileUrl(it.id, "raw"), it.id, "raw");
    }
    if (act === "seek") {
      if (playing.id !== it.id) await playUrl(fileUrl(it.id, "voice"), it.id, "voice");
      const r = target.getBoundingClientRect();
      const frac = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
      const go = () => { if (isFinite(player.duration)) player.currentTime = frac * player.duration; };
      return isFinite(player.duration) ? go() : player.addEventListener("loadedmetadata", go, { once: true });
    }
    if (act === "reveal") { await api.post("/api/reveal", { item: it.id }); return; }
    if (act === "save") {
      // check first: navigating to a missing file would replace the whole window with an error page
      const url = fileUrl(it.id, it.mp3 ? "mp3" : "voice", true);
      const head = await fetch(url, { method: "HEAD", cache: "no-store" });
      if (!head.ok) throw Object.assign(new Error("Bu səsin faylı artıq kompüterdə yoxdur. Siyahı yeniləndi."), { gone: true });
      const a = document.createElement("a");
      a.href = url; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
      return;
    }
    if (act === "reuse") {
      const { text } = await api.get(`/api/text?item=${encodeURIComponent(it.id)}`);
      if (isBusy()) return;
      $("text").value = text; updateStats(); saveSettings(); toast("Mətn redaktora qaytarıldı.");
      return;
    }
    if (act === "delete") {
      if (!confirm("Bu səs kompüterdən birdəfəlik silinsin? Geri qaytarmaq olmayacaq.")) return;
      if (playing.id === it.id) stopPlayer();
      await api.post("/api/delete", { item: it.id });
      card.style.opacity = ".3";
      await loadHistory();
    }
  } catch (ex) {
    if (ex.gone) return itemGone(ex, it);
    toast(ex.message, true);
  }
}

/* player */
function playUrl(url, id, kind) {
  player.src = url; playing = { id, kind };
  syncPlaying();
  return player.play().catch(() => {});
}
// Play state shown on the cards, updated in place: rebuilding the list while the user presses a
// button swaps the button under the pointer and the click is lost.
function syncPlaying() {
  for (const card of document.querySelectorAll("#historyList .item")) {
    const on = card.dataset.id === playing.id;
    card.classList.toggle("playing", on);
    const btn = card.querySelector('[data-act="play"]');
    const live = on && !player.paused;
    if (btn && btn.dataset.state !== String(live)) {
      btn.dataset.state = String(live);
      btn.innerHTML = live ? PAUSE_SVG : PLAY_SVG;
    }
    const raw = card.querySelector('[data-act="raw"]');
    if (raw) raw.classList.toggle("on", on && playing.kind === "raw");
    if (!on) { const f = card.querySelector(".seek .fill"); if (f) f.style.width = "0%"; }
  }
}
function stopPlayer() { playing = { id: null, kind: null }; player.pause(); player.removeAttribute("src"); player.load(); syncPlaying(); }
player.addEventListener("timeupdate", () => {
  if (!playing.id) return;
  const card = document.querySelector(`.item[data-id="${CSS.escape(playing.id)}"] .seek .fill`);
  if (card && isFinite(player.duration)) card.style.width = `${(player.currentTime / player.duration) * 100}%`;
});
player.addEventListener("ended", () => { playing = { id: null, kind: null }; syncPlaying(); });
player.addEventListener("pause", () => syncPlaying());
player.addEventListener("play", () => syncPlaying());
player.addEventListener("error", () => {
  // the file could not be loaded (removed outside the window): resync instead of a silent dead button
  if (!playing.id || !player.getAttribute("src")) return;
  const it = items.find((i) => i.id === playing.id) || { id: playing.id };
  itemGone(new Error("Bu səsin faylı artıq kompüterdə yoxdur. Siyahı yeniləndi."), it);
});

/* ------------------------------------------------------------ job */
const isBusy = () => state && state.job && state.job.status === "running";
function renderJob() {
  if (!state || !$("generateBtn")) return;
  const job = state.job, busy = isBusy();
  $("generateBtn").classList.toggle("hidden", busy);
  $("cancelBtn").classList.toggle("hidden", !busy);
  $("generateBtn").disabled = !$("text").value.trim();
  $("text").disabled = busy;
  $("shortcutHint").textContent = busy ? "" : `${MOD} + Enter`;
  const fill = $("jobFill");
  if (busy) {
    $("statusText").textContent = job.stage + (job.label ? ` — ${job.label}` : "");
    $("statusEta").textContent = fmtEta(job.eta_seconds);
    fill.style.width = `${Math.round(job.progress * 100)}%`;
    fill.parentElement.classList.toggle("indeterminate", job.progress < 0.04);
  } else {
    fill.parentElement.classList.remove("indeterminate");
    $("statusEta").textContent = "";
    if (job && job.status === "failed") {
      $("statusText").textContent = "Alınmadı";
      fill.style.width = "0%";
    } else if (job && job.status === "done") {
      $("statusText").textContent = `Hazırdır · ${fmtTime(job.seconds)} səs, ${Math.round(job.elapsed || 0)} saniyəyə yaradıldı`;
      fill.style.width = "100%";
    } else if (job && job.status === "cancelled") {
      $("statusText").textContent = "Dayandırıldı"; fill.style.width = "0%";
    } else {
      $("statusText").textContent = state.engine.state === "ready" ? "Hazırdır — səs modeli yaddaşdadır" : "Hazırdır";
      fill.style.width = "0%";
    }
    const chars = $("text").value.trim().length;
    const est = settings && chars ? estimate(chars, settings.quality) : null;
    if (est != null) $("statusEta").textContent = `· ${modeName(settings.quality)}: təxmini ${fmtDur(est).replace("≈ ", "")}`;
  }
  // transitions
  if (job && (job.id !== lastJobId || job.status !== lastJobStatus)) {
    const was = lastJobStatus;
    lastJobId = job.id; lastJobStatus = job.status;
    if (was === "running" && job.status === "done")
      notifyUser("Səs hazırdır", `${fmtTime(job.seconds)} səs · ${snippet($("text").value)}`);
    if (was === "running" && job.status === "failed") notifyUser("Səsləndirmə alınmadı", job.error || "Yenidən cəhd edin.");
    if (was === "running" && job.status === "done") {
      loadHistory().then(() => {
        renderHistory(job.id);
        const it = items.find((i) => i.id === job.id);
        if (it) playUrl(fileUrl(it.id, "voice"), it.id, "voice");
      });
      if (job.suspect && job.suspect.length) toast(`Hazırdır. Hissə ${job.suspect.join(", ")} qeyri-adi sürətlə oxundu — dinləyib yoxlayın.`);
    }
    if (was === "running" && job.status === "failed") { toast(job.error || "Səsləndirmə alınmadı", true); loadHistory(); }
    if (was === "running" || job.status === "running") renderModes();
  }
}
/* "Səs hazırdır" notification: the Mac app shows a system notification through its native shell; the Windows
   (Edge) window uses the browser's Notification API, which Windows shows as a normal notification. */
const nativeNotify = window.webkit?.messageHandlers?.notify;
function notifyPermission() {
  if (!$("notify").checked) return;
  if (nativeNotify) return nativeNotify.postMessage({ type: "permission" });
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => {});
}
function notifyUser(title, body) {
  if (!$("notify").checked) return;
  if (nativeNotify) return nativeNotify.postMessage({ type: "notify", title, body });
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  try {
    const n = new Notification(title, { body, icon: "logo.svg", tag: "goyalma-tts" });
    n.onclick = () => { window.focus(); n.close(); };
  } catch (_) {}
}
const snippet = (t) => { t = String(t || "").replace(/\s+/g, " ").trim(); return t.length > 70 ? t.slice(0, 68) + "…" : t; };

async function generate() {
  if (isBusy()) return;
  const text = $("text").value.trim();
  if (!text) return toast("Əvvəlcə mətn yazın.", true);
  stopPlayer();
  notifyPermission();
  saveSettings(true);
  try {
    await api.post("/api/generate", {
      text, voice: settings.voice, speed: +$("speed").value, pause: +$("pause").value, para_pause: +$("para_pause").value,
      max_pause: +$("max_pause").value, quality: settings.quality, numbers: $("numbers").checked, mp3: $("mp3").checked,
      intonation: $("intonation").checked,
    });
    lastJobStatus = "running";
    schedule(150);
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------ events */
$("generateBtn").addEventListener("click", generate);
$("cancelBtn").addEventListener("click", () => api.post("/api/cancel").then(() => schedule(100)));
$("setupStart").addEventListener("click", startSetup);
$("setupCancel").addEventListener("click", () => api.post("/api/setup/cancel").then(() => schedule(100)));
$("logsBtn").addEventListener("click", () => api.post("/api/open-logs"));
$("aboutLogs").addEventListener("click", () => api.post("/api/open-logs"));
$("aboutSite").addEventListener("click", () => api.post("/api/open-url", { url: state?.website || "https://www.itsgoyalma.com" }));
$("updateBtn").addEventListener("click", () => state?.update && api.post("/api/open-url", { url: state.update.url }));
$("aboutBench").addEventListener("click", async () => {
  if (isBusy()) return toast("Səsləndirmə bitəndən sonra yoxlayın.", true);
  $("aboutDialog").close();
  greetSpan = null; greetAutoPlayed = false; recheck = true; welcomePlayer.removeAttribute("src");
  try { await api.post("/api/bench/start"); schedule(100); } catch (e) { toast(e.message, true); }
});
$("openFolderBtn").addEventListener("click", () => api.post("/api/open-output"));
$("aboutBtn").addEventListener("click", () => {
  $("aboutVersion").textContent = `Versiya ${state?.version || ""}`;
  $("aboutDevice").textContent = state ? (state.engine.label || state.hardware.accelerator_label) : "";
  $("aboutMode").textContent = state && state.perf ? `${modeName(state.perf.recommended)}${state.perf.source === "default" ? " (təqribi)" : ""}` : "—";
  $("aboutDialog").showModal();
});
$("text").addEventListener("input", () => { updateStats(); saveSettings(); });
$("pasteBtn").addEventListener("click", async () => {
  try {
    const t = await navigator.clipboard.readText();
    if (t) { $("text").value = t; updateStats(); saveSettings(); }
  } catch { $("text").focus(); toast(`Yapışdırmaq üçün ${MOD} + V sıxın.`); }
});
$("clearBtn").addEventListener("click", () => { if (isBusy()) return; $("text").value = ""; updateStats(); saveSettings(); $("text").focus(); });
for (const k of ["speed", "pause", "para_pause", "max_pause"])
  $(k).addEventListener("input", () => { updateOutputs(); updateStats(); saveSettings(); });
for (const k of ["numbers", "mp3", "intonation", "notify"]) $(k).addEventListener("change", () => { updateOutputs(); saveSettings(); });
$("notify").addEventListener("change", notifyPermission);
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); if (state?.ready) generate(); }
  if (e.key === " " && document.activeElement === document.body && playing.id) { e.preventDefault(); player.paused ? player.play() : player.pause(); }
});
document.addEventListener("contextmenu", (e) => { if (!e.target.closest("textarea, input")) e.preventDefault(); });

/* heartbeat: lets the local server stop when the window closes */
setInterval(() => api.post("/api/ping").catch(() => {}), 5000);
api.post("/api/ping").catch(() => {});
refresh();
