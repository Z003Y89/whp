import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const doc = JSON.parse(readFileSync(0, "utf8"));
assert.equal(doc.version, "0.1", "unknown version");
const w = doc.watch;
// Independent consumer for the synthetic demo, not a general-purpose validator.
assert.deepEqual(doc.checks.map((c) => c.outcome), ["blocked", "match", "match"]);
assert.deepEqual(doc.lifecycle.map((c) => c.type), [
  "created", "claimed", "transferred", "cancelled",
]);
assert.equal(doc.state, "cancelled");
assert.equal(doc.holder, null);
assert.equal(w.cursor, 6);
assert.equal(doc.intents.length, 1);
const [i] = doc.intents;
const key = createHash("sha256")
  .update(JSON.stringify([w.id, w.source, i.event_id, i.action]))
  .digest("hex");
assert.equal(i.effect_key, key);
console.log("WHP 0.1: outage recorded; handoff and replay produced one local draft intent; watch cancelled.");
