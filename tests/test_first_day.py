"""DB 가 2020-01-02(자료 첫날)부터 시작할 때 eval_report·predict_today·score_predictions 가 끝까지 도는지.

첫날의 전 거래일은 2019-12-30(12-31 연말 휴장)이다. 그날 값은 없으므로 첫날 라벨은 "없음"이고 채점에서 빠진다.
"""

import datetime
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import eval_report  # noqa: E402
import predict_today  # noqa: E402
import score_predictions as sp  # noqa: E402
from kstock import labels, store  # noqa: E402
from kstock.availability import KST, datagokr_available_at, previous_business_day  # noqa: E402

FIRST, END = datetime.date(2020, 1, 2), datetime.date(2020, 3, 31)


def make_db(path):
    days = eval_report.business_days(FIRST, END)
    with store.connect(path) as conn:
        for source, code in eval_report.TARGETS:
            rows, close = [], 10000
            for i, day in enumerate(days):
                open_ = close + (100 if i % 3 else -100)
                rows.append({"code": code, "base_date": day, "open": open_, "high": open_, "low": open_,
                             "close": open_, "volume": 1, "base_price": close if source == "datagokr_stock" else None,
                             "available_at": datagokr_available_at(day)})
                close = open_
            for r in rows:  # 매일 수집처럼 공개되자마자 받음(predict_today 는 T 전에 받은 값만 씀)
                store.save_prices(conn, source, [r], r["available_at"])
    conn.close()
    return days


def test_previous_business_day_of_first_day():
    assert previous_business_day(FIRST) == datetime.date(2019, 12, 30)  # 12-31 연말 휴장


def test_first_day_label_is_missing(tmp_path):
    make_db(tmp_path / "k.sqlite")
    with sqlite3.connect(tmp_path / "k.sqlite") as conn:
        now = datetime.datetime(2020, 4, 1, 9, 0, tzinfo=KST)
        label = labels.make_label(conn, "datagokr_stock", "005930", FIRST, now)
        assert label.status == labels.MISSING and label.direction is None
        assert labels.make_label(conn, "datagokr_stock", "005930", FIRST + datetime.timedelta(days=1), now).status \
            == labels.READY
    conn.close()


def test_eval_report_runs_from_first_day(tmp_path):
    db, out = tmp_path / "k.sqlite", tmp_path / "report.md"
    days = make_db(db)
    assert eval_report.main(["--db", str(db), "--out", str(out), "--now", "2020-04-01T09:00+09:00",
                             "--n-boot", "100"]) == 0
    text = out.read_text(encoding="utf-8")
    # 03-31·04-01 은 공개 전이라 대기. 첫날만 없음
    assert text.count(f"영업일 {len(days) + 1}일: 완료 {len(days) - 2}(보합 0), 확인 필요 0, 없음 1, 대기 2") == 5


def test_predict_and_score_first_day(tmp_path):
    make_db(tmp_path / "k.sqlite")
    common = ["--db", str(tmp_path / "k.sqlite"), "--out-dir", str(tmp_path / "rec"), "--kstock-commit", "abc123"]
    for x in ("2020-01-02", "2020-01-03", "2020-03-02"):  # 첫날, 학습 자료 없는 달, 두 달 쌓인 뒤
        assert predict_today.main([*common, "--date", x, "--now", f"{x}T07:45+09:00"]) == 0
    rec = json.loads((tmp_path / "rec" / "predictions" / "2020" / "2020-03-02.json").read_text(encoding="utf-8"))
    assert rec["status"] == "예측" and rec["targets"]["005930"]["train_days"] > 0  # 첫날(없음)은 학습에서 빠짐
    first = json.loads((tmp_path / "rec" / "predictions" / "2020" / "2020-01-02.json").read_text(encoding="utf-8"))
    assert first["targets"]["005930"]["error"] == "T 에 알던 값이 없음"

    with sqlite3.connect(tmp_path / "k.sqlite") as conn:
        counts = sp.score_all(conn, tmp_path / "rec", datetime.datetime(2020, 4, 1, 9, 0, tzinfo=KST))
    conn.close()
    assert counts["pending"] == 0
    score = json.loads((tmp_path / "rec" / "scores" / "2020" / "2020-01-02.json").read_text(encoding="utf-8"))
    assert score["targets"]["005930"]["label_status"] == labels.MISSING
    assert score["targets"]["005930"]["reason"] == sp.REASONS[labels.MISSING]
