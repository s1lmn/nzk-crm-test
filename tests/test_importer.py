import json
import random
from contextlib import closing
from datetime import date
from pathlib import Path
from sqlite3 import Connection

import pytest

from nzk_crm.db import connect, initialize
from nzk_crm.events import Event
from nzk_crm.importer import EventImportError, ImportResult, import_file
from nzk_crm.report import DailyReport, daily_report

DAY = date(2026, 6, 15)
EXPECTED = DailyReport("2026-06-15", 3, 1, 2)
DATA = Path(__file__).resolve().parents[1] / "data" / "events.jsonl"
TABLES = ("leads", "visits", "bookings", "payments", "imported_events")


def load(connection: Connection, tmp_path: Path, events: list[Event]) -> ImportResult:
    path = tmp_path / "batch.jsonl"
    path.write_text("\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8")
    return import_file(connection, path)


def rows(connection: Connection, query: str, params: tuple = ()) -> list[tuple]:
    return [tuple(row) for row in connection.execute(query, params)]


def counts(connection: Connection) -> dict[str, int]:
    return {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES
    }


def assert_complete_state(connection: Connection) -> None:
    assert daily_report(connection, DAY) == EXPECTED
    assert counts(connection) == {
        "leads": 3,
        "visits": 1,
        "bookings": 2,
        "payments": 2,
        "imported_events": 9,
    }
    assert rows(
        connection,
        """
        SELECT source, account, external_id, occurred_at FROM leads
        ORDER BY source, account, external_id
    """,
    ) == [
        ("vk", "1", "42", "2026-06-15T07:00:00.000000+00:00"),
        ("vk", "2", "42", "2026-06-15T07:05:00.000000+00:00"),
        ("website", "main", "F1", "2026-06-15T07:10:00.000000+00:00"),
    ]
    assert rows(
        connection,
        """
        SELECT l.external_id, v.source, v.account, v.external_id, v.occurred_at
        FROM leads l JOIN visits v ON v.id = l.visit_id
    """,
    ) == [("F1", "website", "main", "V1", "2026-06-15T07:09:00.000000+00:00")]
    assert rows(
        connection,
        """
        SELECT b.external_id, l.source, l.account, l.external_id,
               b.house_nights, b.created_at, b.cancelled_at
        FROM bookings b JOIN leads l ON l.id = b.lead_id ORDER BY b.external_id
    """,
    ) == [
        ("B1", "vk", "1", "42", 2, "2026-06-15T07:30:00.000000+00:00", None),
        (
            "B2",
            "vk",
            "2",
            "42",
            1,
            "2026-06-15T08:00:00.000000+00:00",
            "2026-06-15T08:15:00.000000+00:00",
        ),
    ]
    assert rows(
        connection,
        """
        SELECT p.source, p.external_id, b.external_id, p.payment_type, p.occurred_at
        FROM payments p JOIN bookings b ON b.id = p.booking_id ORDER BY p.external_id
    """,
    ) == [
        ("crm", "P1", "B1", "prepayment", "2026-06-15T07:40:00.000000+00:00"),
        ("crm", "P2", "B1", "balance", "2026-06-15T12:00:00.000000+00:00"),
    ]
    assert rows(connection, "PRAGMA foreign_key_check") == []


def test_initial_file(connection: Connection) -> None:
    result = import_file(connection, DATA)
    assert result == ImportResult(9, 2, 0)
    assert result.total == 11
    assert_complete_state(connection)


def test_repeated_import_preserved_across_connections(tmp_path: Path) -> None:
    database = tmp_path / "persistent.sqlite3"
    with closing(connect(database)) as conn:
        initialize(conn)
        import_file(conn, DATA)
        before = daily_report(conn, DAY)
    with closing(connect(database)) as conn:
        initialize(conn)
        assert import_file(conn, DATA) == ImportResult(0, 11, 0)
        assert daily_report(conn, DAY) == before
        assert_complete_state(conn)


def test_duplicate_lead_with_new_event_id(connection, tmp_path, by_id):
    lead = by_id["E01"]
    repeated = dict(lead, event_id="new-lead-event", occurred_at="2026-06-15T07:00:00Z")
    assert load(connection, tmp_path, [lead, lead, repeated]) == ImportResult(1, 1, 1)
    assert counts(connection)["leads"] == 1
    assert counts(connection)["imported_events"] == 2
    assert daily_report(connection, DAY).unique_leads == 1


def test_same_vk_id_different_accounts(connection, tmp_path, by_id):
    load(connection, tmp_path, [by_id["E01"], by_id["E02"], by_id["E03"]])
    assert rows(connection, "SELECT source, account, external_id FROM leads ORDER BY id") == [
        ("vk", "1", "42"),
        ("vk", "2", "42"),
        ("website", "main", "F1"),
    ]
    assert daily_report(connection, DAY).unique_leads == 3


def test_duplicate_payment_with_new_event_id(connection, tmp_path, by_id):
    p1 = by_id["E06"]
    result = load(connection, tmp_path, [by_id["E05"], p1, p1, dict(p1, event_id="new-p1")])
    assert result == ImportResult(2, 1, 1)
    assert rows(connection, "SELECT external_id, payment_type FROM payments") == [
        ("P1", "prepayment")
    ]
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 1, 2)


def test_balance_does_not_increase_sales(connection, tmp_path, by_id):
    load(connection, tmp_path, [by_id["E05"], by_id["E06"]])
    before = daily_report(connection, DAY)
    load(connection, tmp_path, [by_id["E07"]])
    assert daily_report(connection, DAY) == before == DailyReport(DAY.isoformat(), 0, 1, 2)
    assert rows(
        connection, "SELECT external_id, payment_type FROM payments ORDER BY external_id"
    ) == [
        ("P1", "prepayment"),
        ("P2", "balance"),
    ]


def test_lead_before_visit_across_imports(connection, tmp_path, by_id):
    query = """SELECT l.external_id, l.visit_id, v.external_id, v.occurred_at
               FROM leads l JOIN visits v ON v.id = l.visit_id"""
    load(connection, tmp_path, [by_id["E03"]])
    form, visit_id, visit, occurred_at = rows(connection, query)[0]
    assert (form, visit, occurred_at) == ("F1", "V1", None)
    assert daily_report(connection, DAY).unique_leads == 1
    load(connection, tmp_path, [by_id["E04"]])
    assert rows(connection, query) == [("F1", visit_id, "V1", "2026-06-15T07:09:00.000000+00:00")]
    assert counts(connection)["visits"] == 1


def test_payment_before_booking_across_restarts(tmp_path, by_id):
    database = tmp_path / "late.sqlite3"
    query = """SELECT p.external_id, p.booking_id, b.external_id, b.created_at
               FROM payments p JOIN bookings b ON b.id = p.booking_id"""
    with closing(connect(database)) as conn:
        initialize(conn)
        load(conn, tmp_path, [by_id["E06"]])
        payment, booking_id, booking, created_at = rows(conn, query)[0]
        assert (payment, booking, created_at) == ("P1", "B1", None)
        assert daily_report(conn, DAY) == DailyReport(DAY.isoformat(), 0, 0, 0)
    with closing(connect(database)) as conn:
        load(conn, tmp_path, [by_id["E05"], by_id["E01"]])
        assert rows(conn, query) == [("P1", booking_id, "B1", "2026-06-15T07:30:00.000000+00:00")]
        assert daily_report(conn, DAY) == DailyReport(DAY.isoformat(), 1, 1, 2)
        assert rows(conn, "PRAGMA foreign_key_check") == []


def test_balance_before_prepayment(connection, tmp_path, by_id):
    load(connection, tmp_path, [by_id["E01"], by_id["E05"], by_id["E07"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 1, 0, 0)
    load(connection, tmp_path, [by_id["E06"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 1, 1, 2)
    assert counts(connection)["payments"] == 2


def test_booking_before_lead(connection, tmp_path, by_id):
    query = """SELECT b.external_id, b.lead_id, l.account, l.external_id, l.occurred_at
               FROM bookings b JOIN leads l ON l.id = b.lead_id"""
    load(connection, tmp_path, [by_id["E05"]])
    booking, lead_id, account, external_id, occurred_at = rows(connection, query)[0]
    assert (booking, account, external_id, occurred_at) == ("B1", "1", "42", None)
    assert daily_report(connection, DAY).unique_leads == 0
    load(connection, tmp_path, [by_id["E01"]])
    assert rows(connection, query) == [
        ("B1", lead_id, "1", "42", "2026-06-15T07:00:00.000000+00:00")
    ]
    assert counts(connection)["leads"] == 1
    assert daily_report(connection, DAY).unique_leads == 1


def test_cancelled_unpaid_booking_and_cancellation_before_creation(connection, tmp_path, by_id):
    load(connection, tmp_path, [by_id["E09"]])
    assert rows(connection, "SELECT external_id, created_at, cancelled_at FROM bookings") == [
        ("B2", None, "2026-06-15T08:15:00.000000+00:00"),
    ]
    load(connection, tmp_path, [by_id["E08"], by_id["E02"]])
    assert rows(connection, "SELECT external_id, house_nights, cancelled_at FROM bookings") == [
        ("B2", 1, "2026-06-15T08:15:00.000000+00:00"),
    ]
    assert counts(connection)["payments"] == 0
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 1, 0, 0)


def test_reverse_order(connection, tmp_path, events):
    load(connection, tmp_path, list(reversed(events)))
    assert_complete_state(connection)


@pytest.mark.parametrize("seed", [0, 1, 5, 42, 2026])
def test_shuffled_orders(connection, tmp_path, events, seed):
    random.Random(seed).shuffle(events)
    load(connection, tmp_path, events)
    assert_complete_state(connection)


def test_payment_identity_is_scoped_to_its_source(connection, tmp_path, by_id):
    p1 = by_id["E06"]
    another_source = dict(p1, source="bank", event_id="bank-p1")
    load(connection, tmp_path, [by_id["E05"], p1, another_source])
    assert rows(connection, "SELECT source, external_id FROM payments ORDER BY source") == [
        ("bank", "P1"),
        ("crm", "P1"),
    ]
    assert daily_report(connection, DAY).sold_house_nights == 2


@pytest.mark.parametrize("event_id", ["E03", "E04", "E05", "E09", "E06"])
def test_business_duplicates(connection, tmp_path, by_id, event_id):
    event = by_id[event_id]
    duplicate = dict(event, event_id="second-delivery")
    assert load(connection, tmp_path, [event, duplicate]) == ImportResult(1, 0, 1)
    assert counts(connection)["imported_events"] == 2
    assert rows(connection, "PRAGMA foreign_key_check") == []


@pytest.mark.parametrize(
    "invalid",
    [
        "not json",
        "[]",
        '{"type":"unknown"}',
        '{"type":"lead.created","type":"visit.created"}',
    ],
)
def test_invalid_json_and_event_types(connection, tmp_path, invalid):
    path = tmp_path / "invalid.jsonl"
    path.write_text("\n" + invalid, encoding="utf-8")
    with pytest.raises(EventImportError, match=r"invalid\.jsonl:2:"):
        import_file(connection, path)
    assert all(value == 0 for value in counts(connection).values())


@pytest.mark.parametrize(
    ("event_id", "update", "field"),
    [
        ("E01", {"occurred_at": "2026-06-15T10:00:00"}, "occurred_at"),
        ("E01", {"occurred_at": "2026-02-30T10:00:00+03:00"}, "occurred_at"),
        ("E01", {"occurred_at": "2026-06-15T10:00:00+03:60"}, "occurred_at"),
        ("E01", {"external_id": 42}, "external_id"),
        ("E01", {"account": ""}, "account"),
        ("E03", {"visit_id": None}, "visit_id"),
        ("E05", {"house_nights": 0}, "house_nights"),
        ("E05", {"house_nights": True}, "house_nights"),
        ("E05", {"house_nights": 2**63}, "house_nights"),
        ("E05", {"lead": {"source": "vk"}}, "lead"),
        ("E06", {"payment_type": "refund"}, "payment_type"),
        ("E06", {"booking": "B1"}, "booking"),
        ("E01", {"unknown": "field"}, "unknown fields"),
    ],
)
def test_invalid_fields(connection, tmp_path, by_id, event_id, update, field):
    with pytest.raises(EventImportError, match=field):
        load(connection, tmp_path, [dict(by_id[event_id], **update)])
    assert all(value == 0 for value in counts(connection).values())


def test_rollback_on_validation_error_preserves_prior_batches(connection, tmp_path, by_id):
    load(connection, tmp_path, [by_id["E01"]])
    before = counts(connection)
    with pytest.raises(EventImportError, match=r"batch\.jsonl:2:.*house_nights"):
        load(connection, tmp_path, [by_id["E06"], dict(by_id["E05"], house_nights=-1)])
    assert counts(connection) == before
    assert rows(connection, "SELECT external_id FROM leads") == [("42",)]
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 1, 0, 0)
    assert load(connection, tmp_path, [by_id["E06"], by_id["E05"]]) == ImportResult(2, 0, 0)


@pytest.mark.parametrize("same_event_id", [True, False])
def test_rollback_on_conflicting_duplicate(connection, tmp_path, by_id, same_event_id):
    load(connection, tmp_path, [by_id["E05"]])
    before = counts(connection)
    conflict = dict(by_id["E05"], house_nights=5)
    if not same_event_id:
        conflict["event_id"] = "conflicting-booking"
    with pytest.raises(EventImportError, match="different data|conflicting booking.created"):
        load(connection, tmp_path, [by_id["E06"], conflict])
    assert counts(connection) == before
    assert rows(connection, "SELECT house_nights FROM bookings") == [(2,)]
    assert rows(connection, "PRAGMA foreign_key_check") == []


def test_invalid_utf8_rolls_back_file(connection, tmp_path, by_id):
    path = tmp_path / "bad-encoding.jsonl"
    first_line = json.dumps(by_id["E01"]).encode("utf-8")
    path.write_bytes(first_line + b"\n\xff\n")
    with pytest.raises(EventImportError, match=r"bad-encoding\.jsonl:2:"):
        import_file(connection, path)
    assert all(value == 0 for value in counts(connection).values())
