// Independent restricted wire encoder. No Python or coordinator imports.
import { createHash, createPublicKey, sign, verify } from "node:crypto";

function id(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value) ||
      /[^A-Za-z0-9_.:-]/.test(value)) throw new Error("invalid identifier");
  return value;
}
function integer(value) {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error("invalid integer");
  return value;
}
export function message(scope, report, proof) {
  const values = report.match_ids === undefined ? [] : report.match_ids;
  if (!Array.isArray(values)) throw new Error("invalid match_ids");
  const ids = values.map(id).sort();
  if (ids.length > 256 || new Set(ids).size !== ids.length ||
      !["match", "checked_no_match"].includes(report.outcome) ||
      (report.outcome === "match") !== Boolean(ids.length)) throw new Error("invalid outcome");
  if (report.cursor_to < report.cursor_from || (ids.length && report.cursor_from === report.cursor_to) ||
      report.observed_through_ms > proof.issued_ms) throw new Error("invalid bounds");
  const body = {
    audience: id(scope.audience), context: "whp.source_observation.0.1",
    issued_ms: integer(proof.issued_ms), key_id: id(proof.key_id),
    report: { cursor_from: integer(report.cursor_from), cursor_to: integer(report.cursor_to),
      match_ids: ids, observed_through_ms: integer(report.observed_through_ms),
      outcome: report.outcome, report_id: id(report.report_id) },
    source: id(scope.source), watch_id: id(scope.watch_id),
  };
  return Buffer.from(JSON.stringify(body), "utf8");
}
export function signObservation(privateKey, scope, report, key_id, issued_ms) {
  const proof = { key_id, issued_ms };
  return { ...proof, signature: sign(null, message(scope, report, proof), privateKey).toString("base64url") };
}
export function verifyObservation(publicHex, scope, report, proof) {
  if (Object.keys(proof).sort().join(",") !== "issued_ms,key_id,signature") return false;
  if (!/^[0-9a-f]{64}$/.test(publicHex) || publicHex.length !== 64) return false;
  const sig = Buffer.from(proof.signature, "base64url");
  if (sig.length !== 64 || sig.toString("base64url") !== proof.signature) return false;
  const key = createPublicKey({ key: { kty: "OKP", crv: "Ed25519",
    x: Buffer.from(publicHex, "hex").toString("base64url") }, format: "jwk" });
  return verify(null, message(scope, report, proof), key, sig);
}
export function digest(scope, report, proof) {
  return createHash("sha256").update(message(scope, report, proof)).digest("hex");
}
