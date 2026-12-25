// TG Sticker Creator, the whole page. The server (server.py) owns the data; this draws it and sends edits.
// Drop files -> the server turns them into 512px PNG / WEBM -> arrange them five in a row, like in Telegram -> Sync.
"use strict";

const $ = (s) => document.querySelector(s);
const load = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } };
const save = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const skSize = (n) => n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;
const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl+";
const SK_KEY = "tg-sticker-creator";
const SK_VIEW_MIN = 0.4, SK_VIEW_MAX = 1.5;
function skK() {
  const st = $("#skStage"), room = st ? Math.max(160, st.clientWidth - 28) : 1e9;
  return Math.min(SK.view * 512, room) / 512;
}
const SK_CUT = 2.95;
const SK_RATIO = { "1:1": 1, "4:3": 4 / 3, "3:4": 3 / 4, "16:9": 16 / 9, "9:16": 9 / 16 };
const SK = { bound: false, data: null, slug: "", sel: "", edit: null, drag: null, tdrag: null, skipClick: false, redraw: false, msg: "", busy: "",
  menu: false, renamingPack: false, arm: "", preview: "dark", paused: false, vt: 0, vtId: "", scrub: null,
  saveTimer: 0, saving: false, syncTimer: 0, botOpen: false, people: null, view: 0.8, err: null };
const skRemember = () => save(SK_KEY, { slug: SK.slug, preview: SK.preview, view: SK.view });
const skItem = (id = SK.sel) => SK.data?.pack?.items.find((i) => i.id === id);
const skTitle = () => { const t = SK.data?.pack?.title; return t ? `${t} · TG Sticker Creator` : "TG Sticker Creator"; };
const skT = (t) => `${(Math.max(0, t) || 0).toFixed(2)}s`;
const skRateTxt = (r) => `${(+r).toFixed(2).replace(/0$/, "")}×`;

function skRender() {
  skBind();
  const s = load(SK_KEY, {});
  SK.slug = s.slug || ""; SK.preview = s.preview === "light" ? "light" : "dark";
  SK.view = Math.min(SK_VIEW_MAX, Math.max(SK_VIEW_MIN, +s.view || 0.8));
  skLoad();
}

async function skLoad() {
  try {
    const j = await (await fetch(`api/state?pack=${encodeURIComponent(SK.slug)}`, { cache: "no-store" })).json();
    SK.data = j; SK.slug = j.slug; skRemember();
    if (j.syncing?.running && !SK.syncTimer) SK.syncTimer = setTimeout(skPollSync, 800);
  } catch { SK.msg = "The app is not running. Start it again in the terminal, then reload this page"; }
  skDraw();
}

// ---------------------------------------------------------------- Page
function skDraw() {
  const root = $("#skRoot"); if (!root) return;
  document.title = skTitle();
  if (SK.drag || SK.tdrag?.on) { SK.redraw = true; return; }
  const j = SK.data;
  if (!j) { root.innerHTML = `<div class="muted tl-empty">${esc(SK.msg)}</div>`; return; }
  const pk = j.pack, items = pk?.items || [];
  if (!pk) {
    root.innerHTML = `<form id="skFirst" class="sk-first"><b>Create your first pack</b>
      <span class="muted">The title is shown in Telegram as is. You can change it later</span>
      <span class="sk-firstrow"><input name="title" placeholder="e.g. My stickers" maxlength="64" aria-label="Pack title"><button class="btn solid">+ New pack</button></span>
      <span class="tl-err" role="status">${esc(SK.msg)}</span></form>`;
    return;
  }
  if (!items.some((x) => x.id === SK.sel)) SK.sel = items[0]?.id || "";
  const live = items.filter((x) => !x.hold), held = items.filter((x) => x.hold);
  const bad = items.filter((x) => x.issues?.length).length;
  const pageY = window.scrollY, rightY = root.querySelector(".sk-right")?.scrollTop || 0;
  root.innerHTML = skTop(j, pk) + `<div class="sk-notes">${skSyncNote()}</div><div class="sk-work">
    <section class="sk-left">
      <div class="sk-panel" id="skPanel" data-pv="${SK.preview}">
        <div class="sk-ptitle"><span class="sk-pname">${esc(pk.title)}</span><span class="sk-pcount">${live.length} / ${j.limits.items}</span></div>
        <div class="sk-sheet">${live.map((x) => skTile(x)).join("")}
          <label class="sk-add" id="skAdd" tabindex="0" title="Add images, GIFs, animated WebP or videos"><input type="file" id="skFile" multiple accept="${esc(j.accept.join(","))},image/*,video/*" hidden><span aria-hidden="true">+</span></label></div>
        ${held.length ? `<div class="sk-ptitle sk-holdt"><span class="sk-pname">Hold</span><span class="sk-pcount">Not in the pack · ${held.length}</span></div>
          <div class="sk-sheet sk-held">${held.map((x) => skTile(x)).join("")}</div>` : ""}
        <div class="sk-hint">${items.length ? `Drop or ${MOD}V to add · Drag to reorder` : `Drop images, GIFs, animated WebP or videos here, or paste with ${MOD}V`}</div>
      </div>
      ${bad ? `<div class="em-sync"><button type="button" class="btn" id="skFix">Re-render ${bad} that break the rules</button></div>` : ""}
      ${skSyncBar()}
    </section>
    <section class="sk-right"><div id="skStageWrap">${skStageHtml(skItem())}</div><div id="skEdit">${skEditor(skItem(), j)}</div></section>
  </div>`;
  if (window.scrollY !== pageY) window.scrollTo(0, pageY);
  skPlaceStage();
  if (rightY) root.querySelector(".sk-right").scrollTop = rightY;
}

function skTop(j, pk) {
  const cur = j.packs.find((p) => p.slug === SK.slug);
  const title = SK.renamingPack ? `<input id="skPackRename" class="em-in em-ptitle-in" value="${esc(pk.title)}" maxlength="64" aria-label="Pack title">`
    : `<button type="button" class="em-pbtn" id="skPackBtn" aria-haspopup="listbox" aria-expanded="${SK.menu}">
        <span class="muted">Pack</span><b>${esc(pk.title)}</b>${cur ? `<span class="muted">${cur.live}</span>` : ""}<span class="em-caret" aria-hidden="true">▾</span></button>`;
  return `<div class="em-top">
    <div class="em-pwrap sk-pwrap">${title}
      ${SK.renamingPack ? "" : `<button type="button" class="btn sm" id="skPackRen" title="Change the pack title shown in Telegram">Rename</button>`}
      ${SK.menu ? `<div class="em-menu" role="listbox" aria-label="Packs">
        ${j.packs.map((p) => `<button type="button" class="em-mitem" role="option" data-sk-pack="${esc(p.slug)}" aria-selected="${p.slug === SK.slug}">
          <span class="em-mcheck" aria-hidden="true">${p.slug === SK.slug ? "●" : ""}</span><span class="em-mtitle">${esc(p.title)}</span>
          <span class="muted">${p.live}${p.remote ? " · TG" : ""}</span></button>`).join("")}
        <form id="skNew" class="em-mnew"><input name="title" placeholder="New pack title" aria-label="New pack title" maxlength="64"><button class="btn sm solid">+ New pack</button></form>
      </div>` : ""}
    </div>
    <span class="tl-gap"></span>
    ${skSyncBtn()}
    <span class="seg em-pv" role="group" aria-label="Preview background">${[["dark", "Dark"], ["light", "Light"]].map(([k, t]) =>
      `<button type="button" data-sk-pv="${k}" aria-pressed="${SK.preview === k}">${t}</button>`).join("")}</span>
  </div>`;
}
function skMenu(open) { SK.menu = open; skDraw(); if (open) setTimeout(() => document.querySelector("#skRoot .em-mitem[aria-selected=true], #skRoot .em-mnew input")?.focus(), 0); }
function skPackRenameDone(el, ok) {
  if (!SK.renamingPack) return;
  SK.renamingPack = false;
  const v = el.value.trim();
  if (ok && v && v !== SK.data.pack.title) skDo("meta", { title: v }); else skDraw();
}

function skTile(x) {
  const st = x.hold ? ["ok", "On hold"] : !x.sent ? ["new", "Not on Telegram yet"] : x.stale ? ["re", "Edited, will be replaced"] : x.emoji !== x.sent_emoji ? ["emo", "Emoji changed"] : ["ok", "On Telegram"];
  return `<button type="button" class="sk-tile" data-id="${esc(x.id)}" aria-selected="${x.id === SK.sel}" title="${esc(st[1])}">
    ${skMedia(x, "sk-tmedia")}<span class="em-tst" data-st="${st[0]}" aria-label="${esc(st[1])}"></span>
    ${x.issues?.length ? `<span class="sk-tbad" title="${esc(x.issues.join(" / "))}">×</span>` : ""}${x.lock ? `<span class="sk-tlock" title="Locked">🔒</span>` : ""}<span class="sk-temo">${esc(x.emoji)}</span></button>`;
}
function skMedia(x, cls) {
  const url = `files/${encodeURIComponent(SK.slug)}/out/${encodeURIComponent(x.out)}?t=${Math.round((x.at || 0) * 10)}`;
  return x.kind === "video" ? `<video class="${cls}" src="${url}" autoplay loop muted playsinline></video>` : `<img class="${cls}" src="${url}" alt="" draggable="false">`;
}

// ---------------------------------------------------------------- Frame and placement (same maths as canvas / place in render.py)
function skCanvas(sw, sh, shape, ratio) {
  let r = (shape === "free" && ratio) || SK_RATIO[shape] || (sw && sh ? sw / sh : 1);
  r = Math.min(4, Math.max(0.25, r));
  const even = (v) => Math.max(2, Math.floor(v / 2 + 0.5) * 2);
  return r >= 1 ? [512, Math.min(512, even(512 / r))] : [Math.min(512, even(512 * r)), 512];
}
function skPlace(sw, sh, c) {
  const [cw, ch] = skCanvas(sw, sh, c.shape, c.ratio);
  const base = (c.fit === "cover" ? Math.max : Math.min)(cw / sw, ch / sh);
  const w = sw * base * c.zoom, h = sh * base * c.zoom;
  return { cw, ch, w, h, l: (cw - w) / 2 + c.x, t: (ch - h) / 2 + c.y };
}
const skCur = (x) => ({ shape: x.shape || "orig", ratio: x.ratio ?? null, fit: x.fit || "contain", zoom: x.zoom ?? 1, x: x.x ?? 0, y: x.y ?? 0,
  start: x.start ?? 0, end: x.end ?? x.sdur ?? x.dur ?? 3, rate: x.rate ?? 1, key: { mode: "off", ...(x.key || {}) },
  ...(SK.edit?.id === x.id ? SK.edit : {}) });
const skOut = (x, c) => {
  const len = c.end - c.start, out = len / c.rate, fit = x.long === "speed" && out > SK_CUT;
  return { stop: fit ? c.end : Math.min(c.end, c.start + SK_CUT * c.rate), rate: fit ? len / SK_CUT : c.rate, len: Math.min(out, SK_CUT), fit };
};

// ---------------------------------------------------------------- Preview
function skStatus(x) {
  const lim = SK.data.limits[x.kind === "video" ? "video" : "static"], bad = x.issues?.length;
  return `<span class="sk-status${bad ? " bad" : ""}">${x.kind === "video" ? "Video" : "Static"} · <span id="skDim">${x.w}×${x.h}</span>${x.kind === "video" ? ` · ${(+x.dur).toFixed(1)}s · ${Math.round(x.fps)}fps` : ""} · ${skSize(x.bytes)} / ${Math.round(lim / 1024)} KB${bad ? `<br>× ${esc(x.issues.join(" / "))}` : ""}</span>`;
}
function skStageHtml(x) {
  if (!x) return `<div class="sk-stage sk-stage-empty" data-pv="${SK.preview}"><span class="muted">Add a sticker to preview it here</span></div>`;
  const base = `files/${encodeURIComponent(SK.slug)}`, t = Math.round((x.at || 0) * 10);
  const src = x.kind === "video" ? (x.prev ? `${base}/prev/${encodeURIComponent(x.prev)}?t=${t}` : "")
    : x.keyed ? `${base}/key/${encodeURIComponent(x.keyed)}?t=${t}` : `${base}/in/${encodeURIComponent(x.src)}`;
  return `<div class="sk-stage" id="skStage" tabindex="0" aria-label="Preview. Drag the frame to crop, drag the image to move it, Ctrl or ⌘ + wheel to zoom, arrow keys move 1px" data-pv="${SK.preview}">
      ${x.kind === "video" ? (src ? `<video id="skSrc" src="${src}" loop muted playsinline ${SK.paused ? "" : "autoplay"}></video>` : `<span class="muted em-prep">No preview file</span>`)
        : `<img id="skSrc" src="${src}" alt="" draggable="false">`}
      <div class="sk-frame" id="skFrame" aria-hidden="true">${x.lock ? "" : ["n", "s", "w", "e", "nw", "ne", "sw", "se"].map((h) => `<i class="sk-h" data-sk-h="${h}"></i>`).join("")}</div>
      ${skStatus(x)}
      <span class="em-busy muted" id="skBusy">${SK.saving ? "Saving…" : ""}</span>
    </div>`;
}

// ---------------------------------------------------------------- Settings of the selected sticker
function skEditor(x, j) {
  if (!x) return `<div class="muted tl-empty sk-noedit">Select a sticker to edit it</div>`;
  const c = skCur(x);
  const keyOn = c.key.mode !== "off", ki = x.key_info || {};
  const emos = [...new Set([j.pack.emoji, ...j.pack.items.map((i) => i.emoji)].filter(Boolean))].slice(0, 14);
  return `<div class="em-ehead">
      <span class="sk-lockwrap"><button type="button" class="btn sm${x.lock ? " sk-lockon" : ""}" id="skLock" aria-pressed="${!!x.lock}" aria-describedby="skLockTip">${x.lock ? "🔒 Locked" : "🔓 Lock"}</button><span class="sk-locktip" id="skLockTip" role="tooltip">${x.lock ? "Edits are blocked, except emoji and hold. Click to unlock (L)" : "Protect a finished sticker from accidental edits (L)"}</span></span>
      <button type="button" class="btn sm" id="skHold" title="Leave it out of the pack, or put it back (H)">${x.hold ? "Restore" : "Hold"}</button>
      <button type="button" class="btn sm${SK.arm === x.id ? " sk-arm" : ""}" id="skRm" title="Delete${x.sent ? " (also removed from Telegram on the next sync)" : ""}">${SK.arm === x.id ? "Delete?" : "Delete"}</button></div>
    <div class="${x.lock ? "sk-locked" : ""}">${x.kind === "video" && x.prev ? skTimeline(x) : ""}</div>
    ${SK.err?.id === x.id ? `<div class="sk-err" role="alert">× ${esc(SK.err.msg)}</div>` : ""}
    <div class="em-ctrl${x.lock ? " sk-locked" : ""}">
      <label class="tk-sl sk-viewrow" title="Preview size only. Does not affect the export"><span>View</span><input type="range" id="skView" min="${SK_VIEW_MIN * 100}" max="${SK_VIEW_MAX * 100}" step="5" value="${Math.round(SK.view * 100)}"><output id="skViewOut">${Math.round(SK.view * 100)}%</output></label>
      <div class="tk-row sk-lk"><span class="muted sk-lab">Shape</span><span class="seg em-seg" role="group" aria-label="Shape">${Object.entries(j.shapes).map(([k, t2]) =>
        `<button type="button" data-sk-shape="${k}" aria-pressed="${c.shape === k}">${esc(t2)}</button>`).join("")}</span></div>
      <label class="tk-sl sk-lk"><span>Zoom</span><input type="range" id="skZoom" min="5" max="400" step="1" value="${Math.round(c.zoom * 100)}"><output id="skZoomOut">${Math.round(c.zoom * 100)}%</output></label>
      <div class="tk-row sk-lk"><span class="muted sk-lab">Fit</span><span class="seg em-seg" role="group" aria-label="Fit">${Object.entries(j.fits).map(([k, t2]) => `<button type="button" data-sk-fit="${k}" aria-pressed="${c.fit === k}">${esc(t2)}</button>`).join("")}</span>
        <button type="button" class="btn sm" id="skCenter" title="Arrow keys move 1px, Shift + arrows 10px">Center</button></div>
      ${x.kind === "video" ? `<div class="tk-row sk-lk"><span class="muted sk-lab">Over 3s</span><span class="seg em-seg" role="group" aria-label="When longer than 3 seconds">${Object.entries(j.longs).map(([k, t2]) =>
        `<button type="button" data-sk-long="${k}" aria-pressed="${x.long === k}">${esc(t2)}</button>`).join("")}</span></div>` : ""}
      <div class="tk-row sk-lk"><span class="muted sk-lab">Remove BG</span><span class="seg em-seg" role="group" aria-label="Remove background">${Object.entries(j.keys).map(([k, t2]) =>
        `<button type="button" data-sk-key="${k}" aria-pressed="${c.key.mode === k}">${esc(t2)}</button>`).join("")}</span>
        ${keyOn && ki.mode ? `<span class="muted">Used: ${esc(j.keys[ki.mode] || ki.mode)}</span>` : ""}</div>
      ${keyOn ? `<label class="tk-sl sk-lk"><span>Threshold</span><input type="range" id="skTol" min="0" max="200" step="1" value="${Math.round(c.key.tol ?? ki.tol ?? 45)}"><output id="skTolOut">${Math.round(c.key.tol ?? ki.tol ?? 45)}${c.key.tol == null ? " auto" : ""}</output></label>
        <label class="tk-sl sk-lk"><span>Shrink edge</span><input type="range" id="skChoke" min="0" max="8" step="1" value="${c.key.choke ?? 0}"><output id="skChokeOut">${c.key.choke ?? 0}px</output></label>
        <label class="tk-row sk-keep sk-lk" title="Only removes background connected to the edges. Enclosed gaps stay filled"><input type="checkbox" id="skKeep" ${c.key.keep ? "checked" : ""}> Keep similar colors inside the subject</label>
        ${c.key.tol != null || c.key.choke ? `<div class="tk-row sk-note"><button type="button" class="cv-link" id="skKeyAuto">Reset to auto</button></div>` : ""}` : ""}
      <div class="tk-row em-emo"><span class="muted sk-lab">Emoji</span><input id="skEmoji" value="${esc(x.emoji)}" aria-label="Emoji">
        <span class="sk-emos">${emos.map((e) => `<button type="button" class="sk-emo" data-sk-emo="${esc(e)}" aria-pressed="${e === x.emoji}">${esc(e)}</button>`).join("")}</span></div>
    </div>`;
}

function skTimeline(x) {
  const c = skCur(x), o = skOut(x, c);
  return `<div class="em-tl">
    <div class="em-bar" id="skBar" aria-label="Timeline. Click or drag to seek, drag the end handles to trim">
      <div class="em-sel" id="skSel"></div><div class="em-cut" id="skCutBar" title="Cut off, past 3 seconds"></div>
      <span class="em-h sk-lk" data-h="start" title="Start (I)"></span><span class="em-h sk-lk" data-h="end" title="End (O)"></span>
      <div class="em-head" id="skHead"></div>
    </div>
    <div class="tk-row em-tlrow">
      <button type="button" class="btn sm" id="skPlay" aria-label="Play / pause (Space)">${SK.paused ? "▶" : "❚❚"}</button>
      <button type="button" class="btn sm" data-sk-step="-1" aria-label="Previous frame (,)">◀|</button>
      <button type="button" class="btn sm" data-sk-step="1" aria-label="Next frame (.)">|▶</button>
      <button type="button" class="btn sm sk-lk" data-sk-mark="start" title="Start here (I)">[ Start</button>
      <button type="button" class="btn sm sk-lk" data-sk-mark="end" title="End here (O)">End ]</button>
      <button type="button" class="cv-link sk-lk" data-sk-mark="all">Reset</button>
      <span class="tl-gap"></span><output class="em-now" id="skNow">0.00s</output><span class="muted">/ ${skT(x.sdur)}</span>
    </div>
    <label class="tk-sl em-rate sk-lk"><span>Speed</span><input type="range" id="skRate" min="-2" max="2" step="0.05" value="${Math.log2(c.rate).toFixed(2)}" aria-label="Playback speed"><output id="skRateOut">${skRateTxt(c.rate)}</output></label>
    <div class="tk-row muted em-tlinfo" id="skTlInfo">${skTlInfo(x, c, o)}</div>
  </div>`;
}
function skTlInfo(x, c, o) {
  const len = c.end - c.start, over = len / c.rate > SK_CUT;
  return `Range ${skT(c.start)} – ${skT(c.end)} (${skT(len)})${c.rate !== 1 ? ` · ${skRateTxt(c.rate)}` : ""} → export ${skT(o.len)}${over ? (o.fit ? ` · ${skRateTxt(o.rate)} to fit 3s` : " · cut at 3s") : ""}`;
}
function skDrawTl() {
  const x = skItem(), bar = $("#skBar");
  if (!x || !bar || !x.sdur) return;
  const c = skCur(x), o = skOut(x, c), pct = (t) => `${(t / x.sdur) * 100}%`;
  Object.assign($("#skSel").style, { left: pct(c.start), width: pct(o.stop - c.start) });
  Object.assign($("#skCutBar").style, { left: pct(o.stop), width: pct(c.end - o.stop) });
  bar.querySelector('[data-h="start"]').style.left = pct(c.start);
  bar.querySelector('[data-h="end"]').style.left = pct(c.end);
  const info = $("#skTlInfo"); if (info) info.innerHTML = skTlInfo(x, c, o);
  const rs = $("#skRate"); if (rs && document.activeElement !== rs) rs.value = Math.log2(c.rate).toFixed(2);
  const ro = $("#skRateOut"); if (ro) ro.textContent = skRateTxt(c.rate);
}
function skTick() {
  requestAnimationFrame(skTick);
  const v = $("#skSrc"), x = skItem();
  if (!v || v.tagName !== "VIDEO" || !x || !x.sdur) return;
  const c = skCur(x), o = skOut(x, c);
  if (v.playbackRate !== o.rate) v.playbackRate = o.rate;
  if (!v.paused && !SK.scrub && (v.currentTime >= o.stop - 0.01 || v.currentTime < c.start - 0.04)) v.currentTime = c.start;
  SK.vt = v.currentTime;
  const head = $("#skHead"); if (head) head.style.left = `${(v.currentTime / x.sdur) * 100}%`;
  const now = $("#skNow"); if (now) now.textContent = skT(v.currentTime);
}
const skVideo = () => { const v = $("#skSrc"); return v?.tagName === "VIDEO" ? v : null; };
function skSeek(t) { const v = skVideo(), x = skItem(); if (v && x) v.currentTime = Math.min(Math.max(0, t), x.sdur); }
function skStep(n) { const v = skVideo(), x = skItem(); if (!v || !x) return; v.pause(); SK.paused = true; skSeek(v.currentTime + n / (x.sfps || 30)); skPlayBtn(); }
function skToggle() { const v = skVideo(); if (!v) return; if (v.paused) { v.play(); SK.paused = false; } else { v.pause(); SK.paused = true; } skPlayBtn(); }
function skPlayBtn() { const b = $("#skPlay"); if (b) b.textContent = SK.paused ? "▶" : "❚❚"; }
function skMark(which) {
  const v = skVideo(), x = skItem(); if (!v || !x) return;
  const c = skCur(x), t = Math.round(v.currentTime * 1000) / 1000;
  if (which === "all") skSet({ start: 0, end: x.sdur });
  else if (which === "start") skSet({ start: Math.min(t, c.end - 0.05) });
  else skSet({ end: Math.max(t, c.start + 0.05) });
}

function skPlaceStage() {
  const st = $("#skStage"), img = $("#skSrc"), fr = $("#skFrame"), x = skItem();
  if (!st || !fr || !x) return;
  const c = skCur(x);
  const sw = x.sw || img?.naturalWidth || img?.videoWidth || 512, sh = x.sh || img?.naturalHeight || img?.videoHeight || 512;
  const p = skPlace(sw, sh, c), k = skK();
  st.style.height = `${Math.round(512 * k) + 56}px`;
  if (SK.drag?.crop) { skPlaceCrop(st, fr, img); const d = $("#skDim"); if (d) d.textContent = `${p.cw}×${p.ch}`; return; }
  const ox = (st.clientWidth - p.cw * k) / 2, oy = (st.clientHeight - p.ch * k) / 2;
  const vo = $("#skViewOut"); if (vo) vo.textContent = `${Math.round(k * 100)}%`;
  Object.assign(fr.style, { left: `${ox}px`, top: `${oy}px`, width: `${p.cw * k}px`, height: `${p.ch * k}px` });
  const dim = $("#skDim"); if (dim) dim.textContent = `${p.cw}×${p.ch}`;
  if (!img) return;
  if (img.tagName === "VIDEO" && !img.dataset.ready) {
    img.dataset.ready = "1";
    img.addEventListener("loadedmetadata", () => { if (SK.vtId === x.id && SK.vt) img.currentTime = SK.vt; SK.vtId = x.id; }, { once: true });
  }
  skDrawTl();
  Object.assign(img.style, { width: `${p.w * k}px`, height: `${p.h * k}px`, left: `${ox + p.l * k}px`, top: `${oy + p.t * k}px` });
}

// ---------------------------------------------------------------- Crop by dragging the frame. The image stays put while dragging; on release the frame scales up to 512
function skCropStart(e, h, x) {
  const c = skCur(x), img = $("#skSrc");
  const sw = x.sw || img?.naturalWidth || img?.videoWidth || 512, sh = x.sh || img?.naturalHeight || img?.videoHeight || 512;
  const p = skPlace(sw, sh, c);
  SK.drag = { crop: h, px: e.clientX, py: e.clientY, k: skK(), sw, sh, p, f: { l: 0, t: 0, w: p.cw, h: p.ch }, moved: false };
}
function skCropMove(e) {
  const d = SK.drag, { p, k, crop: h } = d, MIN = 24;
  const dx = (e.clientX - d.px) / k, dy = (e.clientY - d.py) / k;
  if (!d.moved && Math.hypot(dx, dy) * k < 3) return;
  const W = h.includes("w"), E = h.includes("e"), N = h.includes("n"), S = h.includes("s"), keep = e.shiftKey && h.length === 2;
  const snap = (v, a, b) => (keep ? v : [a, b].find((q) => Math.abs(v - q) * k < 7) ?? v);
  let w = p.cw, hh = p.ch;
  if (E) w = snap(p.cw + dx, p.l, p.l + p.w); else if (W) w = p.cw - snap(dx, p.l, p.l + p.w);
  if (S) hh = snap(p.ch + dy, p.t, p.t + p.h); else if (N) hh = p.ch - snap(dy, p.t, p.t + p.h);
  if (keep) { const s = Math.max(w / p.cw, hh / p.ch, MIN / Math.min(p.cw, p.ch)); w = p.cw * s; hh = p.ch * s; }
  w = Math.max(MIN, w); hh = Math.max(MIN, hh);
  if (W || E) w = Math.min(hh * 4, Math.max(hh / 4, w));
  if (N || S) hh = Math.min(w * 4, Math.max(w / 4, hh));
  const f = { w, h: hh, l: W ? p.cw - w : 0, t: N ? p.ch - hh : 0 };
  const ratio = Math.round((w / hh) * 1e4) / 1e4, s = 512 / Math.max(w, hh), [cw, ch] = skCanvas(d.sw, d.sh, "free", ratio);
  const zoom = (p.w * s) / (d.sw * Math.min(cw / d.sw, ch / d.sh));
  const x = (p.l - f.l + p.w / 2) * s - cw / 2, y = (p.t - f.t + p.h / 2) * s - ch / 2;
  if (zoom < 0.05 || zoom > 10 || Math.abs(x) > 1024 || Math.abs(y) > 1024) return;
  d.moved = true; d.f = f;
  skSet({ shape: "free", ratio, fit: "contain", zoom, x, y });
}
function skPlaceCrop(st, fr, img) {
  const { p, k, f, crop: h } = SK.drag, fs = k * Math.min(1, 512 / Math.max(f.w, f.h)), w = f.w * fs, hh = f.h * fs;
  const at = (room, size0, size, lo, hi) => {
    const o = (room - size0) / 2, v = lo ? o + size0 - size : hi ? o : o + (size0 - size) / 2;
    return Math.max(Math.min(14, (room - size) / 2), Math.min(v, room - size - 14));
  };
  const l = at(st.clientWidth, p.cw * k, w, h.includes("w"), h.includes("e")), t = at(st.clientHeight, p.ch * k, hh, h.includes("n"), h.includes("s"));
  Object.assign(fr.style, { left: `${l}px`, top: `${t}px`, width: `${w}px`, height: `${hh}px` });
  if (img) Object.assign(img.style, { width: `${p.w * fs}px`, height: `${p.h * fs}px`, left: `${l + (p.l - f.l) * fs}px`, top: `${t + (p.t - f.t) * fs}px` });
}

function skSet(patch) {
  const x = skItem(); if (!x) return;
  if (x.lock) { skLockedNote(); return; }
  SK.edit = { ...skCur(x), ...patch, id: x.id };
  const c = SK.edit;
  c.rate = Math.min(4, Math.max(0.25, Math.round(c.rate * 100) / 100));
  if (x.sdur) { c.start = Math.min(Math.max(0, c.start), x.sdur - 0.05); c.end = Math.min(x.sdur, Math.max(c.start + 0.05, c.end)); }
  c.zoom = Math.min(10, Math.max(0.05, c.zoom)); c.x = Math.round(Math.min(1024, Math.max(-1024, c.x))); c.y = Math.round(Math.min(1024, Math.max(-1024, c.y)));
  const z = $("#skZoom"); if (z && document.activeElement !== z) z.value = Math.round(c.zoom * 100);
  const zo = $("#skZoomOut"); if (zo) zo.textContent = `${Math.round(c.zoom * 100)}%`;
  document.querySelectorAll("[data-sk-fit]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.skFit === c.fit)));
  document.querySelectorAll("[data-sk-shape]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.skShape === c.shape)));
  document.querySelectorAll("[data-sk-key]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.skKey === c.key.mode)));
  const to = $("#skTolOut"); if (to && c.key.tol != null) to.textContent = String(Math.round(c.key.tol));
  const co = $("#skChokeOut"); if (co) co.textContent = `${c.key.choke ?? 0}px`;
  skPlaceStage();
  const b = $("#skBusy"); if (b) b.textContent = "…";
  clearTimeout(SK.saveTimer);
  SK.saveTimer = setTimeout(skCommit, patch.key ? 600 : 450);
}
async function skCommit() {
  if (SK.drag || SK.scrub) { SK.saveTimer = setTimeout(skCommit, 300); return; }
  const e = SK.edit; if (!e) return;
  const x = skItem(e.id); if (!x) { SK.edit = null; return; }
  SK.saving = true;
  const b = $("#skBusy"); if (b) b.textContent = e.key.mode !== "off" && JSON.stringify(e.key) !== JSON.stringify({ mode: "off", ...(x.key || {}) }) ? "Removing background…" : "Saving…";
  const key = e.key.mode === "off" ? { mode: "off" } : { mode: e.key.mode, tol: e.key.tol ?? null, soft: e.key.soft ?? null, choke: e.key.choke ?? null, keep: !!e.key.keep };
  const fields = { shape: e.shape, ...(e.shape === "free" && e.ratio ? { ratio: e.ratio } : {}), fit: e.fit, zoom: e.zoom, x: e.x, y: e.y, key, ...(x.kind === "video" && x.sdur ? { start: e.start, end: e.end, rate: e.rate } : {}) };
  try { await skPost("update", { id: e.id, fields }); SK.msg = ""; SK.err = null; }
  catch (err) { SK.err = { id: e.id, msg: err.message }; }
  SK.saving = false;
  if (SK.edit === e) SK.edit = null;
  await skLoad();
}

function skLockedNote() {
  const n = $("#skLock"); if (!n) return;
  n.classList.remove("flash"); void n.offsetWidth; n.classList.add("flash");
}
async function skToggleLock(x) {
  if (SK.edit && SK.edit.id === x.id) { clearTimeout(SK.saveTimer); await skCommit(); }
  skDo("update", { id: x.id, fields: { lock: !x.lock } });
}

// ---------------------------------------------------------------- Sync
function skSyncBtn() {
  const t = SK.data.telegram, pk = SK.data.pack, pl = SK.data.plan || {}, live = pk.items.filter((x) => !x.hold), run = SK.data.syncing?.running;
  const parts = [pl.add?.length && `add ${pl.add.length}`, pl.replace?.length && `replace ${pl.replace.length}`, pl.delete && `remove ${pl.delete}`,
    pl.emoji?.length && `emoji ${pl.emoji.length}`, pl.reorder && "reorder", pl.title && "title"].filter(Boolean);
  const max = SK.data.limits.items;
  if (!t.token || !t.owner) return `<button type="button" class="btn sm solid sk-sync" id="skSetup" title="Needed once, to put packs on Telegram">Set up bot</button>`;
  const why = !live.length ? "The pack is empty" : live.length > max ? `${max} stickers max`
    : live.some((x) => x.issues?.length) ? "Some stickers break Telegram's rules (marked ×)" : "";
  const same = pk.remote && !parts.length;
  return `<button type="button" class="btn sm solid sk-sync" id="skSync" ${why || same || run || SK.busy ? "disabled" : ""} title="${esc(why || (same ? "Telegram has the same pack" : "Send the changes to Telegram"))}">${
    run ? "Syncing…" : same ? "Up to date" : pk.remote ? `Sync <span>(${parts.join(", ")})</span>` : `Create pack <span>(${live.length})</span>`}</button>`;
}
function skSyncNote() {
  const sy = SK.data.syncing, run = sy?.running, pct = sy ? Math.round((sy.done / Math.max(1, sy.total)) * 100) : 0;
  return `${sy ? `<div class="em-prog" data-state="${run ? "run" : sy.error ? "err" : "ok"}">
      <div class="em-progbar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${run ? pct : 100}%"></i></div>
      <span class="em-progtxt">${run ? `Syncing… ${sy.done} / ${sy.total} · ${esc(sy.step || "")}`
        : sy.error ? `× ${esc(sy.error)}` : `✓ Synced to Telegram${skSyncSum(sy.result)}`}</span>
      ${run ? "" : `<button type="button" class="cv-link" id="skSyncClear">Dismiss</button>`}
    </div>` : ""}<div class="tk-row muted em-syncnote" role="status" aria-live="polite">${esc(SK.msg)}</div>`;
}
function skSyncBar() {
  const t = SK.data.telegram, pk = SK.data.pack, live = pk.items.filter((x) => !x.hold);
  const full = `${pk.name}_by_${t.bot || "<bot>"}`;
  return `<div class="em-sync">
      ${pk.remote ? `<a href="${esc(pk.remote.url)}" target="_blank" rel="noopener">${esc(pk.remote.url.replace("https://", ""))} ↗</a>` : ""}
      <span class="tl-gap"></span>
      <button type="button" class="cv-link" id="skExport" ${live.length && !SK.busy ? "" : "disabled"} title="For sending to @Stickers by hand, with an emoji list">${SK.busy === "export" ? "Exporting…" : "Export files ↗"}</button>
    </div>
    <details class="em-bot" ${SK.botOpen ? "open" : ""} id="skBot"><summary class="tl-sub"><span>Bot settings</span><span class="muted">${t.bot ? `@${esc(t.bot)}` : "Not set"} · t.me/addstickers/${esc(full)}</span></summary>
      <div class="em-tg">
        <div class="tk-row"><span class="muted">Title</span><b>${esc(pk.title)}</b><span class="muted">Shown in Telegram as is. Only the URL gets _by_…</span></div>
        <label class="tk-row"><span class="muted">URL name</span><input id="skName" class="em-in" value="${esc(pk.name)}" maxlength="40" ${pk.remote ? "disabled" : ""}>
          <span class="muted em-url">t.me/addstickers/${esc(full)}${pk.remote ? " (fixed once created)" : ""}</span></label>
        <div class="tk-row"><span class="tl-dot ${t.token ? "on" : ""}" aria-hidden="true"></span><span>1. Bot</span>
          ${t.token ? `<a href="https://t.me/${esc(t.bot)}" target="_blank" rel="noopener">@${esc(t.bot)} ↗</a>`
            : `<span class="muted">Send /newbot to <a href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather ↗</a> and paste the token it gives you</span>`}</div>
        <form class="tk-row" id="skToken"><input name="token" class="em-in sk-token" type="password" autocomplete="off" spellcheck="false" placeholder="${t.token ? "Paste another token to switch bots" : "123456789:ABC…"}" aria-label="Bot token"><button class="btn sm">Save token</button>
          <span class="muted">Stored only on this computer</span></form>
        <div class="tk-row"><span class="tl-dot ${t.owner ? "on" : ""}" aria-hidden="true"></span><span>2. You</span>
          <span>${t.owner ? `${esc(t.ownerName || "")} <span class="muted">(${t.owner})</span>` : `<span class="muted">${t.bot ? `Open <a href="https://t.me/${esc(t.bot)}" target="_blank" rel="noopener">@${esc(t.bot)} ↗</a>, press Start, then` : "Save the token first"}</span>`}</span>
          <button type="button" class="cv-link" id="skFind" ${t.token ? "" : "disabled"}>${t.owner ? "Change" : "Find me"}</button></div>
        ${SK.people ? `<div class="tk-row em-people">${SK.people.length ? SK.people.map((p) =>
          `<button type="button" class="btn sm" data-sk-owner="${p.id}" data-name="${esc(p.name)}">${esc(p.name)}${p.username ? ` @${esc(p.username)}` : ""}</button>`).join("")
          : `<span class="muted">No one found. Open @${esc(t.bot || "bot")} in Telegram, press Start (or send any message), then try again</span>`}</div>` : ""}
        <div class="tk-row muted">Local files are kept after upload · <button type="button" class="cv-link" data-sk-reveal="in">in/ ↗</button> <button type="button" class="cv-link" data-sk-reveal="out">out/ ↗</button></div>
      </div></details>`;
}
const skSyncSum = (j) => { if (!j) return ""; const r = [j.add && `added ${j.add}`, j.replace && `replaced ${j.replace}`, j.delete && `removed ${j.delete}`, j.emoji && `emoji ${j.emoji}`, j.move && `moved ${j.move}`].filter(Boolean); return r.length ? ` (${r.join(" · ")})` : ""; };
async function skPollSync() {
  clearTimeout(SK.syncTimer); SK.syncTimer = 0;
  if (SK.drag || SK.edit || SK.tdrag?.on) { SK.syncTimer = setTimeout(skPollSync, 800); return; }
  try {
    const j = await (await fetch(`api/state?pack=${encodeURIComponent(SK.slug)}`, { cache: "no-store" })).json();
    SK.data = j;
    const el = document.querySelector("#skRoot .em-prog"), sy = j.syncing;
    if (sy?.running && el) {
      el.querySelector("i").style.width = `${Math.round((sy.done / Math.max(1, sy.total)) * 100)}%`;
      el.querySelector(".em-progtxt").textContent = `Syncing… ${sy.done} / ${sy.total} · ${sy.step || ""}`;
    } else skDraw();
    if (sy?.running) SK.syncTimer = setTimeout(skPollSync, 800);
  } catch { SK.syncTimer = setTimeout(skPollSync, 1500); }
}

// ---------------------------------------------------------------- Server
async function skPost(act, body) {
  const r = await fetch(`api/${act}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pack: SK.slug, ...body }) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.ok) throw new Error(j.error || `Failed (${r.status})`);
  return j;
}
async function skDo(act, body, after) {
  try { const j = await skPost(act, body); SK.msg = ""; if (after) after(j); } catch (err) { SK.msg = `× ${err.message}`; }
  await skLoad();
}
async function skUpload(files) {
  files = files.filter((f) => f.size);
  if (!files.length || !SK.data?.pack) return;
  let last = "", failed = [];
  for (const [i, f] of files.entries()) {
    SK.msg = `Adding… ${i + 1} / ${files.length} · ${f.name}`;
    const note = document.querySelector("#skRoot .em-syncnote"); if (note) note.textContent = SK.msg;
    try {
      const r = await fetch(`api/upload?pack=${encodeURIComponent(SK.slug)}&name=${encodeURIComponent(f.name || "pasted.png")}`, { method: "POST", body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) throw new Error(j.error || `Could not add (${r.status})`);
      last = j.item.id;
    } catch (err) { failed.push(`${f.name}: ${err.message}`); }
    if (i % 3 === 2) await skLoad();
  }
  SK.msg = failed.length ? `× ${failed.slice(0, 2).join(" / ")}${failed.length > 2 ? ` and ${failed.length - 2} more` : ""}` : "";
  if (last) { SK.sel = last; SK.edit = null; }
  await skLoad();
}

function skSelect(id) {
  if (SK.sel === id) return;
  if (SK.edit) { clearTimeout(SK.saveTimer); skCommit(); }
  SK.sel = id; SK.vt = 0; SK.arm = "";
  document.querySelectorAll(".sk-tile").forEach((r) => r.setAttribute("aria-selected", String(r.dataset.id === id)));
  const right = $("#skEdit"), x = skItem(id);
  if (!right || !x) { skDraw(); return; }
  right.innerHTML = skEditor(x, SK.data);
  const wrap = $("#skStageWrap"); if (wrap) wrap.innerHTML = skStageHtml(x);
  skPlaceStage();
}

// ---------------------------------------------------------------- Events
function skBind() {
  if (SK.bound) return;
  SK.bound = true;
  const inSk = (e) => e.target.closest?.("#skRoot");
  document.addEventListener("click", (e) => {
    if (SK.menu && !e.target.closest?.(".sk-pwrap")) { skMenu(false); if (!inSk(e)) return; }
    if (!inSk(e)) return;
    const t = e.target;
    if (t.closest("#skPackBtn")) { skMenu(!SK.menu); return; }
    const pi = t.closest("[data-sk-pack]");
    if (pi) { SK.menu = false; if (pi.dataset.skPack !== SK.slug) { SK.slug = pi.dataset.skPack; SK.sel = ""; SK.edit = null; SK.msg = ""; skLoad(); } else skDraw(); return; }
    if (t.closest("#skPackRen")) { SK.renamingPack = true; skDraw(); const el = $("#skPackRename"); el?.focus(); el?.select(); return; }
    if (t.closest(".em-menu")) return;
    const tile = t.closest(".sk-tile");
    if (tile) { if (!SK.skipClick) skSelect(tile.dataset.id); return; }
    const pv = t.closest("[data-sk-pv]");
    if (pv) { SK.preview = pv.dataset.skPv; skRemember(); skDraw(); return; }
    if (t.closest("#skFix")) { SK.msg = "Re-rendering…"; skDraw(); skDo("rerender-bad", {}, (j) => { SK.msg = `✓ Re-rendered ${j.count}`; }); return; }
    if (t.closest("#skSetup")) { SK.botOpen = true; const d = $("#skBot"); d.open = true; d.scrollIntoView({ block: "center" }); d.querySelector(SK.data.telegram.token ? "#skFind" : ".sk-token")?.focus(); return; }
    const x = skItem();
    if (t.closest("#skLock") && x) { skToggleLock(x); return; }
    if (t.closest("#skHold") && x) { skDo("update", { id: x.id, fields: { hold: !x.hold } }); return; }
    if (t.closest("#skRm") && x) {
      if (SK.arm !== x.id) { SK.arm = x.id; skDraw(); setTimeout(() => { if (SK.arm === x.id) { SK.arm = ""; skDraw(); } }, 5000); return; }
      SK.arm = ""; SK.edit = null; clearTimeout(SK.saveTimer); skDo("remove", { ids: [x.id] }); return;
    }
    if (t.closest("#skPlay")) { skToggle(); return; }
    const stp = t.closest("[data-sk-step]");
    if (stp) { skStep(Number(stp.dataset.skStep)); return; }
    const mk = t.closest("[data-sk-mark]");
    if (mk) { skMark(mk.dataset.skMark); return; }
    const shp = t.closest("[data-sk-shape]");
    if (shp && x) {
      const k = shp.dataset.skShape, c = skCur(x), sw = x.sw || 512, sh = x.sh || 512;
      if (k === "free") { const [cw, ch] = skCanvas(sw, sh, c.shape, c.ratio); if (c.shape !== "free") skSet({ shape: "free", ratio: Math.round((cw / ch) * 1e4) / 1e4 }); }
      else skSet({ shape: k, fit: k === "orig" ? "contain" : "cover", zoom: 1, x: 0, y: 0 });
      return;
    }
    const fit = t.closest("[data-sk-fit]");
    if (fit) { skSet({ fit: fit.dataset.skFit, zoom: 1, x: 0, y: 0 }); return; }
    if (t.closest("#skCenter")) { skSet({ x: 0, y: 0 }); return; }
    const lg = t.closest("[data-sk-long]");
    if (lg && x) { if (x.lock) { skLockedNote(); return; } skDo("update", { id: x.id, fields: { long: lg.dataset.skLong } }); return; }
    const ky = t.closest("[data-sk-key]");
    if (ky && x) { skSet({ key: { mode: ky.dataset.skKey, keep: !!skCur(x).key.keep } }); return; }
    if (t.closest("#skKeyAuto") && x) { skSet({ key: { mode: skCur(x).key.mode, keep: !!skCur(x).key.keep } }); return; }
    const emo = t.closest("[data-sk-emo]");
    if (emo && x) { skDo("update", { id: x.id, fields: { emoji: emo.dataset.skEmo } }); return; }
    if (t.closest("#skExport")) {
      SK.busy = "export"; SK.msg = ""; skDraw();
      skDo("export", { allVideo: true }, () => { SK.msg = "✓ Exported to export/ (folder opened). Order and emoji are in list.txt"; }).finally(() => { SK.busy = ""; skDraw(); });
      return;
    }
    if (t.closest("#skSyncClear")) { skDo("sync-clear", {}); return; }
    const rv = t.closest("[data-sk-reveal]");
    if (rv) { skPost("reveal", { dir: rv.dataset.skReveal }).catch(() => {}); return; }
    if (t.closest("#skFind")) { SK.msg = "Searching…"; skDraw(); skDo("owner-find", {}, (j) => { SK.people = j.people; }); return; }
    const ow = t.closest("[data-sk-owner]");
    if (ow) { skDo("owner", { id: Number(ow.dataset.skOwner), name: ow.dataset.name }, () => { SK.people = null; }); return; }
    if (t.closest("#skSync")) { SK.msg = ""; skDo("sync", {}, () => skPollSync()); }
  });
  document.addEventListener("focusout", (e) => {
    if (e.target.id === "skPackRename") skPackRenameDone(e.target, true);
  });
  document.addEventListener("toggle", (e) => { if (e.target.id === "skBot") SK.botOpen = e.target.open; }, true);
  document.addEventListener("input", (e) => {
    if (!inSk(e)) return;
    const t = e.target, x = skItem(); if (!x) return;
    if (t.id === "skZoom") skSet({ zoom: Number(t.value) / 100 });
    else if (t.id === "skRate") skSet({ rate: 2 ** Number(t.value) });
    else if (t.id === "skTol") skSet({ key: { ...skCur(x).key, tol: Number(t.value) } });
    else if (t.id === "skChoke") skSet({ key: { ...skCur(x).key, choke: Number(t.value) } });
    else if (t.id === "skView") { SK.view = Number(t.value) / 100; skRemember(); skPlaceStage(); }
  });
  document.addEventListener("change", (e) => {
    if (!inSk(e)) return;
    const t = e.target;
    if (t.id === "skFile") { skUpload([...t.files]); t.value = ""; return; }
    if (t.id === "skKeep") { const x = skItem(); if (x) skSet({ key: { ...skCur(x).key, keep: t.checked } }); return; }
    if (t.id === "skName") { skDo("meta", { name: t.value }); return; }
    if (t.id === "skEmoji" && SK.sel) skDo("update", { id: SK.sel, fields: { emoji: t.value } });
  });
  document.addEventListener("submit", (e) => {
    if (e.target.id === "skToken") {
      e.preventDefault();
      const token = e.target.elements.token.value.trim();
      if (token) skDo("token", { token }, (j) => { SK.people = null; SK.msg = `✓ Connected to @${j.bot}`; });
      return;
    }
    if (e.target.id !== "skNew" && e.target.id !== "skFirst") return;
    e.preventDefault();
    const title = e.target.elements.title.value.trim();
    if (title) { SK.menu = false; skDo("new", { title }, (j) => { SK.slug = j.slug; SK.sel = ""; SK.edit = null; }); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.id === "skPackRename") {
      if (e.key === "Enter") { e.preventDefault(); skPackRenameDone(e.target, true); }
      else if (e.key === "Escape") { e.preventDefault(); skPackRenameDone(e.target, false); }
      return;
    }
      if (SK.menu && e.key === "Escape") { skMenu(false); $("#skPackBtn")?.focus(); return; }
    if (e.target.id === "skAdd" && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); $("#skFile").click(); return; }
    if (!SK.sel || e.metaKey || e.ctrlKey || e.altKey) return;
    const tg = e.target, typing = tg.matches?.("select, textarea, input:not([type=range]):not([type=checkbox])") || tg.isContentEditable;
    if (typing) return;
    const x = skItem(); if (!x) return;
    const d = e.shiftKey ? 10 : 1, c = skCur(x);
    if (x.kind === "video") {
      if (e.key === " " && !tg.matches?.("button, input")) { e.preventDefault(); skToggle(); return; }
      if (e.key === ",") { skStep(-1); return; }
      if (e.key === ".") { skStep(1); return; }
      if (e.key === "i" || e.key === "I") { skMark("start"); return; }
      if (e.key === "o" || e.key === "O") { skMark("end"); return; }
    }
    if (e.key === "h" || e.key === "H") { skDo("update", { id: x.id, fields: { hold: !x.hold } }); return; }
    if (e.key === "l" || e.key === "L") { skToggleLock(x); return; }
    const mv = { ArrowLeft: [-d, 0], ArrowRight: [d, 0], ArrowUp: [0, -d], ArrowDown: [0, d] }[e.key];
    if (mv) { e.preventDefault(); skSet({ x: c.x + mv[0], y: c.y + mv[1] }); }
    else if (e.key === "+" || e.key === "=") skSet({ zoom: c.zoom * 1.05 });
    else if (e.key === "-") skSet({ zoom: c.zoom / 1.05 });
  });
  const scrub = (e) => {
    const { bar, h } = SK.scrub, x = skItem(), r = bar.getBoundingClientRect();
    const t = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * x.sdur;
    if (h === "start") { skSet({ start: t }); skSeek(skCur(x).start); }
    else if (h === "end") { skSet({ end: t }); skSeek(skCur(x).end); }
    else skSeek(t);
  };
  document.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const bar = e.target.closest?.("#skBar");
    if (bar && skItem()?.sdur) { SK.scrub = { bar, h: e.target.closest(".em-h")?.dataset.h || "" }; bar.setPointerCapture(e.pointerId); scrub(e); return; }
    const st = e.target.closest?.("#skStage"), x = skItem();
    if (st && x && x.lock) { skLockedNote(); return; }
    const hd = st && x && e.target.closest(".sk-h");
    if (hd) { e.preventDefault(); skCropStart(e, hd.dataset.skH, x); st.setPointerCapture(e.pointerId); st.style.cursor = getComputedStyle(hd).cursor; st.classList.add("drag"); st.focus({ preventScroll: true }); return; }
    if (st && x) { const c = skCur(x); SK.drag = { px: e.clientX, py: e.clientY, x: c.x, y: c.y }; st.setPointerCapture(e.pointerId); st.classList.add("drag"); st.focus({ preventScroll: true }); return; }
    const tile = e.target.closest?.(".sk-sheet:not(.sk-held) .sk-tile");
    if (tile) SK.tdrag = { id: tile.dataset.id, px: e.clientX, py: e.clientY, on: false, over: null };
  });
  const clearMarks = () => document.querySelectorAll(".sk-tile.drop-before, .sk-tile.drop-after").forEach((el) => el.classList.remove("drop-before", "drop-after"));
  document.addEventListener("pointermove", (e) => {
    if (SK.scrub) { scrub(e); return; }
    if (SK.drag?.crop) { skCropMove(e); return; }
    if (SK.drag) { const k = skK(); skSet({ x: SK.drag.x + (e.clientX - SK.drag.px) / k, y: SK.drag.y + (e.clientY - SK.drag.py) / k }); return; }
    const d = SK.tdrag; if (!d) return;
    if (!d.on) {
      if (Math.hypot(e.clientX - d.px, e.clientY - d.py) < 7) return;
      d.on = true; document.querySelector(`.sk-tile[data-id="${CSS.escape(d.id)}"]`)?.classList.add("dragging"); $("#skPanel")?.classList.add("sorting");
    }
    clearMarks(); d.over = null;
    const el = document.elementFromPoint(e.clientX, e.clientY)?.closest?.(".sk-sheet:not(.sk-held) .sk-tile");
    if (el && el.dataset.id !== d.id) {
      const r = el.getBoundingClientRect(), side = e.clientX < r.left + r.width / 2 ? "before" : "after";
      el.classList.add(`drop-${side}`); d.over = { id: el.dataset.id, side };
    }
  });
  const up = () => {
    SK.scrub = null;
    if (SK.drag) {
      const crop = SK.drag.crop, st = $("#skStage"); SK.drag = null;
      if (st) { st.classList.remove("drag"); st.style.cursor = ""; }
      if (crop && st && !SK.redraw) { st.classList.add("settle"); setTimeout(() => st.classList.remove("settle"), 240); skPlaceStage(); }
    }
    const d = SK.tdrag; SK.tdrag = null;
    if (d?.on) {
      SK.skipClick = true; setTimeout(() => { SK.skipClick = false; }, 0);
      clearMarks(); document.querySelector(".sk-tile.dragging")?.classList.remove("dragging"); $("#skPanel")?.classList.remove("sorting");
      if (d.over) {
        const ids = SK.data.pack.items.filter((x) => !x.hold).map((x) => x.id).filter((i) => i !== d.id);
        ids.splice(ids.indexOf(d.over.id) + (d.over.side === "after" ? 1 : 0), 0, d.id);
        SK.redraw = false; skDo("reorder", { ids }); return;
      }
    }
    if (SK.redraw) { SK.redraw = false; skDraw(); }
  };
  document.addEventListener("pointerup", up);
  document.addEventListener("pointercancel", up);
  document.addEventListener("wheel", (e) => {
    const st = e.target.closest?.("#skStage"), x = skItem(); if (!st || !x) return;
    if (!(e.ctrlKey || e.metaKey || e.altKey)) return;
    e.preventDefault();
    if (x.lock) { skLockedNote(); return; }
    skSet({ zoom: skCur(x).zoom * Math.exp(-e.deltaY * 0.0015) });
  }, { passive: false });
  window.addEventListener("resize", () => { skPlaceStage(); });
  requestAnimationFrame(skTick);
  for (const ev of ["dragenter", "dragover"]) document.addEventListener(ev, (e) => {
    if (!inSk(e) || !$("#skPanel") || ![...(e.dataTransfer?.types || [])].includes("Files")) return;
    e.preventDefault(); $("#skPanel").classList.add("over");
  });
  document.addEventListener("dragleave", (e) => { const r = inSk(e); if (r && !r.contains(e.relatedTarget)) $("#skPanel")?.classList.remove("over"); });
  document.addEventListener("drop", (e) => {
    if (!inSk(e) || !$("#skPanel") || !e.dataTransfer?.files?.length) return;
    e.preventDefault(); $("#skPanel").classList.remove("over"); skUpload([...e.dataTransfer.files]);
  });
  document.addEventListener("paste", (e) => {
    if (!SK.data?.pack || e.target.matches?.("input, textarea")) return;
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); skUpload(files); }
  });
}

skRender();
