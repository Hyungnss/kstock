"""1단계 비교표: 기록 DB 로 정답 라벨을 만들고 walk-forward 로 예측기를 돌려 마크다운 보고서를 파일로 쓴다.

    python scripts/eval_report.py --db records/data/kstock.sqlite --out report.md
    python scripts/eval_report.py --db k.sqlite --out r.md --now 2026-12-08T09:00+09:00 --predictors A coin

- 대상: 코스피, 코스닥, 005930, 000660, 042700. 대상마다 정답 라벨(kstock.labels, 시점 --now)을 만든다.
  라벨 → outcomes 약속(labels docstring): 오름 1, 내림 0, 보합 None, 대기·없음·확인 필요는 키를 뺀다.
- 예측기마다 매월 재학습 walk-forward(kstock.walkforward)로 확률을 내고 Brier, 적중률, 보정 표를 쓴다.
  예측기는 PREDICTORS 이름으로 고른다. fit(train, outcomes) / predict(dates) 를 갖추면 되고,
  predict_direction(dates) 가 있으면 적중률에는 그것을 쓴다. 모델·기준 D 는 PREDICTORS 에 더해 끼운다.
- 짝 비교: 첫 예측기와 나머지를 같은 날끼리 Brier 로 비교한다(kstock.evaluate.paired_comparison).
  두 번째 방법이 아직 없어, 지금은 기준 A 와 동전 던지기(늘 0.5)로 틀만 보여 준다.
- 예측가(계획서 2장): 기준 A(학습 구간 갭률 중앙값, 80% 구간 = 10%·90% 분위)를 같은 walk-forward 로 돌려
  MAE(%, 실제 시가 대비)를 기준 '갭 0'(전날 종가 그대로)과 짝 비교하고, 80% 구간 적중 비율을 본다.
  기준 'EWY 변화율'은 미국 시세 출처가 정해질 때까지 '미정'으로만 적는다.
- 기준 A2(최근 60개 완료일, kstock.walkforward.RecentUp·price.RecentGapMedian)도 같은 walk-forward 로 돌린다.
  학습 부족(완료일 60개 미만)인 달은 그 예측기만 건너뛰고 건너뛴 달 수를 적는다. 짝 비교는 첫 예측기(기본 A2)와 나머지.
  진단: 80% 구간 적중 비율을 연도별, 그리고 최근 변동성(학습 구간 마지막 RECENT_DAYS 개 갭률 절대값의 평균,
  즉 T0 까지 자료) 삼분위별로 나눠 보인다. 삼분위 경계는 채점한 날 전체에서 정한 것이라 나눠 보기 용도일 뿐이다.
- 보고서에는 가격에서 나온 값이 들어가므로 파일로만 쓴다(비공개 저장소용). 화면에는 쓴 대상 수만 낸다.
- DB 는 읽기 전용으로 연다(예전 DB 이전 같은 쓰기를 하지 않음).
"""

import argparse
import contextlib
import datetime
import sqlite3
import sys
from pathlib import Path
from statistics import quantiles

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kstock import evaluate, labels, price  # noqa: E402
from kstock.availability import KST, is_business_day  # noqa: E402
from kstock.walkforward import AlwaysUp, RecentUp, monthly_splits, train_outcomes  # noqa: E402

TARGETS = (("datagokr_index", "코스피"), ("datagokr_index", "코스닥"), ("datagokr_stock", "005930"),
           ("datagokr_stock", "000660"), ("datagokr_stock", "042700"))


class CoinFlip:
    """동전 던지기: 늘 0.5. 짝 비교의 틀을 보여 주는 자리표시 예측기. 방향은 p >= 0.5 규칙대로 '오름'이 된다."""

    name = "동전 던지기"

    def fit(self, train, outcomes):
        return self

    def predict(self, dates):
        return {d: 0.5 for d in dates}


PREDICTORS = {"A": AlwaysUp, "A2": RecentUp, "coin": CoinFlip}
PRICE_PREDICTORS = {"A": price.GapMedian, "A2": price.RecentGapMedian}  # 예측가. 짝 비교는 A2 - A
OUTCOME = {labels.UP: 1, labels.DOWN: 0, labels.FLAT: None}
RECENT_DAYS = 20  # 진단용 최근 변동성: 학습 구간 마지막 20개 갭률


def parse_args(argv):
    parser = argparse.ArgumentParser(description="1단계 비교표를 마크다운 파일로 쓴다.")
    parser.add_argument("--db", type=Path, required=True, help="기록 DB (kstock.sqlite)")
    parser.add_argument("--out", type=Path, required=True, help="보고서 파일 경로 (.md)")
    parser.add_argument("--now", type=datetime.datetime.fromisoformat, default=None,
                        help="라벨 시점 (시간대 포함 ISO, 기본: 지금 KST)")
    parser.add_argument("--predictors", nargs="+", choices=sorted(PREDICTORS), default=["A2", "A", "coin"],
                        help="예측기 이름. 첫 번째가 짝 비교의 기준")
    parser.add_argument("--min-train", type=int, default=20)
    parser.add_argument("--n-boot", type=int, default=2000)
    args = parser.parse_args(argv)
    if args.now is not None and args.now.tzinfo is None:
        parser.error("--now 에는 시간대가 있어야 합니다(예: 2026-12-08T09:00+09:00).")
    return args


def business_days(begin, end):
    day, days = begin, []
    while day <= end:
        if is_business_day(day):
            days.append(day)
        day += datetime.timedelta(days=1)
    return days


def target_labels(conn, source, code, now):
    """DB 의 첫 날짜부터 now 날짜까지 영업일 라벨. 행이 없으면 빈 목록."""
    first = conn.execute("SELECT MIN(date) FROM raw_prices WHERE source=? AND code=?", (source, code)).fetchone()[0]
    if first is None:
        return []
    return labels.make_labels(conn, source, code, business_days(datetime.date.fromisoformat(first), now.date()), now)


def to_outcomes(label_list):
    return {lb.date: OUTCOME[lb.direction] for lb in label_list if lb.status == labels.READY}


def status_counts(label_list):
    counts = {s: 0 for s in (labels.READY, labels.PENDING, labels.MISSING, labels.CHECK)}
    for lb in label_list:
        counts[lb.status] += 1
    counts["보합"] = sum(1 for lb in label_list if lb.status == labels.READY and lb.direction == labels.FLAT)
    return counts


def run_predictors(dates, outcomes, names, min_train):
    """예측기마다 매월 재학습 walk-forward 로 (이름, 확률, 방향 판단용 값, 건너뛴 달 수).

    fit 이 ValueError(학습 부족 등)를 내는 달은 그 예측기만 건너뛴다.
    """
    results = {}
    splits = monthly_splits(dates, min_train=min_train)
    for name in names:
        probs, directions, skipped = {}, {}, 0
        for split in splits:
            try:
                model = PREDICTORS[name]().fit(split.train, train_outcomes(split.train, outcomes))  # 학습 날짜 정답만
            except ValueError:
                skipped += 1
                continue
            probs.update(model.predict(split.test))
            directions.update(getattr(model, "predict_direction", model.predict)(split.test))
        results[name] = (PREDICTORS[name].name, probs, directions, skipped)
    return results


def _fmt(x):
    return "-" if x is None else f"{x:.4f}"


def gap_up_line(outcomes):
    """시가 갭 오른 날 비율(보합 제외). 기준 A(늘 오름)의 적중률은 50% 가 아니라 이 값과 견줘 읽는다."""
    up = sum(1 for v in outcomes.values() if v == 1)
    n = sum(1 for v in outcomes.values() if v is not None)
    rate = f"{up / n:.4f}" if n else "-"
    return (f"시가 갭 오른 날 비율(보합 제외): {rate} ({up}/{n}일). 기준 A 는 늘 '오름'이라 적중률이 곧 이 비율이다"
            "(예측한 날만 세므로 조금 다를 수 있음). 기준 A 의 적중률은 50% 가 아니라 이 값과 비교해야 하며, "
            "50% 를 넘는다고 실력이 있다는 뜻이 아니다.")


def target_section(code, label_list, results, n_boot):
    outcomes = to_outcomes(label_list)
    c = status_counts(label_list)
    lines = [f"## {code}", "",
             f"영업일 {len(label_list)}일: 완료 {c[labels.READY]}(보합 {c['보합']}), 확인 필요 {c[labels.CHECK]}, "
             f"없음 {c[labels.MISSING]}, 대기 {c[labels.PENDING]} → 정답 없음 "
             f"{c[labels.CHECK] + c[labels.MISSING] + c[labels.PENDING]}일", "",
             gap_up_line(outcomes), "",
             "| 예측기 | 예측일 | 채점일 | Brier | 적중률 | 학습 부족으로 건너뛴 달 |", "|---|---|---|---|---|---|"]
    for _, (name, probs, directions, skipped) in results.items():
        scored = [d for d in probs if outcomes.get(d) is not None]
        b = evaluate.brier(probs, outcomes) if scored else None
        h = evaluate.hit_rate(directions, outcomes) if scored else None
        lines.append(f"| {name} | {len(probs)} | {len(scored)} | {_fmt(b)} | {_fmt(h)} | {skipped} |")
    for _, (name, probs, _, _) in results.items():
        table = evaluate.calibration_table(probs, outcomes)
        lines += ["", f"보정 표 ({name})", "", "| 구간 | 예측 수 | 평균 확률 | 실제 오른 비율 |", "|---|---|---|---|"]
        lines += [f"| [{r['lo']:.1f}, {r['hi']:.1f}) | {r['n']} | {r['mean_prob']:.4f} | {r['actual_rate']:.4f} |"
                  for r in table] or ["| - | 0 | - | - |"]
    names = list(results)
    for other in names[1:]:
        (a_name, a_probs, _, _), (b_name, b_probs, _, _) = results[names[0]], results[other]
        lines += ["", f"짝 비교 (Brier, A = {a_name}, B = {b_name}, 차이 = A - B)", ""]
        try:
            r = evaluate.paired_comparison(a_probs, b_probs, outcomes, n_boot=n_boot)
        except ValueError as e:
            lines.append(f"비교 못 함: {e}")
            continue
        lines += ["| n | 평균 차이 | 95% 구간 | 판정 | 한쪽만 예측 | 보합 | 정답 없음 |", "|---|---|---|---|---|---|---|",
                  f"| {r['n']} | {r['mean_diff']:.4f} | [{r['ci_low']:.4f}, {r['ci_high']:.4f}] | {r['verdict']} | "
                  f"{r['excluded']} | {r['flat']} | {r['no_outcome']} |"]
    return lines


def run_price(source, code, label_list, min_train):
    """예측가 기준 A·A2 를 매월 재학습 walk-forward 로 돌려 채점한 {예측기 이름: {날짜: score_price 결과}}.

    완료 라벨인 날만. 학습 부족(ValueError)인 달은 그 예측기만 건너뛴다. recent_vol 은 진단용 최근 변동성.
    """
    gaps = price.gaps_from_labels(label_list)
    by_date = {lb.date: lb for lb in label_list}
    scored = {cls.name: {} for cls in PRICE_PREDICTORS.values()}
    for split in monthly_splits([lb.date for lb in label_list], min_train=min_train):
        train_gaps = {d: gaps[d] for d in split.train if d in gaps}  # 학습 날짜만(T0 까지 공개된 정답)
        if not train_gaps:
            continue
        recent = [abs(train_gaps[d]) for d in sorted(train_gaps)[-RECENT_DAYS:]]
        recent_vol = sum(recent) / len(recent)
        for cls in PRICE_PREDICTORS.values():
            try:
                model = cls().fit(split.train, train_gaps)
            except ValueError:
                continue
            for day, forecast in model.predict([d for d in split.test if d in gaps]).items():
                scored[cls.name][day] = dict(price.score_price(by_date[day], forecast, source, code),
                                             recent_vol=recent_vol)
    return scored


def coverage_by_year(scored):
    """[(연도, n, 적중 비율)]."""
    years = {}
    for day, s in scored.items():
        years.setdefault(day.year, []).append(s["in_interval"])
    return [(y, len(v), sum(v) / len(v)) for y, v in sorted(years.items())]


def coverage_by_volatility(scored, groups=3, reference=None):
    """최근 변동성 분위 묶음별 [(이름, 아래 경계, 위 경계, n, 적중 비율)]. 값이 groups 개보다 적으면 빈 목록.

    경계는 reference(기본: scored)의 변동성으로 정한다. 예측기끼리 같은 경계로 보려고 둔다.
    """
    vols = sorted(s["recent_vol"] for s in (reference or scored).values())
    if len(set(vols)) < groups:
        return []
    cuts = quantiles(vols, n=groups, method="inclusive")
    names = ("낮음", "중간", "높음") if groups == 3 else tuple(str(i + 1) for i in range(groups))
    rows = []
    for i in range(groups):
        lo, hi = (cuts[i - 1] if i else vols[0]), (cuts[i] if i < groups - 1 else vols[-1])
        inside = [s["in_interval"] for s in scored.values()
                  if (i == 0 or s["recent_vol"] > lo) and (i == groups - 1 or s["recent_vol"] <= hi)]
        rows.append((names[i], lo, hi, len(inside), sum(inside) / len(inside) if inside else None))
    return [r for r in rows if r[3]] if reference is None else rows


def _mae_row(label, a, b, n_boot):
    try:
        r = evaluate.paired_loss_comparison(a, b, n_boot=n_boot)
    except ValueError as e:
        return f"| {label} | 0 | - | - | - | - | 비교 못 함: {e} |"
    return (f"| {label} | {r['n']} | {r['mean_a']:.4f} | {r['mean_b']:.4f} | {r['mean_diff']:.4f} | "
            f"[{r['ci_low']:.4f}, {r['ci_high']:.4f}] | {r['verdict']} |")


def price_section(scored, n_boot):
    """scored: run_price 결과 {예측기 이름: {날짜: 채점}}."""
    lines = ["", "예측가 (기준 A: 학습 구간 갭률 중앙값, 기준 A2: 최근 60개 완료 갭률 중앙값. "
             "80% 구간 = 같은 갭률의 10%·90% 분위, 오차는 실제 시가 대비 %)", ""]
    names = [n for n in scored if scored[n]]
    if not names:
        return lines + ["채점된 날 없음"]
    errs = {n: {d: s["abs_err_pct"] for d, s in scored[n].items()} for n in names}
    base = {d: s["base_abs_err_pct"] for n in names for d, s in scored[n].items()}
    lines += ["| 비교 (A vs B) | n | A MAE(%) | B MAE(%) | 평균 차이(A - B) | 95% 구간 | 판정 |",
              "|---|---|---|---|---|---|---|"]
    lines += [_mae_row(f"{n} vs 갭 0", errs[n], base, n_boot) for n in names]
    if len(names) > 1:
        lines.append(_mae_row(f"{names[-1]} vs {names[0]}", errs[names[-1]], errs[names[0]], n_boot))
    lines += ["| EWY 변화율 | - | - | - | - | - | 미정 (미국 시세 출처 미정) |", "",
              "| 80% 구간 적중 | n | 비율 | 95% 구간 | 판정 |", "|---|---|---|---|---|"]
    for n in names:
        cov = evaluate.interval_coverage({d: s["in_interval"] for d, s in scored[n].items()}, n_boot=n_boot)
        lines.append(f"| {n} | {cov['n']} | {cov['rate']:.4f} | [{cov['ci_low']:.4f}, {cov['ci_high']:.4f}] | "
                     f"{cov['verdict']} |")
    head = " | ".join(f"{n} n | {n} 비율" for n in names)
    sep = "|---" * (1 + 2 * len(names)) + "|"
    by_year = {n: {y: (k, r) for y, k, r in coverage_by_year(scored[n])} for n in names}
    years = sorted({y for n in names for y in by_year[n]})
    lines += ["", "80% 구간 적중 진단: 연도별", "", f"| 연도 | {head} |", sep]
    lines += ["| " + " | ".join([str(y)] + [_cell(by_year[n].get(y)) for n in names]) + " |" for y in years]
    reference = scored[names[0]]  # 같은 경계로 나눔(첫 예측기의 날 전체)
    by_vol = {n: coverage_by_volatility(scored[n], reference=reference) for n in names}
    lines += ["", f"80% 구간 적중 진단: 최근 변동성(학습 구간 마지막 {RECENT_DAYS}개 갭률 절대값 평균, T0 까지 자료) "
              f"삼분위별 (경계는 {names[0]} 의 날로 정함)", "", f"| 변동성 | 범위(%) | {head} |", "|---" + sep]
    rows = by_vol[names[0]]
    if not rows:
        return lines + ["| - | - |" + " - |" * (2 * len(names))]
    for i, (label, lo, hi, _, _) in enumerate(rows):
        cells = [_cell(by_vol[n][i][3:]) for n in names]
        lines.append(f"| {label} | {lo * 100:.3f} ~ {hi * 100:.3f} | " + " | ".join(cells) + " |")
    return lines


def _cell(nr):
    """(n, 비율) → 'n | 비율'. 없으면 '0 | -'."""
    if not nr or not nr[0]:
        return "0 | -"
    return f"{nr[0]} | {nr[1]:.4f}"


def build_report(conn, now, names, min_train=20, n_boot=2000, targets=TARGETS):
    lines = ["# 1단계 비교표", "", f"- 라벨 시점: {now.isoformat()}",
             f"- 예측기: {', '.join(PREDICTORS[n].name for n in names)} (매월 재학습 walk-forward, 최소 학습 {min_train}일)",
             "- 정답: 시가가 전날 종가보다 높은지(오름)·낮은지(내림) = 시가 갭 방향(계획서 2장 1차 목표). "
             "종가끼리 비교한 오른 날 비율과 다르다",
             "- Brier 는 낮을수록 좋음. 보합·정답 없는 날은 채점에서 뺌",
             "- 동전 던지기(늘 0.5)는 짝 비교의 틀 확인용이다. 비교할 방법으로 보지 않는다", ""]
    written = 0
    for source, code in targets:
        label_list = target_labels(conn, source, code, now)
        if not label_list:
            lines += [f"## {code}", "", "자료 없음", ""]
            continue
        dates = [lb.date for lb in label_list]
        try:
            results = run_predictors(dates, to_outcomes(label_list), names, min_train)
        except ValueError as e:  # 학습 구간에 결과가 없는 등
            lines += [f"## {code}", "", f"계산 못 함: {e}", ""]
            continue
        lines += target_section(code, label_list, results, n_boot)
        try:
            lines += price_section(run_price(source, code, label_list, min_train), n_boot) + [""]
        except Exception as e:  # 예측가가 실패해도 방향 비교표와 다른 대상은 계속 쓴다
            lines += ["", f"예측가 계산 못 함: {type(e).__name__}: {e}", ""]
        written += 1
    return "\n".join(lines), written


def main(argv=None):
    args = parse_args(argv)
    now = args.now or datetime.datetime.now(KST)
    if not args.db.exists():
        print(f"DB 가 없습니다: {args.db}", file=sys.stderr)
        return 2
    with contextlib.closing(sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)) as conn:  # 읽기만
        report, written = build_report(conn, now, args.predictors, args.min_train, args.n_boot)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    print(f"보고서를 썼습니다 (대상 {written}/{len(TARGETS)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
