"""Validation and normalization of the JSONL event contract."""

import re
from datetime import UTC, datetime
from typing import Any

Event = dict[str, Any]

TIMESTAMP_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)"
)
COMMON_FIELDS = {"event_id", "type", "occurred_at", "source", "external_id"}
EVENT_FIELDS = {
    "lead.created": {"account"},
    "visit.created": {"account"},
    "booking.created": {"lead", "house_nights"},
    "booking.cancelled": set(),
    "payment.received": {"booking", "payment_type"},
}


class ValidationError(ValueError):
    """An event does not match the input contract."""


def utc_timestamp(value: datetime) -> str:
    """Fixed-width UTC string suitable for chronological comparison in SQLite."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _timestamp(value: object) -> str:
    if not isinstance(value, str) or not TIMESTAMP_PATTERN.fullmatch(value):
        raise ValidationError("occurred_at: expected ISO 8601 timestamp with timezone")
    try:
        return utc_timestamp(datetime.fromisoformat(value))
    except (ValueError, OverflowError) as error:
        raise ValidationError("occurred_at: invalid timestamp") from error


def _string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValidationError(f"{field}: expected a non-empty string without outer whitespace")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValidationError(f"{field}: invalid Unicode string") from error
    return value


def _keys(value: object, required: set[str], optional: set[str], field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError(f"{field}: expected an object")
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing:
        raise ValidationError(f"{field}: missing fields: {', '.join(sorted(missing))}")
    if extra:
        raise ValidationError(f"{field}: unknown fields: {', '.join(sorted(extra))}")
    return value


def _reference(value: object, fields: set[str], name: str) -> dict[str, str]:
    reference = _keys(value, fields, set(), name)
    return {field: _string(item, f"{name}.{field}") for field, item in reference.items()}


def validate_event(value: object) -> Event:
    if not isinstance(value, dict):
        raise ValidationError("event: expected an object")
    event_type = _string(value.get("type"), "type")
    if event_type not in EVENT_FIELDS:
        raise ValidationError(f"type: unsupported event type {event_type!r}")

    optional = {"visit_id"} if event_type == "lead.created" else set()
    event = _keys(value, COMMON_FIELDS | EVENT_FIELDS[event_type], optional, "event").copy()
    for field in ("event_id", "source", "external_id"):
        _string(event[field], field)
    event["occurred_at"] = _timestamp(event["occurred_at"])

    if event_type in ("lead.created", "visit.created"):
        _string(event["account"], "account")
    if "visit_id" in event:
        _string(event["visit_id"], "visit_id")
    if event_type == "booking.created":
        event["lead"] = _reference(event["lead"], {"source", "account", "external_id"}, "lead")
        nights = event["house_nights"]
        if type(nights) is not int or not 1 <= nights <= 2**63 - 1:
            raise ValidationError("house_nights: expected a positive SQLite integer")
    if event_type == "payment.received":
        event["booking"] = _reference(event["booking"], {"source", "external_id"}, "booking")
        if event["payment_type"] not in ("prepayment", "balance"):
            raise ValidationError("payment_type: expected 'prepayment' or 'balance'")
    return event
