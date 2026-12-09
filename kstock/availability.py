"""날짜 D 의 값을 언제부터 쓸 수 있는지(공개 시각) 계산한다. docs/availability.md 의 표를 코드로 옮긴 것이다."""

import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
DATAGOKR_RELEASE_TIME = datetime.time(13, 0)


# KRX 유가증권시장 휴장일(주말 제외). 공휴일·대체공휴일·임시공휴일·선거일·근로자의 날·연말 휴장(12-31)을 합친 목록이다.
# 출처: 한국거래소 휴장일 안내(krx.co.kr 시장운영 > 휴장일, 공식 안내 주소는 확인하지 못함)와 그 보도. 2025-01-27 임시공휴일·2025-06-03 대선일
# (비즈워치 2025-01-16, 2025-05-20), 2025-12-31 연말 휴장(한국경제 2025-12-18), 2026-06-03 지방선거일·
# 2026-07-17 제헌절(비즈워치 2026-05-20). 자세한 출처는 docs/availability.md "한국 휴장일".
# 이 목록은 확인한 휴장일만 둔다(거래일 달력으로도 쓴다). 확실하지 않은 날은 아래 UNCERTAIN_CLOSED 에 둔다.
# 해가 바뀌면 KRX 가 12월에 내는 다음 해 휴장일 안내를 보고 그 해를 통째로 넣는다.
# 2027: KRX 공식 안내를 찾지 못해(2026-12-09) 관공서의 공휴일에 관한 규정(대체공휴일 포함)과 한국천문연구원
# 2027 국경일·공휴일 표(https://astro.kasi.re.kr/kor/life/post/calendarData?year=2027, "공식 발표 자료가 아님"),
# 연말 휴장(12-31)으로 만들었다. 지정된 임시공휴일·선거일은 없다. **KRX 공식 안내가 나오면 다시 확인한다.**
# 새로 공휴일이 된 노동절·제헌절의 대체공휴일(05-03, 07-19)은 확실하지 않아 UNCERTAIN_CLOSED 에 둔다. 두 날은
# 2027 월력요항(우주항공청, 2026-06-29) 보도에도 대체공휴일로 나온다: 헤럴드경제 https://biz.heraldcorp.com/article/10791105,
# 서울경제 영문 https://en.sedaily.com/news/2026/06/29/south-korea-to-have-119-holidays-in-2027-under-five-day
KRX_HOLIDAYS = {
    # 2019: 자료는 2020-01-02 부터지만 첫날 라벨의 전 거래일(2019-12-30)을 찾으려면 2019 달력이 있어야 한다.
    2019: (  # 설 02-04~06, 어린이날 대체 05-06, 부처님오신날 05-12(일), 추석 09-12~13, 12-31 연말 휴장
        "01-01", "02-04", "02-05", "02-06", "03-01", "05-01", "05-06", "06-06", "08-15", "09-12",
        "09-13", "10-03", "10-09", "12-25", "12-31",
    ),
    # 2020~2023: 관공서의 공휴일에 관한 규정(그해의 대체공휴일 범위)과 KRX 휴장 보도로 맞춤. 근거는 docs/availability.md.
    2020: (  # 04-15 총선, 08-17 임시공휴일, 12-31 연말 휴장. 설 대체 01-27
        "01-01", "01-24", "01-27", "04-15", "04-30", "05-01", "05-05", "08-17", "09-30", "10-01",
        "10-02", "10-09", "12-25", "12-31",
    ),
    2021: (  # 대체공휴일 08-16·10-04·10-11(2021-08 확대), 12-31 연말 휴장
        "01-01", "02-11", "02-12", "03-01", "05-05", "05-19", "08-16", "09-20", "09-21", "09-22",
        "10-04", "10-11", "12-31",
    ),
    2022: (  # 03-09 대선, 06-01 지방선거, 09-12 추석 대체, 10-10 한글날 대체, 12-30 연말 휴장(12-31 토)
        "01-31", "02-01", "02-02", "03-01", "03-09", "05-05", "06-01", "06-06", "08-15", "09-09",
        "09-12", "10-03", "10-10", "12-30",
    ),
    2023: (  # 01-24 설 대체, 05-29 부처님오신날 대체, 10-02 임시공휴일, 12-29 연말 휴장(12-31 일)
        "01-23", "01-24", "03-01", "05-01", "05-05", "05-29", "06-06", "08-15", "09-28", "09-29",
        "10-02", "10-03", "10-09", "12-25", "12-29",
    ),
    2024: (
        "01-01", "02-09", "02-12", "03-01", "04-10", "05-01", "05-06", "05-15", "06-06", "08-15",
        "09-16", "09-17", "09-18", "10-01", "10-03", "10-09", "12-25", "12-31",
    ),
    2025: (
        "01-01", "01-27", "01-28", "01-29", "01-30", "03-03", "05-01", "05-05", "05-06", "06-03",
        "06-06", "08-15", "10-03", "10-06", "10-07", "10-08", "10-09", "12-25", "12-31",
    ),
    2026: (
        "01-01", "02-16", "02-17", "02-18", "03-02", "05-01", "05-05", "05-25", "06-03", "07-17",
        "08-17", "09-24", "09-25", "10-05", "10-09", "12-25", "12-31",
    ),
    2027: (  # 공식 안내 전(위 주석). 설 02-06~08(토~월)+대체 02-09, 추석 09-14~16, 대체공휴일 08-16·10-04·10-11·12-27
        "01-01", "02-08", "02-09", "03-01", "05-05", "05-13", "08-16", "09-14", "09-15", "09-16",
        "10-04", "10-11", "12-27", "12-31",
    ),
}
_HOLIDAYS = {
    datetime.date.fromisoformat(f"{year}-{md}") for year, days in KRX_HOLIDAYS.items() for md in days
}
# 휴장인지 확실하지 않은 날. 공개 시각 계산에서만 휴장으로 쳐서 늘 "늦게" 쪽으로 틀리게 한다.
# 거래일 달력(next_business_day)에는 넣지 않는다. 확인되면 KRX_HOLIDAYS 로 옮기거나 지운다.
UNCERTAIN_CLOSED = frozenset({
    datetime.date(2027, 5, 3),  # 노동절(05-01 토) 대체공휴일. 천문연 표에는 있음, KRX 안내 전
    datetime.date(2027, 7, 19),  # 제헌절(07-17 토) 대체공휴일. 천문연 표에는 있음, KRX 안내 전
})


def is_business_day(day):
    """KRX 영업일인지. 휴장일 목록이 없는 해면 예외를 낸다(모르는 해를 영업일로 치면 공개 시각이 이르게 나옴)."""
    if day.year not in KRX_HOLIDAYS:
        raise ValueError(f"{day.year}년 KRX 휴장일 목록이 없습니다. kstock/availability.py KRX_HOLIDAYS 에 넣어 주세요.")
    return day.weekday() < 5 and day not in _HOLIDAYS


def next_business_day(day, skip=frozenset()):
    """day 다음 KRX 영업일. 주말과 KRX 휴장일, 그리고 skip 에 든 날을 건너뛴다."""
    day += datetime.timedelta(days=1)
    while not is_business_day(day) or day in skip:
        day += datetime.timedelta(days=1)
    return day


def previous_business_day(day):
    """day 직전 KRX 영업일(주말과 KRX 휴장일을 건너뜀). 라벨의 전 거래일, 밤사이 범위의 시작에 쓴다."""
    day -= datetime.timedelta(days=1)
    while not is_business_day(day):
        day -= datetime.timedelta(days=1)
    return day


def datagokr_available_at(day):
    """금융위원회 시세 API 의 날짜 D 값 공개 시각 = D 다음 영업일 13:00 KST.

    근거: 공공데이터포털 안내 "데이터 갱신은 기준일자로부터 영업일 하루 뒤 오후 1시 이후".
    확실하지 않은 휴장일(UNCERTAIN_CLOSED)도 휴장으로 쳐서, 틀려도 늦게 나오게 한다.
    """
    release_day = next_business_day(day, skip=UNCERTAIN_CLOSED)
    return datetime.datetime.combine(release_day, DATAGOKR_RELEASE_TIME, tzinfo=KST)


def last_published_day(now):
    """now 에 금융위원회 값이 이미 공개된(datagokr_available_at <= now) 가장 최근 영업일."""
    day = now.date()
    while not (is_business_day(day) and datagokr_available_at(day) <= now):
        day -= datetime.timedelta(days=1)
    return day


def usable_at(table, t):
    """공개 시각(available_at)이 t 이전인 행만 남긴다. t 이후에 공개되는 값은 쓰지 않는다."""
    if t.tzinfo is None:
        raise ValueError("t 에는 시간대가 있어야 합니다 (예: Asia/Seoul).")
    return table[table["available_at"] <= t]
