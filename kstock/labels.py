"""예측일 X 의 정답(채점용 라벨)을 store 의 raw_prices 에서 만든다.

- 1차 목표(계획서 2장): 방향 = X 의 **시가**가 직전 한국 거래일 **종가**보다 오름 / 내림 / 보합.
  보합(|갭률| <= FLAT_THRESHOLD)인 날은 평가에서 빼고 뺀 날 수를 보고한다(evaluate 쪽 몫).
- 함께 남기는 값: 시가, 종가, 전 거래일 종가, 갭률(시가/전날 종가 - 1), 종가 변화율(종가/전날 종가 - 1).
- 정답은 값이 공개된 뒤에만 만든다. 행의 available_at 이 now 보다 늦으면, 또는 행이 없는데 아직 공개 전이면 "대기".
  행이 없는데 공개 시각이 지났으면 "없음"(수집 실패 등). KRX 휴장일이면 라벨을 만들지 않는다(None).
- 종목은 기준가가 조정된 날(액면분할·권리락·배당락 등)을 "확인 필요"로 두고 방향을 비워 채점에서 뺀다
  (계획서 3장 "분할·배당락일 표시"). 지수에는 적용하지 않는다.
  - X 행에 base_price(= 종가 - vs, 그날의 기준가)가 있으면: base_price ≠ 직전 거래일 원시 종가인 날.
  - 없으면(예전에 받은 행 등): 갭률이 ±30%(가격제한폭)를 넘는 날. 큰 조정만 잡고 작은 권리락·현금 배당락은 못 잡는다.
- raw_prices 의 처음 받은 값만 쓴다. revisions 는 쓰지 않는다.
- 채점 쪽과의 약속: 라벨을 outcomes({날짜: 1 오름 / 0 내림 / None})로 넘길 때 보합은 값 None(뺀 날로 셈)으로,
  대기·없음·확인 필요인 날은 키를 아예 뺀다(정답이 없는 날로 셈).
"""

import datetime
from dataclasses import dataclass

from kstock.availability import datagokr_available_at, is_business_day, previous_business_day

FLAT_THRESHOLD = 0.0  # 보합 기준: |갭률| 이 이 값 이하. 계획서 2장 "시가 = 전날 종가"
PRICE_LIMIT_TENTHS = 3  # 유가증권·코스닥 가격제한폭(기준가 대비 ±30%) = 10분의 3. 비교는 정수로 한다
LIMIT_CHECKED_SOURCES = frozenset({"datagokr_stock"})  # 종목만. 지수는 분할이 없다
BASE_PRICE_TOLERANCE = 1e-6  # 기준가와 전날 종가가 같은지 볼 때의 허용 차이(원 단위 정수라 사실상 같음)
UP, DOWN, FLAT = "오름", "내림", "보합"
READY, PENDING, MISSING, CHECK = "완료", "대기", "없음", "확인 필요"


@dataclass(frozen=True)
class Label:
    date: datetime.date
    code: str
    status: str  # 완료 / 대기 / 없음 / 확인 필요
    direction: str = None  # 오름 / 내림 / 보합 (완료일 때만)
    open: float = None
    close: float = None
    prev_close: float = None
    gap_rate: float = None
    close_rate: float = None


def direction(rate, threshold=FLAT_THRESHOLD):
    if abs(rate) <= threshold:
        return FLAT
    return UP if rate > 0 else DOWN


def _row(conn, source, code, day):
    return conn.execute("SELECT open, close, available_at, base_price FROM raw_prices "
                        "WHERE source=? AND code=? AND date=?",
                        (source, code, day.isoformat())).fetchone()


def make_label(conn, source, code, x, now, expected_available_at=datagokr_available_at):
    """예측일 x 의 라벨. now 는 시간대가 있는 '지금'. 휴장일이면 None."""
    if now.tzinfo is None:
        raise ValueError("now 에는 시간대가 있어야 합니다.")
    if not is_business_day(x):
        return None
    rows = []
    for day in (previous_business_day(x), x):
        row = _row(conn, source, code, day)
        if row is None:
            status = PENDING if expected_available_at(day) > now else MISSING
            return Label(x, code, status)
        if datetime.datetime.fromisoformat(row[2]) > now:
            return Label(x, code, PENDING)
        rows.append(row)
    (_, prev_close, _, _), (open_, close, _, base_price) = rows
    if not prev_close or not open_ or close is None:
        return Label(x, code, MISSING)  # 거래정지 등으로 값이 0·빈 값
    gap = open_ / prev_close - 1
    values = (open_, close, prev_close, gap, close / prev_close - 1)
    if source in LIMIT_CHECKED_SOURCES and _base_adjusted(open_, prev_close, base_price):
        return Label(x, code, CHECK, None, *values)  # 값은 남기고 방향은 비움(채점에서 뺌)
    return Label(x, code, READY, direction(gap), *values)


def _base_adjusted(open_, prev_close, base_price):
    """기준가가 조정된 날인지. base_price 가 있으면 그것으로, 없으면 ±30% 규칙으로 본다."""
    if base_price is not None:
        return abs(base_price - prev_close) > BASE_PRICE_TOLERANCE
    # 갭률(부동소수)과 0.30 을 견주면 정확히 상·하한가인 시가(10000 -> 13000)도 넘은 것으로 나온다. 정수로 비교한다.
    return abs(open_ - prev_close) * 10 > prev_close * PRICE_LIMIT_TENTHS


def make_labels(conn, source, code, days, now, **kwargs):
    """여러 날의 라벨. 휴장일은 빠진다."""
    labels = (make_label(conn, source, code, day, now, **kwargs) for day in days)
    return [label for label in labels if label is not None]
