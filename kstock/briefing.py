"""슬랙 아침 브리핑 문구 (계획서 6장 2단계). 문구만 만드는 순수 함수다. 파일·네트워크를 쓰지 않는다.

입력은 이미 읽어 둔 dict 들이다.
- prediction: 그날 예측 기록(scripts/predict_today.py 형식). 없으면 None(실행되지 않은 날).
- last_score: 가장 최근 채점(scripts/score_predictions.py 의 scores/ 형식). 없으면 None.
- cumulative: score_predictions.cumulative() 결과 {예측기: {대상 또는 '전체': {...}}}. 없으면 None.

브리핑 내용: 대상별 '오를 확률', 기준선 이름, 지금까지 적중률과 Brier(120 거래일 전이면 '판단 보류'),
어제 채점 결과, 밤사이 미국 시장·기준 D 는 출처가 정해질 때까지 '미국 시세 출처 미정' 한 줄,
'참고 정보이며 투자 판단은 본인' 문구. 미실행·수집 실패인 날은 그 사실만 쓴다.
"""

import datetime

WEEKDAYS = "월화수목금토일"
DISCLAIMER = "참고 정보이며 투자 판단은 본인이 합니다."
US_MARKET = "밤사이 미국 시장·기준 D: 미국 시세 출처 미정"
BASELINES = {"기준 A": "기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 오른 날의 비율)"}
FAILED = "수집 실패"


def _day(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.isoformat()}({WEEKDAYS[d.weekday()]})"


def _pct(p):
    return "-" if p is None else f"{p * 100:.0f}%"


def _not_run(x, prediction):
    if prediction is None:
        return f"{_day(x)} 예측 미실행: 예측 기록 없음"
    reason = prediction.get("reason")
    return f"{_day(x)} 예측 {prediction['status']}" + (f": {reason}" if reason else "")


def _prob_lines(prediction):
    names = prediction.get("predictors", [])
    lines = []
    for code, entry in prediction.get("targets", {}).items():
        probs = entry.get("prob_up", {})
        if all(probs.get(n) is None for n in names):
            lines.append(f"• {code}: {FAILED}")  # 그 사실만
            continue
        lines.append(f"• {code}: 오를 확률 " + " · ".join(
            _pct(probs.get(n)) if len(names) == 1 else f"{n} {_pct(probs.get(n))}" for n in names))
    return lines


def _score_lines(score):
    if score is None:
        return ["어제 채점: 아직 없음"]
    head = f"어제 채점 ({_day(score['x'])})"
    if score.get("status") != "채점":
        return [f"{head}: {score.get('status')}" + (f" ({score['reason']})" if score.get("reason") else "")]
    lines = [head]
    for code, target in score.get("targets", {}).items():
        if target.get("label_status") != "완료":
            lines.append(f"• {code}: {target.get('label_status') or '채점 못 함'} ({target.get('reason', '')})")
            continue
        parts = []
        for name, p in target.get("predictions", {}).items():
            if p.get("prob_up") is None:
                parts.append(f"{name} 예측 없음")
            elif p.get("hit") is None:
                parts.append(f"{name} 채점 제외")
            else:
                parts.append(f"{name} {'적중' if p['hit'] else '빗나감'} (Brier {p['brier']:.3f})")
        lines.append(f"• {code}: {target['direction']} → " + (", ".join(parts) or "예측 없음"))
    return lines


def _cumulative_lines(cumulative, names, min_days):
    lines = []
    for name in names:
        total = (cumulative or {}).get(name, {}).get("전체")
        if total is None:
            lines.append(f"지금까지 ({name}): 채점된 날 없음 → 판단 보류")
            continue
        verdict = "판단 보류" if total["days"] < min_days else total.get("verdict", "판단 가능")
        lines.append(f"지금까지 ({name}): 적중률 {_pct(total['hit_rate'])}, Brier {total['brier']:.3f}, "
                     f"{total['days']}/{min_days} 거래일 → {verdict}")
    return lines


def build_briefing(x, prediction, last_score=None, cumulative=None, min_days=120):
    """x(예측일 ISO 날짜)의 아침 브리핑 글. 미실행·수집 실패인 날은 그 사실과 안내 문구만."""
    if prediction is None or prediction.get("status") != "예측":
        return "\n".join([f"*kstock 아침 브리핑* {_not_run(x, prediction)}", DISCLAIMER])
    prob_lines = _prob_lines(prediction)
    if all(line.endswith(FAILED) for line in prob_lines):
        return "\n".join([f"*kstock 아침 브리핑* {_day(x)} 예측 {FAILED}: 모든 대상의 입력이 없음", DISCLAIMER])
    names = prediction.get("predictors", [])
    lines = [f"*kstock 아침 브리핑* {_day(x)}",
             "기준선: " + ", ".join(BASELINES.get(n, n) for n in names),
             *prob_lines,
             US_MARKET,
             *_cumulative_lines(cumulative, names, min_days),
             *_score_lines(last_score),
             DISCLAIMER]
    return "\n".join(lines)
