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


def test_full_briefing():
    text = build_briefing("2026-12-09", PREDICTION, SCORE, CUMULATIVE)
    assert text.splitlines() == [
        "*kstock 아침 브리핑* 2026-12-09(수)",
        "기준선: 기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 오른 날의 비율)",
        "• 코스피: 오를 확률 53%",
        "• 005930: 오를 확률 61%",
        "• 042700: 수집 실패",
        US_MARKET,
        "지금까지 (기준 A): 적중률 67%, Brier 0.219, 38/120 거래일 → 판단 보류",
        "어제 채점 (2026-12-08(화))",
        "• 코스피: 오름 → 기준 A 적중 (Brier 0.160)",
        "• 005930: 보합 → 기준 A 채점 제외",
        "• 000660: 확인 필요 (기준가가 조정된 날)",
        DISCLAIMER,
    ]


def test_judgement_after_120_days_and_two_predictors():
    pred = dict(PREDICTION, predictors=["기준 A", "모델"],
                targets={"코스피": {"prob_up": {"기준 A": 0.5, "모델": 0.42}}})
    cum = {"기준 A": {"전체": {"days": 120, "n": 600, "hit_rate": 0.55, "brier": 0.24, "verdict": "판단 가능"}}}
    text = build_briefing("2026-12-09", pred, None, cum)
    assert "• 코스피: 오를 확률 기준 A 50% · 모델 42%" in text
    assert "기준선: 기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 오른 날의 비율), 모델" in text
    assert "지금까지 (기준 A): 적중률 55%, Brier 0.240, 120/120 거래일 → 판단 가능" in text
    assert "지금까지 (모델): 채점된 날 없음 → 판단 보류" in text
    assert "어제 채점: 아직 없음" in text


def test_not_run_and_failed_days_say_only_that():
    assert build_briefing("2026-12-10", None) == f"*kstock 아침 브리핑* 2026-12-10(목) 예측 미실행: 예측 기록 없음\n{DISCLAIMER}"
    late = {"x": "2026-12-10", "status": "미실행", "reason": "08:50 KST 까지 시작하지 못함", "targets": {}}
    assert build_briefing("2026-12-10", late, SCORE, CUMULATIVE).splitlines() == [
        "*kstock 아침 브리핑* 2026-12-10(목) 예측 미실행: 08:50 KST 까지 시작하지 못함", DISCLAIMER]
    failed = dict(PREDICTION, targets={"코스피": {"prob_up": {"기준 A": None}, "error": "T 에 알던 값이 없음"}})
    assert build_briefing("2026-12-09", failed, SCORE, CUMULATIVE).splitlines() == [
        "*kstock 아침 브리핑* 2026-12-09(수) 예측 수집 실패: 모든 대상의 입력이 없음", DISCLAIMER]


def test_yesterday_not_run():
    text = build_briefing("2026-12-09", PREDICTION, {"x": "2026-12-08", "status": "미실행",
                                                      "reason": "예측 기록 없음(실행되지 않음)"}, CUMULATIVE)
    assert "어제 채점 (2026-12-08(화)): 미실행 (예측 기록 없음(실행되지 않음))" in text
