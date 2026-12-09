"""score_predictions 시험. 임시 폴더와 DB 에 손으로 만든 작은 예시만 쓴다."""

import datetime
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import score_predictions as sp  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at  # noqa: E402

PREV, X = datetime.date(2026, 12, 8), datetime.date(2026, 12, 9)
BEFORE = "2026-12-10T08:30+09:00"  # 12-09 값은 12-10 13:00 공개 → 아직 대기. 12-10 은 08:50 전
AFTER = "2026-12-10T14:00+09:00"


def row(code, day, open_, close, base):
    return {"code": code, "base_date": day, "open": open_, "high": open_, "low": open_, "close": close, "volume": 1,
            "base_price": base, "available_at": datagokr_available_at(day)}


def make_db(path):
    fetched = datetime.datetime(2026, 12, 10, 13, 30, tzinfo=KST)
    with store.connect(path) as conn:
        store.save_prices(conn, "datagokr_stock", [
            row("005930", PREV, 100, 100, 100), row("005930", X, 110, 110, 100),  # 오름
            row("000660", PREV, 100, 100, 100), row("000660", X, 60, 60, 50),  # 기준가 조정 → 확인 필요
            row("042700", PREV, 100, 100, 100)], fetched)  # X 값 없음 → 없음
        store.save_prices(conn, "datagokr_index", [
            row("코스피", PREV, 100, 100, None), row("코스피", X, 100, 100, None)], fetched)  # 보합
    conn.close()


def prediction(status="예측"):
    rec = {"x": X.isoformat(), "t": "2026-12-09T07:40:00+09:00", "run_at": "2026-12-09T07:45:00+09:00",
           "kstock_commit": "abc123", "predictors": ["기준 A", "모델"], "status": status, "targets": {}}
    if status == "예측":
        rec["targets"] = {
            "005930": {"prob_up": {"기준 A": 0.4, "모델": 0.4}, "last_outcome_date": "2026-12-07",
                       "price": {"기준 A": {"gap": 0.05, "low": 0.0, "high": 0.2}}},
            "000660": {"prob_up": {"기준 A": 0.6}, "price": {"기준 A": {"gap": 0.0, "low": -0.1, "high": 0.1}}},
            "042700": {"prob_up": {"기준 A": 0.6}},
            "코스피": {"prob_up": {"기준 A": 0.6}, "price": {"기준 A": {"gap": 0.01, "low": 0.005, "high": 0.02}}},
            "코스닥": {"prob_up": {"기준 A": None}, "error": "T 에 알던 값이 없음"}}
    else:
        rec["reason"] = "08:50 KST 까지 시작하지 못함"
    return rec


def setup(tmp_path, status="예측"):
    make_db(tmp_path / "k.sqlite")
    pred = tmp_path / "rec" / "predictions" / "2026" / "2026-12-09.json"
    pred.parent.mkdir(parents=True)
    pred.write_text(json.dumps(prediction(status), ensure_ascii=False), encoding="utf-8")
    return pred, tmp_path / "rec" / "scores" / "2026" / "2026-12-09.json"


def run(tmp_path, now):
    return sp.main(["--db", str(tmp_path / "k.sqlite"), "--records", str(tmp_path / "rec"), "--now", now])


def test_pending_then_scored_without_touching_prediction(tmp_path, capsys):
    pred, score = setup(tmp_path)
    original = pred.read_bytes()
    assert run(tmp_path, BEFORE) == 0 and not score.exists()  # 대기 → 다음에 다시 봄
    assert run(tmp_path, AFTER) == 0
    assert capsys.readouterr().out.splitlines() == ["채점 0, 대기 1, 이미 있음 0, 기록 없어 미실행 0", "채점 1, 대기 0, 이미 있음 0, 기록 없어 미실행 0"]  # 12-10 은 오늘
    s = json.loads(score.read_text(encoding="utf-8"))
    assert s["status"] == "채점" and s["prediction_file"] == "predictions/2026/2026-12-09.json"
    t = s["targets"]
    assert t["005930"]["direction"] == "오름"
    assert t["005930"]["predictions"]["기준 A"] == {"prob_up": 0.4, "called": "오름", "hit": True,
                                                   "brier": (0.4 - 1) ** 2}  # 기준 A 는 늘 '오름'
    assert t["005930"]["predictions"]["모델"]["called"] == "내림" and t["005930"]["predictions"]["모델"]["hit"] is False
    assert t["000660"] == {"label_status": "확인 필요", "reason": sp.REASONS["확인 필요"]}
    assert t["042700"] == {"label_status": "없음", "reason": sp.REASONS["없음"]}
    assert t["코스피"]["direction"] == "보합" and t["코스피"]["predictions"]["기준 A"]["hit"] is None
    assert t["코스닥"]["label_status"] == "없음"  # 값이 없는 대상
    assert pred.read_bytes() == original  # 예측 기록은 그대로
    # 예측가: 전날 종가 100 → 105(1원 단위), 구간 100~120, 실제 시가 110. 확인 필요(000660)는 채점하지 않음
    assert t["005930"]["price"]["기준 A"] == {"open": 105, "low": 100, "high": 120, "abs_err_pct": 5 / 110 * 100,
                                             "base_abs_err_pct": 10 / 110 * 100, "in_interval": True}
    assert t["코스피"]["price"]["기준 A"]["open"] == 101.0 and t["코스피"]["price"]["기준 A"]["in_interval"] is False
    assert "price" not in t["000660"]
    summary = sp.price_summary(tmp_path / "rec")["기준 A"]
    assert (summary["days"], summary["n"], summary["coverage"], summary["verdict"]) == (1, 2, 0.5, "판단 보류")
    assert summary["mae"] == (5 / 110 * 100 + 1.0) / 2 and summary["base_mae"] == (10 / 110 * 100 + 0.0) / 2


def test_existing_score_is_never_overwritten(tmp_path):
    _, score = setup(tmp_path)
    assert run(tmp_path, AFTER) == 0
    before = score.read_bytes()
    with sqlite3.connect(tmp_path / "k.sqlite") as conn:  # 정답이 바뀌어도
        conn.execute("UPDATE raw_prices SET open = 90 WHERE code = '005930' AND date = ?", (X.isoformat(),))
    assert run(tmp_path, "2026-12-11T14:00+09:00") == 0
    assert score.read_bytes() == before


def test_not_run_record_is_kept_as_not_run(tmp_path):
    _, score = setup(tmp_path, status="미실행")
    assert run(tmp_path, BEFORE) == 0  # 정답을 기다리지 않음
    s = json.loads(score.read_text(encoding="utf-8"))
    assert s["status"] == "미실행" and s["targets"] == {} and s["reason"].startswith("08:50")


def write_score(root, day, hit, prob=0.6):
    path = root / "scores" / str(day.year) / f"{day.isoformat()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    targets = {"005930": {"predictions": {"기준 A": {"prob_up": prob, "hit": hit,
                                                    "brier": None if hit is None else (prob - hit) ** 2}}},
               "000660": {"label_status": "확인 필요", "reason": "..."}}
    path.write_text(json.dumps({"x": day.isoformat(), "status": "채점", "targets": targets}), encoding="utf-8")


def test_cumulative_holds_judgement_before_120_days(tmp_path):
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(121)]
    for i, day in enumerate(days[:119]):
        write_score(tmp_path, day, hit=i % 4 != 0)  # 적중 3/4
    write_score(tmp_path, days[119], hit=None)  # 보합 → 세지 않음
    c = sp.cumulative(tmp_path)["기준 A"]
    assert c["005930"]["days"] == 119 and c["005930"]["verdict"] == "판단 보류"
    assert abs(c["전체"]["hit_rate"] - 89 / 119) < 1e-12 and c["전체"]["n"] == 119
    write_score(tmp_path, days[120], hit=True)
    assert sp.cumulative(tmp_path)["기준 A"]["전체"]["verdict"] == "판단 가능"


def test_days_without_prediction_are_filled_as_not_run(tmp_path):
    pred, _ = setup(tmp_path)  # 12-09 기록만 있음
    # 12-10(목) 23:59 에도 12-10 은 오늘이라 채우지 않음. 12-14(월): 어제까지 빠진 12-10, 12-11(12-12·13 은 주말)
    assert sp.missing_days(tmp_path / "rec", datetime.datetime(2026, 12, 10, 23, 59, tzinfo=KST)) == []
    assert run(tmp_path, "2026-12-14T09:00+09:00") == 0
    scores = tmp_path / "rec" / "scores" / "2026"
    assert sorted(p.name for p in scores.glob("*.json")) == ["2026-12-09.json", "2026-12-10.json", "2026-12-11.json"]
    s = json.loads((scores / "2026-12-11.json").read_text(encoding="utf-8"))
    assert s["status"] == "미실행" and s["prediction_file"] is None
    assert sorted(p.name for p in pred.parent.glob("*.json")) == ["2026-12-09.json"]  # 예측 기록은 만들지 않음
    assert run(tmp_path, "2026-12-14T09:30+09:00") == 0  # 다시 돌려도 덮어쓰지 않음
    assert json.loads((scores / "2026-12-11.json").read_text(encoding="utf-8")) == s


def test_start_option_fills_from_given_day(tmp_path):
    setup(tmp_path)  # 12-09 기록만 있음
    now = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=KST)
    assert sp.missing_days(tmp_path / "rec", now, datetime.date(2026, 12, 7)) == [
        datetime.date(2026, 12, 7), datetime.date(2026, 12, 8)]
    assert sp.missing_days(tmp_path / "empty", now) == []  # 기록도 --start 도 없으면 채우지 않음
    assert sp.main(["--db", str(tmp_path / "k.sqlite"), "--records", str(tmp_path / "rec"),
                    "--now", "2026-12-10T09:00+09:00", "--start", "2026-12-07"]) == 0
    assert sorted(p.name for p in (tmp_path / "rec" / "scores" / "2026").glob("*.json")) == [
        "2026-12-07.json", "2026-12-08.json"]  # 12-09 는 아직 대기


def test_calibration_from_score_files(tmp_path):
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(10)]
    for i, day in enumerate(days):  # 0.65 구간 7번(오름 4), 0.55 구간 3번(오름 3). 보합 하루는 뺌
        prob = 0.65 if i < 7 else 0.55
        write_score(tmp_path, day, hit=(i % 7 < 4) if i < 7 else True, prob=prob)
        path = tmp_path / "scores" / "2026" / f"{day.isoformat()}.json"
        s = json.loads(path.read_text(encoding="utf-8"))
        s["targets"]["005930"]["direction"] = "오름" if s["targets"]["005930"]["predictions"]["기준 A"]["hit"] else "내림"
        path.write_text(json.dumps(s), encoding="utf-8")
    write_score(tmp_path, datetime.date(2026, 1, 20), hit=None)  # 보합(direction 없음)
    c = sp.calibration(tmp_path)["기준 A"]
    assert c["days"] == 10 and c["verdict"] == "판단 보류"
    assert [(round(b["lo"], 1), b["n"]) for b in c["bins"]] == [(0.6, 7), (0.5, 3)]  # 예측 많은 순
    assert abs(c["bins"][0]["actual_rate"] - 4 / 7) < 1e-12 and c["bins"][1]["actual_rate"] == 1
