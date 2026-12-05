import { HistoryChart } from "./chart.js";
import { runBrowserTest } from "./browser-test.js";
import { messages } from "./i18n.js";

const byId = (id) => document.getElementById(id);
const root = document.documentElement;
const historyChart = new HistoryChart(byId("history-chart"), byId("chart-tooltip"));
const targetSelect = byId("target-select");
const targetDialog = byId("target-dialog");
const targetForm = byId("target-form");
const targetFields = targetForm.elements;
const removeDialog = byId("remove-dialog");
const views = { dashboard: "dashboard", targets: "targets", activity: "activity", browser: "browserTest" };
const series = [
  { key: "latency", label: "latency", unit: "ms", color: "--teal", field: "latency_ms" },
  { key: "jitter", label: "jitter", unit: "ms", color: "--purple", field: "jitter_ms" },
  { key: "loss", label: "packetLoss", unit: "%", color: "--peach", field: "loss_pct" },
];
const hiddenSeries = new Set();
const comparisonStyles = [
  { color: "--blue", dash: [8, 4] },
  { color: "--red", dash: [2, 4] },
  { color: "--green", dash: [9, 3, 2, 3] },
];
const comparisonSelection = new Map();
const comparisonPanel = byId("comparison-targets");

let locale = localStorage.getItem("lagwatch-language");
if (!Object.hasOwn(messages, locale)) locale = navigator.language.startsWith("de") ? "de" : "en";
let theme = localStorage.getItem("lagwatch-theme") === "light" ? "light" : "dark";
let view = "dashboard";
let targets = [];
let targetsLoaded = false;
let connectionError = false;
let selectedId = null;
let duration = 3600;
let customRange = null;
let history = null;
let historyRange = null;
let historyError = false;
let comparisonHistories = new Map();
let comparisonError = false;
let historyRangeError = null;
let historyRequest = null;
let targetsRequest = null;
let activityRequest = null;
let activity = null;
let activityError = false;
let editing = null;
let detectedGateway = null;
let gatewayRequest = null;
let archiving = null;
let browserController = null;
let browserResult = null;
let browserStatus = null;
let refreshTimer;
let refreshing = 0;
let historyFetchedAt = 0;
let activityFetchedAt = 0;

function t(key, params = {}) {
  const pattern = messages[locale][key] ?? messages.en[key] ?? key;
  return pattern.replace(/\{(\w+)\}/g, (token, name) => params[name] ?? token);
}

function element(tag, classes, label) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (label !== undefined) node.textContent = label;
  return node;
}

function icon(name) {
  const namespace = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(namespace, "svg");
  const use = document.createElementNS(namespace, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function labeledIconButton(name, label, action) {
  const button = element("button", "button button-icon");
  button.type = "button";
  button.title = t(label);
  button.setAttribute("aria-label", t(label));
  button.append(icon(name));
  button.addEventListener("click", action);
  return button;
}

function setError(id, key) {
  const notice = byId(id);
  notice.dataset.i18n = key ?? "";
  notice.textContent = key ? t(key) : "";
  notice.hidden = !key;
}

function localNumber(value, digits = 2) {
  return Number.isFinite(value)
    ? new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(value)
    : "—";
}

function dateTime(timestamp, timeStyle = "short") {
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle })
    .format(timestamp * 1000);
}

function setStatus(node, status, label = status) {
  node.className = "status status-" + status;
  node.replaceChildren(element("i"), element("span", "", t(label)));
  return node;
}

function sampleStatus(target) {
  if (target.archived) return "archived";
  if (!target.enabled) return "paused";
  if (!target.last_sample) return "pending";
  if (target.last_sample.status === "ok") return "healthy";
  return target.last_sample.status === "timeout" ? "offline" : "serverError";
}

function activeTargets() {
  return targets.filter((target) => !target.archived);
}

function targetById(id) {
  return targets.find((target) => target.id === id);
}

function emptyItem(symbol, title, description) {
  const row = element("div", "empty-item");
  const mark = element("span", "item-icon empty-item-icon");
  mark.append(icon(symbol));
  const copy = element("div", "item-main");
  copy.append(element("strong", "", t(title)));
  if (description) copy.append(element("small", "", t(description)));
  row.append(mark, copy);
  return row;
}

function selectDashboardTarget(id) {
  if (id === selectedId) return;
  const promotedStyle = comparisonSelection.get(id);
  if (comparisonSelection.delete(id) && selectedId !== null) {
    comparisonSelection.set(selectedId, promotedStyle);
  }
  selectedId = id;
  resetHistory();
  if (view === "dashboard") {
    renderDashboard();
    void loadHistory();
  } else {
    location.hash = "dashboard";
  }
}

function targetRow(target, configurable = false) {
  const row = element("div", "item-row");
  row.dataset.targetId = String(target.id);
  const mark = element("span", "item-icon");
  mark.append(icon(target.is_gateway ? "router" : "target"));
  const text = element("div", "item-main");
  const hostLine = configurable
    ? [target.host, t("seconds", { value: target.interval_seconds })].join(" · ")
    : target.host;
  text.append(element("strong", "", target.name), element("small", "mono", hostLine));
  const open = element("button", "item-select");
  open.type = "button";
  open.addEventListener("click", () => selectDashboardTarget(target.id));
  open.append(mark, text);
  row.append(open);
  if (target.last_sample?.status === "ok" && !target.archived && target.enabled) {
    row.append(element("span", "item-value", localNumber(target.last_sample.latency_ms) + " ms"));
  }
  row.append(setStatus(element("span"), sampleStatus(target)));
  if (configurable && !target.archived) {
    const actions = element("div", "item-actions");
    const edit = labeledIconButton("edit", "edit", () => openTargetDialog(targetById(target.id)));
    edit.dataset.action = "edit";
    actions.append(
      edit,
      labeledIconButton("trash", "remove", () => openArchiveDialog(target)),
    );
    row.append(actions);
  }
  return row;
}

function eventRow(outage, showTarget) {
  const row = element("div", "item-row");
  row.dataset.event = "outage";
  const endState = outage.ended_reason ?? "ended";
  const status = !outage.ended_at ? "outage" : endState;
  const mark = element("span", "item-icon" + (status === "outage" ? " warning" : ""));
  mark.append(icon(status === "recovered" ? "shield" : "alert"));
  const text = element("div", "item-main");
  const start = dateTime(outage.started_at);
  const end = outage.ended_at ? dateTime(outage.ended_at) : t("ongoing");
  const targetName = targetById(outage.target_id)?.name ?? t("target");
  text.append(element("strong", "", showTarget ? targetName : t("outage")));
  text.append(element("small", "", start + " – " + end));
  row.append(mark, text, setStatus(element("span"), status));
  return row;
}

function spikeRow(spike) {
  const row = element("div", "item-row");
  row.dataset.event = "spike";
  const mark = element("span", "item-icon warning");
  mark.append(icon("pulse"));
  const text = element("div", "item-main");
  text.append(element("strong", "", targetById(spike.target_id)?.name ?? t("target")));
  const measurement = t("spikeMeasurement", {
    latency: localNumber(spike.latency_ms),
    threshold: localNumber(spike.threshold_ms),
  });
  text.append(element("small", "", dateTime(spike.timestamp, "medium") + " · " + measurement));
  row.append(mark, text, setStatus(element("span"), "degraded", "latencySpike"));
  return row;
}

function currentRange() {
  if (customRange) return customRange;
  const end = Date.now() / 1000;
  return { start: end - duration, end };
}

function rangeQuery({ start, end }) {
  return new URLSearchParams({ start: String(start), end: String(end) }).toString();
}

function resetHistory() {
  historyRequest?.abort();
  history = null;
  historyRange = null;
  historyError = false;
  comparisonHistories.clear();
  comparisonError = false;
  historyRangeError = null;
  historyFetchedAt = 0;
}

function renderMetricGrid() {
  const stats = history?.stats;
  const total = (stats?.sent ?? 0) + (stats?.errors ?? 0);
  const cards = [
    ["latency", "averageLatency", "pulse", stats?.latency_ms, "ms"],
    ["jitter", "jitter", "wave", stats?.jitter_ms, "ms"],
    ["loss", "packetLoss", "loss", stats?.loss_pct, "%"],
    ["errors", "errorRate", "alert", total ? stats.errors : null, ""],
  ];
  byId("metrics-target").textContent = targetById(selectedId)?.name ?? "";
  byId("metrics").replaceChildren(...cards.map(([type, title, symbol, value, unit]) => {
    const card = element("div", "metric-card");
    card.dataset.type = type;
    const heading = element("div", "metric-heading");
    const mark = element("span", "metric-icon");
    mark.append(icon(symbol));
    heading.append(mark, element("span", "", t(title)));
    const measurement = element("div", "metric-value", localNumber(value));
    if (Number.isFinite(value) && unit) measurement.append(element("small", "", unit));
    card.append(heading, measurement);
    return card;
  }));
  const percentiles = [
    ["latency-min", "minimumLatency", stats?.latency_min_ms],
    ["latency-max", "maximumLatency", stats?.latency_max_ms],
    ["latency-p95", "p95Latency", stats?.latency_p95_ms],
    ["latency-p99", "p99Latency", stats?.latency_p99_ms],
  ];
  byId("latency-percentiles").replaceChildren(...percentiles.map(([type, title, value]) => {
    const stat = element("div", "latency-stat");
    stat.dataset.type = type;
    const measurement = element("strong", "", localNumber(value));
    if (Number.isFinite(value)) measurement.append(element("small", "", " ms"));
    stat.append(element("span", "", t(title)), measurement);
    return stat;
  }));
}

function comparisonDash(index) {
  return element("i", "comparison-dash comparison-" + index);
}

function renderComparisonPicker() {
  const candidates = targets.filter(({ id }) => id !== selectedId);
  byId("comparison-picker").hidden = !candidates.length || selectedId === null;
  const count = comparisonSelection.size;
  const countLabel = byId("comparison-count");
  countLabel.hidden = !count;
  countLabel.textContent = t("compareSelected", { count });
  const limit = byId("comparison-limit");
  limit.hidden = count < comparisonStyles.length;
  limit.textContent = t("comparisonLimit", { count: comparisonStyles.length + 1 });
  const fingerprint = JSON.stringify([locale, candidates.map(({ id, name, archived }) => [id, name, archived])]);
  if (comparisonPanel.dataset.fingerprint !== fingerprint) {
    const focused = comparisonPanel.contains(document.activeElement) ? document.activeElement.value : null;
    comparisonPanel.dataset.fingerprint = fingerprint;
    comparisonPanel.replaceChildren(...candidates.map(({ id, name, archived }) => {
      const option = element("label", "comparison-option");
      const input = element("input");
      input.type = "checkbox";
      input.value = String(id);
      option.append(input, element("span", "", archived ? name + " (" + t("archived") + ")" : name));
      return option;
    }));
    if (focused !== null) comparisonPanel.querySelector('input[value="' + focused + '"]')?.focus();
  }
  for (const option of comparisonPanel.querySelectorAll("input")) {
    option.checked = comparisonSelection.has(Number(option.value));
    option.disabled = !option.checked && count >= comparisonStyles.length;
  }
}

function renderComparisonLegend() {
  const legend = byId("comparison-legend");
  legend.hidden = !comparisonSelection.size;
  legend.replaceChildren(...Array.from(comparisonSelection, ([id, index]) => {
    const chip = element("span", "comparison-chip");
    chip.dataset.compareTarget = String(id);
    const data = comparisonHistories.get(id);
    if (data && !data.points.some(({ latency_ms }) => Number.isFinite(latency_ms))) {
      chip.append(comparisonDash(index), element("span", "", targetById(id)?.name), element("small", "", t("comparisonPending")));
    } else {
      chip.append(comparisonDash(index), element("span", "", targetById(id)?.name));
    }
    return chip;
  }));
}

function createLegend() {
  const buttons = series.map(({ key, label }) => {
    const button = element("button");
    button.type = "button";
    button.dataset.metric = key;
    button.append(element("i"), element("span", "", t(label)));
    button.setAttribute("aria-pressed", String(!hiddenSeries.has(key)));
    button.addEventListener("click", () => {
      if (hiddenSeries.has(key)) hiddenSeries.delete(key);
      else hiddenSeries.add(key);
      button.setAttribute("aria-pressed", String(!hiddenSeries.has(key)));
      renderHistory();
    });
    return button;
  });
  byId("chart-metrics").replaceChildren(...buttons);
}

function chartPoints(data) {
  return (data?.points ?? []).map((point) => ({
    timestamp: point.timestamp * 1000,
    latency: point.latency_ms,
    jitter: point.jitter_ms,
    loss: point.loss_pct,
  }));
}

function chartGap(data, target) {
  return Math.max(data?.bucket_seconds ?? 1, target?.interval_seconds ?? 1) * 2300;
}

function renderHistory() {
  const points = chartPoints(history);
  const currentTarget = targetById(selectedId);
  const range = historyRange ?? currentRange();
  const colors = getComputedStyle(root);
  const comparisons = Array.from(comparisonSelection, ([id, index]) => {
    const data = comparisonHistories.get(id);
    const target = targetById(id);
    const style = comparisonStyles[index];
    return {
      points: chartPoints(data),
      label: target?.name ?? t("target"),
      color: colors.getPropertyValue(style.color).trim(),
      dash: style.dash,
      gapMs: chartGap(data, target),
    };
  });
  const usablePoints = points.some((point) => series.some(({ key }) => Number.isFinite(point[key])))
    || comparisons.some(({ points: compared }) => compared.some(({ latency }) => Number.isFinite(latency)));
  const bucketSeconds = history?.bucket_seconds ?? comparisonHistories.values().next().value?.bucket_seconds ?? 1;
  historyChart.setData({
    points,
    comparisons,
    start: range.start * 1000,
    end: range.end * 1000,
    locale,
    gapMs: chartGap(history, currentTarget),
    bucketMs: bucketSeconds * 1000,
    metrics: series.map(({ key, label, unit, color }) => ({
      key, label: t(label), unit, color: colors.getPropertyValue(color).trim(), visible: !hiddenSeries.has(key),
    })),
    noValueLabel: t("noValue"),
    ariaLabel: t("chartLabel") + ". " + t("chartHelp"),
  });

  byId("chart-empty").hidden = usablePoints;
  let emptyTitle = "loading";
  let emptyHint;
  if (targetsLoaded && !currentTarget) {
    emptyTitle = "blankHistory";
    emptyHint = "blankHistoryHint";
  } else if (history?.stats.errors > 0) {
    emptyTitle = "probeFailedChart";
    emptyHint = "probeFailedHint";
  } else if (currentTarget && (customRange || currentTarget.archived || !currentTarget.enabled)) {
    emptyTitle = "noMeasurementsRange";
    emptyHint = "noMeasurementsHint";
  } else if (currentTarget) {
    emptyTitle = "waitingHistory";
    emptyHint = "waitingHistoryHint";
  }
  byId("chart-empty-title").textContent = t(emptyTitle);
  byId("chart-empty-hint").textContent = emptyHint ? t(emptyHint) : "";
  const sampleCount = (history?.stats.sent ?? 0) + (history?.stats.errors ?? 0);
  byId("sample-count").textContent = sampleCount ? t("sampleCount", { count: localNumber(sampleCount, 0) }) : "";
  const exportLink = byId("export");
  if (selectedId === null) {
    exportLink.removeAttribute("href");
    exportLink.setAttribute("aria-disabled", "true");
  } else {
    exportLink.href = "/api/targets/" + selectedId + "/export.csv?" + rangeQuery(range);
    exportLink.removeAttribute("aria-disabled");
  }
  setError("history-error", historyRangeError ?? (historyError ? "requestFailed" : null));
  setError("comparison-error", comparisonError ? "comparisonFailed" : null);
  renderMetricGrid();
  renderComparisonLegend();
  const recent = (history?.outages ?? []).slice(0, 3);
  byId("dashboard-events").replaceChildren(...(recent.length
    ? recent.map((outage) => eventRow(outage, false))
    : [emptyItem("clock", "noOutages")]));
}

function renderTargetSelect() {
  // Avoid closing a native select popup while a poll replaces options.
  if (targetSelect === document.activeElement && targetSelect.value === String(selectedId)) return;
  const options = [];
  if (!targets.length) options.push(new Option(t(targetsLoaded ? "chooseTarget" : "loading"), ""));
  for (const target of targets) {
    const state = target.archived ? " (" + t("archived") + ")" : "";
    options.push(new Option(target.name + state, String(target.id), false, selectedId === target.id));
  }
  targetSelect.replaceChildren(...options);
  targetSelect.disabled = !targets.length;
}

function renderDashboard() {
  const active = activeTargets();
  const statuses = active.filter((target) => target.enabled).map(sampleStatus);
  const health = statuses.some((status) => status === "offline" || status === "serverError")
    ? ["degraded", "issues"]
    : statuses.length ? ["monitoring", "monitoring"] : ["pending", targetsLoaded ? "noTargets" : "loading"];
  if (!statuses.length && active.length) health[1] = "paused";
  setStatus(byId("monitor-status"), ...health);
  renderTargetSelect();
  renderComparisonPicker();
  const node = byId("dashboard-targets");
  if (!node.contains(document.activeElement)) {
    node.replaceChildren(...(active.length
      ? active.slice(0, 4).map((target) => targetRow(target))
      : [emptyItem("target", targetsLoaded ? "noTargets" : "loading")]));
  }
  renderHistory();
}

function renderTargetManagement(force = false) {
  const node = byId("management-targets");
  if (!force && node.contains(document.activeElement)) return;
  const active = activeTargets();
  const archived = targets.filter((target) => target.archived);
  const rows = active.length ? active.map((target) => targetRow(target, true))
    : [emptyItem("target", targetsLoaded ? "noTargets" : "loading")];
  if (archived.length) {
    rows.push(element("h3", "", t("archivedTargets")), ...archived.map((target) => targetRow(target, true)));
  }
  node.replaceChildren(...rows);
}

function renderActivity() {
  setError("activity-error", activityError ? "requestFailed" : null);
  const node = byId("activity-events");
  if (!activity) {
    node.replaceChildren(...(activityError ? [] : [emptyItem("clock", "loading")]));
    return;
  }
  const { events, total } = activity;
  const rows = events.map(({ outage, spike }) => outage ? eventRow(outage, true) : spikeRow(spike));
  if (!rows.length && !activityError) rows.push(emptyItem("clock", "noEvents", "noEventsHint"));
  if (events.length < total) rows.push(element("p", "events-count", t("eventsShown", { count: events.length, total })));
  node.replaceChildren(...rows);
}

async function api(path, { method = "GET", signal, data } = {}) {
  const options = { method, signal, cache: "no-store" };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  if (!response.ok) throw Object.assign(new Error("HTTP " + response.status), { status: response.status });
  return response.status === 204 ? null : response.json();
}

async function loadTargets() {
  targetsRequest?.abort();
  const request = new AbortController();
  targetsRequest = request;
  try {
    const { targets: next } = await api("/api/targets?include_archived=true", { signal: request.signal });
    if (request.signal.aborted) return;
    targets = next;
    targetsLoaded = true;
    if (!targetById(selectedId)) {
      selectedId = activeTargets()[0]?.id ?? targets[0]?.id ?? null;
      resetHistory();
    }
    for (const id of comparisonSelection.keys()) {
      if (id === selectedId || !targetById(id)) {
        comparisonSelection.delete(id);
        comparisonHistories.delete(id);
      }
    }
    connectionError = false;
  } catch {
    if (request.signal.aborted) return;
    connectionError = true;
  }
  byId("connection-error").hidden = !connectionError;
  if (view === "dashboard") renderDashboard();
  else if (view === "targets") renderTargetManagement();
  else if (view === "activity") renderActivity();
}

async function loadHistory() {
  if (selectedId === null || view !== "dashboard") return;
  historyRequest?.abort();
  const request = new AbortController();
  historyRequest = request;
  const id = selectedId;
  const range = currentRange();
  historyFetchedAt = Date.now();
  const query = rangeQuery(range);
  const comparisonIds = [...comparisonSelection.keys()];
  const fetchHistory = (target, filters) => api("/api/targets/" + target + "/history?" + filters, { signal: request.signal });
  const [primary, ...secondary] = await Promise.allSettled([
    fetchHistory(id, query),
    ...comparisonIds.map((target) => fetchHistory(target, query + "&series_only=true")),
  ]);
  if (request.signal.aborted) return;

  historyError = primary.status === "rejected";
  comparisonError = secondary.some(({ status }) => status === "rejected");
  if (!historyError || !history) {
    history = primary.value ?? null;
    historyRange = range;
    comparisonHistories = new Map(secondary.flatMap((result, index) =>
      result.status === "fulfilled" ? [[comparisonIds[index], result.value]] : []));
  }
  renderHistory();
}

async function loadActivity() {
  if (view !== "activity") return;
  activityRequest?.abort();
  const request = new AbortController();
  activityRequest = request;
  const end = Date.now() / 1000;
  const query = rangeQuery({ start: end - Number(byId("activity-range").value), end });
  activityFetchedAt = Date.now();
  const [outages, spikes] = await Promise.allSettled([
    api("/api/outages?" + query, { signal: request.signal }),
    api("/api/spikes?" + query, { signal: request.signal }),
  ]);
  if (request.signal.aborted) return;
  activityError = outages.status === "rejected" || spikes.status === "rejected";
  if (outages.value || spikes.value) {
    const events = [
      ...(outages.value?.outages ?? []).map((outage) => ({ timestamp: outage.started_at, outage })),
      ...(spikes.value?.spikes ?? []).map((spike) => ({ timestamp: spike.timestamp, spike })),
    ];
    activity = {
      events: events.sort((left, right) => right.timestamp - left.timestamp).slice(0, 500),
      total: (outages.value?.outages_total ?? 0) + (spikes.value?.spikes_total ?? 0),
    };
  }
  renderActivity();
}

async function refresh() {
  const generation = ++refreshing;
  clearTimeout(refreshTimer);
  await loadTargets();
  if (generation !== refreshing) return;
  const chartInterval = duration > 3600 ? 30000 : 5000;
  const staleHistory = !history || (!customRange && Date.now() - historyFetchedAt >= chartInterval);
  if (view === "dashboard" && staleHistory) await loadHistory();
  if (view === "activity" && Date.now() - activityFetchedAt >= 30000) await loadActivity();
  if (generation !== refreshing) return;
  refreshTimer = setTimeout(refresh, view === "dashboard" ? 5000 : 15000);
}

function activateView() {
  const requested = location.hash.slice(1);
  view = Object.hasOwn(views, requested) ? requested : "dashboard";
  for (const key of Object.keys(views)) {
    const visible = key === view;
    byId("view-" + key).hidden = !visible;
    const link = document.querySelector('[data-view="' + key + '"]');
    if (visible) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  byId("current-view-label").textContent = t(views[view]);
  if (view === "dashboard") {
    renderDashboard();
    void loadHistory();
  } else {
    historyRequest?.abort();
  }
  if (view === "activity") {
    renderActivity();
    void loadActivity();
  } else {
    activityRequest?.abort();
  }
  if (view === "targets") renderTargetManagement(true);
  window.scrollTo({ top: 0 });
}

function setTheme() {
  root.dataset.theme = theme;
  byId("theme-toggle").replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
  localStorage.setItem("lagwatch-theme", theme);
  renderHistory();
}

function setLocale() {
  root.lang = locale;
  localStorage.setItem("lagwatch-language", locale);
  byId("locale-select").value = locale;
  for (const node of document.querySelectorAll("[data-i18n]")) {
    if (node.dataset.i18n) node.textContent = t(node.dataset.i18n);
  }
  for (const node of document.querySelectorAll("[data-label]")) {
    node.setAttribute("aria-label", t(node.dataset.label));
    if (node.matches("button")) node.title = t(node.dataset.label);
  }
  byId("current-view-label").textContent = t(views[view]);
  createLegend();
  renderDashboard();
  renderTargetManagement(true);
  renderActivity();
  renderBrowser();
}

function openTargetDialog(target = null) {
  editing = target;
  detectedGateway = null;
  byId("target-dialog-title").textContent = t(target ? "editTarget" : "addTarget");
  setError("target-error", null);
  targetFields.namedItem("name").value = target?.name ?? "";
  targetFields.namedItem("host").value = target?.host ?? "";
  targetFields.namedItem("interval_seconds").value = target?.interval_seconds ?? 2;
  targetFields.namedItem("spike_threshold_ms").value = target?.spike_threshold_ms ?? "";
  targetFields.namedItem("enabled").checked = target?.enabled ?? true;
  targetDialog.showModal();
}

function openArchiveDialog(target) {
  archiving = target;
  setError("remove-error", null);
  byId("remove-description").textContent = t("removeDescription", { name: target.name });
  removeDialog.showModal();
}

async function detectGateway() {
  const button = byId("detect-gateway");
  const request = new AbortController();
  gatewayRequest = request;
  button.disabled = true;
  setError("target-error", null);
  try {
    const { host } = await api("/api/gateway", { signal: request.signal });
    if (request.signal.aborted) return;
    if (!host) {
      setError("target-error", "gatewayUnavailable");
      return;
    }
    detectedGateway = host;
    targetFields.namedItem("host").value = host;
    const nameField = targetFields.namedItem("name");
    if (!nameField.value.trim()) nameField.value = t("defaultGateway");
    nameField.focus();
  } catch {
    if (!request.signal.aborted) setError("target-error", "requestFailed");
  } finally {
    if (gatewayRequest === request) {
      button.disabled = false;
      gatewayRequest = null;
    }
  }
}

function lockDialog(form, locked) {
  form.closest("dialog").dataset.locked = String(locked);
  for (const control of form.querySelectorAll("button, input")) control.disabled = locked;
}

async function saveTarget(event) {
  event.preventDefault();
  const threshold = targetFields.namedItem("spike_threshold_ms");
  const data = {
    name: targetFields.namedItem("name").value.trim(),
    host: targetFields.namedItem("host").value.trim(),
    interval_seconds: targetFields.namedItem("interval_seconds").valueAsNumber,
    enabled: targetFields.namedItem("enabled").checked,
    spike_threshold_ms: threshold.value === "" ? null : threshold.valueAsNumber,
  };
  const editedId = editing?.id;
  if (!editedId) data.is_gateway = data.host === detectedGateway;
  gatewayRequest?.abort();
  setError("target-error", null);
  lockDialog(targetForm, true);
  try {
    const target = await api(editedId ? "/api/targets/" + editedId : "/api/targets", {
      method: editedId ? "PUT" : "POST", data,
    });
    if (editedId) {
      targets = targets.map((previous) => previous.id === target.id ? target : previous);
    } else {
      targets = [...targets, target];
      selectedId = target.id;
      resetHistory();
    }
    targetDialog.close();
    await refresh();
    if (view === "targets") {
      renderTargetManagement(true);
      if (editedId) {
        byId("management-targets").querySelector('[data-target-id="' + editedId + '"] [data-action="edit"]')
          ?.focus({ preventScroll: true });
      }
    }
  } catch (error) {
    const problem = error.status === 422 ? "invalidTarget" : "requestFailed";
    setError("target-error", problem);
  } finally {
    lockDialog(targetForm, false);
  }
}

async function archiveTarget(event) {
  event.preventDefault();
  const form = byId("remove-form");
  setError("remove-error", null);
  lockDialog(form, true);
  try {
    await api("/api/targets/" + archiving.id, { method: "DELETE" });
    if (selectedId === archiving.id) selectedId = null;
    removeDialog.close();
    await refresh();
    if (view === "targets") {
      renderTargetManagement(true);
      byId("management-targets").querySelector('[data-target-id="' + archiving.id + '"] .item-select')
        ?.focus({ preventScroll: true });
    }
  } catch {
    setError("remove-error", "requestFailed");
  } finally {
    lockDialog(form, false);
  }
}

function localInputTime(seconds) {
  const time = new Date(seconds * 1000);
  const local = new Date(time - time.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
}

function toggleCustom() {
  const form = byId("custom-range");
  form.hidden = !form.hidden;
  byId("custom-toggle").setAttribute("aria-expanded", String(!form.hidden));
  if (!form.hidden) {
    const range = historyRange ?? currentRange();
    byId("range-start").value = localInputTime(range.start);
    byId("range-end").value = localInputTime(range.end);
  }
}

function markRange() {
  for (const button of byId("ranges").querySelectorAll("[data-range]")) {
    button.setAttribute("aria-pressed", String(!customRange && Number(button.dataset.range) === duration));
  }
}

function renderBrowser() {
  const startButton = byId("browser-start");
  startButton.disabled = Boolean(browserController);
  byId("browser-stop").hidden = !browserController;
  byId("browser-status").textContent = browserStatus ? t(browserStatus.key, browserStatus) : "";
  const progress = byId("browser-progress");
  progress.hidden = !browserController;
  progress.max = browserStatus?.total ?? 12;
  progress.value = browserStatus?.completed ?? 0;
  const resultPanel = document.querySelector(".browser-results");
  resultPanel.hidden = !browserResult;
  if (!browserResult) return;
  const { averageMs, jitterMs, p95Ms, failed, total, samples } = browserResult;
  const value = (ms) => Number.isFinite(ms) ? localNumber(ms) + " ms" : "—";
  const stats = [["average", value(averageMs)], ["p95", value(p95Ms)], ["jitter", value(jitterMs)], ["failed", failed + " / " + total]];
  byId("browser-metrics").replaceChildren(...stats.map(([label, amount]) => {
    const cell = element("div");
    cell.append(element("span", "", t(label)), element("strong", "", amount));
    return cell;
  }));
  byId("browser-samples").replaceChildren(...samples.map((sample, index) => {
    const label = sample === null ? t("failedSample") : value(sample);
    const cell = element("span", sample === null ? "failed" : "", label);
    cell.title = t("sample") + " " + (index + 1) + " · " + label;
    return cell;
  }));
}

async function startBrowserTest() {
  if (browserController) return;
  browserController = new AbortController();
  browserStatus = { key: "testProgress", completed: 0, total: 12 };
  browserResult = null;
  renderBrowser();
  try {
    browserResult = await runBrowserTest({
      signal: browserController.signal,
      onProgress: (progress) => {
        browserStatus = { key: "testProgress", ...progress };
        renderBrowser();
      },
    });
  } catch (error) {
    browserStatus = { key: error.name === "AbortError" ? "testStopped" : "requestFailed" };
  } finally {
    browserController = null;
    renderBrowser();
  }
}

window.addEventListener("hashchange", activateView);
byId("locale-select").addEventListener("change", (event) => {
  locale = event.target.value;
  setLocale();
});
byId("theme-toggle").addEventListener("click", () => {
  theme = theme === "dark" ? "light" : "dark";
  setTheme();
});
for (const button of document.querySelectorAll("[data-open-target]")) {
  button.addEventListener("click", () => openTargetDialog());
}
for (const button of document.querySelectorAll("[data-close-dialog]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}
for (const dialog of [targetDialog, removeDialog]) {
  dialog.addEventListener("cancel", (event) => {
    if (dialog.dataset.locked === "true") event.preventDefault();
  });
}
targetDialog.addEventListener("close", () => gatewayRequest?.abort());
byId("detect-gateway").addEventListener("click", detectGateway);
targetForm.addEventListener("submit", saveTarget);
byId("remove-form").addEventListener("submit", archiveTarget);
targetSelect.addEventListener("change", () => selectDashboardTarget(Number(targetSelect.value)));
comparisonPanel.addEventListener("change", (event) => {
  const input = event.target;
  if (!input.matches('input[type="checkbox"]') || input.disabled) return;
  const id = Number(input.value);
  if (input.checked) {
    const used = new Set(comparisonSelection.values());
    const index = comparisonStyles.findIndex((_style, index) => !used.has(index));
    if (index >= 0) comparisonSelection.set(id, index);
  } else {
    comparisonSelection.delete(id);
    comparisonHistories.delete(id);
  }
  comparisonError = false;
  renderComparisonPicker();
  renderHistory();
  void loadHistory();
});
byId("ranges").addEventListener("click", (event) => {
  const button = event.target.closest("[data-range]");
  if (!button) return;
  duration = Number(button.dataset.range);
  customRange = null;
  if (!byId("custom-range").hidden) toggleCustom();
  markRange();
  resetHistory();
  renderHistory();
  void loadHistory();
});
byId("custom-toggle").addEventListener("click", toggleCustom);
byId("custom-range").addEventListener("submit", (event) => {
  event.preventDefault();
  const start = new Date(byId("range-start").value).getTime() / 1000;
  const end = new Date(byId("range-end").value).getTime() / 1000;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || start >= end) {
    historyRangeError = "invalidRange";
    setError("history-error", historyRangeError);
    return;
  }
  if (end - start > 366 * 86400) {
    historyRangeError = "rangeTooLong";
    setError("history-error", historyRangeError);
    return;
  }
  customRange = { start, end };
  markRange();
  resetHistory();
  renderHistory();
  void loadHistory();
});
byId("activity-range").addEventListener("change", () => {
  activity = null;
  renderActivity();
  void loadActivity();
});
byId("browser-start").addEventListener("click", startBrowserTest);
byId("browser-stop").addEventListener("click", () => browserController?.abort());

setTheme();
setLocale();
activateView();
void refresh();
