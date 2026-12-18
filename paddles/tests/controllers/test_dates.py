import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from paddles.controllers import date_from_string


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (datetime.date(2026, 12, 15), datetime.date(2026, 12, 14)),
        (datetime.date(2026, 12, 1), datetime.date(2026, 11, 30)),
        (datetime.date(2027, 1, 1), datetime.date(2026, 12, 31)),
        (datetime.date(2024, 3, 1), datetime.date(2024, 2, 29)),
    ],
)
def test_yesterday(today, expected):
    class FrozenDate(datetime.date):
        @classmethod
        def today(cls):
            return today

    clock = SimpleNamespace(
        date=FrozenDate, datetime=datetime.datetime, timedelta=datetime.timedelta
    )
    with patch("paddles.controllers.datetime", clock):
        value, formatted = date_from_string("yesterday")
    assert value == datetime.datetime.combine(expected, datetime.time())
    assert formatted == expected.strftime("%Y-%m-%d_00:00:00")
