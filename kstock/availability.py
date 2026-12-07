"""날짜 D 의 값을 언제부터 쓸 수 있는지(공개 시각) 계산한다. docs/availability.md 의 표를 코드로 옮긴 것이다."""

import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
DATAGOKR_RELEASE_TIME = datetime.time(13, 0)


def next_business_day(day):
    """day 다음 영업일. 지금은 주말만 건너뛴다.

    TODO: 한국 휴장일(설·추석·임시공휴일 등) 달력을 넣는다 (계획서 4-4).
    """
    day += datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day += datetime.timedelta(days=1)
    return day


def datagokr_available_at(day):
    """금융위원회 시세 API 의 날짜 D 값 공개 시각 = D 다음 영업일 13:00 KST.

    근거: 공공데이터포털 안내 "데이터 갱신은 기준일자로부터 영업일 하루 뒤 오후 1시 이후".
    """
    return datetime.datetime.combine(next_business_day(day), DATAGOKR_RELEASE_TIME, tzinfo=KST)


def usable_at(table, t):
    """공개 시각(available_at)이 t 이전인 행만 남긴다. t 이후에 공개되는 값은 쓰지 않는다."""
    if t.tzinfo is None:
        raise ValueError("t 에는 시간대가 있어야 합니다 (예: Asia/Seoul).")
    return table[table["available_at"] <= t]
