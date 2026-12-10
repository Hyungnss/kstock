"""briefing 시험. 손으로 만든 예시 기록만 쓴다(파일·네트워크 없음)."""

from kstock.briefing import DISCLAIMER, US_MARKET, build_briefing

PREDICTION = {
    "x": "2026-12-09", "status": "예측", "predictors": ["기준 A"],
    "train_cutoff": "2026-12-01T07:40:00+09:00",
    "targets": {"코스피": {"prob_up": {"기준 A": 0.534}}, "005930": {"prob_up": {"기준 A": 0.61}},
                "042700": {"prob_up": {"기준 A": None}, "error": "T 에 알던 값이 없음"}},
}
SCORE = {
    "x": "2026-12-08", "status": "채점",
    "targets": {
        "코스피": {"label_status": "완료", "direction": "오름",
                 "predictions": {"기준 A": {"prob_up": 0.6, "called": "오름", "hit": True, "brier": 0.16}}},
        "005930": {"label_status": "완료", "direction": "보합",
                   "predictions": {"기준 A": {"prob_up": 0.6, "called": "오름", "hit": None, "brier": None}}},
        "000660": {"label_status": "확인 필요", "reason": "기준가가 조정된 날"},
    },
}
CUMULATIVE = {"기준 A": {"전체": {"days": 38, "n": 150, "hit_rate": 0.674, "brier": 0.2194, "verdict": "판단 보류"}}}
CALIBRATION = {"기준 A": {"days": 38, "verdict": "판단 보류", "bins": [
    {"lo": 0.5, "hi": 0.6, "n": 31, "mean_prob": 0.55, "actual_rate": 0.58},
    {"lo": 0.6, "hi": 0.7, "n": 12, "mean_prob": 0.63, "actual_rate": 0.5},
    {"lo": 0.4, "hi": 0.5, "n": 2, "mean_prob": 0.45, "actual_rate": 0.0}]}}


def test_full_briefing():
    text = build_briefing("2026-12-09", PREDICTION, SCORE, CUMULATIVE, CALIBRATION)
    assert text.splitlines() == [
        "*kstock 아침 브리핑* 2026-12-09(수)",
        "기준선: 기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 시가가 전날 종가보다 높았던 날의 비율)",
        "• 코스피: 시가가 전날 종가보다 높을 확률 53.4%(오름)",
        "• 005930: 시가가 전날 종가보다 높을 확률 61%(오름)",
        "• 042700: 수집 실패",
        US_MARKET,
        "지금까지 (기준 A): 적중률 67%, Brier 0.219, 38/120 거래일 → 판단 보류",
        "보정 (기준 A): 50~60% 구간 예측 31번 → 실제 58% 오름, 60~70% 구간 예측 12번 → 실제 50% 오름 (판단 보류)",
        "최근 채점 (2026-12-08(화))",
        "• 코스피: 오름 → 기준 A 적중 (Brier 0.160)",
        "• 005930: 보합 → 기준 A 채점 제외",
        "• 000660: 확인 필요 (기준가가 조정된 날)",
        DISCLAIMER,
    ]


def test_judgement_after_120_days_and_two_predictors():
    pred = dict(PREDICTION, predictors=["기준 A", "모델"],
                targets={"코스피": {"prob_up": {"기준 A": 0.42, "모델": 0.4996}},
                         "005930": {"prob_up": {"기준 A": None, "모델": None}, "error": "학습 기준 시각(T0)에 알던 값이 없음"}})
    cum = {"기준 A": {"전체": {"days": 120, "n": 600, "hit_rate": 0.55, "brier": 0.24, "verdict": "판단 가능"}}}
    cal = {"기준 A": dict(CALIBRATION["기준 A"], days=120, verdict="판단 가능")}
    text = build_briefing("2026-12-09", pred, None, cum, cal)
    assert "• 코스피: 시가가 전날 종가보다 높을 확률 기준 A 42%(오름) · 모델 50.0%(내림)" in text  # 기준 A 는 늘 오름, 50% 근처는 소수
    assert "• 005930: 예측 없음 (학습 기준 시각(T0)에 알던 값이 없음)" in text  # 수집 실패와 구분
    cal_line = next(line for line in text.splitlines() if line.startswith("보정 (기준 A)"))
    assert cal_line.endswith("실제 50% 오름")  # 120 거래일이면 판단 보류를 붙이지 않음
    assert "보정 (모델): 채점된 날 없음 → 판단 보류" in text
    assert "기준선: 기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 시가가 전날 종가보다 높았던 날의 비율), 모델" in text
    assert "지금까지 (기준 A): 적중률 55%, Brier 0.240, 120/120 거래일 → 판단 가능" in text
    assert "지금까지 (모델): 채점된 날 없음 → 판단 보류" in text
    assert "최근 채점: 아직 없음" in text


def test_not_run_and_failed_days_say_only_that():
    assert build_briefing("2026-12-10", None) == f"*kstock 아침 브리핑* 2026-12-10(목) 예측 미실행: 예측 기록 없음\n{DISCLAIMER}"
    late = {"x": "2026-12-10", "status": "미실행", "reason": "08:50 KST 까지 시작하지 못함", "targets": {}}
    assert build_briefing("2026-12-10", late, SCORE, CUMULATIVE).splitlines() == [
        "*kstock 아침 브리핑* 2026-12-10(목) 예측 미실행: 08:50 KST 까지 시작하지 못함", DISCLAIMER]
    failed = dict(PREDICTION, targets={"코스피": {"prob_up": {"기준 A": None}, "error": "T 에 알던 값이 없음"}})
    assert build_briefing("2026-12-09", failed, SCORE, CUMULATIVE).splitlines() == [
        "*kstock 아침 브리핑* 2026-12-09(수) 예측 수집 실패: 모든 대상의 입력이 없음", DISCLAIMER]


def test_price_lines():
    pred = dict(PREDICTION, targets={
        "005930": {"prob_up": {"기준 A": 0.61}, "prev_close": 71_000,
                   "price": {"기준 A": {"gap": 0.0028, "low": -0.007, "high": 0.0127}}},
        "000660": {"prob_up": {"기준 A": 0.61}, "prev_close": None,
                   "price": {"기준 A": {"gap": 0.0012, "low": -0.008, "high": 0.011}}},
        "코스피": {"prob_up": {"기준 A": 0.61}, "prev_close": 2_500.0,
                "price": {"기준 A": {"gap": 0.001234, "low": -0.01, "high": 0.01}}}})
    score = {"x": "2026-12-08", "status": "채점", "targets": {"005930": {
        "label_status": "완료", "direction": "오름",
        "predictions": {"기준 A": {"prob_up": 0.6, "called": "오름", "hit": True, "brier": 0.16}},
        "price": {"기준 A": {"abs_err_pct": 0.4862, "in_interval": False}}}}}
    summary = {"기준 A": {"days": 38, "n": 150, "mae": 0.6234, "base_mae": 0.8011, "coverage": 0.78}}
    text = build_briefing("2026-12-09", pred, score, CUMULATIVE, CALIBRATION, price_summary=summary).splitlines()
    assert "• 005930 예측가 (기준 A): 시가 71,200원, 80% 확률로 70,500~71,900원" in text
    assert "• 000660 예측가 (기준 A): 시가 = 전날 종가 +0.12% (80% 확률로 -0.80%~+1.10%)" in text  # 전날 종가 모름
    assert "• 코스피 예측가 (기준 A): 시가 2,503.09, 80% 확률로 2,475.00~2,525.00" in text
    assert "예측가 지금까지 (기준 A): MAE 0.62% (갭 0: 0.80%), 80% 구간 적중 78%, 38/120 거래일 → 판단 보류" in text
    assert "• 005930: 오름 → 기준 A 적중 (Brier 0.160), 기준 A 예측가 오차 0.49% (구간 밖)" in text


def test_yesterday_not_run():
    text = build_briefing("2026-12-09", PREDICTION, {"x": "2026-12-08", "status": "미실행",
                                                      "reason": "예측 기록 없음(실행되지 않음)"}, CUMULATIVE)
    assert "최근 채점 (2026-12-08(화)): 미실행 (예측 기록 없음(실행되지 않음))" in text


def test_a_and_a2_side_by_side():
    pred = dict(PREDICTION, predictors=["기준 A", "기준 A2"], targets={
        "005930": {"prob_up": {"기준 A": 0.61, "기준 A2": 0.452}, "prev_close": 71_000,
                   "price": {"기준 A": {"gap": 0.0028, "low": -0.007, "high": 0.0127},
                             "기준 A2": {"gap": 0.0, "low": -0.0141, "high": 0.0127}}},
        "코스피": {"prob_up": {"기준 A": 0.61, "기준 A2": None}, "error": "학습 부족: 최근 완료일 40/60개",
                "price": {"기준 A": {"gap": 0.001, "low": -0.01, "high": 0.01}, "기준 A2": None}}})
    lines = build_briefing("2026-12-09", pred).splitlines()
    assert lines[1].startswith("기준선: 기준 A(늘 '오름'") and ", 기준 A2(최근 60개 완료일만 봄" in lines[1]
    assert "• 005930: 시가가 전날 종가보다 높을 확률 기준 A 61%(오름) · 기준 A2 45.2%(내림)" in lines  # A2 는 0.5 규칙
    assert "• 코스피: 시가가 전날 종가보다 높을 확률 기준 A 61%(오름) · 기준 A2 -" in lines
    assert "• 005930 예측가 (기준 A): 시가 71,200원, 80% 확률로 70,500~71,900원" in lines
    assert "• 005930 예측가 (기준 A2): 시가 71,000원, 80% 확률로 70,000~71,900원" in lines
    assert not any(line.startswith("• 코스피 예측가 (기준 A2)") for line in lines)  # 학습 부족이면 줄 없음
    assert "지금까지 (기준 A2): 채점된 날 없음 → 판단 보류" in lines
