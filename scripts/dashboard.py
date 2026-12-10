"""기록 저장소의 README.md 를 매일 보는 '대시보드'로 쓴다. 비공개 저장소에서 GitHub 로그인 뒤에만 보인다.

    python scripts/dashboard.py --records records [--now 2026-12-10T14:30+09:00]

- 파일만 읽고 쓴다(네트워크 없음). 읽는 것: predictions/, scores/, reports/. 쓰는 것: <records>/README.md 하나.
  README 는 대시보드라 매번 새로 쓴다(예측·채점 기록과 달리 덮어씀).
- 내용
  1. 오늘 예측: 예측일 X(now 의 KST 날짜)와 상태(예측·미실행·휴장·기록 없음). 대상별 예측기(기준 A·A2)의
     '시가가 전날 종가보다 높을 확률', 예상 갭 %, 마지막 예측기(A2)의 80% 구간. 기록에 전날 종가(prev_close)가
     있으면 그날 호가 단위로 반올림한 원 단위 가격도 함께 쓴다(kstock.price.price_from_gap).
  2. 최근 20 거래일 채점: 날짜, 대상, 예측 확률, 실제 방향, 예측가 오차(%), 80% 구간 적중.
  3. 누적 성적: 적중률, Brier(score_predictions.cumulative), 예측가 MAE·80% 구간 적중(price_summary).
     채점한 거래일이 120일 전이면 '판단 보류'.
  4. 최신 비교표(reports/eval-*.md)·브리핑(reports/briefings/briefing-*.md) 링크.
  5. '참고 정보이며 투자 판단은 본인이 합니다.'
- 화면에는 쓴 파일 경로만 낸다(값은 README 에만).
"""

import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import score_predictions  # noqa: E402
from kstock.availability import KST, is_business_day  # noqa: E402
from kstock.briefing import DISCLAIMER, INDEX_CODES, PROB_LABEL  # noqa: E402
from kstock.price import STOCK_MARKET, price_from_gap  # noqa: E402

RECENT_DAYS = 20
WEEKDAYS = "월화수목금토일"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="기록 저장소 README.md 대시보드를 쓴다.")
    parser.add_argument("--records", type=Path, required=True, help="predictions/·scores/·reports/ 가 있는 폴더")
    parser.add_argument("--now", type=datetime.datetime.fromisoformat, default=None, help="시간대 포함 ISO (기본: 지금)")
    parser.add_argument("--min-days", type=int, default=score_predictions.MIN_DAYS)
    args = parser.parse_args(argv)
    if args.now is not None and args.now.tzinfo is None:
        parser.error("--now 에는 시간대가 있어야 합니다(예: 2026-12-10T14:30+09:00).")
    return args


def _load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _day(d):
    return f"{d.isoformat()}({WEEKDAYS[d.weekday()]})"


def _pct(p):
    return "-" if p is None else f"{p * 100:.1f}%"


def _gap(g):
    return f"{g * 100:+.2f}%"


def _price(x, code, prev, gap):
    """전날 종가를 알면 그날 호가 단위 가격(지수는 소수 둘째 자리), 모르면 None."""
    if prev is None or not (code in INDEX_CODES or code in STOCK_MARKET):
        return None
    source = "datagokr_index" if code in INDEX_CODES else "datagokr_stock"
    value = price_from_gap(prev, gap, x, source, code)
    return f"{value:,.2f}" if code in INDEX_CODES else f"{value:,.0f}원"


def _forecast_cell(x, code, entry, forecast):
    if not forecast:
        return "-"
    won = _price(x, code, entry.get("prev_close"), forecast["gap"])
    return f"{won} ({_gap(forecast['gap'])})" if won else _gap(forecast["gap"])


def _interval_cell(x, code, entry, forecast):
    if not forecast:
        return "-"
    prev = entry.get("prev_close")
    low, high = _price(x, code, prev, forecast["low"]), _price(x, code, prev, forecast["high"])
    gaps = f"{_gap(forecast['low'])} ~ {_gap(forecast['high'])}"
    return f"{low} ~ {high} ({gaps})" if low else gaps


def today_section(records_dir, x):
    lines = [f"## 오늘 예측 {_day(x)}", ""]
    if not is_business_day(x):
        return lines + ["KRX 휴장일이라 예측하지 않습니다."]
    record = _load(records_dir / "predictions" / f"{x.year:04d}" / f"{x.isoformat()}.json")
    if record is None:
        return lines + ["예측 기록 없음 (미실행 또는 아직 실행 전)"]
    if record.get("status") != "예측":
        return lines + [f"{record.get('status')}: {record.get('reason', '')}".rstrip(": ")]
    names = record.get("predictors", [])
    last = names[-1] if names else None
    lines += [f"상태: 예측 (T {record.get('t', '-')}, 학습 기준 {record.get('train_cutoff', '-')})", "",
              f"| 대상 | {' | '.join(f'{n} {PROB_LABEL}' for n in names)} | "
              f"{' | '.join(f'{n} 예상 시가(갭)' for n in names)} | {last} 80% 구간 |",
              "|---" * (2 + 2 * len(names)) + "|"]
    for code, entry in record.get("targets", {}).items():
        probs = entry.get("prob_up", {})
        prices = entry.get("price") or {}
        cells = [_pct(probs.get(n)) for n in names] + [_forecast_cell(x, code, entry, prices.get(n)) for n in names]
        cells.append(_interval_cell(x, code, entry, prices.get(last)))
        lines.append(f"| {code} | " + " | ".join(cells) + " |")
    lines += ["", "전날 종가가 기록에 없으면(보통 T 에는 공개 전) 가격 대신 갭 % 만 씁니다."]
    return lines


def _joined(values):
    return " / ".join(values) if values else "-"


def recent_section(records_dir, days=RECENT_DAYS):
    paths = sorted((records_dir / "scores").glob("*/*.json"), key=lambda p: p.stem)[-days:]
    lines = [f"## 최근 {days} 거래일 채점", ""]
    if not paths:
        return lines + ["채점된 날이 아직 없습니다."]
    lines += ["| 날짜 | 대상 | 예측 확률 | 실제 방향 | 예측가 오차 | 80% 구간 |", "|---|---|---|---|---|---|"]
    for path in reversed(paths):
        score = _load(path)
        x = datetime.date.fromisoformat(score["x"])
        if score.get("status") != "채점":
            lines.append(f"| {_day(x)} | - | - | {score.get('status')} | - | - |")
            continue
        for code, t in score.get("targets", {}).items():
            preds, prices = t.get("predictions", {}), t.get("price") or {}
            probs = _joined([f"{n} {_pct(p.get('prob_up'))}" for n, p in preds.items()])
            actual = t.get("direction") or t.get("label_status") or "-"
            errs = _joined([f"{n} {s['abs_err_pct']:.2f}%" for n, s in prices.items()])
            inside = _joined([f"{n} {'안' if s['in_interval'] else '밖'}" for n, s in prices.items()])
            lines.append(f"| {_day(x)} | {code} | {probs} | {actual} | {errs} | {inside} |")
    return lines


def cumulative_section(records_dir, min_days):
    cum = score_predictions.cumulative(records_dir, min_days)
    prices = score_predictions.price_summary(records_dir, min_days)
    lines = ["## 누적 성적", ""]
    names = sorted(set(cum) | set(prices))
    if not names:
        return lines + ["채점된 날이 아직 없습니다."]
    lines += ["| 예측기 | 채점 거래일 | 적중률 | Brier | 예측가 MAE (갭 0) | 80% 구간 적중 | 판단 |",
              "|---|---|---|---|---|---|---|"]
    for n in names:
        total, p = cum.get(n, {}).get("전체"), prices.get(n)
        days = max(total["days"] if total else 0, p["days"] if p else 0)
        hit = f"{total['hit_rate'] * 100:.1f}%" if total else "-"
        brier = f"{total['brier']:.3f}" if total else "-"
        mae = f"{p['mae']:.2f}% ({p['base_mae']:.2f}%)" if p else "-"
        cov = f"{p['coverage'] * 100:.1f}%" if p else "-"
        verdict = score_predictions.HELD if days < min_days else score_predictions.OK
        lines.append(f"| {n} | {days}/{min_days} | {hit} | {brier} | {mae} | {cov} | {verdict} |")
    return lines


def links_section(records_dir):
    evals = sorted((records_dir / "reports").glob("eval-*.md"))
    briefs = sorted((records_dir / "reports" / "briefings").glob("briefing-*.md"))
    lines = ["## 파일", ""]
    for label, found in (("최신 비교표", evals), ("최신 브리핑", briefs)):
        rel = found[-1].relative_to(records_dir).as_posix() if found else None
        lines.append(f"- {label}: [{rel}]({rel})" if rel else f"- {label}: 없음")
    return lines


def build_dashboard(records_dir, now, min_days=score_predictions.MIN_DAYS):
    now = now.astimezone(KST)
    # 시각 대신 날짜만 쓴다: 같은 날 다시 돌려도 내용이 같으면 README 가 바뀌지 않아 빈 커밋이 생기지 않는다
    lines = ["# kstock 대시보드", "", f"기준일: {_day(now.date())}", "",
             *today_section(records_dir, now.date()), "",
             *recent_section(records_dir), "",
             *cumulative_section(records_dir, min_days), "",
             *links_section(records_dir), "",
             DISCLAIMER, ""]
    return "\n".join(lines)


def main(argv=None):
    args = parse_args(argv)
    now = args.now or datetime.datetime.now(KST)
    path = args.records / "README.md"
    path.write_text(build_dashboard(args.records, now, args.min_days), encoding="utf-8", newline="\n")
    print(f"대시보드를 썼습니다: {path.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
