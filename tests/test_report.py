from datetime import date

from test_importer import DAY, load, rows

from nzk_crm.report import DailyReport, daily_report


def test_empty_day(connection):
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 0, 0)


def test_house_nights_belong_to_first_prepayment_date(connection, tmp_path, by_id):
    next_day = date(2026, 6, 16)
    following_day = date(2026, 6, 17)
    first = dict(by_id["E06"], occurred_at="2026-06-16T00:15:00+03:00")
    second = dict(by_id["E07"], occurred_at="2026-06-17T11:00:00+03:00")
    load(connection, tmp_path, [second, first, by_id["E05"], by_id["E01"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 1, 0, 0)
    assert daily_report(connection, next_day) == DailyReport(next_day.isoformat(), 0, 1, 2)
    assert daily_report(connection, following_day) == DailyReport(
        following_day.isoformat(), 0, 0, 0
    )
    assert rows(
        connection, "SELECT payment_type, occurred_at FROM payments ORDER BY occurred_at"
    ) == [
        ("prepayment", "2026-06-15T21:15:00.000000+00:00"),
        ("balance", "2026-06-17T08:00:00.000000+00:00"),
    ]


def test_earlier_prepayment_delivered_later_moves_sale_to_its_day(connection, tmp_path, by_id):
    tomorrow = date(2026, 6, 16)
    later = dict(
        by_id["E06"],
        event_id="later-prepayment",
        external_id="P3",
        occurred_at="2026-06-16T10:00:00+03:00",
    )
    load(connection, tmp_path, [by_id["E05"], later])
    assert daily_report(connection, tomorrow) == DailyReport(tomorrow.isoformat(), 0, 1, 2)
    load(connection, tmp_path, [by_id["E06"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 1, 2)
    assert daily_report(connection, tomorrow) == DailyReport(tomorrow.isoformat(), 0, 0, 0)
    assert rows(connection, "SELECT external_id FROM payments ORDER BY external_id") == [
        ("P1",),
        ("P3",),
    ]


def test_no_row_multiplication_with_multiple_payments_and_equal_booking_sizes(
    connection, tmp_path, by_id
):
    booking2 = dict(by_id["E08"], house_nights=2)
    paid2 = dict(
        by_id["E06"],
        event_id="booking2-payment",
        external_id="P4",
        booking={"source": "crm", "external_id": "B2"},
        occurred_at="2026-06-15T11:10:00+03:00",
    )
    extra = dict(by_id["E06"], event_id="extra-payment", external_id="P3")
    load(connection, tmp_path, [by_id["E05"], by_id["E06"], by_id["E07"], extra, booking2, paid2])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 2, 4)
    assert connection.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 4
    assert rows(connection, "SELECT house_nights FROM bookings ORDER BY external_id") == [
        (2,),
        (2,),
    ]


def test_moscow_midnight_with_mixed_offsets(connection, tmp_path, by_id):
    timestamps = [
        "2026-06-15T20:59:59.999999Z",  # 23:59:59.999999 Moscow
        "2026-06-15T21:00:00Z",  # 00:00:00 Moscow next day
        "2026-06-16T01:00:00+04:00",  # same midnight, different offset
        "2026-06-16T23:59:59.999999+03:00",
        "2026-06-16T21:00:00+00:00",  # midnight on June 17
    ]
    batch = []
    for i, timestamp in enumerate(timestamps):
        source = "crm"
        lead = dict(by_id["E01"], event_id=f"lead-{i}", external_id=f"L{i}", occurred_at=timestamp)
        booking = dict(
            by_id["E05"],
            event_id=f"booking-{i}",
            external_id=f"B{i}",
            lead={"source": "vk", "account": "1", "external_id": f"L{i}"},
        )
        payment = dict(
            by_id["E06"],
            event_id=f"payment-{i}",
            external_id=f"P{i}",
            booking={"source": source, "external_id": f"B{i}"},
            occurred_at=timestamp,
        )
        batch.extend((lead, booking, payment))
    load(connection, tmp_path, list(reversed(batch)))
    assert daily_report(connection, DAY) == DailyReport("2026-06-15", 1, 1, 2)
    assert daily_report(connection, date(2026, 6, 16)) == DailyReport("2026-06-16", 3, 3, 6)
    assert daily_report(connection, date(2026, 6, 17)) == DailyReport("2026-06-17", 1, 1, 2)


def test_cancellation_after_prepayment_leaves_historical_sale(connection, tmp_path, by_id):
    cancelled = dict(by_id["E09"], external_id="B1")
    load(connection, tmp_path, [cancelled, by_id["E06"], by_id["E05"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 1, 2)
    assert rows(connection, "SELECT cancelled_at FROM bookings") == [
        ("2026-06-15T08:15:00.000000+00:00",)
    ]


def test_cancellation_before_prepayment_does_not_count_sale(connection, tmp_path, by_id):
    cancelled = dict(by_id["E09"], external_id="B1", occurred_at="2026-06-15T10:35:00+03:00")
    load(connection, tmp_path, [by_id["E06"], cancelled, by_id["E05"]])
    assert daily_report(connection, DAY) == DailyReport(DAY.isoformat(), 0, 0, 0)
    assert rows(connection, "SELECT external_id FROM payments") == [("P1",)]
