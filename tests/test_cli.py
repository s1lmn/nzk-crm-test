import json
from pathlib import Path

from nzk_crm.cli import main

DATA = Path(__file__).resolve().parents[1] / "data" / "events.jsonl"


def test_cli_import_and_report(tmp_path, capsys):
    args = ["--db", str(tmp_path / "cli.sqlite3")]
    assert main([*args, "import", str(DATA)]) == 0
    assert main([*args, "report", "2026-06-15"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "report_date": "2026-06-15",
        "unique_leads": 3,
        "first_prepayments": 1,
        "sold_house_nights": 2,
    }


def test_cli_failed_import_returns_nonzero(tmp_path, caplog):
    invalid = tmp_path / "bad.jsonl"
    invalid.write_text('{"type":"unknown"}', encoding="utf-8")
    assert main(["--db", str(tmp_path / "cli.sqlite3"), "import", str(invalid)]) == 1
    assert "bad.jsonl:1" in caplog.text
