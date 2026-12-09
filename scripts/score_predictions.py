"""2단계 채점: predictions/ 의 예측 기록마다 정답 라벨이 나오면 scores/YYYY/X.json 새 파일로 채점 결과를 남긴다.

    python scripts/score_predictions.py --db records/data/kstock.sqlite --records records [--now ISO] [--start X]

- 예측 기록(predictions/YYYY/X.json, predict_today.py 형식)은 읽기만 한다. 절대 고치지 않는다.
- 채점 파일이 이미 있으면 건너뛴다(덮어쓰지 않음). 새 파일은 open(..., "x") 로만 만든다.
- 정답 라벨(kstock.labels, 시점 --now):
  - 한 대상이라도 '대기'면 그 날은 쓰지 않고 다음 실행에서 다시 본다.
  - '완료'면 대상·예측기별로 방향, 확률, 적중 여부, Brier 를 쓴다. 보합인 날은 적중·Brier 를 비운다(채점에서 뺌).
  - '확인 필요'·'없음'이면 그 이유를 적는다. 예측이 없던 대상(error)도 이유를 적는다.
  - 예측 기록이 '미실행'이면 채점 없이 '미실행'으로 남긴다.
  - 예측 기록이 아예 없는 거래일(PC 가 꺼져 실행되지 않은 날 등)도 '미실행' 채점 파일로 채운다(계획서 6장 2단계).
    범위는 --start(기본: 가장 이른 예측 기록의 X)부터 **어제(now 의 KST 날짜 전날)까지**다. 오늘은 채우지 않는다.
    예측 기록은 X 의 09:00 KST 전에 남긴다(계획서 4-6. 08:50 까지 시작하지 못하면 predict_today 가 '미실행'을
    쓴다). 그래서 어제까지 기록이 없으면 실행되지 않은 날이다. 예측 기록은 만들지 않는다.
- 방향 판단: 기록에 direction 이 있으면 그것, 없으면 예측기별 규칙(기준 A 는 늘 '오름', 계획서 5-1),
  그 밖에는 확률 0.5 이상을 '오름'으로 본다(kstock.evaluate 와 같음).
- 예측가: 기록에 price(갭률, 80% 아래·위)가 있고 라벨이 '완료'면(보합 포함) 그날 호가 단위로 가격을 만들어
  실제 시가 대비 오차(%), 기준 '갭 0' 오차, 구간 적중을 price 에 쓴다(kstock.price.score_price).
- price_summary(): 예측가 누적 MAE(갭 0 과 함께)·80% 구간 적중 비율(브리핑용). 120 거래일 전이면 '판단 보류'.
- cumulative(): 지금까지의 누적 적중률·Brier (브리핑용). 채점한 거래일이 120일 전이면 '판단 보류'.
- calibration(): 예측기별 보정 표(kstock.evaluate.calibration_table, 채점 파일의 prob_up·direction). 브리핑용.
- 채점 파일에는 정답 값에서 나온 방향이 들어가므로 화면에는 개수만 낸다.
"""

import argparse
import contextlib
import datetime
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kstock import evaluate, labels, price  # noqa: E402
from kstock.availability import KST, is_business_day  # noqa: E402

SOURCES = {"코스피": "datagokr_index", "코스닥": "datagokr_index", "005930": "datagokr_stock",
           "000660": "datagokr_stock", "042700": "datagokr_stock"}
OUTCOME = {labels.UP: 1, labels.DOWN: 0, labels.FLAT: None}
ALWAYS_UP = frozenset({"기준 A"})  # 확률과 상관없이 늘 '오름'으로 판단하는 예측기
MIN_DAYS = 120  # 실전 기록 판단 최소 거래일
REASONS = {labels.CHECK: "기준가가 조정된 날(액면분할·권리락 등)이라 방향을 확인해야 함",
           labels.MISSING: "정답 값이 없음(거래정지, 전날 값 없음 등)"}
HELD, OK = "판단 보류", "판단 가능"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="예측 기록을 채점해 scores/ 에 새 파일로 남긴다.")
    parser.add_argument("--db", type=Path, required=True, help="기록 DB (kstock.sqlite)")
    parser.add_argument("--records", type=Path, required=True, help="predictions/ 와 scores/ 가 있는 폴더")
    parser.add_argument("--now", type=datetime.datetime.fromisoformat, default=None,
                        help="라벨 시점 (시간대 포함 ISO, 기본: 지금 KST)")
    parser.add_argument("--start", type=datetime.date.fromisoformat, default=None,
                        help="'미실행' 채우기 시작일 YYYY-MM-DD (기본: 가장 이른 예측 기록의 X)")
    args = parser.parse_args(argv)
    if args.now is not None and args.now.tzinfo is None:
        parser.error("--now 에는 시간대가 있어야 합니다(예: 2026-12-10T14:00+09:00).")
    return args


def called_up(name, prob, entry):
    """예측기가 '오름'으로 판단했는지."""
    if "direction" in entry:
        return entry["direction"] == labels.UP
    return True if name in ALWAYS_UP else prob >= 0.5


def score_target(conn, code, x, entry, now):
    """한 대상의 채점. 정답이 '대기'면 None (다음에 다시 봄)."""
    source = SOURCES.get(code)
    if source is None:
        return {"label_status": None, "reason": "모르는 대상"}
    label = labels.make_label(conn, source, code, x, now)
    if label is None:
        return {"label_status": None, "reason": "휴장일"}
    if label.status == labels.PENDING:
        return None
    if label.status != labels.READY:
        return {"label_status": label.status, "reason": REASONS[label.status]}
    out = {"label_status": label.status, "direction": label.direction, "predictions": {}}
    forecasts = {n: f for n, f in (entry.get("price") or {}).items() if f is not None}
    if forecasts:
        out["price"] = {n: price.score_price(label, (f["gap"], f["low"], f["high"]), source, code)
                        for n, f in forecasts.items()}
    outcome = OUTCOME[label.direction]
    for name, prob in entry.get("prob_up", {}).items():
        if prob is None:
            out["predictions"][name] = {"prob_up": None, "reason": entry.get("error", "예측 없음")}
            continue
        up = called_up(name, prob, entry)
        out["predictions"][name] = {
            "prob_up": prob, "called": labels.UP if up else labels.DOWN,
            "hit": None if outcome is None else up == bool(outcome),  # 보합은 채점에서 뺌
            "brier": None if outcome is None else (prob - outcome) ** 2}
    if not out["predictions"]:
        out["reason"] = entry.get("error", "예측 없음")
    return out


def score_record(conn, record, now):
    """예측 기록 하나의 채점 결과. 어느 대상이든 '대기'면 None."""
    x = datetime.date.fromisoformat(record["x"])
    result = {"x": record["x"], "scored_at": now.astimezone(KST).isoformat(), "status": record["status"],
              "predictors": record.get("predictors", []), "targets": {}}
    if record["status"] != "예측":
        result["reason"] = record.get("reason", "예측 없음")
        return result
    result["status"] = "채점"
    for code, entry in record["targets"].items():
        scored = score_target(conn, code, x, entry, now)
        if scored is None:
            return None
        result["targets"][code] = scored
    return result


def write_once(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def missing_days(records_dir, now, start=None):
    """예측 기록이 없는 거래일. start(기본: 가장 이른 기록의 X)부터 어제(now 의 KST 날짜 전날)까지."""
    have = {p.stem for p in (records_dir / "predictions").glob("*/*.json")}
    if start is None:
        if not have:
            return []
        start = datetime.date.fromisoformat(min(have))
    day, days, today = start, [], now.astimezone(KST).date()
    while day < today:
        if is_business_day(day) and day.isoformat() not in have:
            days.append(day)
        day += datetime.timedelta(days=1)
    return days


def score_all(conn, records_dir, now, start=None):
    """채점하지 않은 예측 기록을 채점하고, 기록이 없는 거래일은 '미실행'으로 채운다.

    돌려주는 값: {"written", "pending", "skipped", "not_run"} 개수.
    """
    counts = {"written": 0, "pending": 0, "skipped": 0, "not_run": 0}
    for day in missing_days(records_dir, now, start):
        out = records_dir / "scores" / f"{day.year:04d}" / f"{day.isoformat()}.json"
        if out.exists():
            continue
        try:
            write_once(out, {"x": day.isoformat(), "scored_at": now.astimezone(KST).isoformat(), "status": "미실행",
                             "reason": "예측 기록 없음(실행되지 않음)", "predictors": [], "targets": {},
                             "prediction_file": None})
            counts["not_run"] += 1
        except FileExistsError:
            pass
    for pred in sorted((records_dir / "predictions").glob("*/*.json")):
        out = records_dir / "scores" / pred.parent.name / pred.name
        if out.exists():
            counts["skipped"] += 1
            continue
        result = score_record(conn, json.loads(pred.read_text(encoding="utf-8")), now)
        if result is None:
            counts["pending"] += 1
            continue
        result["prediction_file"] = pred.relative_to(records_dir).as_posix()
        try:
            write_once(out, result)
        except FileExistsError:
            counts["skipped"] += 1
            continue
        counts["written"] += 1
    return counts


def cumulative(records_dir, min_days=MIN_DAYS):
    """누적 적중률·Brier. 돌려주는 값: {예측기: {대상 또는 '전체': {...}}}.

    days 는 그 예측기·대상이 채점된(보합 뺌) 거래일 수. 전체는 대상들을 한데 모은 값이고, 거래일은 서로 다른 X 의 수.
    days 가 min_days 보다 적으면 verdict 는 '판단 보류'.
    """
    pooled = {}
    for path in sorted((records_dir / "scores").glob("*/*.json")):
        score = json.loads(path.read_text(encoding="utf-8"))
        for code, target in score.get("targets", {}).items():
            for name, p in target.get("predictions", {}).items():
                if p.get("hit") is None:
                    continue
                for key in (code, "전체"):
                    acc = pooled.setdefault(name, {}).setdefault(key, {"days": set(), "hits": 0, "n": 0, "brier": 0.0})
                    acc["days"].add(score["x"])
                    acc["n"] += 1
                    acc["hits"] += p["hit"]
                    acc["brier"] += p["brier"]
    return {name: {key: {"days": len(a["days"]), "n": a["n"], "hit_rate": a["hits"] / a["n"], "brier": a["brier"] / a["n"],
                         "verdict": HELD if len(a["days"]) < min_days else OK}
                   for key, a in by_key.items()}
            for name, by_key in pooled.items()}


def price_summary(records_dir, min_days=MIN_DAYS):
    """예측가 누적. 돌려주는 값: {예측기: {"days", "n", "mae", "base_mae", "coverage", "verdict"}} (모든 대상 합침)."""
    pooled = {}
    for path in sorted((records_dir / "scores").glob("*/*.json")):
        score = json.loads(path.read_text(encoding="utf-8"))
        for target in score.get("targets", {}).values():
            for name, s in (target.get("price") or {}).items():
                acc = pooled.setdefault(name, {"days": set(), "err": [], "base": [], "inside": []})
                acc["days"].add(score["x"])
                acc["err"].append(s["abs_err_pct"])
                acc["base"].append(s["base_abs_err_pct"])
                acc["inside"].append(s["in_interval"])
    return {name: {"days": len(a["days"]), "n": len(a["err"]), "mae": sum(a["err"]) / len(a["err"]),
                   "base_mae": sum(a["base"]) / len(a["base"]), "coverage": sum(a["inside"]) / len(a["inside"]),
                   "verdict": HELD if len(a["days"]) < min_days else OK}
            for name, a in pooled.items()}


def calibration(records_dir, min_days=MIN_DAYS, bins=10):
    """예측기별 보정 표. 돌려주는 값: {예측기: {"days", "verdict", "bins"}}.

    bins 는 calibration_table 의 구간(lo, hi, n, mean_prob, actual_rate)을 예측 수가 많은 순으로 놓은 목록.
    채점에서 뺀 날(보합, 확인 필요·없음, 예측 없음)은 넣지 않는다. 모든 대상을 한데 모은다.
    """
    probs, outcomes = {}, {}
    for path in sorted((records_dir / "scores").glob("*/*.json")):
        score = json.loads(path.read_text(encoding="utf-8"))
        for code, target in score.get("targets", {}).items():
            outcome = OUTCOME.get(target.get("direction"))
            if outcome is None:
                continue
            for name, p in target.get("predictions", {}).items():
                if p.get("prob_up") is None or p.get("hit") is None:
                    continue
                key = (score["x"], code)
                probs.setdefault(name, {})[key] = p["prob_up"]
                outcomes.setdefault(name, {})[key] = outcome
    result = {}
    for name, by_key in probs.items():
        days = len({x for x, _ in by_key})
        table = evaluate.calibration_table(by_key, outcomes[name], bins=bins)
        result[name] = {"days": days, "verdict": HELD if days < min_days else OK,
                        "bins": sorted(table, key=lambda r: (-r["n"], r["lo"]))}
    return result


def main(argv=None):
    args = parse_args(argv)
    now = args.now or datetime.datetime.now(KST)
    if not args.db.exists():
        print(f"DB 가 없습니다: {args.db}", file=sys.stderr)
        return 2
    with contextlib.closing(sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)) as conn:  # 읽기만
        counts = score_all(conn, args.records, now, args.start)
    print(f"채점 {counts['written']}, 대기 {counts['pending']}, 이미 있음 {counts['skipped']}, "
          f"기록 없어 미실행 {counts['not_run']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
