"""미 재무부 국채 금리 XML 시험. 응답 고정본만 쓴다."""

import datetime
import re
import urllib.error
from pathlib import Path

import pytest

from kstock.availability import KST
from kstock.sources import treasury

FIXTURE = (Path(__file__).parent / "fixtures" / "treasury" / "202611.xml").read_text(encoding="utf-8")


def test_parse_fixture():
    rows = treasury.parse_xml(FIXTURE)
    assert sorted({r["base_date"] for r in rows}) == [datetime.date(2026, 11, d) for d in (6, 9, 10, 12)]  # 11/11 없음
    assert len(rows) == 4 * len(treasury.MATURITIES)
    ten = [r for r in rows if r["code"] == "10Y"]
    assert all(isinstance(r["close"], float) and 0 < r["close"] < 20 for r in ten)
    assert rows[0]["code"] == "1M" and rows[0]["open"] is None


@pytest.mark.parametrize("day, expected", [
    (datetime.date(2026, 3, 6), datetime.datetime(2026, 3, 7, 8, 0, tzinfo=KST)),  # 표준시 18:00 EST
    (datetime.date(2026, 3, 9), datetime.datetime(2026, 3, 10, 7, 0, tzinfo=KST)),  # 서머타임 18:00 EDT
    (datetime.date(2026, 10, 30), datetime.datetime(2026, 10, 31, 7, 0, tzinfo=KST)),
    (datetime.date(2026, 11, 2), datetime.datetime(2026, 11, 3, 8, 0, tzinfo=KST)),
])
def test_available_at_is_1800_new_york(day, expected):
    assert treasury.available_at(day) == expected


def test_fetch_month_url_and_errors():
    urls = []

    def fake(url, timeout):
        urls.append(url)
        return FIXTURE

    assert len(treasury.fetch_month(2026, 11, transport=fake)) == 4 * len(treasury.MATURITIES)
    assert urls[0].endswith("data=daily_treasury_yield_curve&field_tdr_date_value_month=202611")

    def down(url, timeout):
        raise urllib.error.URLError("timed out")

    with pytest.raises(treasury.TreasuryError, match="받지 못했습니다"):
        treasury.fetch_month(2026, 11, transport=down)
    for bad in ("<broken", FIXTURE.replace(">4.", ">x4.", 1)):
        with pytest.raises(treasury.TreasuryError):
            treasury.parse_xml(bad)


def test_missing_value_skipped():
    text = re.sub(r'<d:BC_1_5MONTH m:type="Edm.Double">[^<]*</d:BC_1_5MONTH>',
                  '<d:BC_1_5MONTH m:type="Edm.Double" m:null="true" />', FIXTURE, count=1)
    assert len(treasury.parse_xml(text)) == 4 * len(treasury.MATURITIES) - 1
