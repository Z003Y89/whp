// Independent in-memory model of the operations used in trace.json.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const trace = JSON.parse(readFileSync(new URL("trace.json", import.meta.url)));
let terms, cursor, holder = null, until = 0, epoch = 0, cancelled = false;
let watermark = null, last = null;
const events = new Set(), offers = new Map(), reports = new Set();
function apply({op, actor, body: b, t}) {
  if (op === "create") { terms = b; cursor = b.initial_cursor; return 201; }
  if (op === "snapshot") return 200;
  if (op === "cancel") { if (!cancelled) epoch++; cancelled = true; holder = null; return 200; }
  if (cancelled || t >= terms.deadline_ms) return 409;
  function install() { holder = actor; until = Math.min(t + b.lease_ms, terms.deadline_ms); epoch++; return 200; }
  if (op === "claim") return holder && t < until ? 409 : install();
  if (op === "accept") {
    const o = offers.get(b.offer_id);
    if (!o || o.epoch !== epoch || actor !== o.recipient || t >= o.expiry) return 409;
    return install();
  }
  if (holder !== actor || b.epoch !== epoch || t >= until) return 409;
  if (op === "offer") {
    offers.set(b.offer_id, {epoch, recipient: b.recipient, expiry: Math.min(t + b.ttl_ms, until)});
    return 200;
  }
  if (op === "renew") { until = Math.max(until, Math.min(t + b.lease_ms, terms.deadline_ms)); return 200; }
  assert.equal(op, "report");
  if (reports.has(b.report_id)) return 200; // Trace retransmits identical bodies only.
  if (b.cursor_from !== cursor) return 409;
  last = b.outcome;
  if (["match", "checked_no_match"].includes(last)) {
    cursor = b.cursor_to;
    watermark = b.observed_through_ms;
    for (const id of b.match_ids ?? []) events.add(id);
  }
  reports.add(b.report_id);
  return 200;
}
for (const step of trace) {
  assert.equal(apply(step), step.status);
  const active = holder !== null && until > step.t;
  const state = cancelled ? "cancelled" : step.t >= terms.deadline_ms ? "expired" : active ? "active" : "unowned";
  const overdue = Math.min(terms.deadline_ms, step.t) - (watermark ?? trace[0].t) > terms.max_lag_ms;
  const health = ["blocked","partial"].includes(last) ? last : overdue ? "overdue" : watermark === null ? "unknown" : "fresh";
  assert.deepEqual({state, holder: state === "active" ? holder : null, epoch, cursor, health, intents: events.size}, step.view);
}
console.log(trace.length + " model transitions verified.");
