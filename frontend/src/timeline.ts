export interface EventRecord {
  seq: number;
  ts: number;
  type: string;
  run_id: string;
  step_id: string | null;
  attempt: number | null;
  payload: Record<string, unknown>;
}

export interface Segment {
  kind: "queued" | "running" | "retry_wait" | "failed" | "skipped" | "cancelled";
  seq: number;
  ts: number;
  attempt: number | null;
}

export interface Row {
  stepId: string;
  segments: Segment[];
}

const SEGMENT_BY_TYPE: Record<string, Segment["kind"] | undefined> = {
  step_queued: "queued",
  step_started: "running",
  step_retry_scheduled: "retry_wait",
  step_failed: "failed",
  step_skipped: "skipped",
  step_cancelled: "cancelled",
};

export function parseRows(events: EventRecord[]): Row[] {
  const rows = new Map<string, Row>();
  for (const event of events) {
    const kind = SEGMENT_BY_TYPE[event.type];
    if (!kind || !event.step_id) continue;
    if (!rows.has(event.step_id)) {
      rows.set(event.step_id, { stepId: event.step_id, segments: [] });
    }
    rows.get(event.step_id)!.segments.push({
      kind,
      seq: event.seq,
      ts: event.ts,
      attempt: event.attempt,
    });
  }
  return [...rows.values()].sort((a, b) => a.stepId.localeCompare(b.stepId));
}

export function concurrentSeries(events: EventRecord[]): { seq: number; count: number }[] {
  const points: { seq: number; count: number }[] = [];
  let count = 0;
  for (const event of events) {
    if (event.type === "step_started") count += 1;
    if (
      event.type === "step_succeeded" ||
      event.type === "step_failed" ||
      event.type === "step_cancelled"
    ) {
      count = Math.max(0, count - 1);
    }
    points.push({ seq: event.seq, count });
  }
  return points;
}
