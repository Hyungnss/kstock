"""predict_today 시험. 임시 DB 에 손으로 만든 작은 예시만 쓴다. 핵심은 T 이후 값이 쓰이지 않는 것."""

import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import predict_today  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at, is_business_day  # noqa: E402

X = datetime.date(2026, 12, 9)  # 수요일
T = datetime.datetime(2026, 12, 9, 7, 40, tzinfo=KST)
EARLY = datetime.datetime(2026, 12, 9, 7, 0, tzinfo=KST)  # 정상 수집: T 전에 받음
LATE = datetime.datetime(2026, 12, 9, 9, 0, tzinfo=KST)  # T 뒤에 받음(과거 자료 받기 등)
LATE_FETCHED_DAY = datetime.date(2026, 11, 2)


def rows(days):
    """2/3 는 시가가 전날 종가보다 오르고 1/3 은 내림. 12-08·12-09(T 에 공개 전)는 모두 크게 내림."""
    out, close = [], 10000
    for i, day in enumerate(days):
        open_ = close - 500 if day >= datetime.date(2026, 12, 8) else close + (100 if i % 3 else -100)
        out.append({"code": "005930", "base_date": day, "open": open_, "high": open_, "low": open_, "close": open_,
                    "volume": 1, "base_price": close, "available_at": datagokr_available_at(day)})
        close = open_
    return out


def make_db(path, visible_only=False):
    days = [datetime.date(2026, 10, 1) + datetime.timedelta(days=i) for i in range(70)]
    data = rows([d for d in days if is_business_day(d) and d <= X])
    if visible_only:  # T 에 실제로 손에 있던 행만
        data = [r for r in data if r["available_at"] <= T and r["base_date"] != LATE_FETCHED_DAY]
    with store.connect(path) as conn:
        store.save_prices(conn, "datagokr_stock", [r for r in data if r["base_date"] != LATE_FETCHED_DAY], EARLY)
        store.save_prices(conn, "datagokr_stock", [r for r in data if r["base_date"] == LATE_FETCHED_DAY], LATE)
    conn.close()


def run(tmp_path, *extra, db="k.sqlite"):
    return predict_today.main(["--db", str(tmp_path / db), "--out-dir", str(tmp_path / "out"),
                               "--kstock-commit", "abc123", *extra])


def record(tmp_path):
    return json.loads((tmp_path / "out" / "predictions" / "2026" / "2026-12-09.json").read_text(encoding="utf-8"))


def test_values_after_t_are_not_used(tmp_path, capsys):
    make_db(tmp_path / "k.sqlite")
    assert run(tmp_path, "--date", "2026-12-09", "--now", "2026-12-09T07:45+09:00") == 0
    assert "005930" not in capsys.readouterr().out.replace("(대상 5)", "")  # 화면에 확률 없음
    rec = record(tmp_path)
    assert (rec["x"], rec["t"], rec["status"], rec["kstock_commit"]) == ("2026-12-09", T.isoformat(), "예측", "abc123")
    assert rec["run_at"] == "2026-12-09T07:45:00+09:00" and rec["predictors"] == ["기준 A"]
    entry = rec["targets"]["005930"]
    # 12-08 값은 12-09 13:00 공개 → T 에는 없음. 마지막 입력·정답은 12-07
    assert entry["last_input_date"] == "2026-12-07" and entry["last_outcome_date"] == "2026-12-07"
    assert rec["targets"]["코스피"]["error"] == "T 에 알던 값이 없음"

    # T 에 실제로 손에 있던 행만 든 DB 로 돌린 결과와 같아야 한다(공개 전 값, T 뒤에 받은 값 모두 빠짐)
    make_db(tmp_path / "v.sqlite", visible_only=True)
    import sqlite3
    with sqlite3.connect(tmp_path / "v.sqlite") as v, sqlite3.connect(tmp_path / "k.sqlite") as k:
        assert predict_today.predict_target(v, "datagokr_stock", "005930", X, T, ["A"]) == entry
        # 시험 자료가 민감한지: 12-08 값이 공개된 뒤(14:00)라면 확률과 마지막 날짜가 바뀐다
        later = predict_today.predict_target(k, "datagokr_stock", "005930", X, T.replace(hour=14), ["A"])
    assert later["last_outcome_date"] == "2026-12-08" and later["prob_up"] != entry["prob_up"]
    assert later["train_days"] == entry["train_days"] + 3  # 12-08 과, T 뒤에 받은 11-02 로 생기는 11-02·11-03


def test_never_overwrites(tmp_path, capsys):
    make_db(tmp_path / "k.sqlite")
    assert run(tmp_path, "--date", "2026-12-09", "--now", "2026-12-09T07:45+09:00") == 0
    before = record(tmp_path)
    assert run(tmp_path, "--date", "2026-12-09", "--now", "2026-12-09T08:00+09:00") == 1
    assert "덮어쓰지 않습니다" in capsys.readouterr().err and record(tmp_path) == before


def test_not_started_by_0850_is_recorded(tmp_path):
    make_db(tmp_path / "k.sqlite")
    assert run(tmp_path, "--date", "2026-12-09", "--now", "2026-12-09T08:51+09:00") == 0
    rec = record(tmp_path)
    assert rec["status"] == "미실행" and rec["targets"] == {} and rec["reason"].startswith("08:50")


def test_holiday_and_too_early(tmp_path):
    make_db(tmp_path / "k.sqlite")
    assert run(tmp_path, "--date", "2026-12-12", "--now", "2026-12-12T07:45+09:00") == 0  # 토요일
    assert run(tmp_path, "--date", "2026-12-09", "--now", "2026-12-09T07:39+09:00") == 2  # T 전
    assert not (tmp_path / "out").exists()
