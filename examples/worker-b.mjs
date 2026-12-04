// Independent JS client: only uses the HTTP binding, not the Python coordinator internals.
import assert from "node:assert/strict";

const base = process.env.WHP_DEMO_HTTP;
const secret = process.env.WHP_DEMO_SECRET;

async function post(operation, body, expected = 200) {
  const response = await fetch(`${base}/v0.1/watches/fixture/${operation}`, {
    method: "POST",
    headers: { authorization: `Bearer ${secret}`, "content-type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(5000),
  });
  assert.equal(response.status, expected);
  return response.json();
}

const lease = await post("accept", { offer_id: "take-1", lease_ms: 60000 });
assert.equal(lease.holder, "worker-b");
const report = {
  epoch: lease.epoch,
  outcome: "match",
  cursor_from: 4,
  cursor_to: 5,
  report_id: "b-1",
  observed_through_ms: Number(process.env.WHP_DEMO_CLOCK),
  match_ids: ["fixture-cancel-1"],
};
assert.equal((await post("report", report)).recorded, true);
assert.equal((await post("report", report)).recorded, false);
assert.equal((await post("report", {
  ...report, report_id: "b-replay", cursor_from: 5, cursor_to: 6,
})).recorded, true);
