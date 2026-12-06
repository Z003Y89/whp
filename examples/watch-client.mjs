import assert from "node:assert/strict";

export function watchClient(port, watchId, secret) {
  const root = `http://127.0.0.1:${port}/v0.1/watches/${encodeURIComponent(watchId)}`;
  return async function call(path, body, expected = 200) {
    const r = await fetch(root + path, {method: body ? "POST" : "GET",
      headers: {authorization: "Bearer " + secret, "content-type": "application/json"},
      body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(5000)});
    const value = await r.json();
    assert.equal(r.status, expected, JSON.stringify(value));
    return value;
  };
}
