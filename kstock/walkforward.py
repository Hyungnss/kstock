"""walk-forward 분할과 기준 A (계획서 5-1, 5-2).

- 날짜 순서를 지킨다. 섞지 않는다. 학습 창은 확장형, 재학습은 매월(그 달 첫 날짜가 경계).
- 경계 직전 embargo 개 날짜는 학습에서 뺀다. 예측일 X 의 정답은 X 의 시가가 들어간 금융위원회 자료라
  X 다음 영업일 13:00 에 공개되므로, 그 달 첫 거래일 T(07:40)에는 지난달 마지막 거래일의 정답을 아직 모른다.
- 결과 o 는 1(오름)·0(내림)·None(보합, 학습에서 뺌).
- fit 에는 학습 날짜의 정답만 넘긴다(train_outcomes). 예측 달이나 그 뒤의 정답은 모델에 닿지 않는다.
- 기준 A2(사용자 승인 2026-12-10): 학습 구간의 최근 RECENT_WINDOW(60)개 완료일만 본다. 확장형 창이 최근 변동성을
  따라가지 못하는 것을 보완한다. 완료일이 60개가 안 되면 '학습 부족'(ValueError)으로 그 달은 예측하지 않는다.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Split:
    month: tuple  # (연, 월)
    train: tuple  # 학습 날짜
    test: tuple  # 이 달 예측 날짜


def monthly_splits(dates, min_train=20, embargo=1):
    """확장형 학습 창, 매월 재학습 분할. 학습 날짜가 min_train 개보다 적은 달은 건너뛴다."""
    dates = list(dates)
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError("날짜는 겹치지 않고 오름차순이어야 합니다.")
    splits = []
    for i, day in enumerate(dates):
        if i and (day.year, day.month) == (dates[i - 1].year, dates[i - 1].month):
            continue
        train = tuple(dates[:max(0, i - embargo)])
        test = tuple(d for d in dates[i:] if (d.year, d.month) == (day.year, day.month))
        if len(train) >= min_train:
            splits.append(Split((day.year, day.month), train, test))
    return splits


class AlwaysUp:
    """기준 A: 늘 "오른다" (계획서 5-1).

    - Brier 용 확률(predict): 학습 구간에서 오른 날의 비율(보합 뺌). 0.5 보다 낮을 수도 있다.
    - 방향 적중률(predict_direction): 확률과 상관없이 늘 "오름"(1.0)으로 판단한다. 그래서 기준 A 의 적중률은
      평가 구간의 오른 날 비율이다. 적중률·miss 비교에는 predict 대신 이 값을 쓴다.
    """

    name = "기준 A"

    def fit(self, train, outcomes):
        known = [outcomes[d] for d in train if outcomes.get(d) is not None]
        if not known:
            raise ValueError("학습 구간에 오름·내림 결과가 없습니다.")
        self.prob = sum(known) / len(known)
        return self

    def predict(self, dates):
        return {d: self.prob for d in dates}

    def predict_direction(self, dates):
        return {d: 1.0 for d in dates}


RECENT_WINDOW = 60


def recent_days(train, values, window=RECENT_WINDOW):
    """학습 날짜 가운데 values 에 키가 있는(완료) 마지막 window 개. 모자라면 ValueError('학습 부족')."""
    days = sorted(d for d in train if d in values)[-window:]
    if len(days) < window:
        raise ValueError(f"학습 부족: 최근 완료일 {len(days)}/{window}개")
    return days


class RecentUp:
    """기준 A2(방향): 학습 구간 최근 60개 완료일 가운데 오른 날의 비율(보합 뺌). 판단은 확률 0.5 이상이면 '오름'."""

    name = "기준 A2"

    def fit(self, train, outcomes):
        known = [outcomes[d] for d in recent_days(train, outcomes) if outcomes[d] is not None]
        if not known:
            raise ValueError("최근 완료일이 모두 보합입니다.")
        self.prob = sum(known) / len(known)
        return self

    def predict(self, dates):
        return {d: self.prob for d in dates}


def train_outcomes(train, outcomes):
    """학습 날짜의 정답만 남긴 dict. fit 에는 이것만 넘긴다(시간 규칙을 코드로 강제)."""
    return {d: outcomes[d] for d in train if d in outcomes}


def walk_forward(dates, outcomes, make_model, **split_kwargs):
    """분할마다 새 모델을 학습 구간으로 맞추고 그 달을 예측한다. 돌려주는 값: {날짜: 오를 확률}."""
    predictions = {}
    for split in monthly_splits(dates, **split_kwargs):
        model = make_model().fit(split.train, train_outcomes(split.train, outcomes))
        predictions.update(model.predict(split.test))
    return predictions
