"""walk-forward 분할과 기준 A 시험."""

import datetime

import pytest

from kstock import evaluate, walkforward

D = datetime.date
DATES = [D(2026, 1, 28), D(2026, 1, 29), D(2026, 1, 30), D(2026, 2, 2), D(2026, 2, 3), D(2026, 3, 3), D(2026, 3, 4)]


def test_monthly_expanding_splits_with_embargo():
    splits = walkforward.monthly_splits(DATES, min_train=2, embargo=1)
    assert [s.month for s in splits] == [(2026, 2), (2026, 3)]  # 1월은 학습 자료가 없음
    feb, mar = splits
    assert feb.train == (D(2026, 1, 28), D(2026, 1, 29))  # 1/30 은 2/2 T 에 정답을 아직 모름
    assert feb.test == (D(2026, 2, 2), D(2026, 2, 3))
    assert mar.train == tuple(DATES[:4]) and mar.test == (D(2026, 3, 3), D(2026, 3, 4))  # 창이 늘어남
    no_gap = walkforward.monthly_splits(DATES, min_train=2, embargo=0)
    assert no_gap[0].train == tuple(DATES[:3])


def test_dates_must_be_in_order():
    with pytest.raises(ValueError, match="오름차순"):
        walkforward.monthly_splits([D(2026, 2, 2), D(2026, 1, 30)])


def test_baseline_a_uses_train_up_ratio():
    outcomes = {DATES[0]: 1, DATES[1]: None, DATES[2]: 0, DATES[3]: 1, DATES[4]: 1, DATES[5]: 0, DATES[6]: 1}
    preds = walkforward.walk_forward(DATES, outcomes, walkforward.AlwaysUp, min_train=2, embargo=1)
    # 2월: 학습 1/28(오름)·1/29(보합 뺌) → 1/1. 3월: 1/28·1/29·1/30·2/2 → 오름 2, 내림 1 → 2/3
    assert preds == {DATES[3]: 1.0, DATES[4]: 1.0, DATES[5]: pytest.approx(2 / 3), DATES[6]: pytest.approx(2 / 3)}
    # 확률이 0.5 보다 낮아도 기준 A 의 방향은 늘 "오름" → 적중률 = 오른 날 비율
    low = walkforward.AlwaysUp().fit([DATES[0], DATES[2], DATES[5]], outcomes)  # 오름 1, 내림 2 → 1/3
    assert low.predict([DATES[6]]) == {DATES[6]: pytest.approx(1 / 3)}
    test_days = [DATES[3], DATES[5], DATES[6]]  # 오름, 내림, 오름
    assert evaluate.hit_rate(low.predict_direction(test_days), outcomes) == pytest.approx(2 / 3)
    assert evaluate.hit_rate(low.predict(test_days), outcomes) == pytest.approx(1 / 3)  # 확률로 판단하면 "내림"
    with pytest.raises(ValueError, match="결과가 없습니다"):
        walkforward.AlwaysUp().fit([DATES[1]], outcomes)


class Spy:
    """fit 에 넘어온 학습 날짜·정답 날짜와, 이어서 predict 에 넘어온 예측 날짜를 모은다."""

    seen = []
    name = "spy"

    def fit(self, train, outcomes):
        self.fitted = (set(train), set(outcomes))
        return self

    def predict(self, dates):
        Spy.seen.append((*self.fitted, set(dates)))
        return {d: 0.5 for d in dates}


def test_fit_gets_only_train_outcomes(monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import eval_report

    dates = [datetime.date(2026, 9, 1) + datetime.timedelta(days=i) for i in range(90)]
    outcomes = {d: i % 2 for i, d in enumerate(dates)}  # 모든 날에 정답이 있어도
    Spy.seen = []
    walkforward.walk_forward(dates, outcomes, Spy, min_train=20)
    monkeypatch.setitem(eval_report.PREDICTORS, "spy", Spy)
    eval_report.run_predictors(dates, outcomes, ["spy"], 20)  # predict 와 predict_direction 대신 predict 두 번
    assert len(Spy.seen) >= 4  # 10·11월 분할 × 두 경로
    for train, given, test in Spy.seen:
        assert given <= train  # 학습 날짜의 정답만
        assert max(given) < min(test)  # 예측 달과 그 뒤의 정답은 넘어가지 않음


def test_recent_up_uses_last_60_completed_days():
    from kstock.walkforward import RecentUp
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(100)]
    outcomes = {d: (1 if i < 30 else 0) for i, d in enumerate(days)}  # 앞 30일은 오름, 뒤 70일은 내림
    outcomes[days[95]] = None  # 보합은 60개에 들고 비율에서는 빠짐
    model = RecentUp().fit(days, outcomes)
    assert model.predict([days[0]])[days[0]] == 0.0  # 최근 60개(40~99일)는 모두 내림·보합
    outcomes = {d: (1 if i % 4 else 0) for i, d in enumerate(days[:60])}
    assert RecentUp().fit(days, outcomes).prob == 45 / 60
    with pytest.raises(ValueError, match="학습 부족"):
        RecentUp().fit(days[:59], outcomes)
