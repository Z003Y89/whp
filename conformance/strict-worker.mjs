// Synthetic source and receiving worker in one process for integration testing only.
import assert from "node:assert/strict";
import { watchClient } from "../examples/watch-client.mjs";
import { createPrivateKey } from "node:crypto";
import { readFileSync } from "node:fs";
import { signObservation, verifyObservation, digest } from "./proof.mjs";
const config = JSON.parse(readFileSync(0, "utf8"));
const scope = { audience: config.audience, source: "fixture", watch_id: "watch" };
const call = watchClient(config.port, "watch", config.secret);
const privateKey = createPrivateKey({key: Buffer.from(config.pkcs8, "base64"), format:"der", type:"pkcs8"});
const offer = {offer_id: "take", lease_ms: 60000};
const lease = await call("/accept", offer);
assert.deepEqual(await call("/accept", offer), lease);
const now = Date.now();
const report = {epoch: lease.epoch, report_id: "signed", outcome: "match", cursor_from: 0, cursor_to: 2,
  match_ids: ["z", "A"], observed_through_ms: now};
const proof = signObservation(privateKey, scope, report, "k1", now);
assert.equal((await call("/report", report, 400)).error, "source_proof_required");
assert.equal((await call("/report", {...report, cursor_to: 3, source_proof: proof}, 400)).error, "invalid_source_signature");
const packet = {...report, source_proof: proof};
assert.equal((await call("/report", packet)).recorded, true);
assert.equal((await call("/report", packet)).recorded, false);
const view = await call("");
const check = view.checks.at(-1);
const saved = {key_id: check.evidence.source_key_id, issued_ms: check.evidence.issued_ms,
  signature: check.evidence.signature};
assert(verifyObservation(config.public_hex, scope, check, saved));
assert.equal(digest(scope, check, saved), check.evidence.digest_sha256);
console.log(JSON.stringify(packet));
