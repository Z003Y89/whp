// Receiving agent. Its inputs are enrollment and an offer ID. All watch state comes over HTTP.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { watchClient } from "./watch-client.mjs";
import { verifyObservation } from "../conformance/proof.mjs";

const config = JSON.parse(readFileSync(0, "utf8"));
const call = watchClient(config.port, "watch", config.secret);
const lease = await call("/accept", {offer_id: config.offer_id, lease_ms: 60000});
const snapshot = await call("");
assert.equal(lease.holder, "b");
assert.equal(snapshot.holder, lease.holder);
assert.equal(snapshot.watch.epoch, lease.epoch);

const [quiet, blocked, partial] = snapshot.checks;
assert.deepEqual(snapshot.checks.map(check => check.outcome), ["checked_no_match", "blocked", "partial"]);
const scope = {audience: config.audience, watch_id: snapshot.watch.id, source: snapshot.watch.source};
assert(lease.epoch > quiet.epoch);
assert.deepEqual(await call("/renew", {epoch: quiet.epoch, lease_ms: 60000}, 409), {error: "stale_lease"});
const evidence = quiet.evidence;
assert(verifyObservation(config.public_hex, scope, quiet, {
  key_id: evidence.source_key_id, issued_ms: evidence.issued_ms, signature: evidence.signature,
}));
const cursor = snapshot.watch.cursor;
assert.equal(cursor, quiet.cursor_to);
assert.equal(snapshot.watch.coverage_ms, quiet.observed_through_ms);
for (const gap of [blocked, partial]) {
  assert.equal(gap.cursor_from, cursor);
  assert.equal(gap.cursor_to, cursor);
  assert.equal(gap.observed_through_ms, null);
  assert.equal(gap.evidence, null);
}

const url = new URL(config.feed);
url.searchParams.set("after", String(cursor));
const response = await fetch(url, {signal: AbortSignal.timeout(5000)});
assert.equal(response.status, 200);
const observation = await response.json();
assert.equal(observation.cursor_from, cursor);
assert(observation.cursor_to > cursor);
assert.deepEqual(observation.match_ids, ["train-cancelled"]);
assert(verifyObservation(config.public_hex, scope, observation, observation.source_proof));
assert.deepEqual(await call("/report", {...observation, epoch: lease.epoch}), {recorded: true});
const final = await call("");
assert.equal(final.watch.cursor, observation.cursor_to);
assert.equal(final.checks.at(-1).epoch, lease.epoch);
console.log(`JavaScript: resumed after ${cursor}, confirmed through ${final.watch.cursor}, found train-cancelled.`);
