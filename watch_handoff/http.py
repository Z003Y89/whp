"""Loopback HTTP profile. Use a single-tenant private network and TLS proxy in production."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import socket
import sqlite3
import time
from threading import BoundedSemaphore

from .attest import AttestationPolicy
from .identity import Introspector
from .store import Lease, ProtocolError, Store, canonical, token, uint

MAX_BODY = 48_000
BEARER = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
ROUTE = re.compile(r"/v0\.1/watches(?:/([A-Za-z0-9][A-Za-z0-9_.:-]{0,127}))?"
                   r"(?:/(claim|renew|offer|accept|report|cancel))?\Z")
CONTROLLER = {"create", "cancel"}
WORKER = {"claim", "renew", "offer", "accept", "report"}


@dataclass(frozen=True)
class Principal:
    name: str
    secret: str
    role: str
    sources: frozenset[str]
    expires_ms: int | None = None


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ProtocolError("duplicate_json_key")
        result[key] = value
    return result


def decode(raw):
    def bad_constant(_):
        raise ProtocolError("invalid_json")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys,
                          parse_constant=bad_constant)
    except (UnicodeError, RecursionError, ValueError) as err:
        if isinstance(err, ProtocolError):
            raise
        raise ProtocolError("invalid_json") from err


def parse_principals(raw):
    config = decode(raw.encode())
    if not isinstance(config, list) or not 1 <= len(config) <= 64:
        raise ValueError("invalid principal list")
    result = []
    for item in config:
        if not isinstance(item, dict) or set(item) - {"expires_ms"} != {"name", "secret", "role", "sources"}:
            raise ValueError("invalid principal")
        name, secret, role, sources = (item[k] for k in ("name", "secret", "role", "sources"))
        token(name)
        if (not isinstance(secret, str) or not BEARER.fullmatch(secret)
                or role not in ("controller", "worker", "reader")
                or not isinstance(sources, list) or not sources):
            raise ValueError("invalid principal")
        if any(name == p.name or hmac.compare_digest(secret, p.secret) for p in result):
            raise ValueError("duplicate principal or secret")
        expires = uint(item["expires_ms"], minimum=1) if "expires_ms" in item else None
        result.append(Principal(name, secret, role, frozenset(token(s) for s in sources), expires))
    return tuple(result)


class Coordinator(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, path, principals, port=0, *, clock=None, attestations=None, identity=None):
        self.path, self.principals = path, principals
        self.clock = clock or (lambda: time.time_ns() // 1_000_000)
        self.attestations = attestations
        self.identity = identity
        self._slots = BoundedSemaphore(32)
        self._lock = open(str(path) + ".lock", "a+b")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Bind the port before making any durable policy changes.
            super().__init__(("127.0.0.1", port), Handler)
            initial = Store(path, clock=clock)
            try:
                members = sorted((p.name, p.role, sorted(p.sources), p.secret, p.expires_ms) for p in principals)
                keys = sorted((s, k, v.public_bytes_raw().hex())
                              for (s, k), v in attestations.keys.items()) if attestations else []
                fingerprint = hashlib.sha256(canonical([
                    members, keys, attestations.max_age_ms if attestations else None,
                    identity.binding if identity else None,
                ]).encode()).hexdigest()
                binding = attestations.audience if attestations else None
                if identity:
                    binding = canonical([binding, identity.binding])
                initial.bind_policy(binding, fingerprint)
            finally:
                initial.close()
        except BaseException:
            if hasattr(self, "socket"):
                self.socket.close()
            self._lock.close()
            raise

    def server_close(self):
        super().server_close()
        self._lock.close()

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(5)
        return conn, addr


class Handler(BaseHTTPRequestHandler):
    server_version = "WHP/0.1"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Headers, secrets, and identifiers are not emitted by this reference.
        pass

    def respond(self, status, payload):
        data = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(data)

    def principal(self):
        headers = self.headers.get_all("Authorization", [])
        if len(headers) != 1 or not headers[0].isascii() or not headers[0].startswith("Bearer "):
            return None
        secret = headers[0][7:]
        if not BEARER.fullmatch(secret):
            return None
        identity = None
        for p in self.server.principals:
            if hmac.compare_digest(secret, p.secret):
                identity = p
        if identity and self.server.identity:
            identity = self.server.identity.resolve(identity, self.server.clock())
        if identity and identity.expires_ms is not None:
            auth = Store(self.server.path, clock=self.server.clock, initialize=False,
                         credential_expires_ms=identity.expires_ms)
            try:
                auth.check_credential()
            finally:
                auth.close()
        return identity

    def body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0]):
            raise ProtocolError("invalid_content_length")
        if self.headers.get_all("Transfer-Encoding"):
            raise ProtocolError("unsupported_transfer_encoding")
        size = int(lengths[0])
        if size > MAX_BODY:
            raise ProtocolError("body_too_large")
        if self.headers.get_content_type() != "application/json":
            raise ProtocolError("unsupported_content_type")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ProtocolError("incomplete_body")
        data = decode(raw)
        if type(data) is not dict:
            raise ProtocolError("invalid_body")
        return data

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method):
        try:
            self._dispatch(method)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        except ProtocolError as err:
            code = str(err)
            status = {
                "unauthenticated": 401, "forbidden": 403,
                "unknown_watch": 404, "unknown_offer": 404, "not_found": 404,
                "body_too_large": 413, "unsupported_content_type": 415,
                "cancelled": 409, "deadline_passed": 409, "stale_lease": 409,
                "already_owned": 409, "watch_exists": 409, "stale_offer": 409,
                "cursor_mismatch": 409, "idempotency_conflict": 409,
                "identity_unavailable": 503, "clock_rollback": 503, "capacity_reached": 409,
            }.get(code, 400)
            self.respond(status, {"error": code})
        except (sqlite3.Error, OSError):
            self.respond(503, {"error": "coordinator_unavailable"})

    @staticmethod
    def fields(data, keys, optional=()):
        if not set(keys) <= set(data) <= (set(keys) | set(optional)):
            raise ProtocolError("invalid_fields")

    def _dispatch(self, method):
        user = self.principal()
        if user is None:
            raise ProtocolError("unauthenticated")
        match = ROUTE.fullmatch(self.path)
        if not match:
            raise ProtocolError("not_found")
        ident, verb = match.groups()
        if (method == "GET" and (ident is None or verb is not None)
                or method == "POST" and ident is not None and verb is None):
            raise ProtocolError("not_found")
        if method == "POST":
            verb = verb or "create"
            if (verb in CONTROLLER and user.role != "controller"
                    or verb in WORKER and user.role != "worker"):
                raise ProtocolError("forbidden")
            data = self.body()
        else:
            verb, data = "snapshot", {}
        store = Store(self.server.path, clock=self.server.clock, initialize=False,
                      credential_expires_ms=user.expires_ms)
        try:
            if verb == "create":
                self.fields(data, ("id", "source", "mode", "initial_cursor", "deadline_ms", "max_lag_ms"),
                            ("allowed_action",))
                source = token(data["source"])
                if source not in user.sources:
                    raise ProtocolError("forbidden")
                ident = data.pop("id")
                store.create(ident, **data)
                return self.respond(201, store.snapshot(ident))
            # Read source only for authorization; no snapshot/journal is loaded until authorized.
            try:
                source = store.source(ident)
            except ProtocolError as err:
                if str(err) == "unknown_watch":
                    raise ProtocolError("not_found") from err
                raise
            if source not in user.sources:
                raise ProtocolError("not_found")
            if verb == "snapshot":
                return self.respond(200, store.snapshot(ident))
            if verb == "cancel":
                self.fields(data, ())
                return self.respond(200, {"cancelled": store.cancel(ident)})
            if verb == "claim":
                self.fields(data, ("lease_ms",))
                return self.respond(200, asdict(store.claim(ident, user.name, data["lease_ms"])))
            if verb == "accept":
                self.fields(data, ("offer_id", "lease_ms"))
                eligible = {p.name: p.expires_ms for p in self.server.principals
                            if p.role == "worker" and source in p.sources}
                if self.server.identity:
                    sender = store.pending_sender(ident, data["offer_id"], user.name)
                    configured = sender in eligible
                    eligible = {}
                    if configured:
                        principal = next(p for p in self.server.principals if p.name == sender)
                        try:
                            current = self.server.identity.resolve(principal, self.server.clock())
                        except ProtocolError as err:
                            if str(err) not in ("unauthenticated", "forbidden"):
                                raise
                            raise ProtocolError("stale_offer") from err
                        if source not in current.sources:
                            raise ProtocolError("stale_offer")
                        eligible[sender] = current.expires_ms
                return self.respond(200, asdict(store.accept(
                    ident, recipient=user.name, authorized_senders=eligible, **data)))
            if verb == "renew":
                self.fields(data, ("epoch", "lease_ms"))
            elif verb == "offer":
                self.fields(data, ("epoch", "offer_id", "recipient", "ttl_ms"))
                if not any(
                    p.name == data["recipient"] and p.role == "worker" and source in p.sources
                    and (p.expires_ms is None or self.server.clock() < p.expires_ms)
                    for p in self.server.principals
                ):
                    raise ProtocolError("forbidden")
            else:
                self.fields(data, ("epoch", "report_id", "outcome", "cursor_from", "cursor_to"),
                            ("observed_through_ms", "match_ids", "reason_code", "source_proof"))
            lease = Lease(ident, user.name, uint(data.pop("epoch"), minimum=1), 0)
            if verb == "renew":
                return self.respond(200, asdict(store.renew(lease, data["lease_ms"])))
            if verb == "offer":
                return self.respond(200, {"expires_ms": store.offer(lease, **data)})
            supplied_proof = "source_proof" in data
            proof = data.pop("source_proof", None)
            if data["outcome"] in ("match", "checked_no_match") and self.server.attestations:
                def verify(now):
                    return self.server.attestations.verify(
                        source=source, watch_id=ident, now_ms=now, report=data, proof=proof)
                return self.respond(200, {"recorded": store.report(lease, verify_evidence=verify, **data)})
            elif supplied_proof:
                raise ProtocolError("unexpected_source_proof")
            return self.respond(200, {"recorded": store.report(lease, **data)})
        finally:
            store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, default=8765)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--require-source-proofs", dest="strict", action="store_true", default=True)
    profile.add_argument("--unsigned-fixture", dest="strict", action="store_false",
                         help="allow unsigned observations in isolated synthetic demonstrations")
    parser.add_argument("--require-idp", action="store_true",
                        help="require fresh HTTPS token introspection for enrolled identities")
    opts = parser.parse_args()
    if opts.require_idp and not opts.strict:
        parser.error("the identity-provider profile requires strict source proofs")
    try:
        principals = parse_principals(os.environ["WHP_PRINCIPALS"])
    except (KeyError, ValueError):
        parser.exit(2, "WHP_PRINCIPALS is missing or invalid; see spec/http-0.1.md.\n")
    policy = None
    if opts.strict:
        try:
            if any(p.expires_ms is None for p in principals):
                raise ValueError("finite principal expiry required")
            config = decode(os.environ["WHP_ATTESTATIONS"].encode())
            policy = AttestationPolicy(**config)
            known_sources = {source for source, _ in policy.keys}
            if not {s for p in principals for s in p.sources} <= known_sources:
                raise ValueError("uncovered source")
        except (KeyError, ValueError, TypeError, ImportError):
            parser.exit(2, "Strict mode requires expiring principals, WHP_ATTESTATIONS and the signed extra.\n")
    identity = None
    if opts.require_idp:
        try:
            identity = Introspector(**decode(os.environ["WHP_IDP"].encode()))
            if identity.audience != policy.audience:
                raise ValueError("wrong audience")
        except (KeyError, ValueError, TypeError, OSError):
            parser.exit(2, "Valid WHP_IDP settings and matching audience are required.\n")
    with Coordinator(opts.db, principals, opts.port, attestations=policy, identity=identity) as service:
        print(f"WHP listening on 127.0.0.1:{service.server_port}", flush=True)
        service.serve_forever()


if __name__ == "__main__":
    main()
