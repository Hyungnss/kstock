"""원주가 표 변환과 쓸 수 있는 시각 시험. 직접 만든 가짜 응답만 쓴다."""

import datetime
import json
from pathlib import Path

import pytest

from kstock import availability
from kstock.availability import KRX_HOLIDAYS, KST, datagokr_available_at, next_business_day, usable_at
from kstock.sources import datagokr

FIXTURES = Path(__file__).parent / "fixtures" / "datagokr"


def items(name):
    item = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["response"]["body"]["items"]["item"]
    return item if isinstance(item, list) else [item]


def stock_table():
    rows = [i for i in items("stock.json") if i["srtnCd"] == "005930"]
    return datagokr.to_price_table(rows, "stock")


def test_stock_table_raw_prices():
    table = stock_table()
    assert list(table.columns) == datagokr.TABLE_COLUMNS
    assert list(table["base_date"]) == [datetime.date(2026, 12, 3), datetime.date(2026, 12, 4)]  # 날짜순
    last = table.iloc[1]
    assert (last["code"], last["name"]) == ("005930", "가짜전자")
    assert (last["open"], last["high"], last["low"], last["close"], last["volume"]) == (1000, 1200, 900, 1100, 5000)
    assert list(table["base_price"]) == [1000, 1000]  # 종가 - vs: 1000 - 0, 1100 - 100


def test_base_price_missing_vs_is_nan():
    row = {**items("stock.json")[0], "vs": ""}
    assert datagokr.to_price_table([row], "stock")["base_price"].isna().all()
    del row["vs"]
    assert datagokr.to_price_table([row], "stock")["base_price"].isna().all()
    dash = datagokr.to_price_table([{**items("stock.json")[0], "vs": "-"}], "stock")  # 숫자가 아닌 vs
    assert dash["base_price"].isna().all() and (dash.iloc[0]["open"], dash.iloc[0]["close"]) == (1000, 1100)


def test_index_table():
    table = datagokr.to_price_table(items("index.json"), "index")
    assert (table.iloc[0]["code"], table.iloc[0]["name"]) == ("코스피", "코스피")
    assert table.iloc[0]["close"] == pytest.approx(1234.56)


def test_empty_table_keeps_columns():
    table = datagokr.to_price_table([], "stock")
    assert table.empty
    assert list(table.columns) == datagokr.TABLE_COLUMNS


def test_bad_items():
    with pytest.raises(datagokr.DataGoKrError, match="KeyError"):
        datagokr.to_price_table([{"basDt": "20261204", "srtnCd": "005930"}], "stock")
    row = dict(items("stock.json")[0], clpr="천원")
    with pytest.raises(datagokr.DataGoKrError, match="ValueError"):
        datagokr.to_price_table([row], "stock")


def test_friday_available_monday_1300():
    friday = stock_table().iloc[1]
    assert friday["base_date"] == datetime.date(2026, 12, 4)
    assert friday["available_at"] == datetime.datetime(2026, 12, 7, 13, 0, tzinfo=KST)
    assert datagokr_available_at(datetime.date(2026, 12, 3)) == datetime.datetime(2026, 12, 4, 13, 0, tzinfo=KST)


def test_next_business_day_skips_weekend():
    assert next_business_day(datetime.date(2026, 12, 4)) == datetime.date(2026, 12, 7)  # 금 → 월
    assert next_business_day(datetime.date(2026, 12, 5)) == datetime.date(2026, 12, 7)  # 토 → 월
    assert next_business_day(datetime.date(2026, 12, 7)) == datetime.date(2026, 12, 8)  # 월 → 화


@pytest.mark.parametrize(
    "day, expected",
    [
        (datetime.date(2026, 12, 24), datetime.date(2026, 12, 28)),  # 목 → 성탄절(금)·주말 → 월
        (datetime.date(2026, 2, 13), datetime.date(2026, 2, 19)),  # 금 → 주말·설 연휴(2/16~18) → 목
        (datetime.date(2025, 10, 2), datetime.date(2025, 10, 10)),  # 목 → 개천절·추석·대체·한글날 → 금
        (datetime.date(2026, 9, 23), datetime.date(2026, 9, 28)),  # 수 → 추석(9/24~26, 대체 없음)·일 → 월
        (datetime.date(2025, 12, 30), datetime.date(2026, 1, 2)),  # 화 → 연말 휴장(12/31)·신정 → 금
    ],
)
def test_next_business_day_skips_krx_holidays(day, expected):
    assert next_business_day(day) == expected


def test_holiday_available_at_is_not_early():
    assert datagokr_available_at(datetime.date(2026, 12, 24)) == datetime.datetime(2026, 12, 28, 13, 0, tzinfo=KST)


def test_uncertain_closed_only_delays_release(monkeypatch):
    monkeypatch.setattr(availability, "UNCERTAIN_CLOSED", frozenset({datetime.date(2026, 9, 28)}))
    assert next_business_day(datetime.date(2026, 9, 23)) == datetime.date(2026, 9, 28)  # 거래일 달력은 그대로
    assert datagokr_available_at(datetime.date(2026, 9, 23)) == datetime.datetime(2026, 9, 29, 13, 0, tzinfo=KST)


def test_year_without_holiday_list_raises():
    year = max(KRX_HOLIDAYS) + 1
    with pytest.raises(ValueError, match="휴장일 목록이 없습니다"):
        next_business_day(datetime.date(year, 3, 2))
    with pytest.raises(ValueError, match="휴장일 목록이 없습니다"):
        next_business_day(datetime.date(year - 1, 12, 30))  # 다음 영업일 찾다가 목록 없는 해로 넘어감


def test_usable_at_blocks_values_after_t():
    table = stock_table()
    t = datetime.datetime(2026, 12, 7, 7, 40, tzinfo=KST)  # 월요일 T: 금요일 값은 아직 못 씀
    assert list(usable_at(table, t)["base_date"]) == [datetime.date(2026, 12, 3)]
    assert len(usable_at(table, t.replace(hour=13))) == 2  # 13:00 부터 씀
    assert len(usable_at(table, t.replace(hour=12, minute=59))) == 1
    with pytest.raises(ValueError):
        usable_at(table, datetime.datetime(2026, 12, 7, 13))  # 시간대 없는 시각은 거부


def kst13(y, m, d):
    return datetime.datetime(y, m, d, 13, 0, tzinfo=KST)


def test_2027_year_boundary_and_holidays():
    # 12-31 연말 휴장, 1-1 신정, 1-2·3 주말 → 2027-01-04(월) 13:00. 이제 예외 없이 나온다.
    assert datagokr_available_at(datetime.date(2026, 12, 30)) == kst13(2027, 1, 4)
    # 설: 02-06~08(토~월) + 대체공휴일 02-09(화) → 금요일 값은 02-10(수)에 공개
    assert datagokr_available_at(datetime.date(2027, 2, 5)) == kst13(2027, 2, 10)
    assert next_business_day(datetime.date(2027, 2, 5)) == datetime.date(2027, 2, 10)
    # 추석: 09-14~16(화~목) → 월요일 값은 09-17(금)에 공개
    assert datagokr_available_at(datetime.date(2027, 9, 13)) == kst13(2027, 9, 17)
    # 확실하지 않은 05-03(노동절 대체): 공개 시각만 늦게, 거래일 달력은 그대로
    assert datagokr_available_at(datetime.date(2027, 4, 30)) == kst13(2027, 5, 4)
    assert next_business_day(datetime.date(2027, 4, 30)) == datetime.date(2027, 5, 3)


@pytest.mark.parametrize("day,released", [
    (datetime.date(2020, 1, 23), datetime.date(2020, 1, 28)),  # 설 01-24~26 + 대체 01-27
    (datetime.date(2020, 8, 14), datetime.date(2020, 8, 18)),  # 08-17 임시공휴일
    (datetime.date(2021, 10, 1), datetime.date(2021, 10, 5)),  # 개천절 대체 10-04
    (datetime.date(2021, 9, 17), datetime.date(2021, 9, 23)),  # 추석 09-20~22
    (datetime.date(2022, 10, 7), datetime.date(2022, 10, 11)),  # 한글날 대체 10-10
    (datetime.date(2022, 12, 29), datetime.date(2023, 1, 2)),  # 12-30 연말 휴장, 해 넘김
    (datetime.date(2023, 1, 20), datetime.date(2023, 1, 25)),  # 설 01-21~23 + 대체 01-24
    (datetime.date(2023, 9, 27), datetime.date(2023, 10, 4)),  # 추석 09-28~29, 10-02 임시공휴일, 10-03
])
def test_2020_2023_holiday_boundaries(day, released):
    assert datagokr_available_at(day) == datetime.datetime.combine(released, datetime.time(13, 0), tzinfo=KST)
