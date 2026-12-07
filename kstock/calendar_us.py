"""미국(NYSE) 거래일 달력과 예측일의 "밤사이" 범위(계획서 4-3).

- NYSE_HOLIDAYS / NYSE_EARLY_CLOSES 는 NYSE 공식 안내를 옮긴 것이다. 목록이 없는 해면 예외를 낸다.
  출처: NYSE Holidays & Trading Hours (https://www.nyse.com/markets/hours-calendars),
  2026: ICE NYSE 2026 Yearly Trading Calendar (https://www.nyse.com/publicdocs/nyse/ICE_NYSE_2026_Yearly_Trading_Calendar.pdf),
  2025-01-09 카터 전 대통령 국장일 휴장: ICE 발표
  (https://ir.theice.com/press/news-details/2024/The-New-York-Stock-Exchange-Will-Close-Markets-on-January-9-to-Honor-the-Passing-of-Former-President-Jimmy-Carter-on-National-Day-of-Mourning/default.aspx).
- 시각은 zoneinfo 로 바꾼다. 고정된 시차를 쓰지 않는다.
"""

import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from kstock.availability import KST, is_business_day

NY = ZoneInfo("America/New_York")
CLOSE = datetime.time(16, 0)
EARLY_CLOSE = datetime.time(13, 0)
KR_CLOSE = datetime.time(15, 30)
T = datetime.time(7, 40)

NYSE_HOLIDAYS = {
    2024: ("01-01", "01-15", "02-19", "03-29", "05-27", "06-19", "07-04", "09-02", "11-28", "12-25"),
    2025: ("01-01", "01-09", "01-20", "02-17", "04-18", "05-26", "06-19", "07-04", "09-01", "11-27", "12-25"),
    2026: ("01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"),
}
NYSE_EARLY_CLOSES = {  # 13:00 ET 조기 마감
    2024: ("07-03", "11-29", "12-24"),
    2025: ("07-03", "11-28", "12-24"),
    2026: ("11-27", "12-24"),
}


def _dates(table):
    return {datetime.date.fromisoformat(f"{y}-{md}") for y, days in table.items() for md in days}


_HOLIDAYS, _EARLY = _dates(NYSE_HOLIDAYS), _dates(NYSE_EARLY_CLOSES)


def is_us_trading_day(day):
    """NYSE 거래일인지. 휴장일 목록이 없는 해면 예외를 낸다."""
    if day.year not in NYSE_HOLIDAYS:
        raise ValueError(f"{day.year}년 NYSE 휴장일 목록이 없습니다. kstock/calendar_us.py 에 넣어 주세요.")
    return day.weekday() < 5 and day not in _HOLIDAYS


@dataclass(frozen=True)
class UsSession:
    date: datetime.date  # 미국 현지 날짜
    close_at: datetime.datetime  # 장 마감 시각 (KST)
    early_close: bool  # 조기 마감(장 짧음)


def us_session(day):
    """미국 현지 날짜 day 의 정규장. 휴장이면 None."""
    if not is_us_trading_day(day):
        return None
    early = day in _EARLY
    close = datetime.datetime.combine(day, EARLY_CLOSE if early else CLOSE, tzinfo=NY)
    return UsSession(day, close.astimezone(KST), early)


def previous_kr_trading_day(day):
    day -= datetime.timedelta(days=1)
    while not is_business_day(day):
        day -= datetime.timedelta(days=1)
    return day


@dataclass(frozen=True)
class Overnight:
    start: datetime.datetime  # 직전 한국 거래일 15:30 KST
    end: datetime.datetime  # 예측일 T 07:40 KST
    sessions: tuple  # 그 사이에 끝난 미국 정규장(UsSession), 오래된 것부터

    @property
    def no_us_session(self):
        """밤사이 미국 장 없음."""
        return not self.sessions

    @property
    def has_early_close(self):
        """장 짧음(조기 마감 세션이 있음)."""
        return any(s.early_close for s in self.sessions)


def overnight(x):
    """예측일 X(한국 거래일)의 밤사이: X 직전 한국 거래일 장 마감 뒤부터 X 의 T 까지 끝난 미국 세션."""
    if not is_business_day(x):
        raise ValueError(f"{x} 는 한국 거래일이 아닙니다. 휴장일에는 예측하지 않습니다.")
    start = datetime.datetime.combine(previous_kr_trading_day(x), KR_CLOSE, tzinfo=KST)
    end = datetime.datetime.combine(x, T, tzinfo=KST)
    sessions = []
    day = start.date() - datetime.timedelta(days=1)  # 미국 날짜는 KST 보다 하루 늦을 수 있다
    while day <= x:
        session = us_session(day)
        if session and start < session.close_at <= end:
            sessions.append(session)
        day += datetime.timedelta(days=1)
    return Overnight(start, end, tuple(sessions))
