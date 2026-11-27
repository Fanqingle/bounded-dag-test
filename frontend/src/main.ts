import { concurrentSeries, parseRows, type EventRecord } from "./timeline";

const plan = document.querySelector<HTMLTextAreaElement>("#plan")!;
const nInput = document.querySelector<HTMLInputElement>("#n")!;
const toolsBox = document.querySelector<HTMLDivElement>("#tools")!;
const errorsBox = document.querySelector<HTMLElement>("#errors")!;
const timelineBox = document.querySelector<HTMLDivElement>("#timeline")!;
const eventsBody = document.querySelector<HTMLTableSectionElement>("#events")!;
const canvas = document.querySelector<HTMLCanvasElement>("#concurrency")!;

const TOOLS = ["search", "summarize", "generate_image"] as const;
let events: EventRecord[] = [];
let source: EventSource | null = null;
let currentRun: string | null = null;

const COLORS: Record<string, string> = {
  queued: "#dbeafe",
  running: "#bbf7d0",
  retry_wait: "#fef08a",
  failed: "#fecaca",
  skipped: "#e5e7eb",
  cancelled: "#fbcfe8",
};

function toolControls(): void {
  toolsBox.innerHTML = "";
  for (const tool of TOOLS) {
    const line = document.createElement("div");
    line.dataset.tool = tool;
    line.innerHTML = `
      <strong>${tool}</strong>
      <label>latency <input class="latency" type="range" min="0" max="2000" step="50" value="400" /></label>
      <span class="latency-value">400</span>
      <label>failure <input class="failure" type="range" min="0" max="1" step="0.05" value="0" /></label>
      <span class="failure-value">0</span>
    `;
    toolsBox.appendChild(line);
  }
}

function readBody(): Record<string, unknown> {
  const tools: Record<string, { latency_ms: number; failure_rate: number }> = {};
  for (const tool of TOOLS) {
    const line = toolsBox.querySelector<HTMLDivElement>(`[data-tool="${tool}"]`)!;
    tools[tool] = {
      latency_ms: Number(line.querySelector<HTMLInputElement>(".latency")!.value),
      failure_rate: Number(line.querySelector<HTMLInputElement>(".failure")!.value),
    };
  }
  return {
    plan: JSON.parse(plan.value),
    n: Number(nInput.value),
    tools,
    time_scale: 1.0,
  };
}

function renderEvents(): void {
  eventsBody.innerHTML = "";
  for (const event of events) {
    const tr = document.createElement("tr");
    for (const value of [event.seq, event.type, event.step_id ?? "", event.attempt ?? ""]) {
      const td = document.createElement("td");
      td.textContent = String(value);
      tr.appendChild(td);
    }
    eventsBody.appendChild(tr);
  }
}

function renderTimeline(): void {
  timelineBox.innerHTML = "";
  const maxSeq = Math.max(1, ...events.map((event) => event.seq));
  for (const row of parseRows(events)) {
    const line = document.createElement("div");
    line.className = "timeline-row";
    const label = document.createElement("span");
    label.textContent = row.stepId;
    line.appendChild(label);
    for (const segment of row.segments) {
      const block = document.createElement("span");
      block.className = `segment ${segment.kind}`;
      block.style.background = COLORS[segment.kind];
      block.style.left = `${(segment.seq / maxSeq) * 100}%`;
      block.title = `${segment.kind} @ ${segment.seq}`;
      line.appendChild(block);
    }
    timelineBox.appendChild(line);
  }
}

function renderConcurrency(): void {
  const ctx = canvas.getContext("2d")!;
  const width = canvas.width;
  const height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  const series = concurrentSeries(events);
  const limit = Number(nInput.value);
  const maxSeq = Math.max(1, ...series.map((point) => point.seq));
  const y = (count: number): number => height - (count / Math.max(limit + 1, 1)) * height;
  ctx.strokeStyle = "#6b7280";
  ctx.setLineDash([5, 4]);
  ctx.beginPath();
  ctx.moveTo(0, y(limit));
  ctx.lineTo(width, y(limit));
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath();
  series.forEach((point, index) => {
    const px = (point.seq / maxSeq) * width;
    const py = y(point.count);
    if (index === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  ctx.stroke();
}

function render(): void {
  renderEvents();
  renderTimeline();
  renderConcurrency();
}

async function appendFromSnapshot(lastSeq: number): Promise<void> {
  if (!currentRun) return;
  const response = await fetch(`/api/runs/${currentRun}`);
  if (!response.ok) return;
  const snapshot = await response.json();
  if (snapshot.last_seq > lastSeq) {
    const stream = await fetch(`/api/runs/${currentRun}/events?last_event_id=${lastSeq}`);
    const text = await stream.text();
    for (const chunk of text.split("\n\n")) {
      const dataLine = chunk.split("\n").find((line) => line.startsWith("data: "));
      if (!dataLine) continue;
      events.push(JSON.parse(dataLine.slice(6)) as EventRecord);
    }
  }
}

function connect(runId: string, lastSeq: number): void {
  source?.close();
  const url = lastSeq > 0
    ? `/api/runs/${runId}/events?last_event_id=${lastSeq}`
    : `/api/runs/${runId}/events`;
  source = new EventSource(url);
  source.onmessage = (message) => {
    events.push(JSON.parse(message.data) as EventRecord);
    render();
  };
  source.onerror = async () => {
    const last = events.length ? events[events.length - 1].seq : 0;
    source?.close();
    await appendFromSnapshot(last);
    render();
    connect(runId, last);
  };
}

document.querySelector<HTMLButtonElement>("#load-example")!.onclick = async () => {
  const response = await fetch("/api/example");
  const example = await response.json();
  plan.value = JSON.stringify(example.plan, null, 2);
  nInput.value = String(example.n);
  for (const tool of TOOLS) {
    const line = toolsBox.querySelector<HTMLDivElement>(`[data-tool="${tool}"]`)!;
    const config = example.tools[tool];
    line.querySelector<HTMLInputElement>(".latency")!.value = String(config.latency_ms);
    line.querySelector<HTMLInputElement>(".failure")!.value = String(config.failure_rate);
  }
  errorsBox.textContent = "";
};

document.querySelector<HTMLButtonElement>("#run")!.onclick = async () => {
  errorsBox.textContent = "";
  events = [];
  render();
  let body: Record<string, unknown>;
  try {
    body = readBody();
  } catch (error) {
    errorsBox.textContent = String(error);
    return;
  }
  const response = await fetch("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok) {
    errorsBox.textContent = JSON.stringify(payload.errors ?? payload, null, 2);
    return;
  }
  currentRun = payload.run_id as string;
  connect(currentRun, 0);
};

document.querySelector<HTMLButtonElement>("#cancel")!.onclick = async () => {
  if (!currentRun) return;
  await fetch(`/api/runs/${currentRun}/cancel`, { method: "POST" });
};

toolControls();
render();
