"""2단계 매일 아침 예측 기록: 예측일 X 의 T(07:40 KST)에 알 수 있던 값만으로 '오를 확률'을 기록한다.

    python scripts/predict_today.py --db records/data/kstock.sqlite --out-dir records
    python scripts/predict_today.py --db k.sqlite --out-dir out --date 2026-12-09 --now 2026-12-09T07:45+09:00

- X 가 KRX 휴장일이면 아무것도 하지 않는다(파일도 만들지 않음, 종료 코드 0).
- now 가 T 보다 이르면 실패한다(종료 코드 2). 예측은 T 시점의 것이다.
- now 가 X 08:50 KST 를 넘으면 예측하지 않고 '미실행'으로 기록한다(계획서: 08:50 까지 시작하지 못한 날).
- 입력: raw_prices 에서 usable_at(T)(available_at <= T)를 통과하고, 받은 시각(fetched_at)도 T 이전인 행만 쓴다.
  나중에 받은 값(과거 자료 받기 등)은 공개 시각이 T 전이어도 T 에는 손에 없었으므로 뺀다.
  revisions(나중에 고쳐진 값)는 쓰지 않는다. 라벨도 now=T 로 만들어 같은 규칙을 한 번 더 건다.
- 학습은 매월 재학습이다(계획서 5-2, 과거 검증 walk_forward 와 같음). X 가 속한 달의 첫 거래일 T0(07:40)를
  train_cutoff 로 두고, T 에 손에 있던 행 가운데 available_at <= T0 인 것만으로 라벨을 now=T0 으로 만들어 fit 한다.
  그러면 지난달 마지막 거래일의 정답(T0 날 13:00 공개)은 빠져 과거 검증의 embargo=1 과 같아진다.
  같은 달 안에서는 날마다 같은 학습이 되므로, 달이 바뀌는 날만 다시 학습하는 것과 결과가 같다.
- 예측가(계획서 2장): 같은 학습(T0 까지의 완료 라벨 갭률)으로 PRICE_PREDICTORS 의 (갭률, 80% 아래, 위)를
  price 에 남긴다. 전날 종가는 보통 T 에 아직 없으므로(다음 날 13:00 공개) 가격은 채점 때 만든다.
  T 에 전날 종가가 손에 있으면 prev_close 에 남긴다(브리핑이 원 단위로 쓴다). 없으면 None.
  T 에 손에 있던 마지막 종가는 last_close {"date", "close"} 로 남긴다(슬랙 아침 메시지의 '참고 가격'. 사용자 요청 2026-12-14).
- 예측기: 기본 기준 A 와 기준 A2(최근 60개 완료일) 둘 다. A2 는 완료일이 60개가 안 되면 '학습 부족'으로
  확률·예측가를 None 으로 두고 이유를 error·price_error 에 남긴다(A 는 그대로 예측).
- 입력 요약: 대상별로 T 에 손에 있던 행을 날짜 순으로 sha256 한 값(input_sha256)을 남긴다(계획서 4-6).
- 기록(계획서 4-6, 고칠 수 없음): <out-dir>/predictions/YYYY/X.json 새 파일 하나. 이미 있으면 덮어쓰지 않고 실패(종료 코드 1).
  채점(다음 날 결과)은 나중에 scores/ 에 따로 붙인다.
- 기록에는 확률이 들어가므로 화면에는 파일 경로와 대상 수만 낸다.
"""

import argparse
import contextlib
import datetime
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kstock import labels, store  # noqa: E402
from kstock.availability import KST, is_business_day, previous_business_day, usable_at  # noqa: E402
from kstock.price import GapMedian, RecentGapMedian, gaps_from_labels  # noqa: E402
from kstock.walkforward import AlwaysUp, RecentUp  # noqa: E402

TARGETS = (("datagokr_index", "코스피"), ("datagokr_index", "코스닥"), ("datagokr_stock", "005930"),
           ("datagokr_stock", "000660"), ("datagokr_stock", "042700"))
PREDICTORS = {"A": AlwaysUp, "A2": RecentUp}  # 모델·기준 D 는 여기에 더한다. fit(train, outcomes) / predict / name
PRICE_PREDICTORS = {"A": GapMedian, "A2": RecentGapMedian}  # 예측가. fit(train, gaps) / predict -> (갭률, 아래, 위)
T_TIME = datetime.time(7, 40)
DEADLINE_TIME = datetime.time(8, 50)
OUTCOME = {labels.UP: 1, labels.DOWN: 0, labels.FLAT: None}
_COLUMNS = ("source", "code", "date", "open", "high", "low", "close", "volume",
            "fetched_at", "available_at", "base_price")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="예측일 X 의 T 시점 예측을 새 파일로 기록한다.")
    parser.add_argument("--db", type=Path, required=True, help="기록 DB (kstock.sqlite)")
    parser.add_argument("--out-dir", type=Path, required=True, help="predictions/ 를 둘 폴더 (기록 저장소 루트)")
    parser.add_argument("--date", type=datetime.date.fromisoformat, default=None, help="예측일 X (기본: 오늘 KST)")
    parser.add_argument("--now", type=datetime.datetime.fromisoformat, default=None,
                        help="실행 시각 (시간대 포함 ISO, 기본: 지금). 시험용")
    parser.add_argument("--predictors", nargs="+", choices=sorted(PREDICTORS), default=["A", "A2"])
    parser.add_argument("--kstock-commit", default=None, help="기록할 kstock 커밋 (기본: git rev-parse HEAD)")
    args = parser.parse_args(argv)
    if args.now is not None and args.now.tzinfo is None:
        parser.error("--now 에는 시간대가 있어야 합니다(예: 2026-12-09T07:45+09:00).")
    return args


def kstock_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def known_at(conn, source, code, t):
    """T 에 손에 있던 행: usable_at(T)(available_at <= T) 이고 fetched_at <= T 인 raw_prices 행."""
    table = pd.read_sql_query(f"SELECT {', '.join(_COLUMNS)} FROM raw_prices WHERE source=? AND code=?",
                              conn, params=(source, code))
    table["available_at"] = pd.to_datetime(table["available_at"], utc=True)
    table["fetched_at"] = pd.to_datetime(table["fetched_at"], utc=True)
    table = usable_at(table, t)
    return table[table["fetched_at"] <= t]


def month_cutoff(x):
    """X 가 속한 달의 첫 거래일 T0(07:40 KST). 매월 재학습의 학습 기준 시각."""
    day = x.replace(day=1)
    while not is_business_day(day):
        day += datetime.timedelta(days=1)
    return datetime.datetime.combine(day, T_TIME, tzinfo=KST)


def input_sha256(table):
    """T 에 손에 있던 행의 요약 해시. 같은 입력이었는지 나중에 확인하는 용도."""
    rows = [[r.date, r.open, r.high, r.low, r.close, r.volume, None if pd.isna(r.base_price) else r.base_price,
             r.available_at.isoformat(), r.fetched_at.isoformat()] for r in table.sort_values("date").itertuples()]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()


def _snapshot(table):
    """T 에 알던 행만 든 메모리 DB. 라벨은 이 DB 로만 만든다."""
    conn = store.connect(":memory:")
    rows = [(r.source, r.code, r.date, r.open, r.high, r.low, r.close, r.volume,
             r.fetched_at.isoformat(), r.available_at.tz_convert(KST).isoformat(),
             None if pd.isna(r.base_price) else r.base_price) for r in table.itertuples()]
    conn.executemany(f"INSERT INTO raw_prices ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})", rows)
    return conn


def predict_target(conn, source, code, x, t, names, t0=None):
    """한 대상의 예측. t0(학습 기준 시각)의 기본은 month_cutoff(x)."""
    t0 = t0 or month_cutoff(x)
    table = known_at(conn, source, code, t)
    entry = {"last_input_date": max(table["date"]) if len(table) else None,
             "input_sha256": input_sha256(table), "last_scored_date": None, "train_days": 0, "prob_up": {},
             "price": {}, "prev_close": None, "last_close": None}
    if not len(table):
        entry["error"] = "T 에 알던 값이 없음"
        return entry
    last = table[table["date"] == max(table["date"])]
    if not pd.isna(last["close"].iloc[0]):
        entry["last_close"] = {"date": last["date"].iloc[0], "close": float(last["close"].iloc[0])}
    prev = table[table["date"] == previous_business_day(x).isoformat()]
    if len(prev):
        entry["prev_close"] = float(prev["close"].iloc[0])
    train_table = table[table["available_at"] <= t0]
    if not len(train_table):
        entry["error"] = "학습 기준 시각(T0)에 알던 값이 없음"
        return entry
    with contextlib.closing(_snapshot(train_table)) as snap:
        days, day = [], datetime.date.fromisoformat(min(train_table["date"]))
        while day < t0.date():
            if is_business_day(day):
                days.append(day)
            day += datetime.timedelta(days=1)
        label_list = labels.make_labels(snap, source, code, days, t0)
    outcomes = {lb.date: OUTCOME[lb.direction] for lb in label_list if lb.status == labels.READY}
    train = sorted(outcomes)
    known = [d for d in train if outcomes[d] is not None]
    entry["train_days"] = len(known)
    entry["last_scored_date"] = known[-1].isoformat() if known else None  # 오름·내림인 마지막 학습 정답
    for name in names:
        model = PREDICTORS[name]
        try:
            entry["prob_up"][model.name] = float(model().fit(train, outcomes).predict([x])[x])
        except ValueError as e:  # 학습할 정답이 없음 등
            entry["prob_up"][model.name] = None
            entry.setdefault("error", str(e))
    gaps = gaps_from_labels(label_list)
    for name in (n for n in names if n in PRICE_PREDICTORS):
        model = PRICE_PREDICTORS[name]
        try:
            gap, low, high = model().fit(sorted(gaps), gaps).predict([x])[x]
            entry["price"][model.name] = {"gap": gap, "low": low, "high": high}
        except ValueError as e:  # 학습할 갭률이 없음 등
            entry["price"][model.name] = None
            entry.setdefault("price_error", str(e))
    return entry


def build_record(conn, x, t, now, names, commit, targets=TARGETS):
    record = {"x": x.isoformat(), "t": t.isoformat(), "run_at": now.astimezone(KST).isoformat(),
              "kstock_commit": commit, "predictors": [PREDICTORS[n].name for n in names],
              "train_cutoff": month_cutoff(x).isoformat()}
    if now > datetime.datetime.combine(x, DEADLINE_TIME, tzinfo=KST):
        record.update(status="미실행", reason="08:50 KST 까지 시작하지 못함", targets={})
        return record
    record.update(status="예측", targets={code: predict_target(conn, source, code, x, t, names)
                                         for source, code in targets})
    return record


def write_once(path, record):
    """새 파일로만 쓴다. 이미 있으면 FileExistsError (덮어쓰지 않음)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main(argv=None):
    args = parse_args(argv)
    now = args.now or datetime.datetime.now(KST)
    x = args.date or now.astimezone(KST).date()
    if not is_business_day(x):
        print(f"{x} 는 KRX 휴장일이라 아무것도 하지 않습니다.")
        return 0
    t = datetime.datetime.combine(x, T_TIME, tzinfo=KST)
    if now < t:
        print(f"T({t.isoformat()}) 전에는 예측하지 않습니다.", file=sys.stderr)
        return 2
    if not args.db.exists():
        print(f"DB 가 없습니다: {args.db}", file=sys.stderr)
        return 2
    path = args.out_dir / "predictions" / f"{x.year:04d}" / f"{x.isoformat()}.json"
    if path.exists():
        print(f"이미 기록이 있어 덮어쓰지 않습니다: {path}", file=sys.stderr)
        return 1
    with contextlib.closing(sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)) as conn:  # 읽기만
        record = build_record(conn, x, t, now, args.predictors, args.kstock_commit or kstock_commit())
    try:
        write_once(path, record)
    except FileExistsError:
        print(f"이미 기록이 있어 덮어쓰지 않습니다: {path}", file=sys.stderr)
        return 1
    print(f"{record['status']} 기록을 썼습니다: {path.relative_to(args.out_dir).as_posix()} (대상 {len(record['targets'])})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
