from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from famfin.web.formatting import (
    EM_DASH,
    age_filter,
    format_amount,
    format_percent,
    format_price,
    format_quantity,
    format_signed_amount,
    format_signed_percent,
    money_filter,
    no_rate_filter,
    percent_filter,
    price_filter,
    quantity_filter,
)
from famfin.web.ranges import SeriesRange, months_before, range_start


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1234.5", "1,234.50"),
        ("0", "0.00"),
        ("-1234.567", "-1,234.57"),
        ("1234567.891", "1,234,567.89"),
        ("0.125", "0.12"),
        ("0.135", "0.14"),
        ("2.675", "2.68"),
        ("-0.001", "0.00"),
        ("123456789012345678901234.5", "123,456,789,012,345,678,901,234.50"),
    ],
)
def test_format_amount_rounds_half_even_with_separators(value: str, expected: str) -> None:
    assert format_amount(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("10", "10"),
        ("1500.250", "1,500.25"),
        ("0.00010000", "0.0001"),
        ("-0", "0"),
        ("1E+3", "1,000"),
    ],
)
def test_format_quantity_drops_trailing_zeros(value: str, expected: str) -> None:
    assert format_quantity(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("40", "40.00"), ("1.1234567", "1.123457"), ("1234.5", "1,234.50"), ("0.5", "0.50")],
)
def test_format_price_keeps_two_to_six_decimals(value: str, expected: str) -> None:
    assert format_price(Decimal(value)) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0.3333333", "33.33%"), ("-0.05", "-5.00%"), ("0", "0.00%"), ("12.3456", "1,234.56%")],
)
def test_format_percent_scales_a_ratio(value: str, expected: str) -> None:
    assert format_percent(Decimal(value)) == expected


def test_filters_none_value_renders_em_dash_with_reason() -> None:
    for rendered in (
        money_filter(None, "no cost basis"),
        quantity_filter(None),
        price_filter(None),
        percent_filter(None, "no cost basis"),
    ):
        assert EM_DASH in rendered and "title=" in rendered
    assert 'title="no cost basis"' in money_filter(None, "no cost basis")


def test_money_filter_html_reason_is_escaped() -> None:
    assert "<script>" not in money_filter(None, "<script>")


def test_filters_present_values_are_formatted() -> None:
    assert money_filter(Decimal("5")) == "5.00"
    assert quantity_filter(Decimal("5.50")) == "5.5"
    assert price_filter(Decimal("5")) == "5.00"
    assert percent_filter(Decimal("0.5")) == "50.00%"


def test_age_filter_utc_moment_reports_days_in_the_given_zone() -> None:
    today = date(2025, 3, 31)
    utc_evening = datetime(2025, 3, 30, 23, 30, tzinfo=UTC)
    assert age_filter(None, today) == "never imported"
    assert age_filter(utc_evening, today, UTC) == "1 day ago (2025-03-30)"
    assert age_filter(utc_evening, today, timezone(timedelta(hours=2))) == "today"
    assert age_filter(datetime(2025, 3, 1, 8, tzinfo=UTC), today, UTC) == "30 days ago (2025-03-01)"


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        (SeriesRange.ONE_MONTH, date(2025, 2, 28)),
        (SeriesRange.THREE_MONTHS, date(2024, 12, 31)),
        (SeriesRange.YEAR_TO_DATE, date(2025, 1, 1)),
        (SeriesRange.ALL, None),
    ],
)
def test_range_start_each_range_counts_back_from_the_report_date(
    selected: SeriesRange, expected: date | None
) -> None:
    assert range_start(selected, date(2025, 3, 31)) == expected


def test_months_before_month_end_clamps_across_years() -> None:
    assert months_before(date(2025, 3, 31), 1) == date(2025, 2, 28)
    assert months_before(date(2024, 3, 31), 1) == date(2024, 2, 29)
    assert months_before(date(2025, 1, 15), 3) == date(2024, 10, 15)


@pytest.mark.parametrize(
    ("value", "expected"), [("5", "+5.00"), ("-5", "-5.00"), ("0", "0.00"), ("0.001", "0.00")]
)
def test_format_signed_amount_marks_only_nonzero_positive(value: str, expected: str) -> None:
    assert format_signed_amount(Decimal(value)) == expected


def test_format_signed_percent_marks_positive_ratio() -> None:
    assert format_signed_percent(Decimal("0.1")) == "+10.00%"
    assert format_signed_percent(Decimal("-0.1")) == "-10.00%"


def test_no_rate_filter_names_the_pair() -> None:
    assert no_rate_filter("GBP", "CHF") == "no exchange rate GBP/CHF; not included"
