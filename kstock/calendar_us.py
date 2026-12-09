"""미국(NYSE) 거래일 달력과 예측일의 "밤사이" 범위(계획서 4-3).

- NYSE_HOLIDAYS / NYSE_EARLY_CLOSES 는 NYSE 공식 안내를 옮긴 것이다. 목록이 없는 해면 예외를 낸다.
  출처: NYSE Holidays & Trading Hours (https://www.nyse.com/markets/hours-calendars),
  2020: NYSE Group 2020·2021·2022 발표(2019-12) (https://ir.theice.com/press/news-details/2019/NYSE-Group-Announces-2020-2021-and-2022-Holiday-and-Early-Closings-Calendar/default.aspx),
  2021: NYSE Group 2021·2022·2023 발표(2020-12) (https://mondovisione.com/media-and-resources/news/nyse-group-announces-2021-2022-and-2023-holiday-and-early-closings-calendar-20201228/).
    2021-06-18 은 열림(Juneteenth 는 2022 부터),
  2022: NYSE Group 2022·2023·2024 발표(2021-12, Juneteenth 06-20 첫 해. 2022-01-01(토)은 대체 휴장 없음) (https://ir.theice.com/press/news-details/2021/NYSE-Group-Announces-2022-2023-and-2024-Holiday-and-Early-Closings-Calendar/default.aspx),
  2023: NYSE Group 2023·2024·2025 발표(2022-12) (https://ir.theice.com/press/news-details/2022/NYSE-Group-Announces-2023-2024-and-2025-Holiday-and-Early-Closings-Calendar/default.aspx),
  2024: NYSE Group 2024·2025·2026 휴장·조기 마감 발표(2023-11) (https://ir.theice.com/press/news-details/2023/NYSE-Group-Announces-2024-2025-and-2026-Holiday-and-Early-Closings-Calendar/default.aspx),
  2025: NYSE Group 2025·2026·2027 발표(2024) (https://ir.theice.com/press/news-details/2024/NYSE-Group-Announces-2025-2026-and-2027-Holiday-and-Early-Closings-Calendar/default.aspx),
  2026: ICE NYSE 2026 Yearly Trading Calendar (https://www.nyse.com/publicdocs/nyse/ICE_NYSE_2026_Yearly_Trading_Calendar.pdf),
  2027: NYSE Holidays & Trading Hours 페이지(2026-12-09 확인). 06-18·07-05·12-24 는 토·일 공휴일의 대체 휴장,
  조기 마감은 11-26(추수감사절 다음 날) 하나. 2028-01-01(토)은 대체 휴장이 없어 2027-12-31 은 열린다(페이지 각주 2),
  2025-01-09 카터 전 대통령 국장일 휴장: ICE 발표
  (https://ir.theice.com/press/news-details/2024/The-New-York-Stock-Exchange-Will-Close-Markets-on-January-9-to-Honor-the-Passing-of-Former-President-Jimmy-Carter-on-National-Day-of-Mourning/default.aspx).
- 시각은 zoneinfo 로 바꾼다. 고정된 시차를 쓰지 않는다.
- **세션 마감과 자료 공개는 다르다.** 여기서는 장이 끝났는지만 본다. 그 세션의 자료를 T 에 받을 수 있는지는
  출처별 available_at(docs/availability.md)이 정한다. 특징값을 만들 때 둘을 함께 검사한다.
"""

import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from kstock.availability import KST, is_business_day, previous_business_day

NY = ZoneInfo("America/New_York")
CLOSE = datetime.time(16, 0)
EARLY_CLOSE = datetime.time(13, 0)
KR_CLOSE = datetime.time(15, 30)
T = datetime.time(7, 40)

NYSE_HOLIDAYS = {
    2020: ("01-01", "01-20", "02-17", "04-10", "05-25", "07-03", "09-07", "11-26", "12-25"),
    2021: ("01-01", "01-18", "02-15", "04-02", "05-31", "07-05", "09-06", "11-25", "12-24"),
    2022: ("01-17", "02-21", "04-15", "05-30", "06-20", "07-04", "09-05", "11-24", "12-26"),
    2023: ("01-02", "01-16", "02-20", "04-07", "05-29", "06-19", "07-04", "09-04", "11-23", "12-25"),
    2024: ("01-01", "01-15", "02-19", "03-29", "05-27", "06-19", "07-04", "09-02", "11-28", "12-25"),
    2025: ("01-01", "01-09", "01-20", "02-17", "04-18", "05-26", "06-19", "07-04", "09-01", "11-27", "12-25"),
    2026: ("01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"),
    2027: ("01-01", "01-18", "02-15", "03-26", "05-31", "06-18", "07-05", "09-06", "11-25", "12-24"),
}
NYSE_EARLY_CLOSES = {  # 13:00 ET 조기 마감
    2020: ("11-27", "12-24"),
    2021: ("11-26",),
    2022: ("11-25",),
    2023: ("07-03", "11-24"),
    2024: ("07-03", "11-29", "12-24"),
    2025: ("07-03", "11-28", "12-24"),
    2026: ("11-27", "12-24"),
    2027: ("11-26",),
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
    """예측일 X(한국 거래일)의 밤사이: X 직전 한국 거래일 장 마감 뒤부터 X 의 T 까지 끝난 미국 세션.

    세션이 끝났다고 그 자료를 T 에 쓸 수 있는 것은 아니다. 자료마다 available_at <= T 도 따로 확인한다.
    """
    if not is_business_day(x):
        raise ValueError(f"{x} 는 한국 거래일이 아닙니다. 휴장일에는 예측하지 않습니다.")
    start = datetime.datetime.combine(previous_business_day(x), KR_CLOSE, tzinfo=KST)
    end = datetime.datetime.combine(x, T, tzinfo=KST)
    sessions = []
    day = start.date() - datetime.timedelta(days=1)  # 미국 날짜는 KST 보다 하루 늦을 수 있다
    while day <= x:
        session = us_session(day)
        if session and start < session.close_at <= end:
            sessions.append(session)
        day += datetime.timedelta(days=1)
    return Overnight(start, end, tuple(sessions))
