"""미 재무부 국채 금리 XML 시험. 응답 고정본만 쓴다."""

import datetime
import re
import urllib.error
from pathlib import Path

import pytest

from kstock.availability import KST
from kstock.sources import treasury

FIXTURE = (Path(__file__).parent / "fixtures" / "treasury" / "202611.xml").read_text(encoding="utf-8")
N = len(treasury.MATURITIES)
UTC = datetime.timezone.utc


def kst(*args):
    return datetime.datetime(*args, tzinfo=KST)


def test_parse_fixture():
    rows = treasury.parse_xml(FIXTURE)
    assert sorted({r["base_date"] for r in rows}) == [datetime.date(2026, 11, d) for d in (10, 12)]  # 11/11 없음
    assert len(rows) == 2 * N
    assert all(isinstance(r["close"], float) and 0 < r["close"] < 20 for r in rows if r["code"] == "10Y")
    assert rows[0]["code"] == "1M" and rows[0]["open"] is None
    assert rows[0]["available_at"] == kst(2026, 11, 11, 8, 0)  # 11-10 18:00 EST


def with_updated(*values):
    """고정본 항목의 <updated> 를 앞에서부터 values 로 바꾼다. None 이면 <updated> 를 뺀다."""
    head, *entries = FIXTURE.split("<entry>")
    for i, value in enumerate(values):
        old = "<updated>2026-11-24T08:56:12Z</updated>\n"
        entries[i] = entries[i].replace(old, "" if value is None else f"<updated>{value}</updated>\n", 1)
    return "<entry>".join([head, *entries])


@pytest.mark.parametrize("values, expected", [
    ((None, None), [None, None]),  # ① <updated> 없음
    (("2026-11-24T08:56:12Z",) * 2, [datetime.datetime(2026, 11, 24, 8, 56, 12, tzinfo=UTC)] * 2),  # ② 일괄 재생성
    (("2026-11-10T20:44:00Z", "2026-11-13T21:00:00Z"),  # ③ 항목마다 다름 (11-12 값이 다음 날 찍힘)
     [datetime.datetime(2026, 11, 10, 20, 44, tzinfo=UTC), datetime.datetime(2026, 11, 13, 21, 0, tzinfo=UTC)]),
])
def test_source_updated_at_kept_but_not_used_for_available_at(values, expected):
    rows = treasury.parse_xml(with_updated(*values))
    by_date = {r["base_date"]: r for r in rows if r["code"] == "10Y"}
    days = [datetime.date(2026, 11, 10), datetime.date(2026, 11, 12)]
    assert [by_date[d]["source_updated_at"] for d in days] == expected
    assert [by_date[d]["available_at"] for d in days] == [kst(2026, 11, 11, 8, 0), kst(2026, 11, 13, 8, 0)]


@pytest.mark.parametrize("day", [datetime.date(2026, 6, 15), datetime.date(2026, 12, 1)])  # 여름, 겨울
def test_previous_day_value_never_usable_at_t(day):
    t = datetime.time(7, 40)
    next_t = datetime.datetime.combine(day + datetime.timedelta(days=1), t, tzinfo=KST)  # X = D+1: X-1 값
    assert treasury.available_at(day) > next_t  # 거부
    assert treasury.available_at(day) <= next_t + datetime.timedelta(days=1)  # X = D+2: X-2 값은 허용


@pytest.mark.parametrize("day, expected", [
    (datetime.date(2026, 3, 6), kst(2026, 3, 7, 8, 0)),  # 표준시 18:00 EST = 08:00 KST
    (datetime.date(2026, 3, 9), kst(2026, 3, 10, 7, 41)),  # 서머타임 18:00 EDT = 07:00 → T 직후로 늦춤
    (datetime.date(2026, 11, 2), kst(2026, 11, 3, 8, 0)),
])
def test_available_at_rule(day, expected):
    assert treasury.available_at(day) == expected


def test_freshness_marks_stale_copy():
    rows = treasury.parse_xml(FIXTURE)  # 마지막 11-12
    now = kst(2026, 12, 7, 7, 40)  # 미 동부 12/6(일) 17:40 → 기대 마지막 날짜 12/4(금)
    assert treasury.freshness(rows, now) == {"last_date": datetime.date(2026, 11, 12),
                                            "expected_date": datetime.date(2026, 12, 4), "stale": True}
    fresh = [{**rows[0], "base_date": datetime.date(2026, 12, 4)}]
    assert not treasury.freshness(fresh, now)["stale"]
    assert treasury.freshness(fresh, kst(2026, 12, 8, 8, 1))["stale"]  # 12/7 18:00 EST 지남 → 12/7 값 기대
    assert treasury.freshness([], now)["stale"]


def test_fetch_month_url_and_errors():
    urls = []
    assert len(treasury.fetch_month(2026, 11, transport=lambda url, timeout: urls.append(url) or FIXTURE)) == 2 * N
    assert urls[0].endswith("data=daily_treasury_yield_curve&field_tdr_date_value_month=202611")

    def down(url, timeout):
        raise urllib.error.URLError("timed out")

    with pytest.raises(treasury.TreasuryError, match="받지 못했습니다"):
        treasury.fetch_month(2026, 11, transport=down)
    for bad in ("<broken", FIXTURE.replace(">4.", ">x4.", 1), with_updated("x")):
        with pytest.raises(treasury.TreasuryError):
            treasury.parse_xml(bad)


def test_missing_value_skipped():
    text = re.sub(r'<d:BC_1_5MONTH m:type="Edm.Double">[^<]*</d:BC_1_5MONTH>',
                  '<d:BC_1_5MONTH m:type="Edm.Double" m:null="true" />', FIXTURE, count=1)
    assert len(treasury.parse_xml(text)) == 2 * N - 1
