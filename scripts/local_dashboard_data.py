"""로컬 대시보드가 화면에 넣는 데이터. 기록 저장소는 읽기만 한다(DB 는 읽기 전용).

- 일봉: data/kstock.sqlite 의 raw_prices (시가·고가·저가·종가·거래량).
- 실제 기록 예측: predictions/ 의 기록(기준 A·A2). 원 단위 가격은 DB 의 전 거래일 종가와 price.price_from_gap
  (그날 호가 단위 반올림)으로 만든다. 전 거래일 종가가 아직 DB 에 없으면 갭 % 만 둔다.
- 다음 거래일(next_target_day): 아직 시가(09:00)가 나오지 않은 가장 이른 KRX 거래일. predict_today 는 예측일 X 의
  T(07:40)에 X 를 예측하므로, 오늘이 거래일이고 09:00 전이면 오늘, 아니면 오늘 다음 거래일이다.
  그날의 실제 기록이 있으면 그것(src 'real'), 없으면 predict_today.predict_target 을 그대로 불러(T = X 07:40,
  T 에 손에 있던 행, 학습 마감 = X 달 첫 거래일 07:40) '미리보기(기록 아님)'를 만든다(src 'preview'). 기록은 쓰지 않는다.
- 과거 재현(백테스트): 실제 기록이 시작되기 전 날짜만. eval_report 와 같은 매월 재학습 walk-forward
  (embargo 1, 학습 날짜의 정답만)로 기준 A·A2 방향 확률과 예측가를 다시 계산한다. 실제 기록과 섞지 않는다(src 'bt').
  시작할 때 한 번 계산하고 기록 저장소 밖 캐시 폴더에 JSON 으로 둔다. 캐시 키는 DB 내용 해시와 계산 판(BACKTEST_VERSION).
"""

import datetime
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import predict_today  # noqa: E402
import score_predictions  # noqa: E402
from kstock import labels, price  # noqa: E402
from kstock.availability import KST, is_business_day, next_business_day, previous_business_day  # noqa: E402
from kstock.walkforward import AlwaysUp, RecentUp, monthly_splits, train_outcomes  # noqa: E402

TARGETS = (("datagokr_index", "코스피"), ("datagokr_index", "코스닥"), ("datagokr_stock", "005930"),
           ("datagokr_stock", "000660"), ("datagokr_stock", "042700"))
NAMES = {"코스피": "코스피", "코스닥": "코스닥", "005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체"}
SOURCES = dict((code, source) for source, code in TARGETS)
MAIN, OTHER = "기준 A2", "기준 A"  # 화면의 주 예측기와 비교용
BACKTEST_VERSION = 2  # 과거 재현 계산을 바꾸면 올린다(캐시 무효화)
OUTCOME = {labels.UP: 1, labels.DOWN: 0, labels.FLAT: None}
OPEN_TIME = datetime.time(9, 0)  # KRX 정규장 시가
BT_MODELS = ((MAIN, RecentUp, price.RecentGapMedian), (OTHER, AlwaysUp, price.GapMedian))
_preview_cache = {}


def connect(records):
    path = records / "data" / "kstock.sqlite"
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) if path.exists() else None


def candles(conn, code):
    """[(날짜, 시가, 고가, 저가, 종가, 거래량)] 날짜순. 값이 빈 행(거래정지 등)은 뺀다."""
    if conn is None:
        return []
    rows = conn.execute("SELECT date, open, high, low, close, volume FROM raw_prices WHERE source=? AND code=? "
                        "ORDER BY date", (SOURCES[code], code)).fetchall()
    return [r for r in rows if r[1] and r[2] and r[3] and r[4]]


def won(code, prev_close, gap, day):
    """전 거래일 종가를 알면 그날 규칙의 가격(종목은 호가 단위, 지수는 소수 둘째 자리), 모르면 None."""
    if prev_close is None or gap is None:
        return None
    return price.price_from_gap(prev_close, gap, day, SOURCES[code], code)


def _forecast(code, day, prev_close, prob, f, label=None, always_up=False):
    """한 날의 예측 묶음. f = (갭, 아래, 위) 또는 None. label 이 '완료'면 실제와의 오차·적중을 더한다."""
    out = {"prob": prob}
    if f is not None:
        out.update(gap=f[0], glow=f[1], ghigh=f[2], open=won(code, prev_close, f[0], day),
                   low=won(code, prev_close, f[1], day), high=won(code, prev_close, f[2], day))
    if label is not None and label.status == labels.READY:
        if f is not None:
            s = price.score_price(label, f, SOURCES[code], code)
            out.update(err=(label.open - s["open"]) / label.open * 100, inside=s["in_interval"])  # 실제 - 예상
        if prob is not None and label.direction != labels.FLAT:
            out["hit"] = (always_up or prob >= 0.5) == (label.direction == labels.UP)
    return out


def _prev_close(conn, code, day):
    row = labels._row(conn, SOURCES[code], code, previous_business_day(day)) if conn is not None else None
    return row[1] if row and row[1] else None


def _item(code, day, entry, names, conn, now, src):
    """기록(또는 미리보기) 한 대상의 예측을 화면용 묶음으로. 전 거래일 종가는 기록 값, 없으면 DB 값."""
    prev = entry.get("prev_close") or _prev_close(conn, code, day)
    label = labels.make_label(conn, SOURCES[code], code, day, now) if conn is not None else None
    item = {"src": src, "status": "예측"}
    for name in names:
        f = (entry.get("price") or {}).get(name)
        item[name] = _forecast(code, day, prev, entry.get("prob_up", {}).get(name),
                               (f["gap"], f["low"], f["high"]) if f else None, label, name == OTHER)
    return item


def real_predictions(records, conn, code, now):
    """실제 기록. {날짜 문자열: {"src": "real", "status", 예측기 이름: 예측 묶음}}."""
    out = {}
    for path in sorted((records / "predictions").glob("*/*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        entry = record.get("targets", {}).get(code)
        if record.get("status") != "예측":
            out[record["x"]] = {"src": "real", "status": record.get("status"), "reason": record.get("reason", "")}
        elif entry is not None:
            out[record["x"]] = _item(code, datetime.date.fromisoformat(record["x"]), entry,
                                     record.get("predictors", []), conn, now, "real")
    return out


def next_target_day(now):
    """아직 시가가 나오지 않은 가장 이른 거래일(predict_today 의 예측일 X 규칙: X 의 07:40 에 X 를 예측)."""
    now = now.astimezone(KST)
    today = now.date()
    if is_business_day(today) and now.time() < OPEN_TIME:
        return today
    return next_business_day(today)


def preview(records, conn, code, x):
    """predict_today 와 같은 계산의 미리보기(기록 아님). 같은 DB·날짜면 다시 계산하지 않는다."""
    db = records / "data" / "kstock.sqlite"
    stat = db.stat() if db.exists() else None
    key = (str(db.resolve()), code, x, stat and (stat.st_mtime_ns, stat.st_size))
    if key not in _preview_cache:
        t = datetime.datetime.combine(x, predict_today.T_TIME, tzinfo=KST)
        names = [predict_today.PREDICTORS[n].name for n in ("A", "A2")]
        entry = predict_today.predict_target(conn, SOURCES[code], code, x, t, ["A", "A2"])
        _preview_cache[key] = (entry, names)
    entry, names = _preview_cache[key]
    item = _item(code, x, entry, names, conn, datetime.datetime.combine(x, predict_today.T_TIME, tzinfo=KST), "preview")
    if entry.get("error"):
        item["reason"] = entry["error"]
    return item


def next_slot(records, conn, code, real, now):
    """다음 거래일과 그 예측: 실제 기록이 있으면 그것, 없으면 미리보기(DB 가 없으면 None)."""
    day = next_target_day(now)
    if day.isoformat() in real:
        return {"date": day.isoformat(), "src": "real", "pred": real[day.isoformat()]}
    pred = preview(records, conn, code, day) if conn is not None else None
    return {"date": day.isoformat(), "src": "preview" if pred else None, "pred": pred}


def pending_days(rows, day):
    """마지막 일봉 다음부터 day 전까지의 거래일(시세가 아직 공개되지 않은 날)."""
    if not rows:
        return []
    out, d = [], next_business_day(datetime.date.fromisoformat(rows[-1][0]))
    while d < datetime.date.fromisoformat(day):
        out.append(d.isoformat())
        d = next_business_day(d)
    return out


def first_record_day(records):
    days = [p.stem for p in (records / "predictions").glob("*/*.json")]
    return datetime.date.fromisoformat(min(days)) if days else None


def backtest(conn, code, now, before):
    """과거 재현: before(첫 실제 기록일) 전 날짜만. 매월 재학습, 학습 날짜의 정답만 쓴다.

    돌려주는 값: {날짜 문자열: {"src": "bt", "기준 A2": 예측 묶음}}.
    """
    rows = candles(conn, code)
    if not rows:
        return {}
    first, last = datetime.date.fromisoformat(rows[0][0]), min(now.astimezone(KST).date(), before or datetime.date.max)
    days, day = [], first
    while day < last:
        if is_business_day(day):
            days.append(day)
        day += datetime.timedelta(days=1)
    label_list = labels.make_labels(conn, SOURCES[code], code, days, now)
    by_day = {lb.date: lb for lb in label_list}
    outcomes = {lb.date: OUTCOME[lb.direction] for lb in label_list if lb.status == labels.READY}
    gaps = price.gaps_from_labels(label_list)
    closes = {datetime.date.fromisoformat(r[0]): r[4] for r in rows}
    out = {}
    for split in monthly_splits([lb.date for lb in label_list], min_train=20):
        train_gaps = {d: gaps[d] for d in split.train if d in gaps}  # 학습 날짜 정답만
        fitted = {}
        for name, prob_cls, gap_cls in BT_MODELS:
            try:
                fitted[name] = (prob_cls().fit(split.train, train_outcomes(split.train, outcomes)).prob,
                                gap_cls().fit(split.train, train_gaps))
            except ValueError:  # 학습 부족 달은 그 예측기만 건너뜀
                continue
        for day in split.test:
            prev = closes.get(previous_business_day(day))
            item = {name: _forecast(code, day, prev, prob, gap_model.predict([day])[day], by_day.get(day), name == OTHER)
                    for name, (prob, gap_model) in fitted.items()}
            if item:
                out.setdefault(day.isoformat(), {"src": "bt"}).update(item)
    return out


def _cache_key(records):
    path = records / "data" / "kstock.sqlite"
    digest = hashlib.sha256(f"v{BACKTEST_VERSION}|{first_record_day(records)}|".encode())
    if path.exists():
        digest.update(path.read_bytes())
    return digest.hexdigest()[:20]


def load_backtest(records, cache_dir, now):
    """과거 재현을 캐시에서 읽거나 계산해 캐시에 쓴다. 캐시 폴더가 기록 저장소 안이면 ValueError."""
    cache_dir = Path(cache_dir).resolve()
    if cache_dir.is_relative_to(Path(records).resolve()):
        raise ValueError("캐시 폴더는 기록 저장소 밖이어야 합니다.")
    path = cache_dir / f"backtest-{_cache_key(records)}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    conn, before = connect(records), first_record_day(records)
    try:
        result = {code: backtest(conn, code, now, before) for _, code in TARGETS} if conn is not None else {}
    finally:
        if conn is not None:
            conn.close()
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def _stats(items, name):
    """예측 묶음 목록의 적중률·MAE·구간 적중."""
    hits = [p["hit"] for p in items if "hit" in p]
    errs = [abs(p["err"]) for p in items if "err" in p]
    inside = [p["inside"] for p in items if "inside" in p]
    return {"name": name, "n_hit": len(hits), "hit": sum(hits) / len(hits) if hits else None,
            "n_err": len(errs), "mae": sum(errs) / len(errs) if errs else None,
            "cover": sum(inside) / len(inside) if inside else None}


def target_data(records, conn, code, now, bt):
    """품목 화면 데이터(페이지에 JSON 으로 넣는다)."""
    rows = candles(conn, code)
    real = real_predictions(records, conn, code, now)
    bt = {d: p for d, p in (bt.get(code) or {}).items() if d not in real}  # 실제 기록이 있는 날은 넣지 않음
    stats = {key: [_stats([p[n] for p in found.values() if n in p], n) for n in (MAIN, OTHER)]
             for key, found in (("real", real), ("bt", bt))}
    nxt = next_slot(records, conn, code, real, now)
    return {"code": code, "name": NAMES[code], "index": SOURCES[code] in price.INDEX_SOURCES,
            "candles": [list(r) for r in rows], "real": real, "bt": bt, "next": nxt, "pending": pending_days(rows, nxt["date"]),
            "stats": stats, "main": MAIN, "other": OTHER, "min_days": score_predictions.MIN_DAYS}


def ticker(records, conn, now):
    """상단 띠: 품목별 최근 종가, 전일 대비, 다음 거래일 예측(주 예측기)."""
    out = []
    for _, code in TARGETS:
        rows = candles(conn, code)
        item = {"code": code, "name": NAMES[code], "index": SOURCES[code] in price.INDEX_SOURCES}
        if rows:
            item.update(date=rows[-1][0], close=rows[-1][4])
            if len(rows) > 1:
                item.update(change=rows[-1][4] - rows[-2][4], pct=(rows[-1][4] / rows[-2][4] - 1) * 100)
        slot = next_slot(records, conn, code, real_predictions(records, conn, code, now), now)
        item["next"] = {"date": slot["date"], "src": slot["src"], "pred": (slot["pred"] or {}).get(MAIN),
                        "status": (slot["pred"] or {}).get("status")}
        out.append(item)
    return out
