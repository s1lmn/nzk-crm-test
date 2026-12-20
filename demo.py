"""Run the sample import and verify its results using only the source checkout."""

import json
import random
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfoNotFoundError

# Prefer this checkout, including when nzk-crm has not been installed.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from nzk_crm.db import connect, initialize
from nzk_crm.importer import import_file
from nzk_crm.report import DailyReport, daily_report

EVENTS = Path(__file__).resolve().parent / "data" / "events.jsonl"
DAY = date(2026, 6, 15)
EXPECTED = DailyReport(DAY.isoformat(), 3, 1, 2)


class DemoError(RuntimeError):
    """A check of the demonstration data failed."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise DemoError(message)


def verify_links(connection: sqlite3.Connection) -> None:
    require(connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "SQLite integrity")
    require(connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1, "Foreign keys enabled")
    require(connection.execute("PRAGMA foreign_key_check").fetchone() is None, "Foreign keys valid")

    form = connection.execute("""
        SELECT l.source, l.account, l.external_id, v.source, v.account, v.external_id
        FROM leads l JOIN visits v ON v.id = l.visit_id
        WHERE l.occurred_at IS NOT NULL AND v.occurred_at IS NOT NULL
    """)
    require(
        [tuple(row) for row in form] == [("website", "main", "F1", "website", "main", "V1")],
        "Expected F1 -> V1 visit link",
    )

    bookings = connection.execute("""
        SELECT b.source, b.external_id, l.source, l.account, l.external_id
        FROM bookings b JOIN leads l ON l.id = b.lead_id
        WHERE b.created_at IS NOT NULL AND l.occurred_at IS NOT NULL
        ORDER BY b.source, b.external_id
    """)
    require(
        [tuple(row) for row in bookings]
        == [
            ("crm", "B1", "vk", "1", "42"),
            ("crm", "B2", "vk", "2", "42"),
        ],
        "Expected booking links to the two distinct VK leads",
    )

    payments = connection.execute("""
        SELECT p.source, p.external_id, p.payment_type, b.source, b.external_id
        FROM payments p JOIN bookings b ON b.id = p.booking_id
        WHERE b.created_at IS NOT NULL
        ORDER BY p.source, p.external_id
    """)
    require(
        [tuple(row) for row in payments]
        == [
            ("crm", "P1", "prepayment", "crm", "B1"),
            ("crm", "P2", "balance", "crm", "B1"),
        ],
        "Expected separate P1 and P2 payments linked to B1",
    )


def run_demo(events: Path, directory: Path) -> None:
    with closing(connect(directory / "original.sqlite3")) as connection:
        initialize(connection)
        result = import_file(connection, events)
        print(
            f"[OK] Initial import: {result.total} events, {result.applied} applied, "
            f"{result.duplicate_events} duplicate events."
        )
        original_report = daily_report(connection, DAY)
        print("SQL report:")
        print(json.dumps(asdict(original_report), indent=2))
        require(original_report == EXPECTED, f"Expected SQL report {asdict(EXPECTED)}")
        print("[OK] Expected totals: 3 leads, 1 first prepayment, 2 house-nights.")

        original_state = tuple(connection.iterdump())
        repeated = import_file(connection, events)
        require(
            repeated.applied == 0
            and repeated.duplicate_events == result.total
            and tuple(connection.iterdump()) == original_state
            and daily_report(connection, DAY) == original_report,
            "Repeated import changed the database or report",
        )
        print(f"[OK] Re-import: {repeated.duplicate_events} duplicate events, database unchanged.")

        verify_links(connection)
        print("[OK] Original database: integrity, foreign keys and business links.")

    lines = events.read_bytes().splitlines()
    random.Random(42).shuffle(lines)
    shuffled = directory / "shuffled.jsonl"
    shuffled.write_bytes(b"\n".join(lines) + b"\n")
    with closing(connect(directory / "shuffled.sqlite3")) as connection:
        initialize(connection)
        import_file(connection, shuffled)
        require(daily_report(connection, DAY) == original_report, "Shuffled report differs")
        print("[OK] Shuffled import in a clean database: report matches.")
        verify_links(connection)
        print("[OK] Shuffled database: integrity, foreign keys and business links.")


def main(events: Path = EVENTS) -> int:
    try:
        with TemporaryDirectory(prefix="nzk-crm-demo-") as directory:
            run_demo(events, Path(directory))
    except ZoneInfoNotFoundError:
        print(
            "[FAIL] Timezone data missing. Install it: python -m pip install tzdata",
            file=sys.stderr,
        )
        return 1
    except (DemoError, OSError, sqlite3.Error, ValueError) as error:
        print(f"[FAIL] {error}", file=sys.stderr)
        return 1
    print("[OK] Temporary files removed.")
    print("Demo completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
