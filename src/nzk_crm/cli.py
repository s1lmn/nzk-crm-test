"""Command-line interface for importing events and generating reports."""

import argparse
import json
import logging
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .db import connect, initialize
from .importer import import_file
from .report import daily_report


def _date(value: str) -> date:
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a date in YYYY-MM-DD format") from error
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import CRM events and build a daily report")
    parser.add_argument("--db", type=Path, default=Path("crm.sqlite3"), help="SQLite database")
    commands = parser.add_subparsers(dest="command", required=True)
    import_parser = commands.add_parser("import", help="import a JSONL file")
    import_parser.add_argument("file", type=Path)
    report_parser = commands.add_parser("report", help="build a Moscow-day SQL report")
    report_parser.add_argument("date", type=_date)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        with closing(connect(args.db)) as connection:
            initialize(connection)
            if args.command == "import":
                result = import_file(connection, args.file)
                logging.info(
                    "Imported %s: total=%d applied=%d duplicate_events=%d duplicate_entities=%d",
                    args.file,
                    result.total,
                    result.applied,
                    result.duplicate_events,
                    result.duplicate_entities,
                )
            else:
                report = daily_report(connection, args.date)
                print(json.dumps(asdict(report), indent=2))
    except (ValueError, OSError, sqlite3.Error, ZoneInfoNotFoundError, OverflowError) as error:
        logging.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
