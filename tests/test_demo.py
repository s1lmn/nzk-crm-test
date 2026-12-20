import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

import pytest

import demo
from nzk_crm.importer import ImportResult
from nzk_crm.report import DailyReport


@pytest.fixture
def temporary_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "temporary"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


def test_demo_success_and_cleanup(temporary_root: Path, capsys: pytest.CaptureFixture) -> None:
    assert demo.main() == 0
    result = capsys.readouterr()
    assert result.err == ""
    report = json.loads(result.out.split("SQL report:\n")[1].split("\n[OK]")[0])
    assert report == {
        "report_date": "2026-06-15",
        "unique_leads": 3,
        "first_prepayments": 1,
        "sold_house_nights": 2,
    }
    assert "Re-import: 11 duplicate events, database unchanged." in result.out
    assert "Shuffled import in a clean database: report matches." in result.out
    assert result.out.count("integrity, foreign keys and business links.") == 2
    assert "Demo completed successfully." in result.out
    assert list(temporary_root.iterdir()) == []


def test_demo_script_runs_from_another_directory(tmp_path: Path, temporary_root: Path) -> None:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.update({name: str(temporary_root) for name in ("TMPDIR", "TEMP", "TMP")})
    result = subprocess.run(
        [sys.executable, str(Path(demo.__file__).resolve())],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Demo completed successfully." in result.stdout
    assert result.stderr == ""
    assert list(temporary_root.iterdir()) == []


def test_demo_script_returns_nonzero_for_wrong_totals(tmp_path: Path, temporary_root: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    source = Path(demo.__file__).resolve().parent
    shutil.copy2(source / "demo.py", checkout / "demo.py")
    shutil.copytree(source / "src" / "nzk_crm", checkout / "src" / "nzk_crm")
    (checkout / "data").mkdir()
    (checkout / "data" / "events.jsonl").write_text("", encoding="utf-8")
    environment = os.environ.copy()
    environment.update({name: str(temporary_root) for name in ("TMPDIR", "TEMP", "TMP")})
    result = subprocess.run(
        [sys.executable, str(checkout / "demo.py")],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert '"unique_leads": 0' in result.stdout
    assert "[FAIL] Expected SQL report" in result.stderr
    assert "Demo completed successfully." not in result.stdout
    assert list(temporary_root.iterdir()) == []


def test_demo_reports_invalid_event_and_cleans_up(
    tmp_path: Path, temporary_root: Path, capsys: pytest.CaptureFixture
) -> None:
    events = tmp_path / "invalid.jsonl"
    events.write_text('{"type":"unknown"}', encoding="utf-8")
    assert demo.main(events) == 1
    assert "invalid.jsonl:1:" in capsys.readouterr().err
    assert list(temporary_root.iterdir()) == []


def test_demo_detects_incorrect_business_link(
    tmp_path: Path, temporary_root: Path, capsys: pytest.CaptureFixture
) -> None:
    events = tmp_path / "bad-link.jsonl"
    lines = demo.EVENTS.read_text(encoding="utf-8").splitlines()
    payloads = [json.loads(line) for line in lines]
    for payload in payloads:
        if payload["event_id"] == "E03":
            payload["visit_id"] = "V2"
    events.write_text("\n".join(json.dumps(payload) for payload in payloads), encoding="utf-8")
    assert demo.main(events) == 1
    result = capsys.readouterr()
    assert "Expected totals: 3 leads" in result.out
    assert "[FAIL] Expected F1 -> V1 visit link" in result.err
    assert list(temporary_root.iterdir()) == []


def test_demo_detects_database_change_during_reimport(
    temporary_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    import_file = demo.import_file
    calls = 0

    def corrupt_reimport(connection: sqlite3.Connection, path: Path) -> ImportResult:
        nonlocal calls
        result = import_file(connection, path)
        calls += 1
        if calls == 2:
            with connection:
                connection.execute("UPDATE imported_events SET payload = payload || ' '")
        return result

    monkeypatch.setattr(demo, "import_file", corrupt_reimport)
    assert demo.main() == 1
    assert "[FAIL] Repeated import changed the database or report" in capsys.readouterr().err
    assert list(temporary_root.iterdir()) == []


def test_demo_detects_shuffled_report_mismatch(
    temporary_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    import_file = demo.import_file

    def corrupt_shuffled_import(connection: sqlite3.Connection, path: Path) -> ImportResult:
        result = import_file(connection, path)
        if path.name == "shuffled.jsonl":
            with connection:
                connection.execute("UPDATE leads SET occurred_at = NULL WHERE source = 'vk'")
        return result

    monkeypatch.setattr(demo, "import_file", corrupt_shuffled_import)
    assert demo.main() == 1
    assert "[FAIL] Shuffled report differs" in capsys.readouterr().err
    assert list(temporary_root.iterdir()) == []


def test_demo_explains_missing_timezone_data(
    temporary_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    def missing_timezone(connection: sqlite3.Connection, report_date: date) -> DailyReport:
        raise ZoneInfoNotFoundError("Europe/Moscow")

    monkeypatch.setattr(demo, "daily_report", missing_timezone)
    assert demo.main() == 1
    assert "python -m pip install tzdata" in capsys.readouterr().err
    assert list(temporary_root.iterdir()) == []
