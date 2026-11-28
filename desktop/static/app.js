"use strict";

const byId = (id) => document.getElementById(id);
const clone = (value) => JSON.parse(JSON.stringify(value));
function equal(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every(key => Object.hasOwn(b, key) && equal(a[key], b[key]));
}
const sources = {
  cpu: "CPU 使用率", ram: "内存使用率", disk: "磁盘使用率",
  network: "上下行网速", net_down: "网络下载", net_up: "网络上传", clock: "系统时间",
  codex_primary: "Codex 主窗口", codex_secondary: "Codex 次窗口",
  claude_primary: "Claude 短周期额度", claude_secondary: "Claude 长周期额度",
  deepseek_cny_total_balance: "DeepSeek 可用余额 · CNY", deepseek_usd_total_balance: "DeepSeek 可用余额 · USD"
};
const palette = ["#84dfb4", "#79c3f8", "#c5a1ef", "#f4ca86"];
const maxPages = 8;
const maxCards = 4;
const providerNames = { codex: "ChatGPT / Codex", claude: "Claude Code", antigravity: "Antigravity", minimax: "MiniMax", deepseek:"DeepSeek" };
const providerColors = { codex: "#85d6ad", claude: "#eda68b", antigravity: "#85c3ed", minimax: "#efc27f", deepseek:"#83adff" };
const typeDrafts = new WeakMap();
const accountModes = new WeakMap();
const accountStyles = new WeakMap();
const sourceWindowDrafts = new WeakMap();
const quotaStyles = {bar:"进度条", ring:"圆环", number:"大数字"};
function activePage() {
  return state.layout?.pages?.[state.page];
}

function pageItems(page) {
  if (page.type === "weather") return [];
  if (page.type === "metrics") return page.cards;
  if (page.type === "mixed") return page.items;
  return page.providers.map(provider => ({provider, ...page.overrides?.[provider]}));
}

function writeItems(page, items, type = page.type) {
  if (type === "metrics" && items.some(item => item.provider)) type = "mixed";
  if (type === "accounts" && items.some(item => item.metric)) type = "mixed";
  delete page.cards;
  delete page.items;
  delete page.providers;
  delete page.overrides;
  page.type = type;
  if (type === "weather") return;
  if (type === "mixed") page.items = items;
  else if (type === "metrics") page.cards = items;
  else {
    page.providers = items.map(item => item.provider);
    const styles = {...accountStyles.get(page)};
    for (const {provider, ...style} of items) {
      if (Object.keys(style).length) styles[provider] = style;
      else delete styles[provider];
    }
    accountStyles.set(page, styles);
    setProviders(page, page.providers);
    if (items.length > 1) accountModes.set(page, {multiple: true, previous: []});
  }
}
const modes = { preview: "仅在电脑预览", usb: "USB 串口", wifi: "Wi-Fi 局域网" };
function knownSources() {
  const metrics = state.live?.metrics || {};
  const entries = Object.entries(metrics);
  return entries.length
    ? Object.fromEntries(entries.map(([key, metric]) => [key, metric.label || sources[key] || key]))
    : sources;
}

function refreshMetricControls() {
  const page = activePage();
  if (!page) return;
  refreshAccountReadings();
  const items = pageItems(page);
  const catalog = knownSources();
  for (const row of byId("cards").querySelectorAll(".metric-row")) {
    const card = items[Number(row.dataset.index)];
    const metric = state.live?.metrics?.[card.metric];
    const options = row.querySelector(".metric-source");
    const available = { ...catalog };
    if (!Object.hasOwn(available, card.metric)) available[card.metric] = sources[card.metric] || card.metric;
    const listKey = JSON.stringify(available);
    if (options.dataset.listKey !== listKey) {
      options.replaceChildren(...Object.entries(available).map(([key, name]) => new Option(name, key)));
      options.value = card.metric;
      options.dataset.listKey = listKey;
    }
    const info = row.querySelector(".reading");
    const reading = metric ? [metric.value, metric.detail].filter(Boolean).join(" · ") : "";
    info.textContent = reading;
    info.hidden = !reading;
  }
}
const state = {
  live: null, layout: null, savedLayout: null, connection: null, savedConnection: null,
  serviceOnline: false, savingLayout: false, savingConnection: false, provisioning: false,
  manualPreview: false, routePending: false, startup: null, startupPending: false,
  writeVersion: 0, polling: false, previewRunning: false, previewPending: false,
  previewVersion: 0, previewTimer: null, previewUrl: null, previewRotation: null, noticeTimer: null, page: 0,
  exiting: false, exited: false, displayDraft: {}, savingDisplay: false, displayTarget: null,
  displayGeneration: 0, displayEditVersion: 0, displayTimer: null, displayError: "", displaySaved: false
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function field(label, control) {
  const wrap = element("label", "field");
  wrap.append(element("span", "", label), control);
  return wrap;
}

function input(type, value, limit) {
  const control = element("input");
  control.type = type;
  control.value = value || "";
  if (limit) control.maxLength = limit;
  return control;
}

function select(entries, value) {
  const control = element("select");
  for (const [key, name] of Object.entries(entries)) control.add(new Option(name, key));
  control.value = value;
  return control;
}

function button(text, action, className = "button small") {
  const control = element("button", className, text);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function notice(text, error = false) {
  clearTimeout(state.noticeTimer);
  const box = byId("notice");
  box.textContent = text;
  box.className = error ? "error" : "";
  box.hidden = false;
  if (!error) state.noticeTimer = setTimeout(() => { box.hidden = true; }, 6000);
}

async function api(path, body, image = false, cancel) {
  const timeouts = { provision:65000, "wifi-scan":30000, "minimax-connection":30000, "deepseek-connection":30000, "weather-search":30000 };
  const timeout = AbortSignal.timeout(timeouts[path] || 15000);
  const options = { cache: "no-store", signal: cancel ? AbortSignal.any([cancel, timeout]) : timeout };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json", "X-Panel-Client": "editor" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/" + path, options);
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    throw Object.assign(new Error(result.error || "电脑服务返回 HTTP " + response.status), {status:response.status});
  }
  return image ? response.blob() : response.json();
}

function errorText(error) {
  if (error.name === "TimeoutError") return "请求超时，请检查电脑服务与设备连接。";
  if (error instanceof TypeError) return "无法访问电脑服务，请检查它是否正在运行。";
  return error.message;
}

function connectionChanged() {
  return state.manualPreview || !equal(state.connection, state.savedConnection);
}

function controlBinding() {
  if (!Array.isArray(state.live?.devices)) return {};
  return {deviceId:state.live.selectedDeviceId ?? null, controlEpoch:state.live.controlEpoch};
}

function mirrorQuery(fields) {
  const query = new URLSearchParams(fields);
  if (Number.isInteger(mirror.binding.controlEpoch)) query.set("controlEpoch",mirror.binding.controlEpoch);
  return query;
}

function deviceAcceptsControls() {
  const status = state.live?.status;
  if (!status?.connected || (status.connectionState && status.connectionState !== "connected")) return false;
  if (!Array.isArray(state.live.devices)) return true;
  const times = [status.lastProbeAt,status.lastAckAt].filter(validDeviceTime);
  return !times.length || times.some(value=>freshDeviceTime(value,status,Date.now()/1000));
}

function updateControls() {
  const dirty = state.layout && !equal(state.layout, state.savedLayout);
  byId("dirty-text").textContent = dirty ? "有未保存更改" : "";
  byId("save-layout").disabled = !dirty || !state.serviceOnline || state.savingLayout || state.savingConnection;
  byId("undo").disabled = !dirty || state.savingLayout;
  const page = activePage();
  byId("add-page").disabled = !page || state.layout.pages.length >= maxPages;
  const full = !page || page.type === "weather" || pageItems(page).length >= maxCards;
  byId("add-card").disabled = full;
  byId("add-account").disabled = full;
  byId("save-connection").disabled = !state.connection || !connectionChanged()
    || !state.serviceOnline || state.savingConnection || state.provisioning || state.savingDisplay;
  syncProvisionTarget();
  byId("exit-app").disabled = !state.serviceOnline || state.exiting || state.provisioning || state.startupPending
    || state.savingConnection || state.savingLayout || state.savingDisplay;
  byId("login-startup").disabled = !state.serviceOnline || !state.startup?.available || state.startup.blockedByWindows
    || state.startupPending || state.exiting;
  renderDeviceRoster();
  renderDisplay();
}

function setService(online) {
  const recovered = online && !state.serviceOnline;
  state.serviceOnline = online;
  if (!online) {
    correctLocalGesture();
    cancelMirrorTween();
    mirror.pose = null;
  }
  byId("service-text").textContent = online ? "电脑服务在线" : "电脑服务离线";
  renderStatus();
  updateControls();
  if (recovered && !byId("connection-view").hidden) void syncStartup();
}

const mirror = { preference:"live", allowDirty:false, target:null, binding:{}, generation:null, meta:null, etag:"", epoch:0, timer:null,
  request:null, gesture:null, intentPage:null, intentUntil:0, commands:Promise.resolve(), pending:0,
  interaction:0, afterSave:null, canvas:null, clockSecond:null, controllable:null, legacyDelay:0,
  layers:new Map(), calibrate:false, fallbackUntil:0, sync:null, pose:null, tween:null,
  resources:null, local:null, paintedSequence:null, boardSequence:null, resourceVersion:null, readNumber:0, fresh:false };

const reduceMirrorMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
reduceMirrorMotion?.addEventListener?.("change", event => { if (event.matches) cancelMirrorTween(); });

function userScreenAction() {
  mirror.interaction++;
  mirror.afterSave = null;
}

const panelAppNames = {functions:"功能菜单", mouse:"模拟鼠标"};
const panelSurfaceNames = {data:"数据页", settings:"设置页", waiting:"等待页", transition:"切换中", none:"尚无画面", ...panelAppNames};

function canControlMirror() {
  return !!mirror.target && !!mirror.meta && !panelAppNames[mirror.meta.surface] && state.serviceOnline && deviceAcceptsControls() &&
    !(mirror.meta.surface === "transition" && mirror.pose?.recipe?.kind === "functions") &&
    !state.savingConnection && !state.routePending && equal(mirror.binding,controlBinding()) &&
    state.live.generation === mirror.generation && mirror.meta.generation === mirror.generation &&
    mirror.meta.pages === state.savedLayout?.pages?.length && sameDevice(mirror.target, state.savedConnection);
}

function refreshPager() {
  if (!state.layout) return;
  const physical = !!mirror.target;
  const total = physical ? mirror.meta?.pages : state.layout.pages.length;
  const controllable = canControlMirror();
  const app = physical && panelAppNames[mirror.meta?.surface];
  const page = physical ? total ? mirror.meta.page : null : state.page;
  byId("page-indicator").textContent = app || (Number.isInteger(page) ? page+1 : "—") + " / " + (total || "—");
  byId("page-cycle").textContent = app ? "请在小屏上操作" : physical ? (mirror.allowDirty ? "控制小屏上已保存的页面" : "滑动或点按画面可控制小屏") :
    drawerOpen ? "预览设置仅在电脑生效 · 上滑收起" : "左右翻页，顶边下拉打开设置";
  byId("prev-page").disabled = physical ? !controllable || total < 2 : state.page === 0;
  byId("next-page").disabled = physical ? !controllable || total < 2 : state.page === total-1;
  byId("mirror-drawer").hidden = !physical;
  byId("mirror-drawer").disabled = !controllable;
  byId("mirror-drawer").textContent = mirror.meta?.surface === "settings" ? "收起设置" : "打开设置";
  byId("prev-page").setAttribute("aria-label",physical ? "小屏上一页" : "预览上一页");
  byId("next-page").setAttribute("aria-label",physical ? "小屏下一页" : "预览下一页");
  const editingDraft = !equal(state.layout, state.savedLayout);
  for (const [i,tab] of [...byId("card-pages").children].entries()) {
    tab.disabled = physical && !controllable && !editingDraft;
    if (i === state.page && !tab.disabled) tab.setAttribute("aria-current","page");
    else tab.removeAttribute("aria-current");
  }
}

function setScreenGeometry(rotation) {
  const landscape = rotation === 90 || rotation === 270;
  previewScreen.parentElement.classList.toggle("landscape", landscape);
  byId("preview-resolution").textContent = landscape ? "448 × 368 px" : "368 × 448 px";
}

function updateBackgroundLabel(theme) {
  const label = byId("background-label");
  if (label) label.textContent = theme === "light" ? "深色背景" : "背景";
}

function updateScreenSource() {
  const data = state.live;
  const dirty = !equal(state.layout, state.savedLayout);
  if (!dirty) mirror.allowDirty = false;
  const knownOffline = Array.isArray(data?.devices) && !data.status?.connected && !!data.selectedDeviceId;
  const compatible = data && (Number.isInteger(data.status?.display?.mirror) || knownOffline) && Number.isInteger(data.generation) &&
    ["usb","wifi"].includes(data.connection?.mode) && sameDevice(data.connection, state.savedConnection);
  const target = compatible && (!dirty || mirror.allowDirty) && mirror.preference === "live" ? data.connection : null;
  if (target && !data.status?.connected) {
    correctLocalGesture();
    cancelMirrorTween();
    mirror.pose = null;
    mirror.request?.abort();
    mirror.meta = null;
  }
  const source = byId("screen-source");
  source.options[0].disabled = !compatible;
  source.value = target ? "live" : "draft";
  byId("screen-heading").textContent = target ? "小屏实时画面" : dirty ? "未保存布局预览" : "布局预览";
  byId("screen-clock-label").textContent = target ? "真机画面更新" : "电脑预览更新";
  for (const label of document.querySelectorAll(".draft-option")) label.hidden = !!target;
  for (const control of document.querySelectorAll(".live-option")) control.hidden = !target;
  byId("mirror-calibrate").disabled = mirror.calibrate || !state.serviceOnline || !data?.status?.connected;
  if ((target === null && mirror.target === null) ||
      (target && sameDevice(target, mirror.target) && data.generation === mirror.generation &&
       equal(controlBinding(),mirror.binding))) {
    if (target && !data.status?.connected) showPausedMirror();
    return;
  }
  mirror.epoch++;
  clearTimeout(mirror.timer);
  mirror.request?.abort();
  mirror.request = null;
  mirror.target = target ? clone(target) : null;
  mirror.binding = target ? controlBinding() : {};
  mirror.generation = target ? data.generation : null;
  mirror.meta = mirror.gesture = mirror.intentPage = null;
  mirror.canvas = mirror.clockSecond = mirror.controllable = null;
  mirror.legacyDelay = 0;
  mirror.calibrate = false;
  mirror.fallbackUntil = 0;
  mirror.sync = null;
  clearMirrorLayers();
  byId("mirror-calibrate").title = "用小屏当前的完整画面校准";
  delete previewScreen.dataset.mirrorSequence;
  mirror.commands = Promise.resolve();
  mirror.pending = 0;
  mirror.etag = "";
  state.previewVersion++;
  state.previewPending = false;
  state.previewRotation = null;
  state.previewTheme = null;
  if (pageSlide) finishPageSlide(pageSlide);
  swipeStart = null;
  settleDrawer(false);
  clearTimeout(state.previewTimer);
  byId("preview-image").textContent = target ? "正在读取小屏画面…" : "正在生成布局预览…";
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  previewScreen.classList.toggle("live-screen", !!target);
  previewScreen.style.filter = target || previewValues.brightness === 100 ? "" : "brightness("+previewValues.brightness+"%)";
  previewScreen.setAttribute("aria-label",target ? "小屏实时画面。左右翻页，向下键打开设置，Escape 收起设置。" :
    "布局预览。左右翻页，顶边下拉打开预览设置。");
  byId("sample-time").textContent = "—";
  byId("preview-state").textContent = target ? "正在连接真机画面" : "正在生成布局预览";
  if (target && !data.status?.connected) showPausedMirror();
  refreshPager();
}

function showPausedMirror() {
  const text = state.live?.status?.connectionState === "switching" ? "正在切换连接" : "小屏已断开";
  byId("preview-dot").className = "dot disconnected";
  byId("preview-state").textContent = text + (mirror.canvas ? " · 保留上次画面" : "");
  if (!mirror.canvas) byId("preview-image").textContent = text;
  refreshPager();
}

function queueMirror(delay=0) {
  clearTimeout(mirror.timer);
  if (!mirror.target || mirror.request || !state.serviceOnline || !state.live?.status?.connected ||
      byId("layout-view").hidden || document.hidden || state.exited) return;
  if (delay > 0) mirror.timer = setTimeout(readMirror, delay);
  else void readMirror();
}

function clearMirrorLayers() {
  removeLocalGesture();
  clearGestureResources();
  mirror.paintedSequence = null;
  mirror.boardSequence = mirror.resourceVersion = null;
  mirror.fresh = false;
  cancelMirrorTween();
  mirror.pose = null;
  for (const bitmap of mirror.layers.values()) bitmap.close();
  mirror.layers.clear();
}

function restartMirror(calibrate) {
  if (!mirror.target) return;
  mirror.request?.abort();
  mirror.request = null;
  mirror.calibrate = calibrate;
  mirror.fallbackUntil = 0;
  mirror.sync = null;
  mirror.etag = "";
  clearMirrorLayers();
  byId("mirror-calibrate").disabled = calibrate;
  byId("preview-state").textContent = calibrate ? "正在读取真机画面校准…" : "正在切换同步方式…";
  queueMirror();
}

byId("mirror-mode").addEventListener("change", () => restartMirror(false));
byId("mirror-calibrate").addEventListener("click", () => restartMirror(true));

function clearGestureResources() {
  const resources = mirror.resources;
  if (!resources) return;
  resources.controller.abort();
  clearTimeout(resources.timer);
  mirror.resources = null;
}

function prefetchGestureResources(version, meta) {
  mirror.resourceVersion = version;
  if (!version || version === "0" || byId("mirror-mode").value !== "replica" || !canControlMirror()) {
    clearGestureResources();
    return;
  }
  const local = mirror.local;
  const predicted = local && local.phase !== "correcting" ? (local.released && local.commit ? local.chain.intent?.to : local) : null;
  const page = predicted?.page ?? meta.page, surface = predicted?.surface ?? meta.surface;
  const ahead = page !== meta.page || (predicted && meta.surface === "transition");
  if (!["data","settings"].includes(surface)) return;
  const key = [mirror.epoch,version,page,surface,meta.rotation,meta.theme,!!ahead].join("/");
  if (mirror.resources?.key === key) return;
  clearGestureResources();
  const resources = {key,page,controller:new AbortController(),timer:null,items:{},attempt:0};
  mirror.resources = resources;
  const {signal} = resources.controller;
  const width = meta.rotation%180 ? 448 : 368, height = meta.rotation%180 ? 368 : 448;
  const query = mirrorQuery({generation:mirror.generation,page,rotation:meta.rotation,theme:meta.theme});
  if (ahead) query.set("lookahead","1");
  async function loadItems(cachedOnly) {
    const res = await fetch("/api/gesture-layers?"+query+(cachedOnly ? "&cached=1" : ""),{signal,cache:"no-store"});
    if (!res.ok) throw new Error("手势图层尚未准备好");
    const items = await res.json();
    signal.throwIfAborted();
    resources.items = items;
    const ids = [...new Set([items.data,items.settings,items.previous?.id,items.next?.id].filter(Boolean))];
    await Promise.all(ids.map(async id => {
      await mirrorLayer(id,meta.generation,width,height,signal);
      if (!signal.aborted) loadLocalDestination();
    }));
    return items;
  }
  async function load() {
    let complete = false;
    try {
      // Publish the locally available pages before a cold read of the board's settings.
      let items = await loadItems(true);
      if (!items.settings && !ahead) items = await loadItems(false);
      complete = items.data && items.settings && (meta.pages<2 || (items.previous?.id && items.next?.id));
    } catch { /* Retry while the device is publishing its assets. */ }
    if (!signal.aborted && !complete && resources.attempt < 3) {
      resources.timer = setTimeout(load,[300,800,1800][resources.attempt++]);
    }
  }
  void load();
}

function copyGestureLayer(source, width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width; canvas.height = height;
  canvas.getContext("2d",{alpha:false}).drawImage(source,0,0);
  return canvas;
}

function loadLocalDestination() {
  const g = mirror.local;
  if (!g || g.confirmed || g.phase === "correcting") return;
  const resources = mirror.resources, items = resources?.items;
  if (g.needsOrigin && items && resources.page === g.page) {
    const image = mirror.layers.get(g.width+"/"+(g.surface==="settings" ? items.settings : items.data));
    if (image) {
      g.origin = copyGestureLayer(image,g.width,g.height);
      g.needsOrigin = false;
      paintLocalGesture(g);
    }
  }
  const option = g.direction > 0 ? items?.next : items?.previous;
  if (resources?.page === g.page && g.axis === "page" && Number.isInteger(option?.page) &&
      option.page>=0 && option.page<g.pages && !g.released && g.destination!==option.page) {
    g.destination = option.page;
    g.targetImage = null;
    g.requestedId = null;
  }
  if (g.targetImage) return;
  if (g.backLayer) {
    const destination = g.axis==="page" ? {page:g.destination,surface:"data"} :
      {page:g.page,surface:g.surface==="data"?"settings":"data"};
    if (sameStop(destination,g.backStop)) {
      g.targetImage = g.backLayer;
      paintLocalGesture(g);
      return;
    }
  }
  if (!items) return;
  let id;
  if (resources.page === g.page) {
    if (g.axis === "page" && option?.page !== g.destination) return;
    id = g.axis === "page" ? option?.id : g.surface === "settings" ? items.data : items.settings;
  } else if (g.axis === "page" && resources.page === g.destination) id = items.data;
  const bitmap = mirror.layers.get(g.width+"/"+id);
  if (!bitmap) {
    if (typeof id === "string" && g.requestedId !== id) {
      g.requestedId = id;
      mirrorLayer(id,g.generation,g.width,g.height,g.controller.signal).then(()=>{
        if (mirror.local === g) loadLocalDestination();
      }).catch(()=>{});
    }
    return;
  }
  g.targetImage = copyGestureLayer(bitmap,g.width,g.height);
  paintLocalGesture(g);
}

function setLocalPhase(g, phase) {
  g.phase = phase;
  previewScreen.dataset.localGesture = phase;
  byId("preview-state").hidden = true;
  const hint = byId("gesture-status");
  hint.hidden = false;
  hint.textContent = {dragging:"正在拖动",settling:g.commit ? "等待小屏确认" : "正在返回",
    waiting:"等待小屏确认",correcting:"正在对齐小屏画面"}[phase];
}

function removeLocalGesture() {
  const g = mirror.local;
  if (!g) return;
  mirror.local = null;
  if (mirror.gesture === g) mirror.gesture = null;
  g.controller.abort();
  cancelAnimationFrame(g.raf);
  clearTimeout(g.timer);
  g.fade?.cancel();
  g.overlay.remove();
  delete previewScreen.dataset.localGesture;
  byId("gesture-status").hidden = true;
  byId("preview-state").hidden = false;
  if (mirror.paintedSequence !== null) previewScreen.dataset.mirrorSequence = mirror.paintedSequence;
}

function paintLocalGesture(g) {
  const ctx = g.overlay.getContext("2d",{alpha:false}), p = Math.round(g.position);
  const w = g.width, h = g.height, dest = g.targetImage;
  ctx.fillStyle = g.theme === "light" ? "#fff" : state.savedLayout?.pages[g.destination ?? g.page]?.background || "#10181d";
  ctx.fillRect(0,0,w,h);
  if (g.axis === "page") {
    ctx.drawImage(g.origin,-g.direction*p,0);
    if (dest) ctx.drawImage(dest,g.direction*(w-p),0);
  } else if (g.surface === "settings") {
    if (dest) ctx.drawImage(dest,0,0);
    ctx.drawImage(g.origin,0,-p);
  } else {
    ctx.drawImage(g.origin,0,0);
    if (dest) ctx.drawImage(dest,0,p-h);
    else {
      ctx.fillStyle = g.theme === "light" ? "#f7f7f7" : "#202a2e";
      ctx.fillRect(0,0,w,p);
    }
  }
}

function animateLocalGesture(g, end, phase, done) {
  cancelAnimationFrame(g.raf);
  setLocalPhase(g,phase);
  const start = g.position, at = performance.now();
  const duration = reduceMirrorMotion?.matches ? 0 : Math.min(165,65+105*Math.abs(end-start)/g.span);
  function step(now) {
    if (mirror.local !== g || g.phase !== phase) return;
    const t = duration ? Math.min(1,Math.max(0,(now-at)/duration)) : 1;
    g.position = start+(end-start)*(1-(1-t)**3);
    paintLocalGesture(g);
    if (t === 1) done();
    else g.raf = requestAnimationFrame(step);
  }
  if (start===end || !duration) step(at+duration);
  else g.raf = requestAnimationFrame(step);
}

function correctLocalGesture() {
  const g = mirror.local;
  if (!g || g.phase === "correcting") return;
  g.chain.cancelled = true;
  if (mirror.gesture?.chain === g.chain) mirror.gesture = null;
  clearTimeout(g.timer);
  cancelAnimationFrame(g.raf);
  // Fade onto the continuously updated authoritative canvas, even if a different page won.
  setLocalPhase(g,"correcting");
  if (reduceMirrorMotion?.matches || document.hidden || !g.overlay.animate) { removeLocalGesture(); return; }
  g.fade = g.overlay.animate([{opacity:1},{opacity:0}],{duration:95,fill:"forwards",easing:"ease-out"});
  g.fade.onfinish = () => { if (mirror.local === g) removeLocalGesture(); };
}

function sameStop(a,b) { return a.page === b.page && a.surface === b.surface; }

function verifyGestureIntent(chain, intent) {
  if (mirror.local?.chain !== chain || chain.intent !== intent || chain.cancelled || intent.confirmed || mirror.calibrate) return;
  mirror.fresh = true;
  mirror.request?.abort();
  mirror.request = null;
  queueMirror();
}

function armGestureDeadline(g) {
  clearTimeout(g.timer);
  const intent = g.chain.intent;
  if (intent && !intent.confirmed && Number.isFinite(intent.deadline)) {
    g.timer = setTimeout(()=>{
      if (mirror.local!==g || g.chain.intent!==intent || intent.confirmed) return;
      if (intent.finalProbe != null) { correctLocalGesture(); return; }
      intent.finalProbe = mirror.readNumber;
      intent.deadline = performance.now()+800;
      verifyGestureIntent(g.chain,intent);
      armGestureDeadline(g);
    },Math.max(0,intent.deadline-performance.now()));
  }
}

function reconcileLocalGesture(meta, readNumber, started, fresh) {
  const g = mirror.local;
  if (!g || g.phase === "correcting") return;
  if (meta.rotation !== g.rotation || meta.theme !== g.theme || meta.generation !== g.generation ||
      meta.pages !== g.pages || !canControlMirror()) { correctLocalGesture(); return; }
  const chain = g.chain, intent = chain.intent;
  if (!intent) { if (!sameStop(g,meta)) correctLocalGesture(); return; }
  if (sameStop(meta,intent.to)) {
    if (intent.ackRead == null || readNumber <= intent.ackRead) return;
    // When rapid commands lead back to the same still frame, allow the panel's
    // pending animation to settle before treating an unchanged sequence as final.
    if (intent.ambiguous && !intent.confirmed && mirror.boardSequence === intent.initialSeq &&
        (!fresh || started < intent.ackAt+280)) return;
    intent.confirmed = true;
    clearTimeout(g.timer);
    if (g.released && g.commit) {
      g.confirmed = true;
      g.targetImage = copyGestureLayer(mirror.canvas,g.width,g.height);
    }
    if (g.phase === "waiting") removeLocalGesture();
    return;
  }
  if (intent.confirmed) { correctLocalGesture(); return; }
  if (intent.finalProbe != null && fresh && readNumber>intent.finalProbe && meta.surface!=="transition") {
    correctLocalGesture(); return;
  }
  if (chain.ops.some(op=>sameStop(meta,op.from) || sameStop(meta,op.to))) return;
  if (meta.surface === "transition") {
    const recipe = mirror.pose?.recipe;
    if (chain.ops.some(op=>op.from.page === meta.page && (!recipe || recipe.kind === "page" ||
        (op.axis === "drawer" ? recipe.kind === "drawer" : recipe.kind === "slide" &&
          (recipe.direction===op.direction || g.pages===2))))) return;
  }
  correctLocalGesture();
}

function trackLocalGesture(g,event) {
  if (g.surface === "settings" && !g.axis && state.live?.status?.display?.intervalSlider) {
    const x = (g.clientX-g.rect.left)*g.width/g.rect.width, y = (g.clientY-g.rect.top)*g.height/g.rect.height;
    const dx = (event.clientX-g.clientX)*g.width/g.rect.width, dy = (event.clientY-g.clientY)*g.height/g.rect.height;
    const rails = g.width > g.height ? [126,195] : [147,247];
    if (x >= 17 && x < g.width-17 && Math.abs(dx) >= 6 && Math.abs(dx)*3 > Math.abs(dy)*4) {
      g.rangeY ??= rails.find(rail => Math.abs(y-rail) <= 18);
    }
    if (g.rangeY !== undefined) return false;
  }
  if (!g.localEnabled || g.released || g.chain.cancelled || (mirror.local && mirror.local !== g && mirror.local !== g.prior)) return false;
  if (!canControlMirror() || mirror.meta.rotation !== g.rotation || mirror.meta.theme !== g.theme ||
      mirror.meta.generation !== g.generation || ((!g.chain.intent || g.chain.intent.confirmed) && !sameStop(mirror.meta,g))) return false;
  const dx = (event.clientX-g.clientX)*g.width/g.rect.width, dy = (event.clientY-g.clientY)*g.height/g.rect.height;
  if (!g.axis) {
    const open = g.surface === "settings", top = (g.clientY-g.rect.top)*g.height/g.rect.height <= 56;
    if ((open || top) && (open ? -dy : dy)>=7 && Math.abs(dy)>Math.abs(dx)*1.25) g.axis="drawer";
    else if (!open && g.pages>1 && Math.abs(dx)>=7 && Math.abs(dx)>Math.abs(dy)*1.25) g.axis="page";
    else return false;
    if (mirror.target.mode === "usb") void api("gesture-start",{target:clone(mirror.target),generation:g.generation,...mirror.binding}).catch(()=>{});
    cancelMirrorTween();
    g.span = g.axis === "page" ? g.width : g.height;
    // Continue from the preceding gesture's intended endpoint, even while its
    // absolute command and the physical display are still catching up.
    let seed = g.seed;
    if (g.prior && mirror.local === g.prior) {
      seed = g.prior.commit ? g.prior.targetImage : g.prior.origin;
      if (!seed) {
        g.prior.position = g.prior.span;
        paintLocalGesture(g.prior);
        seed = g.prior.overlay;
        g.needsOrigin = true;
      }
      removeLocalGesture();
    }
    g.origin = copyGestureLayer(seed || mirror.canvas,g.width,g.height);
    g.prior = g.seed = null;
    g.controller = new AbortController();
    g.overlay = document.createElement("canvas");
    g.overlay.id = "mirror-gesture"; g.overlay.dataset.gesturePreview = "";
    g.overlay.width = g.width; g.overlay.height = g.height;
    g.overlay.setAttribute("aria-hidden","true");
    previewScreen.append(g.overlay);
    mirror.local = g;
    armGestureDeadline(g);
    delete previewScreen.dataset.mirrorSequence;
    setLocalPhase(g,"dragging");
  }
  if (g.axis==="page") {
    const direction = dx<0 ? 1 : -1;
    if (!g.direction || (direction !== g.direction && Math.abs(dx)>=7)) {
      g.direction = direction;
      g.destination = (g.page+direction+g.pages)%g.pages;
      g.targetImage = null;
      g.requestedId = null;
      g.samples = [{t:g.directionChanged ? g.sampledAt : g.time,y:0}];
      g.directionChanged = true;
    }
  }
  g.position = Math.min(g.span,Math.max(0,g.axis==="page" ? -dx*g.direction : g.surface==="settings" ? -dy : dy));
  trackMotion(g.position,event.timeStamp,g);
  loadLocalDestination();
  paintLocalGesture(g);
  return true;
}

function releaseLocalGesture(g,event,cancelled=false) {
  const flick = flickDirection(g.samples,event.timeStamp);
  const commit = !cancelled && (flick ? flick>0 : g.position>=g.span/2);
  g.released = true;
  g.commit = commit;
  if (commit) {
    const from={page:g.page,surface:g.surface};
    const to=g.axis==="page" ? {page:g.destination,surface:"data"} :
      {page:g.page,surface:g.surface==="settings"?"data":"settings"};
    const intent = {from,to,axis:g.axis,direction:g.direction,
      initialSeq:mirror.boardSequence,ambiguous:g.chain.ops.length>0 && sameStop(mirror.meta,to)};
    g.chain.ops.push(intent);
    if (g.chain.ops.length > 24) g.chain.ops.shift();
    g.chain.intent = g.intent = intent;
    armGestureDeadline(g);
    if (mirror.resourceVersion) prefetchGestureResources(mirror.resourceVersion,mirror.meta);
  }
  animateLocalGesture(g,commit ? g.span : 0,"settling",()=>{
    if (!g.chain.intent || g.chain.intent.confirmed) removeLocalGesture();
    else setLocalPhase(g,"waiting");
  });
  if (!commit) return;
  controlScreen(g.axis==="page" ? {action:"page",page:g.destination} : {action:"drawer",open:g.surface!=="settings"},g);
}

function mirrorHeaders(headers) {
  function number(key) {
    const raw = headers.get("X-Panel-"+key);
    return raw !== null && /^\d+$/.test(raw) ? Number(raw) : NaN;
  }
  const meta = {generation:number("Generation"), page:number("Page"), pages:number("Pages"),
    rotation:number("Rotation"), surface:headers.get("X-Panel-Surface"), theme:headers.get("X-Panel-Theme")};
  if (!Number.isInteger(meta.generation) || !Number.isInteger(meta.pages) || meta.pages>maxPages ||
      !Number.isInteger(meta.page) || meta.page >= Math.max(1,meta.pages) || ![0,90,180,270].includes(meta.rotation) ||
      !Object.hasOwn(panelSurfaceNames,meta.surface) ||
      !["dark","light"].includes(meta.theme)) throw new Error("小屏返回了无效的画面信息");
  return meta;
}

async function mirrorLayer(id, generation, width, height, signal) {
  if (typeof id !== "string" || !id.length || id.length > 256) throw new Error("无效的小屏图层标识");
  const layers = mirror.layers;
  const key = width+"/"+id;
  if (layers.has(key)) {
    const bitmap = layers.get(key);
    layers.delete(key);
    layers.set(key, bitmap);
    return bitmap;
  }
  const query = mirrorQuery({generation,id});
  const result = await fetch("/api/screen-layer?"+query, {signal,cache:"no-store"});
  if (!result.ok) throw new Error("小屏图层已更新");
  const bitmap = await createImageBitmap(await result.blob());
  if (signal.aborted || bitmap.width !== width || bitmap.height !== height) {
    bitmap.close();
    throw new Error("小屏图层尺寸或来源已变更");
  }
  if (layers.has(key)) {
    bitmap.close();
    return layers.get(key);
  }
  if (layers.size >= 12) {
    const items = mirror.resources?.items;
    const pinned = new Set([items?.previous?.id,items?.next?.id,items?.settings,items?.data].map(id=>width+"/"+id));
    const oldest = [...layers.keys()].find(key=>!pinned.has(key));
    layers.get(oldest).close();
    layers.delete(oldest);
  }
  layers.set(key,bitmap);
  return bitmap;
}

function cancelMirrorTween(settle=true) {
  const tween = mirror.tween;
  if (!tween) return;
  mirror.tween = null;
  cancelAnimationFrame(tween.id);
  if (settle) tween.finish();
}

function mirrorStartExtent(previous, recipe, meta, span) {
  if (!previous || !recipe || recipe.kind === "page" || recipe.extent === 0 || recipe.extent === span ||
      meta.surface !== "transition" || meta.rotation !== previous.meta.rotation || meta.theme !== previous.meta.theme ||
      meta.generation !== previous.meta.generation || reduceMirrorMotion?.matches ||
      typeof requestAnimationFrame !== "function" || typeof cancelAnimationFrame !== "function") return null;
  if (previous.layer === recipe.base) return 0;
  if (previous.layer === recipe.sheet) return span;
  const last = previous.recipe;
  if (!last || last.kind !== recipe.kind || last.base !== recipe.base || last.sheet !== recipe.sheet ||
      last.direction !== recipe.direction || previous.meta.page !== meta.page) return null;
  // A reversal can arrive mid-interpolation. Stay within the two confirmed positions.
  const low = Math.min(last.extent, recipe.extent), high = Math.max(last.extent, recipe.extent);
  return Math.max(low, Math.min(high, previous.drawn));
}

function presentMirrorFrame(canvas, base, sheet, recipe, meta, headers) {
  const ctx = canvas.getContext("2d", {alpha:false}), width = canvas.width, height = canvas.height;
  const target = recipe?.extent ?? 0, span = recipe?.kind === "slide" ? width : height;
  const from = mirrorStartExtent(mirror.pose, recipe, meta, span);
  const layer = recipe?.kind === "page" ? recipe.base : headers.get("X-Panel-Layer");
  const pose = {recipe,meta,layer,drawn:target};
  cancelMirrorTween(false);
  mirror.pose = pose;
  function draw(extent) {
    pose.drawn = extent;
    if (recipe?.kind === "slide") {
      const shift = -recipe.direction*extent;
      ctx.drawImage(base,shift,0);
      ctx.drawImage(sheet,shift+recipe.direction*width,0);
    } else {
      ctx.drawImage(base,0,0);
      if (recipe?.kind === "drawer") ctx.drawImage(sheet,0,extent-height);
      else if (recipe?.kind === "functions") ctx.drawImage(sheet,0,height-extent);
    }
  }
  function finish() {
    draw(target);
    mirror.paintedSequence = headers.get("X-Panel-Sequence") || "";
    if (!mirror.local) previewScreen.dataset.mirrorSequence = mirror.paintedSequence;
    const second = Math.floor(Date.now()/1000);
    if (second !== mirror.clockSecond) {
      mirror.clockSecond = second;
      byId("sample-time").textContent = new Date(second*1000).toLocaleTimeString("zh-CN",{hour12:false});
    }
  }
  if (from === null || Math.abs(target-from) < 2) { finish(); return; }
  draw(from);
  mirror.paintedSequence = null;
  delete previewScreen.dataset.mirrorSequence;
  const start = performance.now();
  const tween = {id:0,finish};
  mirror.tween = tween;
  function tick(now) {
    if (mirror.tween !== tween) return;
    const progress = Math.min(1, Math.max(0, (now-start)/48));
    const extent = Math.round(from+(target-from)*progress);
    if (extent === target) {
      mirror.tween = null;
      finish();
    } else {
      if (extent !== pose.drawn) draw(extent);
      tween.id = requestAnimationFrame(tick);
    }
  }
  tween.id = requestAnimationFrame(tick);
}

async function paintMirror(response, meta, signal) {
  const width = meta.rotation%180 ? 448 : 368, height = meta.rotation%180 ? 368 : 448;
  let base, sheet, recipe;
  const logical = response.headers.get("Content-Type")?.startsWith("application/json");
  const lastMeta = mirror.pose?.meta;
  if (!logical || meta.surface !== "transition" || meta.rotation !== lastMeta?.rotation ||
      meta.theme !== lastMeta?.theme || meta.generation !== lastMeta?.generation) cancelMirrorTween();
  try {
    if (logical) {
      recipe = await response.json();
      if (!["page","drawer","functions","slide"].includes(recipe.kind) ||
          (recipe.kind !== "page" && (!Number.isInteger(recipe.extent) || recipe.extent < 0 ||
            recipe.extent > (recipe.kind === "slide" ? width : height))) ||
          (recipe.kind === "slide" && ![1,-1].includes(recipe.direction))) throw new Error("无效的小屏动作");
      if (recipe.kind === "page" || recipe.extent === 0 || recipe.extent === (recipe.kind === "slide" ? width : height))
        cancelMirrorTween();
      const layer = id => mirrorLayer(id,mirror.generation,width,height,signal);
      if (recipe.kind === "page" || recipe.base === recipe.sheet) {
        base = await layer(recipe.base);
        sheet = base;
      } else {
        [base,sheet] = await Promise.all([layer(recipe.base),layer(recipe.sheet)]);
      }
    } else {
      base = await createImageBitmap(await response.blob());
      if (base.width !== width || base.height !== height) throw new Error("小屏画面尺寸发生变化");
    }
    if (signal.aborted) return;
    const canvas = mirror.canvas || document.createElement("canvas");
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    presentMirrorFrame(canvas,base,sheet,recipe,meta,response.headers);
    if (!mirror.canvas) {
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", "微雪小屏实时画面");
      byId("preview-image").replaceChildren(canvas);
      mirror.canvas = canvas;
    }
  } finally {
    if (!logical) base?.close();
  }
}

async function readMirror() {
  if (!mirror.target || mirror.request || byId("layout-view").hidden || document.hidden || state.exited) return;
  const epoch = mirror.epoch, controller = new AbortController();
  mirror.request = controller;
  const readNumber = ++mirror.readNumber, started = performance.now(), fresh = mirror.fresh;
  mirror.fresh = false;
  const signal = AbortSignal.any([controller.signal,AbortSignal.timeout(10000)]);
  const calibrate = mirror.calibrate;
  const mode = performance.now() < mirror.fallbackUntil ? "full" : byId("mirror-mode").value;
  let delay = 0;
  try {
    if (!state.serviceOnline || !state.live?.status?.connected) throw new Error("小屏连接中断");
    const query = mirrorQuery({wait:1,generation:mirror.generation,mode});
    if (calibrate) query.set("calibrate","1");
    if (fresh) query.set("fresh","1");
    const response = await fetch("/api/screen?"+query, {
      cache:"no-store", signal,
      headers:mirror.etag && !calibrate && !fresh ? {"If-None-Match":mirror.etag} : {}
    });
    if (epoch !== mirror.epoch || controller.signal.aborted) return;
    if (!response.ok && response.status !== 304) {
      const failure = await response.json().catch(() => ({}));
      throw new Error(failure.error || "暂时无法读取真机画面");
    }
    const meta = mirrorHeaders(response.headers);
    const sync = response.headers.get("X-Panel-Sync") || "";
    const logical = response.headers.get("Content-Type")?.startsWith("application/json");
    if (calibrate && (response.status === 304 || logical)) throw new Error("小屏尚未返回完整校准画面");
    if (response.status !== 304) {
      try {
        await paintMirror(response, meta, signal);
        signal.throwIfAborted();
      } catch (error) {
        if (!logical || signal.aborted) throw error;
        // An asset can expire while this tab is loading it. Resume from the panel's pixels.
        controller.abort();
        correctLocalGesture();
        cancelMirrorTween();
        mirror.pose = null;
        mirror.meta = mirror.sync = null;
        mirror.etag = "";
        mirror.fallbackUntil = performance.now()+3000;
        byId("preview-state").textContent = "正在读取完整镜像以恢复同步…";
        refreshPager();
        return;
      }
      if (epoch !== mirror.epoch) return;
      if (calibrate && sync === "calibrated") {
        byId("mirror-calibrate").title = "上次真机校准 "+new Date().toLocaleTimeString("zh-CN",{hour12:false});
        notice("已按小屏当前画面校准。");
      }
      mirror.legacyDelay = 0;
    } else if (response.headers.get("X-Panel-Wait") !== "1") {
      // Older desktop services return 304 immediately.
      mirror.legacyDelay = Math.min(240, mirror.legacyDelay + 40);
      delay = mirror.legacyDelay;
    }
    mirror.etag = response.headers.get("ETag") || mirror.etag;
    const changed = !equal(mirror.meta, meta);
    mirror.meta = meta;
    const resume = mirror.afterSave;
    if (resume && (panelAppNames[meta.surface] || performance.now() > resume.deadline || !sameDevice(resume.target, mirror.target) || resume.deviceId !== mirror.binding.deviceId ||
        !equal(resume.layout, state.savedLayout) || !equal(state.layout,state.savedLayout))) {
      mirror.afterSave = null;
    } else if (resume && resume.generation === meta.generation && canControlMirror() && meta.surface === "data") {
      mirror.afterSave = null;
      if (meta.page === 0 && resume.page < meta.pages && resume.page !== meta.page)
        controlScreen({action:"page",page:resume.page});
    }
    if (mirror.intentPage === meta.page && !mirror.pending) mirror.intentPage = null;
    const controllable = canControlMirror();
    if (controllable && state.page !== meta.page && equal(state.layout,state.savedLayout)) {
      state.page = meta.page;
      renderLayout();
    }
    if (changed || controllable !== mirror.controllable || mirror.sync !== sync) {
      mirror.controllable = controllable;
      mirror.sync = sync;
      previewScreen.dataset.theme = meta.theme;
      setScreenGeometry(meta.rotation);
      updateBackgroundLabel(meta.theme);
      refreshPager();
      byId("preview-dot").className = "dot live";
      const label = {replica:"状态副本已同步",full:"完整镜像已同步",calibrated:"已与真机校准"}[sync] || "真机画面已同步";
      byId("preview-state").textContent = controllable || panelAppNames[meta.surface] ? label : "小屏正在同步布局";
      byId("preview-state").removeAttribute("title");
    }
    mirror.boardSequence = response.headers.get("X-Panel-Sequence");
    reconcileLocalGesture(meta, readNumber, started, fresh);
    prefetchGestureResources(response.headers.get("X-Panel-Gestures"),meta);
  } catch (error) {
    if (epoch !== mirror.epoch || controller.signal.aborted) return;
    cancelMirrorTween();
    mirror.pose = null;
    delay = 1100;
    correctLocalGesture();
    byId("preview-dot").className = "dot offline";
    byId("preview-state").textContent = mirror.canvas ? "保留上次真机画面" : "等候真机画面";
    byId("preview-state").title = errorText(error);
    if (calibrate) notice("校准未完成，请重试。"+errorText(error), true);
    mirror.meta = null;
    refreshPager();
  } finally {
    if (controller === mirror.request) {
      mirror.request = null;
      if (calibrate && !controller.signal.aborted) {
        mirror.calibrate = false;
        byId("mirror-calibrate").disabled = !state.serviceOnline || !state.live?.status?.connected;
      }
      queueMirror(delay);
    }
  }
}

function controlScreen(fields, local=null) {
  userScreenAction();
  if (mirror.local && !local) correctLocalGesture();
  if (!canControlMirror()) { if (local) correctLocalGesture(); return; }
  const epoch = mirror.epoch;
  const body = {target:clone(mirror.target), generation:mirror.generation, ...mirror.binding, ...fields};
  if (fields.action === "page") mirror.intentPage = fields.page;
  mirror.pending++;
  mirror.commands = mirror.commands.then(async () => {
    if (epoch !== mirror.epoch || !canControlMirror() ||
        (local && (mirror.local?.chain !== local.chain || local.chain.cancelled))) return;
    // A newer page command is absolute. An unopened settings target still
    // needs the preceding page command if it lands on that page.
    if (local && local.intent !== local.chain.intent && (fields.action !== "page" ||
        local.chain.intent.axis !== "drawer" || local.chain.intent.to.page !== fields.page)) return;
    await api("screen-control", body);
    mirror.intentUntil = performance.now()+1500;
    if (local && !local.chain.cancelled && local.chain.intent === local.intent) {
      const intent = local.intent;
      intent.ackRead = mirror.readNumber;
      intent.ackAt = performance.now();
      intent.deadline = intent.ackAt+(body.target.mode==="usb" ? 2400 : 1700);
      if (mirror.local?.chain === local.chain) armGestureDeadline(mirror.local);
      verifyGestureIntent(local.chain,intent);
      if (intent.ambiguous) setTimeout(()=>verifyGestureIntent(local.chain,intent),295);
    }
  }).catch(error => {
    if (epoch === mirror.epoch) {
      if (local && (mirror.local?.chain !== local.chain || local.chain.cancelled)) return;
      if (local && local.chain.intent !== local.intent &&
          !(fields.action==="page" && local.chain.intent.axis==="drawer" && local.chain.intent.to.page===fields.page)) return;
      mirror.intentPage = null;
      notice(errorText(error), true);
      if (local) correctLocalGesture();
    }
  }).finally(() => {
    if (epoch !== mirror.epoch) return;
    if (--mirror.pending === 0) {
      queueMirror();
    }
  });
}

function remoteStep(direction) {
  if (!canControlMirror()) return;
  const count=mirror.meta.pages;
  const from=(mirror.pending || performance.now() < mirror.intentUntil) ? mirror.intentPage ?? mirror.meta.page : mirror.meta.page;
  controlScreen({action:"page",page:(from+direction+count)%count});
}

function schedulePreview(changed = false) {
  if (!state.layout || state.exited || byId("layout-view").hidden) return;
  updateScreenSource();
  if (mirror.target) { queueMirror(); return; }
  const preference = byId("preview-angle").value;
  const liveAngle = state.serviceOnline && state.live?.status?.connected ? state.live.status.settings?.rotation : 0;
  const rotation = Number(preference === "auto" ? liveAngle || 0 : preference);
  const themePreference = byId("preview-theme").value;
  const theme = themePreference === "auto" ? state.live?.status?.settings?.theme || "dark" : themePreference;
  updateBackgroundLabel(theme);
  if (state.previewTheme !== theme) {
    state.previewTheme = theme;
    previewScreen.dataset.theme = theme;
    changed = true;
    refreshWatchControls();
  }
  if (state.previewRotation !== rotation) {
    state.previewRotation = rotation;
    changed = true;
    setScreenGeometry(rotation);
    if (drawerOpen) refreshWatchControls();
  }
  if (changed) {
    state.previewVersion++;
    if (pageSlide) finishPageSlide(pageSlide);
    if (swipeStart?.axis === "page") swipeStart = null;
  }
  if (pageSlide) return;
  state.previewPending = true;
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(renderPreview, changed ? 180 : 0);
}

async function loadPageImage(index, cancel) {
  const blob = await api("preview?page=" + index + "&rotation=" + state.previewRotation + "&theme=" + state.previewTheme, state.layout, true, cancel);
  const img = new Image();
  img.alt = "第 " + (index + 1) + " 页屏幕预览";
  img.src = URL.createObjectURL(blob);
  try { await img.decode(); }
  catch (error) { URL.revokeObjectURL(img.src); throw error; }
  return img;
}

function showPageImage(img) {
  byId("preview-image").replaceChildren(img);
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = img.src;
  byId("preview-dot").className = "dot live";
  byId("preview-state").textContent = "实时预览";
  byId("preview-state").removeAttribute("title");
  byId("sample-time").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });
}

async function renderPreview() {
  if (mirror.target || pageSlide || state.previewRunning || !state.previewPending || byId("layout-view").hidden) return;
  state.previewPending = false;
  state.previewRunning = true;
  const version = state.previewVersion;
  try {
    const img = await loadPageImage(state.page);
    if (version !== state.previewVersion) { URL.revokeObjectURL(img.src); return; }
    showPageImage(img);
  } catch (error) {
    if (version === state.previewVersion) {
      byId("preview-dot").className = "dot offline";
      byId("preview-state").textContent = "预览暂停";
      byId("preview-state").title = errorText(error);
      if (!state.previewUrl) byId("preview-image").textContent = errorText(error);
    }
  } finally {
    state.previewRunning = false;
    if (state.previewPending) schedulePreview();
  }
}

function layoutChanged() {
  userScreenAction();
  updateControls();
  schedulePreview(true);
}

function defaultCard(cards = []) {
  const catalog = knownSources();
  const metric = Object.keys(catalog).find((key) => !cards.some((card) => card.metric === key)) || Object.keys(catalog)[0];
  return {metric, label: catalog[metric].slice(0, 24), color: palette[cards.length % palette.length]};
}

function cardAction(name, label, disabled, handler) {
  const control = button("", handler, "icon-btn" + (name === "trash" ? " danger" : ""));
  control.title = label;
  control.setAttribute("aria-label", label);
  control.disabled = disabled;
  control.append(icon(name));
  return control;
}

function renderLayout() {
  if (!state.layout?.pages?.length) return;
  const pages = state.layout.pages;
  state.page = Math.min(state.page, pages.length - 1);
  const page = activePage();
  renderPages();
  const name = input("text", page.name, 24);
  name.id = "page-name";
  name.addEventListener("input", () => {
    page.name = name.value;
    renderPages();
    layoutChanged();
  });
  const background = input("color", page.background);
  background.id = "page-background";
  background.addEventListener("input", () => { page.background = background.value; layoutChanged(); });
  const kind = select({ metrics: "自选指标", accounts: "AI 账号额度", mixed: "指标与账号混排", weather:"天气" }, page.type);
  kind.id = "page-type";
  kind.addEventListener("change", () => {
    const drafts = typeDrafts.get(page) || {};
    const items = pageItems(page);
    drafts[page.type] = items;
    let next = items;
    if (kind.value === "weather") {
      next = [];
      if (page.name === "新页面") page.name = "天气";
    } else if (page.type === "weather") {
      next = drafts[kind.value] || (kind.value === "accounts" ? [{provider:"codex"}] : [defaultCard()]);
    } else if (kind.value !== "mixed") {
      next = items.filter(item => kind.value === "accounts" ? item.provider : item.metric);
      if (!next.length) next = drafts[kind.value] || (kind.value === "accounts" ? [{provider:"codex"}] : [defaultCard()]);
    } else if (drafts.mixed) {
      const accepts = item => page.type === "metrics" ? item.metric : item.provider;
      const replacements = items.slice();
      let free = maxCards - items.length;
      next = drafts.mixed.flatMap(item => {
        if (accepts(item)) return replacements.splice(0, 1);
        if (free === 0) return [];
        free--;
        return [item];
      });
      next.push(...replacements);
    }
    typeDrafts.set(page, drafts);
    writeItems(page, next, kind.value);
    renderLayout();
    byId("page-type").focus();
    layoutChanged();
  });
  const backdropField = field("背景", background);
  backdropField.firstElementChild.id = "background-label";
  name.title = "仅在工作台中使用的页面名称";
  byId("layout-fields").replaceChildren(field("页面名称", name), field("内容类型", kind), backdropField);
  updateBackgroundLabel(mirror.meta?.theme || state.previewTheme);
  const actions = byId("page-actions");
  actions.replaceChildren(
    cardAction("up", "页面前移", state.page === 0, () => movePage(-1)),
    cardAction("down", "页面后移", state.page === pages.length - 1, () => movePage(1)),
    cardAction("trash", "删除当前页", pages.length === 1, () => {
      pages.splice(state.page, 1);
      state.page = Math.min(state.page, pages.length - 1);
      renderLayout();
      byId("card-pages").children[state.page]?.focus();
      layoutChanged();
    })
  );
  byId("content-heading").textContent = {accounts:"本页账号", metrics:"本页指标", mixed:"本页卡片", weather:"天气地点"}[page.type];
  byId("content-heading").nextElementSibling.hidden = page.type === "weather";
  if (page.type === "weather") {
    const details = element("p", "hint");
    details.id = "page-weather-location";
    const link = element("a", "text-link", "设置天气地点 →");
    link.href = "#weather";
    byId("cards").replaceChildren(details, link);
    renderWeatherLocation();
  } else if (page.type === "accounts") renderAccounts();
  else renderCards();
  updateControls();
}

function movePage(direction) {
  const pages = state.layout.pages;
  const target = state.page + direction;
  pages.splice(target, 0, pages.splice(state.page, 1)[0]);
  state.page = target;
  renderLayout();
  byId("card-pages").children[target]?.focus();
  layoutChanged();
}

function selectPage(index, direction = Math.sign(index - state.page)) {
  userScreenAction();
  if (mirror.target) {
    if (index < 0 || index >= state.layout.pages.length) return;
    if (equal(state.layout,state.savedLayout)) controlScreen({action:"page",page:index});
    else { state.page = index; renderLayout(); }
    return;
  }
  if (!state.layout || index === state.page || index < 0 || index >= state.layout.pages.length) return;
  if (state.exited) {
    state.page = index;
    renderLayout();
    return;
  }
  if (swipeStart?.axis === "page") swipeStart = null;
  settlePageSlide(beginPageSlide(index, direction), true);
}

function renderPages() {
  const pages = state.layout.pages;
  const tabs = byId("card-pages");
  const focusedTab = Array.from(tabs.children).indexOf(document.activeElement);
  byId("current-page-title").textContent = "第 " + (state.page + 1) + " 页";
  tabs.replaceChildren(...pages.map((page, index) => {
    const name = page.name.trim() || "未命名";
    const tab = button("", () => selectPage(index), "page-tab");
    tab.append(element("span", "page-position", String(index + 1)), element("span", "page-name", name));
    tab.setAttribute("aria-label", "第 " + (index + 1) + " 页，" + name);
    tab.title = name;
    if (index === state.page) tab.setAttribute("aria-current", "page");
    return tab;
  }));
  refreshPager();
  if (focusedTab >= 0) tabs.children[Math.min(focusedTab, pages.length - 1)]?.focus({preventScroll:true});
}

byId("add-page").addEventListener("click", () => {
  const pages = state.layout.pages;
  if (pages.length >= maxPages) return;
  const page = { name: "新页面", type: "metrics", background: activePage().background, cards: [defaultCard()] };
  pages.push(page);
  state.page = pages.length - 1;
  renderLayout();
  layoutChanged();
  byId("page-name").focus();
  byId("page-name").select();
});
byId("prev-page").addEventListener("click", () => mirror.target ? remoteStep(-1) : selectPage(state.page-1));
byId("next-page").addEventListener("click", () => mirror.target ? remoteStep(1) : selectPage(state.page+1));
byId("mirror-drawer").addEventListener("click", () => controlScreen({action:"drawer",open:mirror.meta?.surface !== "settings"}));
byId("screen-source").addEventListener("change", event => {
  userScreenAction();
  mirror.preference = event.target.value;
  mirror.allowDirty = mirror.preference === "live" && !equal(state.layout,state.savedLayout);
  schedulePreview(true);
});
byId("preview-angle").addEventListener("change", () => schedulePreview(true));
byId("preview-theme").addEventListener("change", () => schedulePreview(true));

const previewScreen = byId("screen");
const watchDrawer = byId("watch-drawer");
const previewValues = { brightness: 100, interval: 0 };
const previewRotations = [0, 90, 180, 270];
let drawerOpen = false;
let swipeStart = null;
let suppressWatchClick = false;
let previewCycle = null;
let pageSlide = null;

function beginPageSlide(index, direction) {
  if (pageSlide) finishPageSlide(pageSlide);
  // Freeze the old frame while the two sheets move together.
  state.previewVersion++;
  clearTimeout(state.previewTimer);
  state.previewPending = false;
  const viewport = byId("preview-image");
  const track = element("div", "page-track");
  const origin = element("div", "page-sheet");
  origin.append(...viewport.childNodes);
  const number = "第 " + (index + 1) + " 页";
  const target = element("div", "page-sheet", "正在加载" + number);
  target.style.left = direction * 100 + "%";
  target.style.backgroundColor = state.previewTheme === "light" ? "#fff" : state.layout.pages[index].background;
  track.append(origin, target);
  viewport.replaceChildren(track);
  const slide = {index, direction, track, origin, target, number, progress:0, extreme:0, returning:false,
    controller:new AbortController(), image:null, error:null, committed:false, settled:false};
  pageSlide = slide;
  loadPageImage(index, slide.controller.signal).then(img => {
    if (pageSlide !== slide) { URL.revokeObjectURL(img.src); return; }
    slide.image = img;
    target.replaceChildren(img);
    if (slide.settled) finishPageSlide(slide);
  }).catch(error => {
    if (pageSlide !== slide) return;
    slide.error = errorText(error);
    target.textContent = number + "预览暂不可用";
    if (slide.settled) finishPageSlide(slide);
  });
  return slide;
}

function finishPageSlide(slide) {
  pageSlide = null;
  slide.animation?.cancel();
  slide.controller.abort();
  const viewport = byId("preview-image");
  if (!slide.committed) {
    viewport.replaceChildren(...slide.origin.childNodes);
    if (slide.image) URL.revokeObjectURL(slide.image.src);
  } else if (slide.image) {
    showPageImage(slide.image);
  } else {
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = null;
    viewport.replaceChildren(...slide.target.childNodes);
    if (slide.error) {
      byId("preview-dot").className = "dot offline";
      byId("preview-state").textContent = "预览暂停";
      byId("preview-state").title = slide.error;
    }
  }
}

function settlePageSlide(slide, commit) {
  slide.committed = commit;
  if (commit) {
    state.page = slide.index;
    renderLayout();
    if (!slide.image) byId("preview-state").textContent = "正在加载" + slide.number;
  }
  const end = commit ? 1 : 0;
  const transform = value => "translateX(" + (-slide.direction * value * 100) + "%)";
  const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 1 :
    110 + 120 * Math.abs(end - slide.progress);
  slide.track.style.transform = transform(end);
  slide.animation = slide.track.animate([{transform:transform(slide.progress)}, {transform:transform(end)}],
    {duration, easing:"cubic-bezier(.22,.7,.25,1)"});
  slide.animation.onfinish = () => {
    if (pageSlide !== slide) return;
    slide.settled = true;
    if (!commit || slide.image || slide.error) finishPageSlide(slide);
  };
  schedulePreviewCycle();
}

function schedulePreviewCycle() {
  clearTimeout(previewCycle);
  if (mirror.target || state.exited || !previewValues.interval || drawerOpen) return;
  previewCycle = setTimeout(() => {
    if (!document.hidden && !byId("layout-view").hidden && !document.querySelector("dialog[open]") &&
        !document.querySelector(".editor-panel").contains(document.activeElement) &&
        !swipeStart && !pageSlide && state.layout?.pages.length > 1 && equal(state.layout, state.savedLayout)) {
      selectPage((state.page + 1) % state.layout.pages.length, 1);
    }
    schedulePreviewCycle();
  }, previewValues.interval * 1000);
}

function watchValue(key) {
  if (key === "theme") return state.previewTheme || "dark";
  return key === "rotation" ? state.previewRotation || 0 : previewValues[key];
}

function refreshWatchStatus() {
  const display = state.live?.status?.connected ? state.live.status.display : null;
  const minute = display?.clockMinute;
  const clock = byId("watch-clock");
  if (Number.isInteger(minute) && minute >= 0 && minute < 1440) {
    clock.textContent = [Math.floor(minute / 60), minute % 60].map(n => String(n).padStart(2,"0")).join(":");
    clock.title = "小屏时间";
  } else {
    clock.textContent = new Date().toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
    clock.title = "电脑预览时间";
  }
  const charge = display?.batteryPercent;
  const known = Number.isInteger(charge) && charge >= 0 && charge <= 100;
  byId("watch-battery").textContent = (display?.charging ? "⚡ " : "") + (known ? charge : "--") + "%";
  byId("watch-battery").title = known ? "小屏电量" : "小屏电量未知";
}

function refreshWatchControls() {
  refreshWatchStatus();
  byId("watch-level").value = previewValues.brightness + "%";
  byId("watch-brightness").value = previewValues.brightness;
  byId("watch-brightness").setAttribute("aria-valuetext", previewValues.brightness + "%");
  byId("watch-interval").value = previewValues.interval;
  const intervalText = previewValues.interval ? previewValues.interval + " 秒" : "0 秒 · 关闭";
  byId("watch-interval-value").value = intervalText;
  byId("watch-interval-value").toggleAttribute("data-off", previewValues.interval === 0);
  byId("watch-interval").setAttribute("aria-valuetext", intervalText);
  for (const control of watchDrawer.querySelectorAll("button[data-value]")) {
    const selected = control.dataset.value === String(watchValue(control.closest("[data-setting]").dataset.setting));
    control.setAttribute("aria-pressed", String(selected));
  }
  byId("watch-network").textContent = state.live?.status?.deviceIp || "仅电脑预览";
}

for (const choice of watchDrawer.querySelectorAll("[data-setting=theme] button")) {
  choice.addEventListener("click", () => {
    byId("preview-theme").value = choice.dataset.value;
    schedulePreview(true);
  });
}

byId("watch-brightness").addEventListener("input", event => {
  previewValues.brightness = Number(event.target.value);
  previewScreen.style.filter = "brightness(" + previewValues.brightness + "%)";
  refreshWatchControls();
});

byId("watch-interval").addEventListener("input", event => {
  previewValues.interval = Number(event.target.value);
  refreshWatchControls();
  schedulePreviewCycle();
});

{
  const row = element("div", "watch-row");
  row.dataset.setting = "rotation";
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", "旋转角度");
  row.append(element("span", "", "旋转角度"));
  const options = element("div", "watch-choices");
  for (const value of previewRotations) {
    const control = button(value + "°", () => {
      byId("preview-angle").value = String(value);
      schedulePreview(true);
      refreshWatchControls();
    }, "watch-option");
    control.dataset.value = value;
    options.append(control);
  }
  row.append(options);
  byId("watch-controls").append(row);
}

function positionDrawer(fraction) {
  watchDrawer.style.transform = "translateY(" + (fraction - 1) * 100 + "%)";
}

function settleDrawer(open) {
  drawerOpen = open;
  previewScreen.classList.remove("dragging-drawer");
  previewScreen.classList.toggle("drawer-open", open);
  watchDrawer.inert = !open;
  positionDrawer(open ? 1 : 0);
  byId("page-cycle").textContent = open ? "预览设置仅在电脑生效 · 上滑收起" : "左右翻页，顶边下拉打开设置";
  if (open) refreshWatchControls();
  schedulePreviewCycle();
}

previewScreen.addEventListener("keydown", (event) => {
  if (swipeStart) return;
  if (mirror.target) {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") remoteStep(event.key === "ArrowRight" ? 1 : -1);
    else if (["ArrowUp","ArrowDown","Escape"].includes(event.key)) controlScreen({action:"drawer",open:event.key === "ArrowDown"});
    else return;
    event.preventDefault();
    return;
  }
  if (event.key === "ArrowDown" && !drawerOpen) {
    event.preventDefault();
    settleDrawer(true);
    byId("watch-title").focus();
  } else if (drawerOpen && (event.key === "Escape" || (event.key === "ArrowUp" && !event.target.matches("input[type=range]")))) {
    event.preventDefault();
    settleDrawer(false);
    previewScreen.focus();
  } else if (!drawerOpen && (event.key === "ArrowLeft" || event.key === "ArrowRight") && state.layout?.pages.length > 1) {
    event.preventDefault();
    const direction = event.key === "ArrowRight" ? 1 : -1;
    selectPage((state.page + direction + state.layout.pages.length) % state.layout.pages.length, direction);
  }
});

previewScreen.addEventListener("pointerdown", event => {
  if (!event.isPrimary || event.button !== 0 || !state.layout || state.exited || swipeStart) return;
  if (mirror.target) {
    if (mirror.local?.confirmed || mirror.local?.phase === "correcting") removeLocalGesture();
    const prior = mirror.local;
    if (!canControlMirror() || mirror.gesture || (prior && !prior.released)) return;
    const landscape = mirror.meta.rotation%180 !== 0;
    const stop = prior?.chain.intent?.to || mirror.meta;
    mirror.gesture = {id:event.pointerId, rect:previewScreen.getBoundingClientRect(), 
      clientX:event.clientX, clientY:event.clientY, time:event.timeStamp, ...mirror.meta,
      page:stop.page,surface:stop.surface,prior,seed:prior?.commit ? prior.targetImage : prior?.origin,
      backLayer:prior?.origin,backStop:prior && {page:prior.page,surface:prior.surface},
      chain:prior?.chain || {ops:[],intent:null,cancelled:false},
      width:landscape?448:368,height:landscape?368:448,position:0,
      localEnabled:(!!mirror.resources || !!prior) && !!mirror.canvas && byId("mirror-mode").value === "replica" &&
        !mirror.calibrate && ["data","settings"].includes(stop.surface) && typeof requestAnimationFrame === "function",
      sampledAt:event.timeStamp,samples:[{t:event.timeStamp,y:0}]};
    previewScreen.setPointerCapture(event.pointerId);
    return;
  }
  suppressWatchClick = false;
  if (drawerOpen && event.target.matches("#watch-drawer input[type=range]")) return;
  const rect = previewScreen.getBoundingClientRect();
  const logicalHeight = rect.width > rect.height ? 368 : 448;
  swipeStart = {id:event.pointerId, x:event.clientX, y:event.clientY, height:rect.height, width:rect.width,
    scale:logicalHeight / rect.height, logicalHeight, sampledAt:event.timeStamp, startedAt:event.timeStamp,
    samples:[{t:event.timeStamp, y:drawerOpen ? logicalHeight : 0}],
    fromTop:(event.clientY - rect.top) / rect.height <= 48 / logicalHeight, axis:null};
  // Capture on the pressed control so a tap can still activate a drawer button.
  (event.target.closest("#watch-drawer button") || previewScreen).setPointerCapture(event.pointerId);
});

function trackMotion(y, time, gesture=swipeStart) {
  const samples = gesture.samples;
  const last = samples[samples.length - 1];
  if (y !== last.y) {
    if (gesture.sampledAt - last.t >= 16) samples.push({t:gesture.sampledAt, y:last.y});
    samples.push({t:time, y});
    if (samples.length > 16) samples.splice(0, samples.length - 16);
  }
  gesture.sampledAt = time;
}

function dragPreview(event) {
  if (mirror.gesture?.id === event.pointerId) {
    trackLocalGesture(mirror.gesture,event);
    return;
  }
  if (!swipeStart || swipeStart.id !== event.pointerId) return;
  const dx = event.clientX - swipeStart.x;
  const dy = event.clientY - swipeStart.y;
  const height = swipeStart.logicalHeight;
  if (!swipeStart.axis) {
    const displacement = drawerOpen ? -dy : dy;
    if ((drawerOpen || swipeStart.fromTop) && Math.round(displacement * swipeStart.scale) >= 8 && displacement * 3 > Math.abs(dx) * 4) {
      swipeStart.axis = "drawer";
      previewScreen.classList.add("dragging-drawer");
      refreshWatchControls();
    } else if (!drawerOpen && state.layout.pages.length > 1 && Math.round(Math.abs(dx) * swipeStart.scale) >= 8 &&
        Math.abs(dx) * 3 > Math.abs(dy) * 4) {
      swipeStart.axis = "page";
      swipeStart.samples = [{t:swipeStart.startedAt, y:0}];
      const direction = dx < 0 ? 1 : -1;
      const total = state.layout.pages.length;
      beginPageSlide((state.page + direction + total) % total, direction);
    }
  }
  if (swipeStart.axis === "page") {
    const slide = pageSlide;
    slide.progress = Math.max(0, Math.min(1, -slide.direction * dx / swipeStart.width));
    const position = Math.round(slide.progress * swipeStart.width * swipeStart.scale);
    if (slide.returning ? position < slide.extreme : position > slide.extreme) slide.extreme = position;
    else if (Math.abs(position - slide.extreme) >= 12) {
      slide.returning = !slide.returning;
      slide.extreme = position;
    }
    trackMotion(position, event.timeStamp);
    slide.track.style.transform = "translateX(" + (-slide.direction * slide.progress * 100) + "%)";
  } else {
    const visible = Math.max(0, Math.min(height, (drawerOpen ? height : 0) + Math.round(dy * swipeStart.scale)));
    trackMotion(visible, event.timeStamp);
    if (swipeStart.axis === "drawer") positionDrawer(visible / height);
  }
}

previewScreen.addEventListener("pointermove", dragPreview);

function flickDirection(samples, now) {
  const last = samples[samples.length - 1];
  let direction = 0;
  if (now - last.t < 85) {
    for (let index = samples.length - 2; index >= 0; index--) {
      const elapsed = last.t - samples[index].t;
      if (elapsed > 105) break;
      const step = samples[index + 1].y - samples[index].y;
      if (!step) continue;
      if (!direction) direction = Math.sign(step);
      if (step * direction < 0) break;
      const travel = (last.y - samples[index].y) * direction;
      if (travel >= 10 && travel * 1000 >= 240 * Math.max(8, elapsed)) return direction;
    }
  }
  return 0;
}

previewScreen.addEventListener("pointerup", event => {
  if (mirror.target) {
    const gesture=mirror.gesture;
    if (!gesture || gesture.id !== event.pointerId) return;
    mirror.gesture = null;
    if (!canControlMirror() || gesture.rotation !== mirror.meta.rotation || gesture.chain.cancelled ||
        ((!gesture.chain.intent || gesture.chain.intent.confirmed) && !sameStop(gesture,mirror.meta))) { correctLocalGesture(); return; }
    if (trackLocalGesture(gesture,event)) {
      releaseLocalGesture(gesture,event);
      return;
    }
    if (gesture.prior && !sameStop(gesture,mirror.meta)) return;
    const {rect,rotation,surface}=gesture;
    const [w,h] = rotation%180 ? [448,368] : [368,448];
    const dx = (event.clientX-gesture.clientX)*w/rect.width, dy = (event.clientY-gesture.clientY)*h/rect.height;
    const startY=(gesture.clientY-rect.top)*h/rect.height;
    const threshold=event.timeStamp-gesture.time < 300 ? 10 : 26;
    if (gesture.rangeY !== undefined) {
      const x=Math.max(32,Math.min(w-32,Math.floor((event.clientX-rect.left)*w/rect.width)));
      controlScreen({action:"tap",x,y:gesture.rangeY,rotation});
    } else if (Math.abs(dy) >= threshold && Math.abs(dy) > Math.abs(dx)*1.2 &&
        ((dy < 0 && surface === "settings") || (dy > 0 && startY <= 56 && surface !== "settings"))) {
      controlScreen({action:"drawer",open:dy>0});
    } else if (surface === "data" && Math.abs(dx)>=threshold && Math.abs(dx)>Math.abs(dy)*1.2) {
      remoteStep(dx < 0 ? 1 : -1);
    } else if (surface === "settings" && Math.abs(dy)<12) {
      const x=Math.max(0,Math.min(w-1,Math.floor((event.clientX-rect.left)*w/rect.width)));
      const y=Math.max(0,Math.min(h-1,Math.floor((event.clientY-rect.top)*h/rect.height)));
      controlScreen({action:"tap",x,y,rotation});
    }
    return;
  }
  if (!swipeStart || swipeStart.id !== event.pointerId) return;
  dragPreview(event);
  const {y, height, axis, samples} = swipeStart;
  const dy = event.clientY - y;
  swipeStart = null;
  const flick = flickDirection(samples, event.timeStamp);
  if (axis === "drawer") {
    suppressWatchClick = true;
    const visible = (drawerOpen ? height : 0) + dy;
    settleDrawer(flick ? flick > 0 : visible >= height / 2);
  } else if (axis === "page") {
    suppressWatchClick = true;
    const moved = samples[samples.length - 1].y;
    settlePageSlide(pageSlide, !pageSlide.returning && (pageSlide.progress >= .5 || (moved >= 24 && flick > 0)));
  }
});
previewScreen.addEventListener("click", event => {
  if (suppressWatchClick && event.detail) {
    event.preventDefault();
    event.stopPropagation();
    suppressWatchClick = false;
  }
}, true);
function cancelDrawerDrag(event) {
  if (mirror.gesture?.id === event.pointerId) {
    const g = mirror.gesture;
    mirror.gesture=null;
    if (g===mirror.local && !g.released) releaseLocalGesture(g,event,true);
  }
  if (!swipeStart || swipeStart.id !== event.pointerId) return;
  const axis = swipeStart.axis;
  swipeStart = null;
  if (axis === "page") settlePageSlide(pageSlide, false);
  else settleDrawer(drawerOpen);
}
previewScreen.addEventListener("pointercancel", cancelDrawerDrag);
previewScreen.addEventListener("lostpointercapture", cancelDrawerDrag);

function editOrder(from, to) {
  const page = activePage();
  const cards = pageItems(page).slice();
  const removed = cards.splice(from, 1)[0];
  if (to !== null) cards.splice(to, 0, removed);
  writeItems(page, cards);
  renderLayout();
  layoutChanged();
  const focused = byId("cards").querySelectorAll(".card-row")[Math.min(to ?? from, cards.length - 1)];
  focused?.querySelector(".row-fields select, .account-fields input")?.focus();
}

function moveCardControl(index) {
  const pages = state.layout.pages;
  const current = activePage();
  const items = pageItems(current);
  const item = items[index];
  const control = element("select", "move-card");
  control.add(new Option("移动卡片…", ""));
  pages.forEach((other, ix) => {
    if (other.type === "weather") return;
    const targetItems = pageItems(other);
    if (other !== current && targetItems.length < maxCards && (!item.provider || !targetItems.some(entry => entry.provider === item.provider))) {
      control.add(new Option("第 " + (ix + 1) + " 页 · " + other.name, String(ix)));
    }
  });
  if (items.length > 1 && pages.length < maxPages) control.add(new Option("单独新建一页", "new"));
  if (control.options.length === 1) return null;
  control.setAttribute("aria-label", "移动第 " + (index + 1) + " 张卡片到其他页面");
  control.addEventListener("change", () => {
    const picked = control.value;
    if (picked === "") return;
    if (items.length === 1 && !confirm("移动后此页将为空，合并到目标页面？")) {
      control.value = "";
      return;
    }
    // Resolve the item when moved so that recent label and color edits travel with it.
    const sourceItems = pageItems(current).slice();
    const [card] = sourceItems.splice(index, 1);
    let destination;
    if (picked === "new") {
      destination = { name: card.label || accountName(card.provider), background: current.background };
      writeItems(destination, [card], card.provider ? "accounts" : "metrics");
      pages.splice(state.page + 1, 0, destination);
    } else {
      destination = pages[Number(picked)];
      writeItems(destination, [...pageItems(destination), card]);
    }
    if (sourceItems.length === 0) pages.splice(pages.indexOf(current), 1);
    else writeItems(current, sourceItems);
    state.page = pages.indexOf(destination);
    renderLayout();
    byId("card-pages").children[state.page]?.focus();
    layoutChanged();
  });
  return control;
}

function isQuotaMetric(key) {
  return /^(codex|claude|ag|minimax|deepseek)_/.test(key);
}

function cardMenu(index, count, label, removeLabel) {
  const move = moveCardControl(index);
  if (count === 1 && !move) return null;
  const menu = element("details", "card-menu");
  const summary = element("summary", "", "更多");
  summary.setAttribute("aria-label", label + "的更多操作");
  menu.append(summary);
  if (count > 1) {
    const tools = element("div", "card-tools");
    tools.append(
      cardAction("up", label + "上移", index === 0, () => editOrder(index, index - 1)),
      cardAction("down", label + "下移", index === count - 1, () => editOrder(index, index + 1)),
      cardAction("trash", removeLabel, false, () => editOrder(index, null))
    );
    menu.append(tools);
  }
  if (move) menu.append(move);
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.open) {
      menu.open = false;
      summary.focus();
      event.stopPropagation();
    }
  });
  return menu;
}

function quotaStylePicker(index, style, change) {
  const group = element("fieldset", "quota-style");
  group.append(element("legend", "", "额度样式"));
  const options = element("div", "quota-style-options");
  for (const [value, title] of Object.entries(quotaStyles)) {
    const label = element("label");
    const radio = input("radio", value);
    radio.name = "quota-style-" + index;
    radio.checked = value === (style || "bar");
    radio.addEventListener("change", () => {
      if (!radio.checked) return;
      change(value);
      layoutChanged();
    });
    label.append(radio, element("span", "", title));
    options.append(label);
  }
  group.append(options);
  return group;
}

function renderCards() {
  const page = activePage();
  const cards = pageItems(page);
  const catalog = knownSources();
  const rows = cards.map((card, index) => {
    if (card.provider) return accountRow(page, card, index, cards);
    const row = element("div", "card-row metric-row");
    row.dataset.index = String(index);
    const bar = element("div", "card-bar");
    const colorDot = element("span", "color-dot");
    colorDot.style.backgroundColor = card.color;
    const name = element("span", "card-name", card.label || catalog[card.metric] || card.metric);
    const prefix = "第 " + (index + 1) + " 个指标";
    const menu = cardMenu(index, cards.length, prefix, "移除" + prefix);
    bar.append(colorDot, name);
    if (menu) bar.append(menu);
    const fields = element("div", "row-fields");
    const choices = element("select", "metric-source");
    const label = input("text", card.label, 24);
    choices.addEventListener("change", () => {
      card.metric = choices.value;
      if (!isQuotaMetric(card.metric)) delete card.style;
      const current = knownSources();
      card.label = (current[card.metric] || card.metric).slice(0, 24);
      label.value = card.label;
      name.textContent = card.label;
      renderCards();
      byId("cards").querySelector('[data-index="' + index + '"] .metric-source')?.focus();
      layoutChanged();
    });
    label.addEventListener("input", () => {
      card.label = label.value;
      name.textContent = card.label || knownSources()[card.metric] || card.metric;
      layoutChanged();
    });
    const color = input("color", card.color);
    color.addEventListener("input", () => {
      card.color = color.value;
      colorDot.style.backgroundColor = card.color;
      layoutChanged();
    });
    fields.append(field("指标来源", choices), field("显示名称", label), field("颜色", color));
    const foot = element("div", "card-foot");
    foot.append(element("p", "reading"));
    const provider = card.metric.split("_")[0];
    if (openProvider[provider]) foot.append(providerButton(provider));
    row.append(bar, fields);
    if (isQuotaMetric(card.metric)) {
      row.append(quotaStylePicker(index, card.style, value => {
        if (value === "bar") delete card.style;
        else card.style = value;
      }));
    }
    row.append(foot);
    return row;
  });
  byId("cards").replaceChildren(...rows);
  refreshMetricControls();
  updateControls();
}

function accountName(id) {
  return state.live?.accounts?.[id]?.label || providerNames[id] || id;
}

function setProviders(page, providers) {
  const styles = {...accountStyles.get(page), ...page.overrides};
  accountStyles.set(page, styles);
  page.providers = providers;
  const overrides = Object.fromEntries(providers.filter(id => styles[id]).map(id => [id, styles[id]]));
  if (Object.keys(overrides).length) page.overrides = overrides;
  else delete page.overrides;
}

function setAccountStyle(page, id, key, value) {
  if (page.type === "mixed") {
    const item = page.items.find(entry => entry.provider === id);
    if (value) item[key] = value;
    else delete item[key];
    return;
  }
  const styles = {...accountStyles.get(page), ...page.overrides};
  const style = {...styles[id]};
  if (value) style[key] = value;
  else delete style[key];
  if (Object.keys(style).length) styles[id] = style;
  else delete styles[id];
  delete page.overrides;
  accountStyles.set(page, styles);
  setProviders(page, page.providers);
}

function renderAccounts() {
  const page = activePage();
  const selection = accountModes.get(page) || { multiple: page.providers.length > 1, previous: [] };
  accountModes.set(page, selection);
  const switcher = element("div", "selection-mode");
  switcher.setAttribute("role", "group");
  switcher.setAttribute("aria-label", "每页展示账号数量");
  for (const [multiple, text] of [[false, "单个账号"], [true, "组合账号"]]) {
    const choice = button(text, () => {
      if (selection.multiple === multiple) return;
      if (multiple) setProviders(page, [...new Set([...page.providers, ...selection.previous])].slice(0, maxCards));
      else {
        selection.previous = page.providers.slice();
        setProviders(page, page.providers.slice(0, 1));
      }
      selection.multiple = multiple;
      accountModes.set(page, selection);
      renderAccounts();
      byId("cards").querySelector(".mode-button[aria-pressed=true]")?.focus();
      layoutChanged();
    }, "mode-button");
    choice.setAttribute("aria-pressed", String(selection.multiple === multiple));
    switcher.append(choice);
  }
  const picker = element("div", "account-picker");
  picker.setAttribute("role", "group");
  picker.setAttribute("aria-label", "选择本页展示的 AI 账号");
  for (const id of Object.keys(providerNames)) {
    const label = element("label", "account-option");
    const box = input(selection.multiple ? "checkbox" : "radio", "");
    box.name = "page-account";
    box.checked = page.providers.includes(id);
    box.disabled = selection.multiple && (box.checked ? page.providers.length === 1 : page.providers.length >= maxCards);
    box.dataset.provider = id;
    box.addEventListener("change", () => {
      if (!selection.multiple) setProviders(page, [id]);
      else if (box.checked) setProviders(page, [...page.providers, id]);
      else setProviders(page, page.providers.filter(key => key !== id));
      renderAccounts();
      byId("cards").querySelector("input[data-provider='" + id + "']")?.focus();
      layoutChanged();
    });
    label.append(box, element("span", "", accountName(id)));
    picker.append(label);
  }
  const items = pageItems(page);
  const rows = items.map((item, index) => accountRow(page, item, index, items));
  byId("cards").replaceChildren(switcher, picker, ...rows);
  refreshAccountReadings();
}

function accountRow(page, item, index, items) {
  const id = item.provider;
  const row = element("div", "card-row account-row");
  row.dataset.provider = id;
  row.dataset.index = String(index);
  const bar = element("div", "card-bar");
  const dot = element("span", "color-dot");
  dot.style.background = item.color || providerColors[id];
  const title = element("span", "card-name", item.label || accountName(id));
  bar.append(dot, title, element("span", "account-plan"));
  if (openProvider[id]) bar.append(providerButton(id));
  const menu = cardMenu(index, items.length, accountName(id), "移除" + accountName(id));
  if (menu) bar.append(menu);
  const fields = element("div", "account-fields");
  if (page.type === "mixed") {
    fields.classList.add("row-fields");
    const sources = Object.fromEntries(Object.keys(providerNames)
      .filter(key => key === id || !items.some(other => other.provider === key))
      .map(key => [key, accountName(key)]));
    const source = select(sources, id);
    source.className = "account-source";
    source.addEventListener("change", () => {
      const drafts = sourceWindowDrafts.get(item) || new Map();
      if (item.windowRules?.length) drafts.set(id, item.windowRules);
      else drafts.delete(id);
      sourceWindowDrafts.set(item, drafts);
      item.provider = source.value;
      if (drafts.has(item.provider)) item.windowRules = drafts.get(item.provider);
      else delete item.windowRules;
      renderLayout();
      byId("cards").querySelector('[data-index="' + index + '"] .account-source')?.focus();
      layoutChanged();
    });
    fields.append(field("账号来源", source));
  }
  const label = input("text", item.label || "", 24);
  label.placeholder = accountName(id);
  label.addEventListener("input", () => {
    setAccountStyle(page, id, "label", label.value.trim());
    title.textContent = label.value.trim() || accountName(id);
    layoutChanged();
  });
  const color = input("color", item.color || providerColors[id]);
  color.addEventListener("input", () => {
    setAccountStyle(page, id, "color", color.value === providerColors[id] ? "" : color.value);
    dot.style.background = color.value;
    refreshAccountReadings();
    layoutChanged();
  });
  fields.append(field("显示名称", label), field("颜色", color));
  const picker = quotaStylePicker(index, item.style, value => {
    setAccountStyle(page, id, "style", value === "bar" ? "" : value);
    refreshAccountReadings();
  });
  const windows = element("section", "account-windows");
  const header = element("div", "window-heading");
  const reset = button("恢复默认", () => {
    setAccountStyle(page, id, "windowRules", null);
    refreshAccountReadings();
    layoutChanged();
  }, "button small reset-windows");
  reset.title = "恢复全部窗口、来源顺序和卡片样式";
  header.append(element("h4", "", "额度窗口"), element("span", "window-count"), reset);
  windows.append(header, element("p", "hint window-status"), element("div", "window-list"));
  row.append(bar, fields, picker, windows);
  return row;
}

function orderedWindows(item, account) {
  const live = new Map();
  const legacy = [];
  for (const win of account.windows || []) {
    if (typeof win.id === "string" && win.id) live.set(win.id, win);
    else legacy.push({reading:win});
  }
  const entries = (item.windowRules || []).map(rule => {
    const reading = live.get(rule.id);
    live.delete(rule.id);
    return {rule, reading};
  });
  for (const [id, reading] of live) entries.push({rule:{id}, reading});
  return entries.concat(legacy);
}

function editWindowRule(page, provider, id, edit, value) {
  const item = pageItems(page).find(card => card.provider === provider);
  const account = state.live?.accounts?.[provider] || {};
  // Materialize the visible source order before editing so styling the last window
  // cannot bring it to the front. Future IDs are appended by orderedWindows().
  const rules = orderedWindows(item, account).filter(entry => entry.rule).map(({rule, reading}) => {
    const result = {...rule};
    const label = reading?.label?.replace(/[\u0000-\u001f]/g, " ").trim();
    if (label) result.label = Array.from(label).slice(0, 128).join("");
    return result;
  });
  const index = rules.findIndex(rule => rule.id === id);
  if (index < 0) return;
  const rule = rules[index];
  if (edit === "move") {
    const target = index + value;
    if (target < 0 || target >= rules.length) return;
    rules.splice(target, 0, rules.splice(index, 1)[0]);
  } else if (edit === "visible") {
    if (value) delete rule.visible;
    else rule.visible = false;
  } else if (value) rule.style = value;
  else delete rule.style;
  setAccountStyle(page, provider, "windowRules", rules);
  refreshAccountReadings();
  layoutChanged();
}

function windowEditorRow(page, provider, id) {
  const row = element("div", "account-window");
  row.dataset.windowId = id || "";
  const identity = element("label", "window-identity");
  const visible = input("checkbox", "");
  visible.className = "window-visible";
  visible.addEventListener("change", () => editWindowRule(page, provider, id, "visible", visible.checked));
  identity.append(visible, element("span", "window-name"));
  const preview = element("span", "window-preview");
  preview.append(element("strong"), element("i", "window-meter"));
  const details = element("small", "window-detail");
  const controls = element("div", "window-controls");
  const style = select({"":"继承卡片", ...quotaStyles}, "");
  style.className = "window-style";
  style.addEventListener("change", () => editWindowRule(page, provider, id, "style", style.value));
  const order = element("div", "card-tools");
  order.append(
    cardAction("up", "窗口上移", false, () => editWindowRule(page, provider, id, "move", -1)),
    cardAction("down", "窗口下移", false, () => editWindowRule(page, provider, id, "move", 1))
  );
  controls.append(style, order);
  row.append(identity, preview, details, controls);
  if (!id) {
    visible.hidden = true;
    controls.hidden = true;
  }
  return row;
}

function updateWindowRow(row, entry, index, total, cardStyle) {
  const {rule, reading} = entry;
  const title = reading?.label || rule?.label || rule?.id || "额度窗口";
  row.querySelector(".window-name").textContent = title;
  const visible = row.querySelector(".window-visible");
  if (visible.checked !== (rule?.visible !== false)) visible.checked = rule?.visible !== false;
  row.classList.toggle("window-hidden", !visible.checked);
  const preview = row.querySelector(".window-preview");
  preview.dataset.style = rule?.style || cardStyle;
  const measured = Number.isFinite(reading?.percent);
  const ring = measured && preview.dataset.style === "ring";
  preview.classList.toggle("ring-reading", ring);
  if (ring) {
    preview.setAttribute("role", "img");
    preview.setAttribute("aria-label", title + "剩余 " + reading.percent + "%");
  } else {
    preview.removeAttribute("role");
    preview.removeAttribute("aria-label");
  }
  preview.querySelector("strong").textContent = measured ? reading.percent + (ring ? "%" : "% 剩余")
    : reading ? reading.detail || "暂无读数" : "暂未返回";
  const meter = preview.querySelector(".window-meter");
  meter.hidden = !measured;
  if (measured) meter.style.setProperty("--percent", Math.max(0, Math.min(100, reading.percent)) + "%");
  const detail = [...new Set([reading?.reset, measured && reading.detail].filter(Boolean))].join(" · ");
  row.querySelector(".window-detail").textContent = detail;
  const style = row.querySelector(".window-style");
  const inherited = "继承卡片（" + quotaStyles[cardStyle] + "）";
  if (style.options[0].textContent !== inherited) style.options[0].textContent = inherited;
  if (style.value !== (rule?.style || "")) style.value = rule?.style || "";
  style.setAttribute("aria-label", title + "的显示样式");
  const [up, down] = row.querySelectorAll(".card-tools button");
  up.disabled = index === 0;
  down.disabled = index >= total - 1;
  for (const [button, text] of [[up, "上移"], [down, "下移"]]) {
    button.title = title + text;
    button.setAttribute("aria-label", button.title);
  }
}

function refreshAccountReadings() {
  const page = activePage();
  if (!page) return;
  const items = pageItems(page);
  for (const row of byId("cards").querySelectorAll(".account-row")) {
    const provider = row.dataset.provider;
    const item = items[Number(row.dataset.index)];
    const account = state.live?.accounts?.[provider] || {};
    row.querySelector(".account-plan").textContent = account.plan || "";
    const holder = row.querySelector(".account-windows");
    const token = JSON.stringify([item.windowRules, item.style, item.color, account.windows, account.status]);
    if (holder.dataset.token === token) continue;
    holder.dataset.token = token;
    holder.style.setProperty("--window-color", item.color || providerColors[provider]);
    const entries = orderedWindows(item, account);
    const missing = !account.windows?.length;
    const status = holder.querySelector(".window-status");
    status.textContent = missing ? account.status || "等待账号数据" : "";
    status.hidden = !missing;
    holder.querySelector(".window-count").textContent = entries.length
      ? entries.filter(entry => entry.rule?.visible !== false).length + " / " + entries.length + " 已选" : "";
    holder.querySelector(".reset-windows").hidden = !item.windowRules?.length;
    const list = holder.querySelector(".window-list");
    const old = new Map(Array.from(list.children, node => [node.dataset.key, node]));
    const keys = entries.map((entry, index) => entry.rule ? "id:" + entry.rule.id : "legacy:" + index);
    const retained = new Set(keys);
    for (const [key, node] of old) if (!retained.has(key)) node.remove();
    const focused = list.contains(document.activeElement) ? document.activeElement : null;
    const editableCount = entries.filter(entry => entry.rule).length;
    entries.forEach((entry, index) => {
      const key = keys[index];
      const node = old.get(key) || windowEditorRow(page, provider, entry.rule?.id);
      node.dataset.key = key;
      updateWindowRow(node, entry, index, editableCount, item.style || "bar");
      if (list.children[index] !== node) list.insertBefore(node, list.children[index] || null);
    });
    if (focused?.isConnected && !focused.disabled && document.activeElement !== focused) focused.focus({preventScroll:true});
  }
}

byId("add-card").addEventListener("click", () => {
  const page = activePage();
  const items = pageItems(page);
  if (items.length >= maxCards) return;
  writeItems(page, [...items, defaultCard(items)]);
  renderLayout();
  layoutChanged();
  byId("cards").lastElementChild.querySelector(".metric-source").focus();
});

byId("add-account").addEventListener("click", () => {
  const page = activePage();
  const items = pageItems(page);
  if (items.length >= maxCards) return;
  const provider = Object.keys(providerNames).find(id => !items.some(item => item.provider === id));
  if (!provider) return;
  writeItems(page, [...items, {provider}]);
  renderLayout();
  layoutChanged();
  byId("cards").lastElementChild.querySelector("select, input")?.focus();
});

byId("undo").addEventListener("click", () => {
  state.layout = clone(state.savedLayout);
  renderLayout();
  layoutChanged();
});

function configureKeyDialog(provider) {
  const get = suffix => byId(provider + "-" + suffix);
  const dialog = get("dialog"), key = get("key"), region = get("region");
  let version = 0, busy = false, regionEdited = false;
  function message(text, error = false) {
    get("status").textContent = text;
    get("status").classList.toggle("form-error", error);
  }
  function updateBusy(value) {
    busy = value;
    key.disabled = value;
    if (region) region.disabled = value;
    get("remove").disabled = value;
    get("save").disabled = value || !key.value.trim();
  }
  function regionLink() {
    if (region) get("official").href = region.value === "global" ? "https://platform.minimax.io/console/plan" : "https://platform.minimax.cn/console/plan";
  }
  async function open() {
    if (dialog.open) return;
    const session = ++version;
    get("form").reset();
    regionEdited = false;
    get("remove").hidden = true;
    regionLink();
    updateBusy(false);
    message("正在读取本机连接状态…");
    dialog.showModal();
    key.focus();
    try {
      const info = await api(provider + "-connection");
      if (session !== version) return;
      if (region && !regionEdited) region.value = info.region === "global" ? "global" : "cn";
      regionLink();
      get("remove").hidden = !info.saved;
      const help = {saved:"已保存 Key，输入新 Key 可更换账号。", env:"正在使用环境变量中的 Key。", cli:"正在使用本机 MiniMax CLI 的登录信息。",
        none:region ? "请选择套餐地区，并填写该地区的套餐专用 Key。" : "填写 DeepSeek 开放平台的 API Key 以读取余额。"};
      message(info.warning || help[info.source] || help.none, !!info.warning);
    } catch (error) {
      if (session === version) message(errorText(error), true);
    }
  }
  byId("connect-" + provider).addEventListener("click", open);
  get("close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { ++version; key.value = ""; updateBusy(false); });
  region?.addEventListener("change", () => { regionEdited = true; regionLink(); });
  key.addEventListener("input", () => updateBusy(busy));
  async function save(remove) {
    if (busy || (!remove && !key.value.trim())) return;
    if (remove && !confirm("移除这台电脑保存的 " + providerNames[provider] + " Key？")) return;
    const session = ++version;
    updateBusy(true);
    message(remove ? "正在移除本机保存的 Key…" : "正在验证 Key 并读取账号数据…");
    try {
      const result = remove ? await api(provider + "-disconnect", {}) : await api(provider + "-connection",
        region ? {region:region.value, key:key.value.trim()} : {key:key.value.trim()});
      if (session !== version) return;
      key.value = "";
      get("remove").hidden = remove;
      if (result.account && state.live?.accounts) state.live.accounts[provider] = result.account;
      message(result.message || (remove ? "已移除本机保存的 Key。" : "已验证并保存到本机。"));
      refreshMetricControls();
      refreshQuotaSources();
      schedulePreview(true);
      await poll();
    } catch (error) {
      if (session === version) message(errorText(error), true);
    } finally {
      if (session === version) updateBusy(false);
    }
  }
  get("form").addEventListener("submit", event => { event.preventDefault(); void save(false); });
  get("remove").addEventListener("click", () => void save(true));
  return open;
}

const openProvider = Object.fromEntries(["minimax", "deepseek"].map(id => [id, configureKeyDialog(id)]));

function providerButton(id) {
  const control = button("配置 " + providerNames[id], openProvider[id], "button small minimax-connect");
  control.prepend(icon("link"));
  return control;
}

function refreshQuotaSources() {
  for (const row of document.querySelectorAll(".provider-config")) {
    const account = state.live?.accounts?.[row.dataset.provider];
    const count = account?.windows?.length || 0;
    const summary = row.querySelector(".provider-reading");
    const countText = row.dataset.provider === "deepseek" ? count + " 项余额" : count + " 个额度窗口";
    const reading = count ? [account.plan, countText].filter(Boolean).join(" · ") : account?.status || "等待读取";
    if (summary.textContent !== reading) summary.textContent = reading;
    summary.classList.toggle("available", count > 0);
  }
}

byId("copy-claude").addEventListener("click", async () => {
  const control = byId("copy-claude");
  const fallback = byId("copy-fallback");
  control.disabled = true;
  try {
    const { command } = await api("claude-settings");
    if (typeof command !== "string" || !command.trim()) throw new Error("电脑服务未提供配置命令。");
    try {
      await navigator.clipboard.writeText(command);
      fallback.hidden = true;
      notice("已复制命令，可粘贴到 Claude Code 设置的 statusLine.command 字段。");
    } catch {
      fallback.hidden = false;
      const box = fallback.querySelector("textarea");
      box.value = command;
      box.focus();
      box.select();
      notice("请按 Ctrl+C 复制已选中的配置命令。");
    }
  } catch (error) { notice(errorText(error), true); }
  finally { control.disabled = false; }
});

byId("save-layout").addEventListener("click", async () => {
  if (state.savingLayout) return;
  const layout = clone(state.layout);
  const page = state.page, interaction = mirror.interaction, target = displayDevice(), deviceId = controlBinding().deviceId;
  state.savingLayout = true;
  state.writeVersion++;
  updateControls();
  try {
    const response = await api("layout", layout);
    state.savedLayout = layout;
    if (target && mirror.preference === "live" && interaction === mirror.interaction &&
        Number.isInteger(response.generation) && Number.isInteger(state.live?.status?.display?.mirror)) {
      mirror.afterSave = {page, layout, target, deviceId, generation:response.generation, deadline:performance.now()+15000};
    }
    notice("布局已保存。");
  } catch (error) { notice(errorText(error), true); }
  finally {
    state.savingLayout = false;
    state.writeVersion++;
    updateControls();
    void poll();
  }
});

function updatePortLists() {
  for (const list of document.querySelectorAll("datalist.port-list")) {
    list.replaceChildren(...(state.live?.ports || []).map((port) => new Option(port.label || port.id, port.id)));
  }
}

function portField(id, value, change) {
  const wrap = element("div", "port-row");
  const control = input("text", value, 128);
  control.id = id;
  control.setAttribute("list", id + "-options");
  control.placeholder = "选择或输入串口，如 COM3";
  control.autocomplete = "off";
  control.addEventListener("input", () => change(control.value.trim()));
  const list = element("datalist", "port-list");
  list.id = id + "-options";
  const refresh = button("刷新", async () => {
    await poll();
    if (state.serviceOnline) notice("发现 " + (state.live.ports || []).length + " 个串口。");
  });
  refresh.prepend(icon("refresh"));
  wrap.append(field("USB 串口", control), list, refresh);
  return wrap;
}

function createProvisionForm() {
  const fields = element("div", "form-fields");
  const hint = element("p", "hint");
  fields.append(hint);
  let port = "", boardId, portEdited = false;
  const ssid = input("text", "", 32);
  ssid.id = "wifi-ssid";
  ssid.placeholder = "可手动输入隐藏网络名称";
  const password = input("password", "", 64);
  password.id = "wifi-password";
  password.autocomplete = "new-password";
  const nearby = element("select");
  nearby.id = "wifi-networks";
  const manual = new Option("手动输入 / 隐藏网络…", "\u0000manual");
  const manualField = field("手动输入 Wi-Fi 名称", ssid);
  manualField.hidden = true;
  const scanStatus = element("p", "hint");
  scanStatus.id = "wifi-scan-status";
  scanStatus.setAttribute("role", "status");
  let scanEpoch = 0, pending = false, attempted = false, scanTimer = 0;
  const scanButton = button("扫描 Wi-Fi", () => runScan());
  scanButton.id = "scan-wifi";
  scanButton.prepend(icon("refresh"));
  const networkRow = element("div", "port-row");
  networkRow.append(field("Wi-Fi 名称（SSID）", nearby), scanButton);
  function syncNetworkChoice() {
    if (!manualField.hidden) nearby.selectedIndex = manual.index;
    else if (ssid.value) {
      if (![...nearby.options].some(option => option.value === ssid.value)) {
        nearby.add(new Option(ssid.value + "（已选）", ssid.value), manual.index);
      }
      nearby.value = ssid.value;
    }
  }
  function scanIdle() {
    nearby.replaceChildren(new Option("选择要加入的网络", ""), manual);
    syncNetworkChoice();
    scanStatus.textContent = port ? "" : "请选择配网用的 USB 串口。";
  }
  function canUsePort() {
    return !!port && state.serviceOnline && !state.provisioning && !state.routePending &&
      !state.savingConnection && !state.savingDisplay && !state.exiting && !state.exited;
  }
  async function runScan() {
    if (!canUsePort() || pending) return;
    const ticket = ++scanEpoch;
    pending = attempted = true;
    scanButton.disabled = true;
    action.disabled = true;
    scanButton.textContent = "扫描中…";
    scanStatus.textContent = "开发板正在扫描附近的网络…";
    try {
      const result = await api("wifi-scan", {port,...controlBinding()});
      if (ticket !== scanEpoch) return;
      const choices = new Map();
      for (const entry of result.networks || []) {
        if (typeof entry.ssid !== "string" || !entry.ssid) continue;
        if (!choices.has(entry.ssid) || entry.rssi > choices.get(entry.ssid).rssi) choices.set(entry.ssid, entry);
      }
      nearby.replaceChildren(new Option("选择要加入的网络", ""));
      for (const entry of [...choices.values()].sort((a,b) => b.rssi - a.rssi)) {
        const strength = Number.isFinite(entry.rssi) ? entry.rssi + " dBm · " : "";
        nearby.add(new Option(entry.ssid + " · " + strength + (entry.secure ? "加密" : "开放"), entry.ssid));
      }
      nearby.add(manual);
      syncNetworkChoice();
      scanStatus.textContent = choices.size ? "发现 " + choices.size + " 个网络。" : "没有扫描到网络。可重新扫描，或选择手动输入。";
    } catch (error) {
      if (ticket === scanEpoch) scanStatus.textContent = errorText(error);
    } finally {
      if (ticket === scanEpoch) {
        pending = false;
        scanButton.textContent = "重新扫描";
        refresh();
      }
    }
  }
  function scheduleFirstScan() {
    if (!canUsePort() || attempted || document.hidden || byId("connection-view").hidden) {
      clearTimeout(scanTimer);
      scanTimer = 0;
    } else if (!scanTimer) {
      scanTimer = setTimeout(() => {
        scanTimer = 0;
        if (!document.hidden && !byId("connection-view").hidden && !attempted) void runScan();
      }, 450);
    }
  }
  function setPort(value) {
    port = value;
    ++scanEpoch;
    clearTimeout(scanTimer);
    scanTimer = 0;
    attempted = pending = false;
    scanButton.textContent = "扫描 Wi-Fi";
    scanIdle();
  }
  const serial = portField("provision-port", port, value => {
    portEdited = true;
    if (port !== value) setPort(value);
    refresh();
  });
  const portInput = serial.querySelector("input");
  fields.append(serial);
  nearby.addEventListener("change", () => {
    manualField.hidden = nearby.selectedOptions[0] !== manual;
    if (!manualField.hidden) ssid.focus();
    else {
      ssid.value = nearby.value;
      if (nearby.value) password.focus();
    }
  });
  scanIdle();
  fields.append(networkRow, scanStatus, manualField, field("Wi-Fi 密码", password));
  const action = button("发送配网信息", async () => {
    if (!canUsePort() || pending) return;
    if (!ssid.value.trim()) { (manualField.hidden ? nearby : ssid).focus(); notice("请选择或输入 Wi-Fi 名称。", true); return; }
    state.provisioning = true;
    action.textContent = "正在发送…";
    updateControls();
    try {
      const payload = {port,ssid:ssid.value,password:password.value,...controlBinding()};
      const result = await api("provision", payload);
      if (password.value === payload.password) password.value = "";
      notice(result.message || "配网信息已发送。");
      await poll();
    } catch (error) { notice(errorText(error), true); }
    finally { state.provisioning = false; action.textContent = "发送配网信息"; updateControls(); }
  });
  action.id = "provision-button";
  const end = element("div");
  end.append(action);
  fields.append(end);
  byId("provision-fields").append(fields);

  function refresh() {
    const live = state.live, selected = live?.devices?.find(device => device.id === live.selectedDeviceId);
    const id = selected?.id || null;
    const selectedPort = selected?.usbPresent ? selected.port || "" : "";
    if (!state.provisioning) {
      const changed = id !== boardId;
      if (changed) {
        // Keep a draft when an explicitly chosen port is identified. A new
        // physical board must never inherit the previous board's credentials.
        if (boardId || !port || port !== selectedPort) {
          ssid.value = password.value = "";
          manualField.hidden = true;
        }
        boardId = id;
        portEdited = false;
        portInput.readOnly = !!selected;
        portInput.placeholder = selected ? "等待所选小屏接入 USB" : "选择或输入串口，如 COM3";
        hint.textContent = selected ? "配网使用当前所选小屏的 USB 串口。用数据线接入后即可扫描附近的 2.4 GHz Wi-Fi。" : "用数据线接上开发板并选择串口，即可扫描附近的 2.4 GHz Wi-Fi。";
      }
      const next = selected ? selectedPort : portEdited ? port : state.connection?.port || "";
      if (changed || port !== next) {
        portInput.value = next;
        setPort(next);
      }
    }
    scanButton.disabled = action.disabled = pending || !canUsePort();
    scheduleFirstScan();
  }
  return refresh;
}

const syncProvisionTarget = createProvisionForm();

async function syncStartup(enabled) {
  if (state.startupPending || !state.serviceOnline || state.exiting || state.exited) return;
  const writing = typeof enabled === "boolean";
  const checkbox = byId("login-startup"), message = byId("startup-status");
  state.startupPending = true;
  if (writing) message.textContent = "正在保存启动设置…";
  updateControls();
  try {
    state.startup = await api("startup", writing ? {enabled} : undefined);
    message.textContent = state.startup.message || (writing ? (state.startup.enabled ? "已开启开机自启。" : "已关闭开机自启。") : "");
    message.classList.toggle("form-error", !state.startup.available || state.startup.blockedByWindows);
  } catch (error) {
    if (writing) {
      try { state.startup = await api("startup"); }
      catch { state.startup = null; }
    } else state.startup = null;
    message.textContent = errorText(error);
    message.classList.add("form-error");
  } finally {
    checkbox.checked = !!state.startup?.enabled;
    state.startupPending = false;
    updateControls();
  }
}

byId("login-startup").addEventListener("change", event => void syncStartup(event.target.checked));

function deviceName(device) {
  return "小屏 " + device.id.toUpperCase().replace(/(..)(?=.)/g, "$1:");
}

function setText(node,value) {
  if (node.textContent !== value) node.textContent = value;
}

function renderDeviceRoster() {
  const data = state.live, devices = data?.devices;
  byId("device-routing").hidden = !Array.isArray(devices);
  if (!Array.isArray(devices)) return;
  const list = byId("device-list");
  const ids = JSON.stringify(devices.map(d=>d.id));
  const busy = !state.serviceOnline || state.routePending || state.savingConnection || state.savingDisplay || state.provisioning || state.exiting;
  const focused = document.activeElement;
  if ((busy || ids !== list.dataset.ids) && list.contains(focused) && focused.name === "control-device") {
    list.dataset.restoreFocus = focused.id;
  }
  if (ids !== list.dataset.ids) {
    list.dataset.ids = ids;
    const rows = devices.map(device=>{
      const row = element("label","device-choice"), radio = input("radio");
      radio.value = device.id;
      radio.name = "control-device";
      radio.id = "control-device-" + device.id;
      row.htmlFor = radio.id;
      radio.addEventListener("change",()=>void selectControlDevice(device.id));
      const details = element("span");
      details.append(element("strong","",deviceName(device)),element("small"));
      row.append(radio,details,element("output"));
      return row;
    });
    list.replaceChildren(...(rows.length ? rows : [element("p","hint","尚未识别到小屏")]));
  }
  devices.forEach((device,index)=>{
    const row = list.children[index], radio = row.firstElementChild;
    const selected = device.id === data.selectedDeviceId;
    radio.checked = selected;
    radio.disabled = busy;
    const connected = state.serviceOnline && (selected ? deviceAcceptsControls() : device.connected);
    const mode = selected ? data.connection.mode : device.mode;
    const port = device.port || (selected ? data.connection.port : "");
    const host = device.host || (selected ? data.connection.host : "");
    const route = connected && mode === "usb" ? ["USB",port] : connected && mode === "wifi" ? ["Wi-Fi",host] :
      [device.usbPresent && port ? "USB · "+port : "",host ? "已记录 Wi-Fi · "+host : ""];
    setText(row.querySelector("small"),route.filter(Boolean).join(" · ") || "等待设备连接");
    const status = row.lastElementChild;
    const switching = selected && data.status?.connectionState === "switching";
    setText(status,!state.serviceOnline ? "状态未知" : connected ? selected ? "当前控制" : "同步中" : switching ? "切换中" : "离线");
    status.dataset.state = connected || switching || !state.serviceOnline ? "" : "disconnected";
  });
  if (!busy && list.dataset.restoreFocus) {
    if (document.activeElement === document.body && !byId("connection-view").hidden) {
      byId(list.dataset.restoreFocus)?.focus({preventScroll:true});
    }
    delete list.dataset.restoreFocus;
  }
  byId("auto-usb").disabled = busy || (data.autoDiscoverUsb && !data.selectedDeviceId);
  byId("preview-only").disabled = busy || (data.connection.mode === "preview" && !data.autoDiscoverUsb && !data.selectedDeviceId);
}

async function selectControlDevice(id,preview=false) {
  if (!state.serviceOnline || state.routePending || state.savingConnection || state.savingDisplay || state.provisioning) return;
  state.savingConnection = state.routePending = true;
  state.writeVersion++;
  removeLocalGesture();
  mirror.gesture = null;
  renderStatus();
  refreshPager();
  updateControls();
  try {
    if (preview) await api("connection",{...state.savedConnection,mode:"preview",...controlBinding()});
    else await api("active-device",{id,...controlBinding()});
    state.connection = null;
    state.manualPreview = false;
  } catch (error) {
    state.routePending = false;
    notice(errorText(error),true);
  } finally {
    state.savingConnection = false;
    state.writeVersion++;
    updateControls();
    void poll();
  }
}
byId("auto-usb").addEventListener("click",()=>void selectControlDevice(null));
byId("preview-only").addEventListener("click",()=>void selectControlDevice(null,true));

function renderConnection() {
  const c = state.connection;
  const multi = Array.isArray(state.live?.devices);
  const detecting = !multi && state.live?.autoDiscoverUsb && c.mode === "preview" && !state.manualPreview;
  const choices = multi ? {"":"选择方式",usb:modes.usb,wifi:modes.wifi} : state.live?.autoDiscoverUsb ? {discover:"自动识别 USB 小屏",...modes} : modes;
  const mode = select(choices,detecting ? "discover" : multi && c.mode === "preview" ? "" : c.mode);
  if (multi) mode.options[0].disabled = true;
  mode.id = "data-mode";
  mode.addEventListener("change", () => {
    const reported = state.live?.connection;
    const status = state.live?.status;
    if (mode.value === "wifi" && !c.host && state.serviceOnline && status?.connected &&
        reported?.mode === "usb" && c.port === reported.port && sameDevice(reported, state.savedConnection) &&
        [status.lastAckAt, status.lastProbeAt].some(time => freshDeviceTime(time, status, Date.now() / 1000))) {
      const ip = status.deviceIp || "";
      if (/^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/.test(ip) &&
          ip.split(".").every(part => Number(part) <= 255) && ip !== "0.0.0.0" && ip !== "255.255.255.255") c.host = ip;
    }
    state.manualPreview = mode.value === "preview" && !!state.live?.autoDiscoverUsb;
    c.mode = mode.value === "discover" ? "preview" : mode.value;
    renderConnection();
    byId("data-mode").focus();
    updateControls();
  });
  const fields = [field(multi ? "查找方式" : "数据传输方式", mode)];
  if (detecting) {
    fields.push(element("p", "hint", "用 USB 数据线接入小屏，工作台会识别并记住设备。"));
  } else if (c.mode === "preview" && !multi) {
    fields.push(element("p", "hint", "只在电脑上预览。选择 USB 或 Wi-Fi 并保存，即可自动连接小屏。"));
  } else if (c.mode === "usb") {
    fields.push(portField("data-port", c.port, (value) => { c.port = value; updateControls(); }));
    fields.push(element("p", "hint", "使用 USB 数据线接入小屏。保存后，工作台启动时会自动连接，重新插入也会重连。"));
  } else if (c.mode === "wifi") {
    const host = input("text", c.host, 15);
    host.id = "data-host";
    host.placeholder = "例如 192.168.1.42";
    host.inputMode = "decimal";
    host.addEventListener("input", () => { c.host = host.value.trim(); updateControls(); });
    fields.push(field("开发板 IPv4 地址", host));
    fields.push(element("p", "hint", "保存后，工作台会在启动或网络恢复时重连此地址。请让电脑和小屏处于同一局域网。"));
  }
  byId("connect-fields").replaceChildren(...fields);
  updatePortLists();
  updateControls();
}

byId("connection-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (byId("save-connection").disabled) return;
  const connection = clone(state.connection);
  state.savingConnection = true;
  state.writeVersion++;
  updateControls();
  try {
    await api("connection", {...connection,...controlBinding()});
    state.savedConnection = connection;
    state.manualPreview = false;
    notice("连接设置已保存。");
    renderStatus();
  } catch (error) { notice(errorText(error), true); }
  finally {
    state.savingConnection = false;
    state.writeVersion++;
    updateControls();
    await poll();
  }
});

function validDeviceTime(value) {
  return Number.isFinite(value) && value > 0;
}

function freshDeviceTime(time, status, now) {
  const limit = status.staleAfterSeconds > 0 ? status.staleAfterSeconds : 15;
  return validDeviceTime(time) && now - time < limit && time <= now + 2;
}

function sameDevice(left, right) {
  if (!left || !right || left.mode !== right.mode) return false;
  return left.mode === "usb" ? left.port === right.port : left.mode === "wifi" ? left.host === right.host : true;
}

function boardHealth(conn, status, now) {
  if (state.exited) return ["已停止发送画面", ""];
  if (!state.serviceOnline) return ["无法读取小屏状态", "offline"];
  if (conn?.mode === "preview") return [state.live?.autoDiscoverUsb ? "正在查找 USB 小屏" : "仅在电脑预览", ""];
  const ack = status.lastAckAt;
  const probe = status.lastProbeAt;
  const fresh = time => freshDeviceTime(time, status, now);
  if (!status.connected) return [validDeviceTime(ack) || validDeviceTime(probe) ? "小屏连接中断" : "小屏尚未连接", "offline"];
  if (!validDeviceTime(ack) && !validDeviceTime(probe)) return ["等待小屏确认", "offline"];
  if (!fresh(ack) && !fresh(probe)) return ["小屏确认已超时", "offline"];
  const display = status.display;
  if (!display || !fresh(probe)) return [fresh(ack) ? "已收帧 · 屏幕待确认" : "等待屏幕回报", "offline"];
  switch (display.surface) {
    case "data": return display.current && display.paints > 0 ? ["小屏画面已确认", "live"] : ["新画面待显示", "offline"];
    case "settings": return ["小屏正显示设置页", "live"];
    case "functions":
    case "mouse": return ["小屏正显示"+panelAppNames[display.surface], "live"];
    case "transition": return ["小屏正在切换界面", ""];
    case "waiting": return ["小屏正显示等待页", "offline"];
    default: return ["等待首次刷屏", "offline"];
  }
}

function formatDeviceTime(seconds, now) {
  if (!validDeviceTime(seconds)) return "暂无记录";
  const instant = new Date(seconds * 1000);
  const today = instant.toDateString() === new Date(now * 1000).toDateString();
  const date = today ? "" : instant.toLocaleDateString("zh-CN") + " ";
  const age = Math.max(0, Math.floor(now - seconds));
  const ago = age < 60 ? age + " 秒前" : age < 3600 ? Math.floor(age / 60) + " 分钟前"
    : age < 86400 ? Math.floor(age / 3600) + " 小时前" : Math.floor(age / 86400) + " 天前";
  return date + instant.toLocaleTimeString("zh-CN", {hour12:false}) + " · " + ago;
}

function renderStatus() {
  const c = state.savedConnection || state.live?.connection;
  const status = sameDevice(c, state.live?.connection) ? state.live?.status || {} : {};
  const now = Date.now() / 1000;
  const [summary, color] = boardHealth(c, status, now);
  const data = state.live, multi = Array.isArray(data?.devices);
  const selected = data?.devices?.find(device=>device.id===data.selectedDeviceId);
  const route = c?.mode === "usb" ? "USB" : c?.mode === "wifi" ? "Wi-Fi" : "";
  const targetName = selected ? deviceName(selected) : "小屏";
  const expired = status.connected && summary === "小屏确认已超时";
  const linkState = state.exited ? "" : !state.serviceOnline ? "service" :
    state.routePending ? "selecting" : expired && status.connectionState !== "switching" ? "expired" :
    status.connectionState || (!status.connected && route ? "disconnected" : "");
  const messages = {
    disconnected:["小屏已断开连接",targetName+" 当前无法接收控制。工作台正在重连。"],
    switching:["正在切换连接",status.message || "正在重新选择这块小屏可用的 USB 或 Wi-Fi。"],
    selecting:["正在切换控制设备","正在读取新设备的状态。"],
    searching:["尚未连接小屏",status.message || "正在自动查找已接入 USB 的小屏。"],
    expired:["小屏连接超时","尚未收到新的设备回报，最近一次画面可能已过期。"],
    service:["电脑服务已离线","暂时无法读取小屏的连接状态。"]
  };
  const warning = messages[linkState], alert = byId("link-alert");
  alert.hidden = !warning;
  if (warning) {
    alert.dataset.state = linkState === "selecting" ? "switching" : linkState;
    setText(byId("link-alert-title"),warning[0]);
    setText(byId("link-alert-detail"),warning[1]);
    byId("link-alert-action").hidden = !byId("connection-view").hidden || linkState === "service";
  }
  const badge = byId("board-state");
  setText(badge,multi ? warning ? warning[0] : status.connected && route ? "小屏已连接 · "+route : summary : summary);
  let indicator = color;
  if (multi && warning) indicator = ["disconnected","expired","service"].includes(linkState) ? "disconnected" : "offline";
  else if (multi && status.connected) indicator = "live";
  byId("board-dot").className = indicator ? "dot "+indicator : "dot";
  const rows = [["小屏状态", multi && warning ? warning[0] : summary]];
  if (multi && selected) {
    rows.unshift(["当前控制",targetName],["实际传输",status.connected ? [route,c.mode === "usb" ? c.port : c.host].filter(Boolean).join(" · ") : "等待连接"]);
  }
  if (c) {
    const target = c.mode === "usb" ? c.port : c.mode === "wifi" ? c.host : "";
    const discovering = c.mode === "preview" && state.live?.autoDiscoverUsb;
    if (!multi || !selected) rows.push(["连接目标", discovering ? "自动识别 USB 小屏" : [modes[c.mode], target].filter(Boolean).join(" · ")]);
    if (discovering && status.message) rows.push(["设备识别", status.message]);
    if (c.mode !== "preview" && state.serviceOnline && !status.connected) rows.push(["自动连接", "等待设备，正在重试"]);
  }
  if (c && c.mode !== "preview") {
    const lastAck = formatDeviceTime(status.lastAckAt, now);
    const lastPaint = formatDeviceTime(status.lastPaintAt, now);
    byId("board-last-ack").textContent = lastAck;
    byId("board-last-paint").textContent = lastPaint;
    rows.push(["最近确认收帧", lastAck],
      ["最近设备回报", formatDeviceTime(status.lastProbeAt, now)],
      ["最近观察到重绘", lastPaint]);
    const display = status.display;
    if (display) {
      const page = display.surface === "data" && display.paints > 0 && Number.isInteger(display.page) ? " · 第 " + (display.page + 1) + " 页" : "";
      rows.push(["上次回报的屏幕", (panelSurfaceNames[display.surface] || "未知") + page]);
      if (Number.isInteger(display.receivedFrames) && Number.isInteger(display.paints)) {
        rows.push(["设备累计", "收帧 " + display.receivedFrames + " 次 · 数据页重绘 " + display.paints + " 次"]);
      }
    } else if (status.connected && status.paged && Number.isInteger(status.settings?.page)) {
      rows.push(["设备选中的页", "第 " + (status.settings.page + 1) + " 页"]);
    }
    if (status.deviceIp && status.deviceIp !== "-") rows.push(["开发板 IP", status.deviceIp]);
    if (status.message) rows.push(["最近传输结果", status.message]);
  }
  byId("board-freshness").hidden = !c || c.mode === "preview" || state.exited;
  const holder = byId("transport-status");
  const labels = JSON.stringify(rows.map(([label]) => label));
  if (holder.dataset.labels !== labels) {
    holder.replaceChildren(...rows.flatMap(([label]) => [element("dt", "", label), element("dd")]));
    holder.dataset.labels = labels;
  }
  rows.forEach(([, value], index) => {
    const cell = holder.children[index * 2 + 1];
    if (cell.textContent !== value) cell.textContent = value;
  });
}

function displayDevice() {
  const {connection, status} = state.live || {};
  if (!state.serviceOnline || !deviceAcceptsControls() || !status.paged || !status.settings || state.routePending ||
      state.savingConnection || state.provisioning || state.exiting) return null;
  const addressKey = connection?.mode === "usb" ? "port" : "host";
  if (state.savedConnection?.mode !== connection?.mode || state.savedConnection?.[addressKey] !== connection?.[addressKey]) return null;
  if (connection?.mode === "usb") return {mode:"usb", port:connection.port};
  if (connection?.mode === "wifi") return {mode:"wifi", host:connection.host};
  return null;
}

function renderDisplay() {
  const status = state.live?.status;
  const device = displayDevice();
  const targetLink = byId("display-target");
  if (device) {
    const address = device.mode === "usb" ? "USB · " + device.port : "Wi-Fi · " + device.host;
    const id = state.live.selectedDeviceId;
    setText(targetLink, address);
    targetLink.title = (id ? deviceName({id}) + " · " : "") + "前往设备连接";
    targetLink.setAttribute("aria-label", "当前小屏 " + address + "，前往设备连接");
  } else {
    setText(targetLink, "选择小屏");
    targetLink.title = "在设备连接中选择小屏";
    targetLink.removeAttribute("aria-label");
  }
  const target = device && JSON.stringify({...device,...controlBinding()});
  if (target !== state.displayTarget) {
    clearTimeout(state.displayTimer);
    state.displayTimer = null;
    state.displayDraft = {};
    state.displayError = "";
    state.displaySaved = false;
    state.displayGeneration++;
    state.displayTarget = target;
  }
  const current = status?.settings;
  const fields = byId("display-fields");
  fields.disabled = !device;
  const hasMouseSpeed = !!device && Number.isInteger(current?.mouseSpeed);
  const intervalSlider = !!status?.display?.intervalSlider;
  byId("interval-slider-field").hidden = !intervalSlider;
  byId("interval-legacy-field").hidden = intervalSlider;
  byId("device-interval").disabled = !intervalSlider;
  byId("device-interval-legacy").disabled = intervalSlider;
  byId("mouse-speed-field").hidden = !hasMouseSpeed;
  byId("device-mouse-speed").disabled = !hasMouseSpeed;
  byId("device-mouse-speed").value = hasMouseSpeed ? state.displayDraft.mouseSpeed ?? current.mouseSpeed : "";
  const hasScrollDirection = !!device && typeof current?.scrollReversed === "boolean";
  if (!hasScrollDirection) delete state.displayDraft.scrollReversed;
  byId("scroll-direction-field").hidden = !hasScrollDirection;
  byId("device-scroll-direction").disabled = !hasScrollDirection;
  byId("device-scroll-direction").value = hasScrollDirection ? state.displayDraft.scrollReversed ?? current.scrollReversed : "";
  if (device) {
    const brightness = state.displayDraft.brightness ?? current.brightness;
    byId("device-brightness").value = brightness;
    byId("brightness-value").value = brightness + "%";
    byId("device-brightness").setAttribute("aria-valuetext", brightness + "%");
    const interval = state.displayDraft.interval ?? current.interval;
    byId("device-interval").value = interval;
    byId("device-interval-legacy").value = interval;
    byId("interval-value").value = interval ? interval + " 秒" : "关闭";
    byId("device-interval").setAttribute("aria-valuetext", byId("interval-value").value);
    byId("device-rotation").value = state.displayDraft.rotation ?? current.rotation;
    byId("device-theme").disabled = !["dark", "light"].includes(current.theme);
    byId("device-theme").value = state.displayDraft.theme ?? current.theme ?? "";
    byId("theme-compat").hidden = !byId("device-theme").disabled;
  } else {
    byId("brightness-value").value = "—";
    byId("device-brightness").removeAttribute("aria-valuetext");
    byId("interval-value").value = "—";
    byId("device-interval").removeAttribute("aria-valuetext");
    byId("device-interval-legacy").selectedIndex = -1;
    byId("device-rotation").selectedIndex = -1;
    byId("device-theme").selectedIndex = -1;
    byId("device-theme").disabled = true;
    byId("theme-compat").hidden = true;
  }
  let hint;
  if (!state.serviceOnline) hint = "等待电脑服务连接。";
  else if (state.live?.connection?.mode === "preview" || !status?.connected) hint = "连接开发板后可读取和调整设置。";
  else if (!status.paged) hint = "当前固件不支持触控设置，请更新开发板固件。";
  else if (!device) hint = "等待读取小屏设置。";
  else if (state.displayError) hint = "保存失败。" + state.displayError + " 重新调整可重试。";
  else if (Object.keys(state.displayDraft).length) hint = "正在保存到小屏…";
  else if (state.displaySaved) hint = "已保存到小屏，可继续调整。";
  else hint = "调整后自动保存到当前小屏。";
  if (hint !== byId("display-sync").textContent) byId("display-sync").textContent = hint;
}

async function saveDisplay() {
  clearTimeout(state.displayTimer);
  state.displayTimer = null;
  renderDisplay();
  const target = displayDevice();
  if (!target || state.savingDisplay || !Object.keys(state.displayDraft).length) return;
  const patch = { ...state.displayDraft };
  const generation = state.displayGeneration;
  const editVersion = state.displayEditVersion;
  state.savingDisplay = true;
  state.writeVersion++;
  updateControls();
  try {
    const binding = controlBinding();
    if ("deviceId" in binding) binding.generation = state.live.generation;
    const data = await api("display-settings", {target, changes:patch,...binding});
    renderDisplay();
    if (generation === state.displayGeneration) {
      state.live.status.settings = data.settings;
      for (const [key, value] of Object.entries(state.displayDraft)) {
        if (value === data.settings[key]) delete state.displayDraft[key];
        else if (value === patch[key]) throw new Error("小屏回读的设置与所选值不同。");
      }
      state.displaySaved = true;
      schedulePreview();
    }
  } catch (error) {
    renderDisplay();
    if (generation === state.displayGeneration && editVersion === state.displayEditVersion)
      state.displayError = errorText(error);
  } finally {
    state.savingDisplay = false;
    state.writeVersion++;
    updateControls();
    if (Object.keys(state.displayDraft).length && !state.displayError && state.displayTimer === null) void saveDisplay();
    if (state.displayError) void poll();
  }
}

function editDisplay(key, raw, immediate = true) {
  renderDisplay();
  if (!displayDevice()) return;
  const value = key === "theme" || key === "scrollReversed" ? raw : Number(raw);
  const retry = !!state.displayError;
  const current = state.live.status.settings[key];
  if (key === "scrollReversed" && typeof current !== "boolean") return;
  if (retry || (state.displayDraft[key] ?? current) !== value) {
    state.displayEditVersion++;
    state.displayError = "";
    if (value === current && !state.savingDisplay && !retry) delete state.displayDraft[key];
    else state.displayDraft[key] = value;
    renderDisplay();
  }
  if (!Object.keys(state.displayDraft).length) return;
  if (immediate) void saveDisplay();
  else if (state.displayTimer === null) state.displayTimer = setTimeout(saveDisplay, 220);
}

byId("device-brightness").addEventListener("input", (event) => editDisplay("brightness", event.target.value, false));
byId("device-brightness").addEventListener("change", (event) => editDisplay("brightness", event.target.value));
byId("device-interval").addEventListener("input", (event) => editDisplay("interval", event.target.value, false));
byId("device-interval").addEventListener("change", (event) => editDisplay("interval", event.target.value));
byId("device-interval-legacy").addEventListener("change", (event) => editDisplay("interval", event.target.value));
byId("device-rotation").addEventListener("change", (event) => editDisplay("rotation", event.target.value));
byId("device-theme").addEventListener("change", (event) => editDisplay("theme", event.target.value));
byId("device-mouse-speed").addEventListener("change", (event) => editDisplay("mouseSpeed", event.target.value));
byId("device-scroll-direction").addEventListener("change", (event) => editDisplay("scrollReversed", event.target.value === "true"));
byId("display-form").addEventListener("submit", (event) => {
  event.preventDefault();
});

byId("exit-app").addEventListener("click", async () => {
  if (!window.confirm("退出电脑端将停止向开发板发送画面。确定退出？")) return;
  state.exiting = true;
  state.writeVersion++;
  updateControls();
  try {
    await api("exit", {});
    state.exited = true;
    mirror.epoch++;
    clearTimeout(mirror.timer);
    mirror.request?.abort();
    clearMirrorLayers();
    if (pageSlide) finishPageSlide(pageSlide);
    swipeStart = null;
    clearTimeout(previewCycle);
    state.previewVersion++;
    clearTimeout(state.previewTimer);
    setService(false);
    byId("service-text").textContent = "电脑端已退出";
    byId("preview-dot").className = "dot offline";
    byId("preview-state").textContent = "电脑端已退出";
    byId("transport-status").replaceChildren(element("dt", "", "状态"), element("dd", "", "已停止发送画面"));
    notice("电脑端已退出。双击小屏工作台可重新打开。");
    clearTimeout(state.noticeTimer);
  } catch (error) { notice(errorText(error), true); }
  finally { state.exiting = false; updateControls(); }
});

let weatherConfig = null;
let weatherInitialized = false;
let weatherLoading = false;
let weatherRetryAfter = 0;
let weatherAutoRequested = false;
let locationRevision = 0;
let locationWrites = Promise.resolve();
let searchVersion = 0;

function weatherMessage(text, error = false) {
  const node = byId("weather-config-status");
  node.textContent = text;
  node.classList.toggle("form-error", error);
}

function renderWeatherLocation() {
  const location = weatherConfig?.location;
  const reading = state.live?.weather;
  const details = [];
  if (location) {
    details.push(location.name, Number(location.latitude).toFixed(2) + "°, " + Number(location.longitude).toFixed(2) + "°");
    if (location.latitude === reading?.location?.latitude && location.longitude === reading.location.longitude) {
      if (reading.condition) details.push(reading.condition);
      if (Number.isFinite(reading.temperature)) details.push(reading.temperature + "°C");
      if (reading.status === "stale") details.push("上次天气");
      if (reading.status === "error") details.push("天气更新失败");
      if (reading.status === "loading") details.push("正在更新天气");
    }
  }
  byId("weather-location").textContent = location?.name || (weatherInitialized ? "尚未设置地点" : "等待读取");
  byId("weather-mode").textContent = weatherConfig ? ((weatherConfig.mode === "manual" ? "手动地点" : "浏览器定位") +
    (details.length > 1 ? " · " + details.slice(1).join(" · ") : "")) : "";
  const line = byId("page-weather-location");
  if (line) line.textContent = details.join(" · ") || "允许浏览器定位，或选择天气页要显示的城市。";
}

function syncWeatherConfig(info) {
  if (!info || !["auto", "manual"].includes(info.mode)) return;
  if (Number.isInteger(weatherConfig?.revision) &&
      (!Number.isInteger(info.revision) || info.revision < weatherConfig.revision)) return;
  weatherConfig = {mode:info.mode, location:info.location ?? null, revision:info.revision};
}

async function initializeWeather() {
  if (weatherLoading) return;
  weatherLoading = true;
  const revision = locationRevision;
  try {
    const info = await api("weather-config");
    weatherInitialized = true;
    if (revision !== locationRevision) return;
    syncWeatherConfig(info);
    renderWeatherLocation();
    if (!weatherAutoRequested) {
      weatherAutoRequested = true;
      if (weatherConfig?.mode === "auto") locateWeather(true);
    }
  } catch (error) {
    weatherRetryAfter = Date.now() + 2000;
    if (revision === locationRevision) weatherMessage(errorText(error), true);
  } finally { weatherLoading = false; }
}

function saveWeatherLocation(location, revision) {
  weatherMessage("正在保存天气地点…");
  locationWrites = locationWrites.then(async () => {
    if (revision !== locationRevision || state.exiting || state.exited) return;
    try {
      const info = await api("weather-config", location);
      if (revision !== locationRevision) return;
      syncWeatherConfig(info);
      renderWeatherLocation();
      weatherMessage(info.superseded ? "天气地点已被更新，已保留较新的选择。" : "天气地点已保存。");
      byId("weather-results").replaceChildren();
      byId("weather-search-status").textContent = "";
      await poll();
    } catch (error) {
      if (revision === locationRevision) weatherMessage(errorText(error), true);
    }
  });
}

function locateWeather(passive = false) {
  const revision = ++locationRevision;
  const expectedRevision = weatherConfig?.revision;
  if (!navigator.geolocation) {
    weatherMessage("浏览器无法读取位置，请选择城市或手动填写坐标。", true);
    return;
  }
  function active() {
    return revision === locationRevision && state.serviceOnline && !state.exiting && !state.exited;
  }
  function requestPosition(canRetry) {
    if (!active()) return;
    weatherMessage("正在获取当前位置，请在浏览器中允许定位。");
    navigator.geolocation.getCurrentPosition(position => {
      if (!active()) return;
      const {latitude, longitude} = position.coords;
      saveWeatherLocation({mode:"auto", latitude:Number(latitude.toFixed(2)), longitude:Number(longitude.toFixed(2)),
        name:"当前位置", passive, ...(Number.isInteger(expectedRevision) ? {expectedRevision} : {})}, revision);
    }, error => {
      if (!active()) return;
      if (canRetry && (error.code === 2 || error.code === 3)) {
        weatherMessage("暂时无法获取电脑位置，30 秒后会重试一次。也可以手动选择城市。");
        setTimeout(() => {
          if (weatherConfig?.mode === "auto" && weatherConfig.revision === expectedRevision) requestPosition(false);
        }, 30000);
        return;
      }
      const text = error.code === 1 ? "浏览器未获定位权限，可在地址栏允许定位后重试。" : "暂时无法获取电脑位置，可重新定位。";
      weatherMessage(text + "也可以手动选择城市。", true);
    }, {enableHighAccuracy:false, timeout:12000, maximumAge:900000});
  }
  requestPosition(passive);
}

function useWeatherCity(location) {
  ++searchVersion;
  saveWeatherLocation({mode:"manual", latitude:location.latitude, longitude:location.longitude, name:location.name}, ++locationRevision);
}

byId("locate-weather").addEventListener("click", () => locateWeather());
byId("weather-coordinates").addEventListener("submit", event => {
  event.preventDefault();
  const name = byId("weather-city").value.trim();
  if (name) useWeatherCity({name, latitude:byId("weather-latitude").valueAsNumber, longitude:byId("weather-longitude").valueAsNumber});
});
byId("weather-query").addEventListener("input", () => {
  ++searchVersion;
  byId("weather-results").replaceChildren();
  byId("weather-search-status").textContent = "";
});
byId("weather-search-form").addEventListener("submit", async event => {
  event.preventDefault();
  const query = byId("weather-query").value.trim();
  if (!query) return;
  const version = ++searchVersion;
  const holder = byId("weather-results"), status = byId("weather-search-status");
  holder.replaceChildren();
  status.textContent = "正在搜索城市…";
  try {
    const {results} = await api("weather-search", {query});
    if (version !== searchVersion) return;
    status.textContent = results.length ? "选择城市后立即应用到天气页。" : "未找到城市。可尝试拼音、英文名或手动填写坐标。";
    for (const city of results) {
      const choice = button("", () => useWeatherCity(city), "weather-result");
      choice.append(element("strong", "", city.name), element("small", "", [city.region, city.country].filter(Boolean).join(" · ")));
      holder.append(choice);
    }
  } catch (error) { if (version === searchVersion) status.textContent = errorText(error); }
});

async function poll() {
  if (state.polling || state.exiting || state.exited) return;
  state.polling = true;
  const version = state.writeVersion;
  try {
    const data = await api("state");
    if (version !== state.writeVersion || state.savingLayout || state.savingConnection || state.savingDisplay) return;
    if (!data.layout?.pages?.length) throw new Error("请重启小屏工作台以加载新版页面编辑器。");
    const discoveryChanged = !!data.autoDiscoverUsb !== !!state.live?.autoDiscoverUsb;
    state.live = data;
    state.routePending = false;
    const layoutReplaced = !state.layout || (!equal(state.savedLayout, data.layout) && equal(state.layout, state.savedLayout));
    if (layoutReplaced) {
      state.layout = clone(data.layout);
      renderLayout();
    }
    state.savedLayout = clone(data.layout);
    if (!state.connection || ((!equal(state.savedConnection, data.connection) || discoveryChanged) && !connectionChanged())) {
      state.connection = clone(data.connection);
      renderConnection();
    }
    state.savedConnection = clone(data.connection);
    updatePortLists();
    refreshMetricControls();
    refreshQuotaSources();
    setService(true);
    if (Number.isInteger(data.weather?.revision) && data.weather.revision > (weatherConfig?.revision ?? -1)) {
      syncWeatherConfig(data.weather);
    }
    if (!weatherInitialized && Date.now() >= weatherRetryAfter) void initializeWeather();
    renderWeatherLocation();
    schedulePreview(layoutReplaced);
  } catch (error) {
    setService(false);
    mirror.controllable = null;
    byId("preview-dot").className = "dot offline";
    byId("preview-state").textContent = state.previewUrl || mirror.canvas ? "保留最后一帧" : "等待读数";
    if (!state.layout) {
      byId("cards").replaceChildren(element("p", "empty", errorText(error)));
      byId("preview-image").textContent = "等待电脑服务";
    }
  } finally { state.polling = false; }
}

function showPage() {
  const pages = ["layout", "quota", "weather", "connection"];
  const current = pages.includes(location.hash.slice(1)) ? location.hash.slice(1) : "layout";
  const changingView = byId(current + "-view").hidden;
  for (const page of pages) {
    byId(page + "-view").hidden = current !== page;
    if (current === page) byId("tab-" + page).setAttribute("aria-current", "page");
    else byId("tab-" + page).removeAttribute("aria-current");
  }
  if (current === "layout") schedulePreview();
  else { clearTimeout(mirror.timer); mirror.request?.abort(); cancelMirrorTween(); removeLocalGesture(); clearGestureResources(); }
  if (current === "weather" && state.serviceOnline) void initializeWeather();
  if (state.live) renderStatus();
  syncProvisionTarget();
  if (current === "connection" && state.serviceOnline) void syncStartup();
  if (changingView) window.scrollTo(0, 0);
}

window.addEventListener("hashchange", showPage);
byId("layout-jumps").addEventListener("click", event => {
  const button = event.target.closest("button[data-layout-target]");
  if (!button) return;
  const section = byId(button.dataset.layoutTarget);
  section.querySelector("h2").focus({preventScroll:true});
  section.scrollIntoView({block:"start"});
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { clearTimeout(mirror.timer); mirror.request?.abort(); cancelMirrorTween(); removeLocalGesture(); clearGestureResources(); }
  else if (!byId("layout-view").hidden) schedulePreview();
});
window.addEventListener("beforeunload", (event) => {
  if (!equal(state.layout, state.savedLayout) || connectionChanged() || Object.keys(state.displayDraft).length) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    void poll();
    if (!byId("connection-view").hidden) void syncStartup();
  }
});
showPage();
poll();
setInterval(() => { if (!document.hidden) poll(); }, 1500);
setInterval(() => {
  if (!document.hidden && !state.exited) {
    if (state.live) renderStatus();
    if (drawerOpen && !mirror.target) refreshWatchStatus();
  }
}, 1000);
