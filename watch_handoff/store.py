"""Transactional reference coordinator, not a network authentication service."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass

MAX_INT = 2**53 - 1
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
RESULTS = frozenset({"match", "checked_no_match", "partial", "blocked"})
TTL_MAX = 300_000


class ProtocolError(ValueError):
    """Stable machine-readable error code in the exception message."""


@dataclass(frozen=True)
class Lease:
    watch_id: str
    holder: str
    epoch: int
    expires_ms: int


def token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise ProtocolError("invalid_identifier")
    return value


def uint(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_INT:
        raise ProtocolError("invalid_integer")
    return value


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def effect_key(watch_id, source, event_id, action):
    return hashlib.sha256(
        canonical([watch_id, source, event_id, action]).encode("ascii")
    ).hexdigest()


class Store:
    def __init__(self, path, *, clock=None, initialize=True, credential_expires_ms=None):
        self._credential_expires_ms = credential_expires_ms
        self._clock = clock or (lambda: time.time_ns() // 1_000_000)
        self._db = sqlite3.connect(path, isolation_level=None, timeout=5)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA synchronous=FULL")
        if not initialize:
            return
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript("""
        CREATE TABLE IF NOT EXISTS coordinator_clock (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), floor_ms INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO coordinator_clock VALUES(1,0);
        CREATE TABLE IF NOT EXISTS http_policy (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            audience TEXT, fingerprint TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS watches (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, mode TEXT NOT NULL,
            cursor INTEGER NOT NULL, deadline_ms INTEGER NOT NULL,
            max_lag_ms INTEGER NOT NULL, allowed_action TEXT, created_ms INTEGER NOT NULL,
            coverage_ms INTEGER, cancelled INTEGER NOT NULL DEFAULT 0,
            epoch INTEGER NOT NULL DEFAULT 0, holder TEXT, lease_until INTEGER
        );
        CREATE TABLE IF NOT EXISTS checks (
            watch_id TEXT NOT NULL REFERENCES watches(id), report_id TEXT NOT NULL,
            epoch INTEGER NOT NULL, recorded_ms INTEGER NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(watch_id, report_id)
        );
        CREATE TABLE IF NOT EXISTS intents (
            effect_key TEXT PRIMARY KEY, watch_id TEXT NOT NULL REFERENCES watches(id),
            event_id TEXT NOT NULL, action TEXT NOT NULL, created_ms INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handoffs (
            watch_id TEXT NOT NULL REFERENCES watches(id), offer_id TEXT NOT NULL,
            sender TEXT NOT NULL, recipient TEXT NOT NULL, epoch INTEGER NOT NULL,
            expires_ms INTEGER NOT NULL, accepted_epoch INTEGER,
            PRIMARY KEY(watch_id, offer_id)
        );
        CREATE TABLE IF NOT EXISTS lifecycle (
            seq INTEGER PRIMARY KEY,
            watch_id TEXT NOT NULL REFERENCES watches(id), type TEXT NOT NULL,
            epoch INTEGER NOT NULL, holder TEXT, recorded_ms INTEGER NOT NULL
        );
        """)

    def close(self):
        self._db.close()

    @contextmanager
    def _transaction(self, *, emergency=False):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            now = uint(self._clock())
            floor = self._db.execute(
                "SELECT floor_ms FROM coordinator_clock WHERE singleton=1"
            ).fetchone()[0]
            if now < floor and not emergency:
                raise ProtocolError("clock_rollback")
            now = max(now, floor)
            if now != floor:
                self._db.execute("UPDATE coordinator_clock SET floor_ms=? WHERE singleton=1", (now,))
            # Preserve observed expiry even when the operation rejects or only reads.
            self._db.execute("SAVEPOINT operation")
            try:
                if self._credential_expires_ms is not None and now >= self._credential_expires_ms:
                    raise ProtocolError("unauthenticated")
                yield now
            except ProtocolError:
                self._db.execute("ROLLBACK TO operation")
                self._db.commit()
                raise
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def check_credential(self):
        with self._transaction(emergency=True):
            pass

    def bind_policy(self, audience, fingerprint):
        """Fence lease generations before serving after a policy change."""
        with self._transaction(emergency=True) as now:
            policy = self._db.execute("SELECT * FROM http_policy").fetchone()
            if policy is None:
                if self._db.execute("SELECT 1 FROM watches LIMIT 1").fetchone():
                    raise ProtocolError("legacy_database_requires_new_baseline")
                self._db.execute("INSERT INTO http_policy VALUES(1,?,?)", (audience, fingerprint))
                return
            if policy["audience"] != audience:
                raise ProtocolError("database_profile_mismatch")
            if policy["fingerprint"] == fingerprint:
                return
            for row in self._db.execute("SELECT id,epoch FROM watches WHERE holder IS NOT NULL").fetchall():
                epoch = uint(row["epoch"] + 1)
                self._db.execute("UPDATE watches SET epoch=?,holder=NULL,lease_until=NULL WHERE id=?",
                                 (epoch, row["id"]))
                self._log(row["id"], "policy_changed", epoch, None, now)
            self._db.execute("UPDATE http_policy SET fingerprint=?", (fingerprint,))

    def _row(self, watch_id):
        row = self._db.execute(
            "SELECT * FROM watches WHERE id=?", (token(watch_id),)
        ).fetchone()
        if row is None:
            raise ProtocolError("unknown_watch")
        return row

    def _log(self, watch_id, kind, epoch, holder, now):
        if kind not in ("cancelled", "policy_changed") and self._db.execute(
            "SELECT count(*) FROM lifecycle WHERE watch_id=?", (watch_id,)
        ).fetchone()[0] >= 2048:
            raise ProtocolError("capacity_reached")
        self._db.execute(
            "INSERT INTO lifecycle(watch_id,type,epoch,holder,recorded_ms) VALUES(?,?,?,?,?)",
            (watch_id, kind, epoch, holder, now),
        )

    @staticmethod
    def _active(row, now):
        if row["cancelled"]:
            raise ProtocolError("cancelled")
        if now >= row["deadline_ms"]:
            raise ProtocolError("deadline_passed")

    def _owned(self, lease, now):
        row = self._row(lease.watch_id)
        self._active(row, now)
        if (row["holder"] != lease.holder or row["epoch"] != lease.epoch
                or row["lease_until"] is None or now >= row["lease_until"]):
            raise ProtocolError("stale_lease")
        return row

    def create(self, watch_id, *, source, mode, initial_cursor, deadline_ms,
               max_lag_ms, allowed_action=None):
        token(watch_id)
        token(source)
        if mode not in ("event", "poll"):
            raise ProtocolError("invalid_mode")
        uint(initial_cursor)
        uint(deadline_ms)
        uint(max_lag_ms, minimum=1)
        if allowed_action is not None:
            token(allowed_action)
        with self._transaction() as now:
            if deadline_ms <= now:
                raise ProtocolError("deadline_passed")
            if self._db.execute("SELECT count(*) FROM watches").fetchone()[0] >= 128:
                raise ProtocolError("capacity_reached")
            result = self._db.execute(
                """INSERT INTO watches(id,source,mode,cursor,deadline_ms,max_lag_ms,allowed_action,created_ms)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                (watch_id, source, mode, initial_cursor, deadline_ms, max_lag_ms, allowed_action, now),
            )
            if result.rowcount != 1:
                raise ProtocolError("watch_exists")
            self._log(watch_id, "created", 0, None, now)

    def _install_lease(self, row, holder, lease_ms, now, kind):
        token(holder)
        if uint(lease_ms, minimum=1) > TTL_MAX:
            raise ProtocolError("lease_too_long")
        epoch = uint(row["epoch"] + 1)
        until = min(now + lease_ms, row["deadline_ms"])
        self._db.execute(
            "UPDATE watches SET holder=?,epoch=?,lease_until=? WHERE id=?",
            (holder, epoch, until, row["id"]),
        )
        self._log(row["id"], kind, epoch, holder, now)
        return Lease(row["id"], holder, epoch, until)

    def claim(self, watch_id, holder, lease_ms):
        with self._transaction() as now:
            row = self._row(watch_id)
            self._active(row, now)
            if row["lease_until"] is not None and now < row["lease_until"]:
                raise ProtocolError("already_owned")
            return self._install_lease(row, holder, lease_ms, now, "claimed")

    def renew(self, lease, lease_ms):
        if uint(lease_ms, minimum=1) > TTL_MAX:
            raise ProtocolError("lease_too_long")
        with self._transaction() as now:
            row = self._owned(lease, now)
            until = max(row["lease_until"], min(now + lease_ms, row["deadline_ms"]))
            self._db.execute("UPDATE watches SET lease_until=? WHERE id=?", (until, lease.watch_id))
            self._log(lease.watch_id, "renewed", lease.epoch, lease.holder, now)
            return Lease(lease.watch_id, lease.holder, lease.epoch, until)

    def transfer(self, lease, next_holder, lease_ms):
        """Caller is a trusted coordinator; authenticate recipient before calling."""
        with self._transaction() as now:
            row = self._owned(lease, now)
            if next_holder == lease.holder:
                raise ProtocolError("same_holder")
            return self._install_lease(row, next_holder, lease_ms, now, "transferred")

    def offer(self, lease, *, offer_id, recipient, ttl_ms):
        token(offer_id)
        token(recipient)
        if uint(ttl_ms, minimum=1) > TTL_MAX:
            raise ProtocolError("lease_too_long")
        if recipient == lease.holder:
            raise ProtocolError("same_holder")
        with self._transaction() as now:
            row = self._owned(lease, now)
            existing = self._db.execute(
                "SELECT * FROM handoffs WHERE watch_id=? AND offer_id=?",
                (lease.watch_id, offer_id),
            ).fetchone()
            if existing is not None:
                if existing["recipient"] != recipient or existing["epoch"] != lease.epoch:
                    raise ProtocolError("idempotency_conflict")
                return existing["expires_ms"]
            until = min(now + ttl_ms, row["lease_until"], row["deadline_ms"])
            self._db.execute(
                "INSERT INTO handoffs VALUES(?,?,?,?,?,?,NULL)",
                (lease.watch_id, offer_id, lease.holder, recipient, lease.epoch, until),
            )
            self._log(lease.watch_id, "offered", lease.epoch, lease.holder, now)
            return until

    def pending_sender(self, watch_id, offer_id, recipient):
        row = self._db.execute(
            "SELECT sender FROM handoffs WHERE watch_id=? AND offer_id=? AND recipient=? AND accepted_epoch IS NULL",
            (token(watch_id), token(offer_id), token(recipient)),
        ).fetchone()
        return row["sender"] if row else None

    def accept(self, watch_id, *, offer_id, recipient, lease_ms, authorized_senders=None):
        token(offer_id)
        token(recipient)
        if uint(lease_ms, minimum=1) > TTL_MAX:
            raise ProtocolError("lease_too_long")
        with self._transaction() as now:
            row = self._row(watch_id)
            self._active(row, now)
            offer = self._db.execute(
                "SELECT * FROM handoffs WHERE watch_id=? AND offer_id=? AND recipient=?",
                (watch_id, offer_id, recipient),
            ).fetchone()
            if offer is None:
                raise ProtocolError("unknown_offer")
            if offer["accepted_epoch"] is not None:
                if (offer["accepted_epoch"] == row["epoch"] and row["holder"] == recipient
                        and row["lease_until"] is not None and now < row["lease_until"]):
                    return Lease(watch_id, recipient, row["epoch"], row["lease_until"])
                raise ProtocolError("stale_offer")
            if authorized_senders is not None:
                if offer["sender"] not in authorized_senders:
                    raise ProtocolError("stale_offer")
                expires = authorized_senders[offer["sender"]]
                if expires is not None and now >= expires:
                    raise ProtocolError("stale_offer")
            if (now >= offer["expires_ms"] or row["epoch"] != offer["epoch"]
                    or row["holder"] != offer["sender"]):
                raise ProtocolError("stale_offer")
            lease = self._install_lease(row, recipient, lease_ms, now, "transferred")
            self._db.execute(
                "UPDATE handoffs SET accepted_epoch=? WHERE watch_id=? AND offer_id=?",
                (lease.epoch, watch_id, offer_id),
            )
            return lease

    def cancel(self, watch_id):
        """Caller has independently verified principal's authority to cancel."""
        with self._transaction(emergency=True) as now:
            row = self._row(watch_id)
            if row["cancelled"]:
                return False
            epoch = uint(row["epoch"] + 1)
            self._db.execute(
                "UPDATE watches SET cancelled=1,epoch=?,holder=NULL,lease_until=NULL WHERE id=?",
                (epoch, watch_id),
            )
            self._log(watch_id, "cancelled", epoch, None, now)
            return True

    def report(self, lease, *, report_id, outcome, cursor_from, cursor_to,
               observed_through_ms=None, match_ids=(), reason_code=None, evidence=None,
               verify_evidence=None):
        token(report_id)
        if not isinstance(outcome, str) or outcome not in RESULTS:
            raise ProtocolError("invalid_outcome")
        uint(cursor_from)
        uint(cursor_to)
        if cursor_to < cursor_from:
            raise ProtocolError("invalid_range")
        if not isinstance(match_ids, (list, tuple)) or len(match_ids) > 256:
            raise ProtocolError("invalid_matches")
        ids = sorted(token(x) for x in match_ids)
        if len(set(ids)) != len(ids):
            raise ProtocolError("duplicate_matches")
        positive = outcome in ("match", "checked_no_match")
        if positive:
            uint(observed_through_ms)
            if bool(ids) != (outcome == "match") or (ids and cursor_from == cursor_to):
                raise ProtocolError("invalid_matches")
            if reason_code is not None:
                raise ProtocolError("unexpected_reason")
        else:
            token(reason_code)
            if observed_through_ms is not None or ids or cursor_to != cursor_from:
                raise ProtocolError("unverified_coverage")
        with self._transaction() as now:
            row = self._owned(lease, now)
            if verify_evidence is not None:
                evidence = verify_evidence(now)
            if evidence is not None:
                if (not positive or not isinstance(evidence, dict)
                        or set(evidence) != {"source_key_id", "digest_sha256", "issued_ms", "signature"}
                        or not isinstance(evidence["digest_sha256"], str)
                        or not re.fullmatch(r"[0-9a-f]{64}", evidence["digest_sha256"])):
                    raise ProtocolError("invalid_evidence")
                token(evidence["source_key_id"])
                uint(evidence["issued_ms"])
                if not re.fullmatch(r"[A-Za-z0-9_-]{86}", evidence["signature"]):
                    raise ProtocolError("invalid_evidence")
            body = canonical(dict(
                outcome=outcome, cursor_from=cursor_from, cursor_to=cursor_to,
                observed_through_ms=observed_through_ms, match_ids=ids, reason_code=reason_code,
                evidence=evidence,
            ))
            existing = self._db.execute(
                "SELECT body FROM checks WHERE watch_id=? AND report_id=?",
                (lease.watch_id, report_id),
            ).fetchone()
            if existing is not None:
                prior = json.loads(existing["body"])
                prior.setdefault("evidence", None)  # Journals written before signed proofs.
                if canonical(prior) != body:
                    raise ProtocolError("idempotency_conflict")
                return False
            if row["cursor"] != cursor_from:
                raise ProtocolError("cursor_mismatch")
            if positive and (
                observed_through_ms > now or (row["coverage_ms"] is not None
                and observed_through_ms < row["coverage_ms"])
            ):
                raise ProtocolError("invalid_watermark")
            count, size = self._db.execute(
                "SELECT count(*),coalesce(sum(length(body)),0) FROM checks WHERE watch_id=?",
                (lease.watch_id,),
            ).fetchone()
            if count >= 1024 or size + len(body) > 2_097_152:
                raise ProtocolError("capacity_reached")
            self._db.execute(
                "INSERT INTO checks VALUES(?,?,?,?,?)",
                (lease.watch_id, report_id, lease.epoch, now, body),
            )
            if positive:
                self._db.execute(
                    "UPDATE watches SET cursor=?,coverage_ms=? WHERE id=?",
                    (cursor_to, observed_through_ms, lease.watch_id),
                )
                if row["allowed_action"]:
                    for event_id in ids:
                        key = effect_key(
                            lease.watch_id, row["source"], event_id, row["allowed_action"],
                        )
                        self._db.execute(
                            "INSERT INTO intents VALUES(?,?,?,?,?) ON CONFLICT(effect_key) DO NOTHING",
                            (key, lease.watch_id, event_id, row["allowed_action"], now),
                        )
                    count = self._db.execute(
                        "SELECT count(*) FROM intents WHERE watch_id=?", (lease.watch_id,)
                    ).fetchone()[0]
                    if count > 4096:
                        raise ProtocolError("capacity_reached")
            return True

    def source(self, watch_id):
        return self._row(watch_id)["source"]

    def snapshot(self, watch_id):
        """Read a consistent view. No credentials or raw event payloads are exported."""
        with self._transaction() as now:
            row = self._row(watch_id)
            checks = self._db.execute(
                "SELECT report_id,epoch,recorded_ms,body FROM checks WHERE watch_id=? ORDER BY rowid",
                (watch_id,),
            ).fetchall()
            last = json.loads(checks[-1]["body"]) if checks else None
            if row["cancelled"]:
                state = "cancelled"
            elif now >= row["deadline_ms"]:
                state = "expired"
            elif row["lease_until"] is None or now >= row["lease_until"]:
                state = "unowned"
            else:
                state = "active"
            # Deadline freezes the observation window, not the freshness clock before it.
            end = min(now, row["deadline_ms"])
            coverage = row["coverage_ms"]
            if last and last["outcome"] in ("partial", "blocked"):
                health = last["outcome"]
            elif coverage is None:
                health = "overdue" if end - row["created_ms"] > row["max_lag_ms"] else "unknown"
            elif end - coverage > row["max_lag_ms"]:
                health = "overdue"
            else:
                health = "fresh"
            return {
                "version": "0.1", "as_of_ms": now,
                "watch": {k: row[k] for k in (
                    "id", "source", "mode", "cursor", "deadline_ms", "max_lag_ms",
                    "allowed_action", "created_ms", "coverage_ms", "epoch"
                )},
                "state": state, "coverage_health": health,
                "holder": row["holder"] if state == "active" else None,
                "lease_expires_ms": row["lease_until"] if state == "active" else None,
                "checks": [
                    {"report_id": c["report_id"], "epoch": c["epoch"],
                     "recorded_ms": c["recorded_ms"], "evidence": None, **json.loads(c["body"])}
                    for c in checks
                ],
                "intents": [dict(x) for x in self._db.execute(
                    "SELECT effect_key,event_id,action,created_ms FROM intents WHERE watch_id=? ORDER BY rowid",
                    (watch_id,),
                )],
                "lifecycle": [dict(x) for x in self._db.execute(
                    "SELECT type,epoch,holder,recorded_ms FROM lifecycle WHERE watch_id=? ORDER BY seq",
                    (watch_id,),
                )],
            }
