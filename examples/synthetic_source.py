"""Finite synthetic source with stable dense positions and an authoritative head time."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    upper_cursor: int
    through_ms: int
    # Every position, including nonmatches, must be present in the retained range.
    rows: tuple[tuple[int, str, bool], ...]


def inspect(batch, cursor, report_id):
    report = {"report_id": report_id, "cursor_from": cursor, "cursor_to": cursor}
    if batch is None:
        return report | {"outcome": "blocked", "reason_code": "source_offline"}
    ordered = {}
    for position, event, matches in batch.rows:
        if cursor < position <= batch.upper_cursor:
            if position in ordered and ordered[position] != (event, matches):
                return report | {"outcome": "partial", "reason_code": "inconsistent_position"}
            ordered[position] = (event, matches)
    if batch.upper_cursor < cursor or len(ordered) != batch.upper_cursor - cursor:
        return report | {"outcome": "partial", "reason_code": "source_gap"}
    ids = sorted({event for event, matches in ordered.values() if matches})
    return report | {"cursor_to": batch.upper_cursor, "outcome": "match" if ids else "checked_no_match",
                     "match_ids": ids, "observed_through_ms": batch.through_ms}
