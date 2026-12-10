"""슬랙 아침 브리핑 문구 (계획서 6장 2단계). 문구만 만드는 순수 함수다. 파일·네트워크를 쓰지 않는다.

입력은 이미 읽어 두거나 계산해 둔 dict 들이다.
- prediction: 그날 예측 기록(scripts/predict_today.py 형식). 없으면 None(실행되지 않은 날).
- last_score: 가장 최근 채점(scripts/score_predictions.py 의 scores/ 형식). 없으면 None.
- cumulative: score_predictions.cumulative() 결과 {예측기: {대상 또는 '전체': {...}}}. 없으면 None.
- price_summary: score_predictions.price_summary() 결과 {예측기: {"days", "mae", "base_mae", "coverage"}}. 없으면 None.
- calibration: score_predictions.calibration() 결과 {예측기: {"days", "verdict", "bins"}}. 없으면 None.

브리핑 내용: 대상별 '시가가 전날 종가보다 높을 확률'(계획서 2장 1차 목표, 시가 갭 방향)과 예측기의 판단(오름·내림), 기준선 이름, 지금까지 적중률과 Brier,
보정 상태(예측이 많은 구간 두 개에서 실제로 시가가 높았던 비율), 최근 채점 결과, 밤사이 미국 시장·기준 D 는 출처가
정해질 때까지 '미국 시세 출처 미정' 한 줄, '참고 정보이며 투자 판단은 본인' 문구.
예측가(계획서 2장): 기록에 전날 종가(prev_close)가 있으면 '시가 71,200원, 80% 확률로 70,500~71,900원',
없으면(보통 T 에는 전날 종가가 아직 공개 전) '시가 = 전날 종가 +0.12% (80% 확률로 -0.80%~+1.10%)'.
120 거래일 전이면 적중률·보정 줄에 '판단 보류'를 붙인다. 미실행·수집 실패인 날은 그 사실만 쓴다.
"""

import datetime

from kstock.price import STOCK_MARKET, price_from_gap

WEEKDAYS = "월화수목금토일"
DISCLAIMER = "참고 정보이며 투자 판단은 본인이 합니다."
US_MARKET = "밤사이 미국 시장·기준 D: 미국 시세 출처 미정"
PROB_LABEL = "시가가 전날 종가보다 높을 확률"
BASELINES = {"기준 A": "기준 A(늘 '오름'으로 판단, 확률은 학습 기간에 시가가 전날 종가보다 높았던 날의 비율)",
             "기준 A2": "기준 A2(최근 60개 완료일만 봄: 확률은 그중 시가가 전날 종가보다 높았던 비율, "
                      "50% 이상이면 '오름'. 예측가는 같은 60일 갭률의 중앙값과 10%·90% 분위)"}
ALWAYS_UP = frozenset({"기준 A"})  # score_predictions.ALWAYS_UP 과 같아야 한다
FAILED = "수집 실패"
NO_INPUT = "T 에 알던 값이 없음"  # predict_today 의 수집 실패 표시
HELD = "판단 보류"
INDEX_CODES = frozenset({"코스피", "코스닥"})


def _day(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.isoformat()}({WEEKDAYS[d.weekday()]})"


def _pct(p):
    """확률을 %로. 45~55% 사이는 소수 한 자리(0.4996 이 '50%' 로 보여 판단과 어긋나지 않게)."""
    if p is None:
        return "-"
    return f"{p * 100:.1f}%" if 0.45 <= p <= 0.55 else f"{p * 100:.0f}%"


def _call(name, prob, entry):
    """예측기의 판단. 기록에 direction 이 있으면 그것, 없으면 score_predictions.called_up 과 같은 규칙."""
    if "direction" in entry:
        return entry["direction"]
    return "오름" if name in ALWAYS_UP or prob >= 0.5 else "내림"


def _not_run(x, prediction):
    if prediction is None:
        return f"{_day(x)} 예측 미실행: 예측 기록 없음"
    reason = prediction.get("reason")
    return f"{_day(x)} 예측 {prediction['status']}" + (f": {reason}" if reason else "")


def _missing(entry):
    """확률이 없는 대상의 짧은 사유. 입력이 없으면 수집 실패, 그 밖(학습 자료 부족 등)은 예측 없음."""
    error = entry.get("error")
    return FAILED if error == NO_INPUT else f"예측 없음 ({error or '이유 없음'})"


def _num(value, code):
    return f"{value:,.2f}" if code in INDEX_CODES else f"{value:,.0f}"


def _price_text(x, code, entry, forecast):
    """예측가 한 줄. 전날 종가를 알면 그날 호가 단위의 가격, 모르면 갭률(%)."""
    prev = entry.get("prev_close")
    source = "datagokr_index" if code in INDEX_CODES else "datagokr_stock"
    if prev is not None and (code in INDEX_CODES or code in STOCK_MARKET):
        day = datetime.date.fromisoformat(x)
        open_, low, high = (price_from_gap(prev, forecast[k], day, source, code) for k in ("gap", "low", "high"))
        unit = "" if code in INDEX_CODES else "원"
        return f"시가 {_num(open_, code)}{unit}, 80% 확률로 {_num(low, code)}~{_num(high, code)}{unit}"
    return (f"시가 = 전날 종가 {forecast['gap'] * 100:+.2f}% "
            f"(80% 확률로 {forecast['low'] * 100:+.2f}%~{forecast['high'] * 100:+.2f}%)")


def _price_lines(x, prediction):
    lines = []
    for code, entry in prediction.get("targets", {}).items():
        for name, forecast in (entry.get("price") or {}).items():
            if forecast is not None:
                lines.append(f"• {code} 예측가 ({name}): {_price_text(x, code, entry, forecast)}")
    return lines


def _price_summary_lines(summary, min_days):
    lines = []
    for name, s in (summary or {}).items():
        verdict = HELD if s["days"] < min_days else s.get("verdict", "판단 가능")
        lines.append(f"예측가 지금까지 ({name}): MAE {s['mae']:.2f}% (갭 0: {s['base_mae']:.2f}%), "
                     f"80% 구간 적중 {s['coverage'] * 100:.0f}%, {s['days']}/{min_days} 거래일 → {verdict}")
    return lines


def _prob_lines(prediction):
    names = prediction.get("predictors", [])
    lines = []
    for code, entry in prediction.get("targets", {}).items():
        probs = entry.get("prob_up", {})
        if all(probs.get(n) is None for n in names):
            lines.append((code, _missing(entry)))
            continue
        parts = []
        for n in names:
            p = probs.get(n)
            text = "-" if p is None else f"{_pct(p)}({_call(n, p, entry)})"
            parts.append(text if len(names) == 1 else f"{n} {text}")
        lines.append((code, f"{PROB_LABEL} " + " · ".join(parts)))
    return lines


def _score_lines(score):
    if score is None:
        return ["최근 채점: 아직 없음"]
    head = f"최근 채점 ({_day(score['x'])})"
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
        for name, s in (target.get("price") or {}).items():
            parts.append(f"{name} 예측가 오차 {s['abs_err_pct']:.2f}% (구간 {'안' if s['in_interval'] else '밖'})")
        lines.append(f"• {code}: {target['direction']} → " + (", ".join(parts) or "예측 없음"))
    return lines


def _cumulative_lines(cumulative, names, min_days):
    lines = []
    for name in names:
        total = (cumulative or {}).get(name, {}).get("전체")
        if total is None:
            lines.append(f"지금까지 ({name}): 채점된 날 없음 → {HELD}")
            continue
        verdict = HELD if total["days"] < min_days else total.get("verdict", "판단 가능")
        lines.append(f"지금까지 ({name}): 적중률 {total['hit_rate'] * 100:.0f}%, Brier {total['brier']:.3f}, "
                     f"{total['days']}/{min_days} 거래일 → {verdict}")
    return lines


def _calibration_lines(calibration, names, min_days, top=2):
    """예측이 가장 많은 구간 top 개: '50~60% 구간 예측 31번 → 실제 58% 오름'."""
    lines = []
    for name in names:
        cal = (calibration or {}).get(name)
        if not cal or not cal.get("bins"):
            lines.append(f"보정 ({name}): 채점된 날 없음 → {HELD}")
            continue
        parts = [f"{b['lo'] * 100:.0f}~{b['hi'] * 100:.0f}% 구간 예측 {b['n']}번 → 실제 {b['actual_rate'] * 100:.0f}% 오름"
                 for b in cal["bins"][:top]]
        tail = f" ({HELD})" if cal["days"] < min_days else ""
        lines.append(f"보정 ({name}): " + ", ".join(parts) + tail)
    return lines


def build_briefing(x, prediction, last_score=None, cumulative=None, calibration=None, min_days=120,
                   price_summary=None):
    """x(예측일 ISO 날짜)의 아침 브리핑 글. 미실행·수집 실패인 날은 그 사실과 안내 문구만."""
    if prediction is None or prediction.get("status") != "예측":
        return "\n".join([f"*kstock 아침 브리핑* {_not_run(x, prediction)}", DISCLAIMER])
    prob_lines = _prob_lines(prediction)
    if all(text == FAILED for _, text in prob_lines):
        return "\n".join([f"*kstock 아침 브리핑* {_day(x)} 예측 {FAILED}: 모든 대상의 입력이 없음", DISCLAIMER])
    names = prediction.get("predictors", [])
    lines = [f"*kstock 아침 브리핑* {_day(x)}",
             "기준선: " + ", ".join(BASELINES.get(n, n) for n in names),
             *(f"• {code}: {text}" for code, text in prob_lines),
             *_price_lines(x, prediction),
             US_MARKET,
             *_cumulative_lines(cumulative, names, min_days),
             *_calibration_lines(calibration, names, min_days),
             *_price_summary_lines(price_summary, min_days),
             *_score_lines(last_score),
             DISCLAIMER]
    return "\n".join(lines)
