"""Moscow business-day boundaries and execution of the SQL report."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .db import SQL_DIR
from .events import utc_timestamp


@dataclass(frozen=True)
class DailyReport:
    report_date: str
    unique_leads: int
    first_prepayments: int
    sold_house_nights: int


def daily_report(connection: sqlite3.Connection, report_date: date) -> DailyReport:
    moscow = ZoneInfo("Europe/Moscow")
    day_start = datetime.combine(report_date, time.min, tzinfo=moscow)
    day_end = datetime.combine(report_date + timedelta(days=1), time.min, tzinfo=moscow)
    parameters = {
        "report_date": report_date.isoformat(),
        "day_start_utc": utc_timestamp(day_start),
        "day_end_utc": utc_timestamp(day_end),
    }
    query = (SQL_DIR / "daily_report.sql").read_text(encoding="utf-8")
    row = connection.execute(query, parameters).fetchone()
    return DailyReport(**dict(row))
