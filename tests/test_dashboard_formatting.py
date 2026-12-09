"""Unit tests for dashboard/components/formatting.py -- pure functions,
no DB or Streamlit runtime needed."""

import math
from datetime import date, datetime
from decimal import Decimal

from dashboard.components.formatting import (
    PLACEHOLDER,
    format_currency_compact,
    format_currency_exact,
    format_date,
    format_hhi,
    format_integer,
    format_number_compact,
    format_percentage,
)


class TestFormatCurrencyCompact:
    def test_billions(self):
        assert format_currency_compact(234_804_825_100) == "$234.8B"

    def test_millions(self):
        assert format_currency_compact(5_234_000) == "$5.2M"

    def test_thousands(self):
        assert format_currency_compact(42_500) == "$42.5K"

    def test_small_value_shown_in_full(self):
        assert format_currency_compact(825) == "$825"

    def test_zero(self):
        assert format_currency_compact(0) == "$0"

    def test_negative_value_keeps_sign_prefix(self):
        assert format_currency_compact(-5_234_000) == "-$5.2M"

    def test_none_is_placeholder(self):
        assert format_currency_compact(None) == PLACEHOLDER

    def test_nan_is_placeholder(self):
        assert format_currency_compact(float("nan")) == PLACEHOLDER

    def test_inf_is_placeholder(self):
        assert format_currency_compact(float("inf")) == PLACEHOLDER

    def test_bool_is_not_treated_as_number(self):
        assert format_currency_compact(True) == PLACEHOLDER

    def test_custom_decimals(self):
        assert format_currency_compact(234_804_825_100, decimals=2) == "$234.80B"

    def test_decimal_type_from_psycopg_is_formatted_not_placeholder(self):
        # psycopg returns NUMERIC columns as decimal.Decimal, not float --
        # get_supplier_contracts() hands these through uncast.
        assert format_currency_compact(Decimal("5234000")) == "$5.2M"


class TestFormatCurrencyExact:
    def test_integer_value_has_no_decimals(self):
        assert format_currency_exact(234_804_825_100) == "$234,804,825,100"

    def test_fractional_value_keeps_cents(self):
        assert format_currency_exact(1234.5) == "$1,234.50"

    def test_none_is_placeholder(self):
        assert format_currency_exact(None) == PLACEHOLDER

    def test_decimal_type_from_psycopg_is_formatted_not_placeholder(self):
        assert format_currency_exact(Decimal("234804825100")) == "$234,804,825,100"


class TestFormatNumberCompact:
    def test_millions_no_dollar_sign(self):
        assert format_number_compact(5_234_000) == "5.2M"

    def test_small_value(self):
        assert format_number_compact(42) == "42"

    def test_none_is_placeholder(self):
        assert format_number_compact(None) == PLACEHOLDER


class TestFormatInteger:
    def test_rounds_and_adds_commas(self):
        assert format_integer(1234.6) == "1,235"

    def test_none_is_placeholder(self):
        assert format_integer(None) == PLACEHOLDER

    def test_nan_is_placeholder(self):
        assert format_integer(float("nan")) == PLACEHOLDER


class TestFormatPercentage:
    def test_default_one_decimal(self):
        assert format_percentage(12.345) == "12.3%"

    def test_none_is_placeholder(self):
        assert format_percentage(None) == PLACEHOLDER


class TestFormatHhi:
    def test_plain_integer_no_symbol(self):
        assert format_hhi(2583.4) == "2,583"

    def test_never_has_dollar_or_percent_sign(self):
        result = format_hhi(10000)
        assert "$" not in result
        assert "%" not in result

    def test_none_is_placeholder(self):
        assert format_hhi(None) == PLACEHOLDER


class TestFormatDate:
    def test_date_object(self):
        assert format_date(date(2024, 3, 14)) == "Mar 14, 2024"

    def test_datetime_object(self):
        assert format_date(datetime(2024, 3, 14, 9, 30)) == "Mar 14, 2024"

    def test_none_is_placeholder(self):
        assert format_date(None) == PLACEHOLDER

    def test_empty_string_is_placeholder(self):
        assert format_date("") == PLACEHOLDER

    def test_non_date_value_falls_back_to_str(self):
        assert format_date("2024-03-14") == "2024-03-14"
