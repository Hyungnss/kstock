"""예측가 (계획서 2장 '예측가', 사용자 요청 2026-12-03). 표준 라이브러리만 쓴다.

- 예상 시가 = 전날 종가 × (1 + 예측 갭률). 종목은 그날의 호가 단위로 반올림(반올림은 0.5 를 올림),
  지수는 소수 둘째 자리. 80% 구간도 갭률 두 개(아래·위)를 같은 식으로 가격으로 바꾼다.
- 종목은 상·하한가 밖으로 예측하지 않는다. 계산은 KRX 안내(Daily Price Limits,
  https://global.krx.co.kr/contents/GLB/06/0602/0602010201/GLB0602010201T5.jsp)대로:
  ① 기준가격 × 0.3, ② 그 금액을 **기준가격의** 호가 단위 미만 절사, ③ 기준가격에 더하거나 빼고 그 가격의 호가 단위
  미만 절사. 예: 9,980원 → 2,994 → 2,990 → 상한 12,970, 하한 6,990. 기준가격은 전날 종가로 둔다.
- 호가 단위는 날짜별 규칙을 따른다. 2023-01-25 개편 전에는 유가증권·코스닥이 달랐고, 개편 뒤에는 같다.
  - 지금 표(TICKS_NEW) 출처: 「유가증권시장 업무규정 시행세칙」 제32조제2항 본문, 「코스닥시장 업무규정 시행세칙」
    제18조제2항. 찾기쉬운 생활법령정보의 인용 표
    (https://www.easylaw.go.kr/CSA/template/hwp/csm/1701/2-1-2-12/parsed/content.view.html)와 일곱 구간이 같다.
  - 개편일 2023-01-25: 이투데이 2023-01-19 (https://etoday.co.kr/news/view/2214472, "설 연휴가 끝나는 25일 …
    호가가격단위가 세분화할 예정").
  - 개편 전 유가증권 표(TICKS_OLD["KOSPI"]): 지금 표에 바뀐 세 구간(1,000~2,000원 5→1원, 1만~2만원 50→10원,
    10만~20만원 500→100원. 비즈워치·MTN 2022-11-01)을 되돌리고, "이 외 구간은 현행 호가단위를 유지"(이투데이)로 맞춘 것.
  - 개편 전 코스닥 표(TICKS_OLD["KOSDAQ"]): 출처 확인 못 함. 대상 종목이 모두 유가증권이라 지금 쓰이지 않는다.
  - 자세한 것은 docs/data-sources.md 4장.
- 기준 A(예측가): 학습 구간 갭률의 중앙값, 80% 구간은 10%·90% 분위. 학습 구간은 방향 예측과 같은 walk-forward.
- 기준 A2(예측가): 학습 구간 최근 60개 완료 갭률의 중앙값과 10%·90% 분위. 60개가 안 되면 '학습 부족'.
- 채점: 실제 시가 대비 절대 오차(%), 기준 '갭 0'(전날 종가 그대로)의 오차, 실제 시가가 구간 안에 들었는지.
"""

import datetime
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from statistics import median, quantiles

from kstock import labels
from kstock.walkforward import recent_days

TICK_REFORM = datetime.date(2023, 1, 25)
# (이 값 미만, 호가 단위). None 은 그 위 전부
TICKS_NEW = ((2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50), (200_000, 100), (500_000, 500), (None, 1_000))
TICKS_OLD = {
    "KOSPI": ((1_000, 1), (5_000, 5), (10_000, 10), (50_000, 50), (100_000, 100), (500_000, 500), (None, 1_000)),
    "KOSDAQ": ((1_000, 1), (5_000, 5), (10_000, 10), (50_000, 50), (None, 100)),
}
STOCK_MARKET = {"005930": "KOSPI", "000660": "KOSPI", "042700": "KOSPI"}  # 대상 종목의 시장
INDEX_SOURCES = frozenset({"datagokr_index"})
PRICE_LIMIT = Decimal("0.3")
INTERVAL = (0.1, 0.9)  # 80% 구간 = 10%·90% 분위


def tick_size(price, day, market):
    table = TICKS_NEW if day >= TICK_REFORM else TICKS_OLD[market]
    for upper, tick in table:
        if upper is None or price < upper:
            return tick


def _to_tick(value, day, market, rounding, at=None):
    """value 를 호가 단위로. 단위는 at(없으면 value) 가격대의 것."""
    tick = tick_size(value if at is None else at, day, market)
    return int((value / tick).quantize(Decimal(1), rounding=rounding)) * tick


def limit_prices(base, day, market):
    """(하한가, 상한가). KRX 3단계 계산(맨 위 설명). 절사는 모두 내림."""
    amount = _to_tick(Decimal(str(base)) * PRICE_LIMIT, day, market, ROUND_FLOOR, at=base)
    return tuple(_to_tick(Decimal(str(base)) + sign * amount, day, market, ROUND_FLOOR) for sign in (-1, 1))


def price_from_gap(prev_close, gap, day, source, code):
    """전날 종가와 갭률로 그날(day) 규칙의 가격. 종목은 호가 단위·상하한가 안, 지수는 소수 둘째 자리."""
    value = Decimal(str(prev_close)) * (1 + Decimal(str(gap)))
    if source in INDEX_SOURCES:
        return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    market = STOCK_MARKET[code]
    prev = Decimal(str(prev_close))
    low, high = limit_prices(prev, day, market)
    return min(max(_to_tick(value, day, market, ROUND_HALF_UP), low), high)


def gaps_from_labels(label_list):
    """완료 라벨의 {날짜: 갭률}. 보합(0)은 넣고, 대기·없음·확인 필요는 뺀다."""
    return {lb.date: lb.gap_rate for lb in label_list if lb.status == labels.READY}


class GapMedian:
    """기준 A(예측가): 학습 구간 갭률의 중앙값, 80% 구간 = 10%·90% 분위. 예측은 (갭률, 아래, 위)."""

    name = "기준 A"

    def fit(self, train, gaps):
        known = sorted(gaps[d] for d in train if gaps.get(d) is not None)
        if len(known) < 2:
            raise ValueError("학습 구간에 갭률이 두 개보다 적습니다.")
        deciles = quantiles(known, n=10, method="inclusive")
        self.gap, self.low, self.high = median(known), deciles[0], deciles[-1]
        return self

    def predict(self, dates):
        return {d: (self.gap, self.low, self.high) for d in dates}


class RecentGapMedian(GapMedian):
    """기준 A2(예측가): 학습 구간 최근 60개 완료 갭률의 중앙값, 80% 구간 = 같은 60개의 10%·90% 분위."""

    name = "기준 A2"

    def fit(self, train, gaps):
        return super().fit(recent_days(train, gaps), gaps)


def score_price(label, forecast, source, code):
    """완료 라벨 하나와 예측 (갭률, 아래, 위)의 채점. 오차는 실제 시가 대비 %."""
    gap, low, high = forecast
    prev, actual, day = label.prev_close, label.open, label.date
    open_ = price_from_gap(prev, gap, day, source, code)
    lo, hi = price_from_gap(prev, low, day, source, code), price_from_gap(prev, high, day, source, code)
    base = price_from_gap(prev, 0.0, day, source, code)  # 갭 0 = 전날 종가 그대로
    return {"open": open_, "low": lo, "high": hi,
            "abs_err_pct": abs(open_ - actual) / actual * 100, "base_abs_err_pct": abs(base - actual) / actual * 100,
            "in_interval": lo <= actual <= hi}
