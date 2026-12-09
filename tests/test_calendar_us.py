"""미국 달력과 밤사이 범위 시험 (계획서 4-3)."""

import datetime

import pytest

from kstock.availability import KST
from kstock.calendar_us import NYSE_HOLIDAYS, is_us_trading_day, overnight, us_session

D = datetime.date


def kst(*args):
    return datetime.datetime(*args, tzinfo=KST)


def closes(x):
    return [(s.date, s.close_at, s.early_close) for s in overnight(x).sessions]


@pytest.mark.parametrize("x, expected", [
    (D(2026, 3, 9), [(D(2026, 3, 6), kst(2026, 3, 7, 6, 0), False)]),  # 금 미국 표준시: 06:00 KST
    (D(2026, 3, 10), [(D(2026, 3, 9), kst(2026, 3, 10, 5, 0), False)]),  # 3/8 부터 미국만 서머타임: 05:00
    (D(2026, 11, 2), [(D(2026, 10, 30), kst(2026, 10, 31, 5, 0), False)]),  # 서머타임 마지막 금요일
    (D(2026, 11, 3), [(D(2026, 11, 2), kst(2026, 11, 3, 6, 0), False)]),  # 11/1 표준시로 돌아감: 06:00
])
def test_dst_boundaries(x, expected):
    assert closes(x) == expected


def test_window_is_previous_kr_close_to_t():
    r = overnight(D(2026, 12, 8))
    assert (r.start, r.end) == (kst(2026, 12, 7, 15, 30), kst(2026, 12, 8, 7, 40))


def test_us_holiday_means_no_session():
    r = overnight(D(2026, 11, 27))  # 미국 11/26 추수감사절 휴장
    assert r.no_us_session and r.sessions == ()


def test_early_close_after_thanksgiving():
    r = overnight(D(2026, 11, 30))  # 11/27 금 13:00 ET 조기 마감 = 11/28 03:00 KST, 주말엔 미국 장 없음
    assert closes(D(2026, 11, 30)) == [(D(2026, 11, 27), kst(2026, 11, 28, 3, 0), True)]
    assert r.has_early_close and not r.no_us_session


def test_several_sessions_after_korean_holidays():
    # 추석 9/24~25 휴장: 직전 한국 거래일 9/23 15:30 부터 9/28 07:40 까지 미국 9/23·24·25 세 번
    assert [s.date for s in overnight(D(2026, 9, 28)).sessions] == [D(2026, 9, 23), D(2026, 9, 24), D(2026, 9, 25)]
    # 설 2/16~18 휴장 + 미국 2/16 대통령의 날 휴장: 2/13 15:30 ~ 2/19 07:40 에 2/13·17·18
    assert [s.date for s in overnight(D(2026, 2, 19)).sessions] == [D(2026, 2, 13), D(2026, 2, 17), D(2026, 2, 18)]


def test_us_calendar_and_errors():
    assert not is_us_trading_day(D(2026, 7, 3))  # 7/4 토 → 7/3 금 대체 휴장
    assert is_us_trading_day(D(2026, 11, 11))  # 재향군인의 날: NYSE 는 열림
    assert us_session(D(2025, 1, 9)) is None  # 카터 국장일 임시 휴장
    with pytest.raises(ValueError, match="NYSE 휴장일 목록이 없습니다"):
        is_us_trading_day(D(max(NYSE_HOLIDAYS) + 1, 3, 2))
    with pytest.raises(ValueError, match="한국 거래일이 아닙니다"):
        overnight(D(2026, 9, 24))


def test_2027_observed_holidays_and_early_close():
    for day in (D(2027, 6, 18), D(2027, 7, 5), D(2027, 12, 24)):  # 토·일 공휴일의 대체 휴장
        assert not is_us_trading_day(day)
    assert is_us_trading_day(D(2027, 12, 31))  # 2028-01-01(토)은 대체 휴장 없음
    assert us_session(D(2027, 11, 26)).early_close and not us_session(D(2027, 11, 24)).early_close


def test_2020_2023_nyse():
    assert is_us_trading_day(D(2021, 6, 18)) and not is_us_trading_day(D(2022, 6, 20))  # Juneteenth 는 2022 부터
    assert is_us_trading_day(D(2021, 12, 31))  # 2022-01-01(토)은 대체 휴장 없음
    assert not is_us_trading_day(D(2020, 7, 3)) and not is_us_trading_day(D(2023, 1, 2))  # 대체 휴장
    assert us_session(D(2020, 12, 24)).early_close and us_session(D(2023, 7, 3)).early_close
