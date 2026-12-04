import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { digest, message, verifyObservation } from "./proof.mjs";
const v = JSON.parse(readFileSync(new URL("proof.json", import.meta.url)));
assert.equal(message(v.scope, v.report, v.proof).toString(), v.canonical);
assert.equal(digest(v.scope, v.report, v.proof), v.sha256);
assert.equal(verifyObservation(v.public_hex, v.scope, v.report, v.proof), true);
assert.equal(verifyObservation(v.public_hex, { ...v.scope, audience: "another" }, v.report, v.proof), false);
console.log("Ed25519 vector verified independently in Node.");
