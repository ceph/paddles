from datetime import datetime

import pytest

from paddles.models import Run


@pytest.mark.parametrize(
    "path",
    [
        "/runs/date/2026-12-18/",
        "/runs/date/from/2026-12-18/to/2026-12-18/",
    ],
)
def test_date_filter_includes_last_fractional_second(app, session, path):
    for name, scheduled in [
        ("first", datetime(2026, 12, 18)),
        ("last", datetime(2026, 12, 18, 23, 59, 59, 500000)),
        ("next", datetime(2026, 12, 19)),
    ]:
        run = Run(name)
        run.scheduled = scheduled
        session.add(run)
    session.commit()

    response = app.get(path)
    assert {run["name"] for run in response.json} == {"first", "last"}
