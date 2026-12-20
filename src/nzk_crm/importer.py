"""Atomic, idempotent application of JSONL events to SQLite."""

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .events import Event, ValidationError, validate_event


class EventImportError(ValueError):
    """An input event cannot be imported."""


@dataclass(frozen=True)
class ImportResult:
    applied: int
    duplicate_events: int
    duplicate_entities: int

    @property
    def total(self) -> int:
        return self.applied + self.duplicate_events + self.duplicate_entities


def _lead(connection: sqlite3.Connection, key: dict[str, Any]) -> sqlite3.Row:
    identity = (key["source"], key["account"], key["external_id"])
    connection.execute(
        """INSERT INTO leads (source, account, external_id) VALUES (?, ?, ?)
           ON CONFLICT (source, account, external_id) DO NOTHING""",
        identity,
    )
    return connection.execute(
        "SELECT * FROM leads WHERE source = ? AND account = ? AND external_id = ?",
        identity,
    ).fetchone()


def _visit(
    connection: sqlite3.Connection, source: str, account: str, external_id: str
) -> sqlite3.Row:
    identity = (source, account, external_id)
    connection.execute(
        """INSERT INTO visits (source, account, external_id) VALUES (?, ?, ?)
           ON CONFLICT (source, account, external_id) DO NOTHING""",
        identity,
    )
    return connection.execute(
        "SELECT * FROM visits WHERE source = ? AND account = ? AND external_id = ?",
        identity,
    ).fetchone()


def _booking(connection: sqlite3.Connection, key: dict[str, Any]) -> sqlite3.Row:
    identity = (key["source"], key["external_id"])
    connection.execute(
        """INSERT INTO bookings (source, external_id) VALUES (?, ?)
           ON CONFLICT (source, external_id) DO NOTHING""",
        identity,
    )
    return connection.execute(
        "SELECT * FROM bookings WHERE source = ? AND external_id = ?", identity
    ).fetchone()


def _check_duplicate(row: sqlite3.Row, expected: dict[str, Any], event: Event) -> bool:
    """Return False for a repeated fact; reject contradictory entity data."""
    if any(row[field] != value for field, value in expected.items()):
        identity = (event["source"], event.get("account"), event["external_id"])
        raise EventImportError(f"conflicting {event['type']} data for {identity!r}")
    return False


def _apply_lead(connection: sqlite3.Connection, event: Event) -> bool:
    lead = _lead(connection, event)
    visit_id = None
    if "visit_id" in event:
        visit_id = _visit(connection, event["source"], event["account"], event["visit_id"])["id"]
    occurred_at = event["occurred_at"]
    if lead["occurred_at"] is not None:
        return _check_duplicate(lead, {"occurred_at": occurred_at, "visit_id": visit_id}, event)
    connection.execute(
        "UPDATE leads SET occurred_at = ?, visit_id = ? WHERE id = ?",
        (occurred_at, visit_id, lead["id"]),
    )
    return True


def _apply_visit(connection: sqlite3.Connection, event: Event) -> bool:
    visit = _visit(connection, event["source"], event["account"], event["external_id"])
    occurred_at = event["occurred_at"]
    if visit["occurred_at"] is not None:
        return _check_duplicate(visit, {"occurred_at": occurred_at}, event)
    connection.execute("UPDATE visits SET occurred_at = ? WHERE id = ?", (occurred_at, visit["id"]))
    return True


def _apply_booking(connection: sqlite3.Connection, event: Event) -> bool:
    booking = _booking(connection, event)
    lead_id = _lead(connection, event["lead"])["id"]
    created_at = event["occurred_at"]
    house_nights = event["house_nights"]
    if booking["created_at"] is not None:
        return _check_duplicate(
            booking,
            {"created_at": created_at, "lead_id": lead_id, "house_nights": house_nights},
            event,
        )
    connection.execute(
        "UPDATE bookings SET created_at = ?, lead_id = ?, house_nights = ? WHERE id = ?",
        (created_at, lead_id, house_nights, booking["id"]),
    )
    return True


def _apply_cancellation(connection: sqlite3.Connection, event: Event) -> bool:
    booking = _booking(connection, event)
    cancelled_at = event["occurred_at"]
    if booking["cancelled_at"] is not None:
        return _check_duplicate(booking, {"cancelled_at": cancelled_at}, event)
    connection.execute(
        "UPDATE bookings SET cancelled_at = ? WHERE id = ?", (cancelled_at, booking["id"])
    )
    return True


def _apply_payment(connection: sqlite3.Connection, event: Event) -> bool:
    booking_id = _booking(connection, event["booking"])["id"]
    key = (event["source"], event["external_id"])
    occurred_at = event["occurred_at"]
    payment_type = event["payment_type"]
    cursor = connection.execute(
        """INSERT INTO payments (source, external_id, booking_id, occurred_at, payment_type)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT (source, external_id) DO NOTHING""",
        (*key, booking_id, occurred_at, payment_type),
    )
    if cursor.rowcount == 1:
        return True
    payment = connection.execute(
        "SELECT * FROM payments WHERE source = ? AND external_id = ?", key
    ).fetchone()
    return _check_duplicate(
        payment,
        {"booking_id": booking_id, "occurred_at": occurred_at, "payment_type": payment_type},
        event,
    )


HANDLERS = {
    "lead.created": _apply_lead,
    "visit.created": _apply_visit,
    "booking.created": _apply_booking,
    "booking.cancelled": _apply_cancellation,
    "payment.received": _apply_payment,
}


def _apply_event(connection: sqlite3.Connection, event: Event) -> str:
    payload = json.dumps(event, sort_keys=True, separators=(",", ":"))
    event_id = event["event_id"]
    existing = connection.execute(
        "SELECT payload FROM imported_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    if existing is not None:
        if existing["payload"] != payload:
            raise EventImportError(f"event_id {event_id!r} reused with different data")
        return "duplicate_events"

    applied = HANDLERS[event["type"]](connection, event)
    connection.execute(
        "INSERT INTO imported_events (event_id, payload) VALUES (?, ?)", (event_id, payload)
    )
    return "applied" if applied else "duplicate_entities"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def import_file(connection: sqlite3.Connection, path: str | Path) -> ImportResult:
    """Import all nonblank lines in one transaction, or roll back the entire file."""
    path = Path(path)
    counts = {"applied": 0, "duplicate_events": 0, "duplicate_entities": 0}
    with connection, path.open("rb") as stream:
        connection.execute("BEGIN IMMEDIATE")
        for line_number, raw_line in enumerate(stream, start=1):
            try:
                line = raw_line.decode("utf-8")
                if not line.strip():
                    continue
                event = validate_event(json.loads(line, object_pairs_hook=_unique_object))
                counts[_apply_event(connection, event)] += 1
            except (ValueError, sqlite3.Error) as error:
                raise EventImportError(f"{path}:{line_number}: {error}") from error
    return ImportResult(**counts)
