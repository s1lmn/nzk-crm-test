import json
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from sqlite3 import Connection

import pytest

from nzk_crm.db import connect, initialize
from nzk_crm.events import Event

DATA = Path(__file__).resolve().parents[1] / "data" / "events.jsonl"


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[Connection]:
    with closing(connect(tmp_path / "test.sqlite3")) as conn:
        initialize(conn)
        yield conn


@pytest.fixture
def events() -> list[Event]:
    return [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def by_id(events: list[Event]) -> dict[str, Event]:
    return {event["event_id"]: event for event in events}
