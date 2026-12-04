const el = id => document.getElementById(id);
const form = el("settings");
const controls = el("fields");
const status = el("status");
const report = el("report");
const scenario = el("scenario");
const source = el("source");
const client = el("client");
const outcome = el("outcome");
const timeline = el("timeline");
const rowsPerPage = 8;
const policies = [
  {key: "token_bucket", label: "Token bucket", theme: "bucket"},
  {key: "sliding_log", label: "Sliding window", theme: "sliding"},
];

let data;
let replayed = [];
let intervals = [];
let selected = null;
let page = 0;
let running = false;

const count = value => value.toLocaleString();
const seconds = value => (value / 1000).toLocaleString(undefined, {maximumFractionDigits: 3}) + " s";

function make(tag, label) {
  const node = document.createElement(tag);
  if (label !== undefined) node.textContent = label;
  return node;
}

function differs(event) {
  return event.token_bucket.allowed !== event.sliding_log.allowed;
}

function chosenClient() {
  return client.value ? data.events.filter(event => event.client === client.value) : data.events;
}

function updateTraceHelp() {
  const file = source.files[0];
  el("clear-file").disabled = !file;
  scenario.disabled = Boolean(file);
  el("scenario-help").textContent = file ? file.name + " will be replayed." :
    scenario.selectedOptions[0].dataset.summary;
}

function announceEdit() {
  if (!data) return;
  status.dataset.error = "false";
  status.textContent = "Settings changed. Run comparison to refresh the report.";
}

function metric({key, label}, summary, settings) {
  const article = make("article");
  const item = summary[key];
  const admitted = make("p", count(item.allowed) + " admitted");
  const denied = make("small", count(item.blocked) + " blocked · " +
    (key === "token_bucket" ? count(settings.burst_capacity) + " capacity" :
      count(settings.limit) + " per window"));
  article.append(make("h3", label), admitted, denied);
  return article;
}

function renderReport(value) {
  const previous = client.value;
  data = value;
  const label = data.summary.total === 1 ? " request" : " requests";
  const settings = data.policy;
  el("example").textContent = data.trace + " · " + count(data.summary.total) + label +
    " · " + count(settings.limit) + " every " + seconds(settings.window_ms) + " per client";
  const different = data.summary.different;
  el("insight").textContent = different
    ? "The two policies make different admission decisions on " + count(different) + (different === 1 ? " request." : " requests.")
    : "Both policies make the same admission decisions on this trace.";
  el("summaries").replaceChildren(...policies.map(policy => metric(policy, data.summary, settings)));
  client.replaceChildren(new Option("All clients", ""), ...Object.keys(data.clients).map(key => new Option(key, key)));
  if (Object.hasOwn(data.clients, previous)) client.value = previous;
  report.hidden = false;
  buildTimeline();
}

function buildTimeline() {
  replayed = chosenClient();
  const first = replayed[0].time_ms;
  const end = replayed.at(-1).time_ms + 1;
  const span = end - first;
  const width = Math.ceil(span / 12);
  intervals = Array.from({length: Math.ceil(span / width)}, (_, index) => ({
    start: first + index * width,
    end: Math.min(end, first + (index + 1) * width),
    events: [],
  }));
  for (const item of replayed) intervals[Math.floor((item.time_ms - first) / width)].events.push(item);
  const highest = Math.max(...intervals.map(slot => slot.events.length), 1);
  timeline.style.setProperty("--intervals", intervals.length);
  el("left").textContent = seconds(first);
  el("right").textContent = seconds(end - 1);
  timeline.replaceChildren(...intervals.map(({start, end, events}, index) => {
    const bin = make("button");
    bin.type = "button";
    bin.className = "interval";
    bin.disabled = !events.length;
    bin.setAttribute("aria-pressed", "false");
    const requests = count(events.length) + (events.length === 1 ? " request" : " requests");
    bin.setAttribute("aria-label", seconds(start) + " to " + seconds(end) + ", " + requests);
    bin.title = bin.getAttribute("aria-label");
    for (const {key, theme} of policies) {
      const bar = make("span");
      bar.className = "series " + theme;
      bar.setAttribute("aria-hidden", "true");
      const allowed = events.filter(event => event[key].allowed).length;
      const denied = events.length - allowed;
      for (const [className, value] of [["rejected", denied], ["accepted", allowed]]) {
        const part = make("span");
        part.className = className;
        part.style.setProperty("--height", (value * 100 / highest) + "%");
        bar.append(part);
      }
      bin.append(bar);
    }
    bin.addEventListener("click", () => {
      selected = selected === index ? null : index;
      page = 0;
      for (const [i, node] of Array.from(timeline.children).entries()) {
        node.setAttribute("aria-pressed", String(i === selected));
      }
      showRows();
    });
    return bin;
  }));
  selected = null;
  page = 0;
  showRows();
}

function decisionCell(decision) {
  const cell = make("td");
  const main = make("span", decision.allowed ? "Admitted" : "429 Too many requests");
  main.className = "result";
  main.dataset.blocked = String(!decision.allowed);
  cell.append(main);
  if (!decision.allowed) {
    const detail = make("span", "Wait " + count(decision.wait_ms) + " ms · Retry-After " + count(decision.retry_after_seconds) + " s");
    detail.className = "wait";
    cell.append(detail);
  }
  return cell;
}

function showRows() {
  const interval = intervals[selected];
  const selectedEvents = interval ? interval.events : replayed;
  let matches = selectedEvents;
  if (outcome.value === "different") matches = selectedEvents.filter(differs);
  if (outcome.value === "blocked") matches = selectedEvents.filter(event => policies.some(({key}) => !event[key].allowed));
  const pageCount = Math.max(1, Math.ceil(matches.length / rowsPerPage));
  page = Math.min(page, pageCount - 1);
  const subset = matches.slice(page * rowsPerPage, (page + 1) * rowsPerPage);
  el("table-title").textContent = (interval ? seconds(interval.start) + "–" + seconds(interval.end) : "Full trace") +
    " · " + count(matches.length) + (matches.length === 1 ? " request" : " requests");
  const rows = subset.map(event => {
    const row = make("tr");
    row.append(make("td", seconds(event.time_ms)), make("td", event.client),
      ...policies.map(({key}) => decisionCell(event[key])));
    return row;
  });
  if (!rows.length) {
    const row = make("tr");
    const cell = make("td", "No requests match this filter.");
    cell.colSpan = 4;
    row.append(cell);
    rows.push(row);
  }
  el("rows").replaceChildren(...rows);
  el("pages").hidden = pageCount === 1;
  el("prev").disabled = page === 0;
  el("next").disabled = page === pageCount - 1;
  el("page").textContent = "Page " + (page + 1) + " of " + pageCount;
}

async function compare(event) {
  event?.preventDefault();
  if (running) return;
  running = true;
  controls.disabled = true;
  status.dataset.error = "false";
  status.textContent = "Replaying trace…";
  report.setAttribute("aria-busy", "true");
  try {
    const options = {
      scenario: scenario.value, limit: el("limit").valueAsNumber, window_ms: el("window").valueAsNumber,
      burst_capacity: el("capacity").valueAsNumber,
    };
    const file = source.files[0];
    if (file) {
      if (file.size > 65536) throw new Error("Choose a CSV up to 64 KiB.");
      options.csv = await file.text();
    }
    const response = await fetch("/api/compare", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(options),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Replay failed.");
    renderReport(result);
    status.textContent = "Comparison complete.";
  } catch (error) {
    status.dataset.error = "true";
    status.textContent = (error.message || "Replay failed.") + (data ? " Showing the last replay." : "");
  } finally {
    controls.disabled = false;
    report.removeAttribute("aria-busy");
    running = false;
  }
}

form.addEventListener("submit", compare);
form.addEventListener("input", announceEdit);
scenario.addEventListener("change", updateTraceHelp);
source.addEventListener("change", updateTraceHelp);
el("clear-file").addEventListener("click", () => {
  source.value = "";
  updateTraceHelp();
  announceEdit();
});
client.addEventListener("change", buildTimeline);
outcome.addEventListener("change", () => { page = 0; showRows(); });
el("prev").addEventListener("click", () => { page--; showRows(); });
el("next").addEventListener("click", () => { page++; showRows(); });
el("save").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(data, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const link = make("a");
  link.href = url;
  link.download = "quotalab-replay.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

compare();
