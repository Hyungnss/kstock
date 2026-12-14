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
    assert rec["run_at"] == "2026-12-09T07:45:00+09:00" and rec["predictors"] == ["기준 A", "기준 A2"]
    entry = rec["targets"]["005930"]
    # 12-08 값은 12-09 13:00 공개 → T 에는 없음. 마지막 입력은 12-07
    assert entry["last_input_date"] == "2026-12-07" and len(entry["input_sha256"]) == 64
    # 매월 재학습: 학습 기준 시각은 12-01(화) 07:40. 그때 아는 마지막 정답은 11-27(11-30 값은 12-01 13:00 공개)
    assert rec["train_cutoff"] == "2026-12-01T07:40:00+09:00" and entry["last_scored_date"] == "2026-11-27"
    assert rec["targets"]["코스피"]["error"] == "T 에 알던 값이 없음"

    # T 에 실제로 손에 있던 행만 든 DB 로 돌린 결과와 같아야 한다(공개 전 값, T 뒤에 받은 값 모두 빠짐)
    make_db(tmp_path / "v.sqlite", visible_only=True)
    import sqlite3
    with sqlite3.connect(tmp_path / "v.sqlite") as v, sqlite3.connect(tmp_path / "k.sqlite") as k:
        assert predict_today.predict_target(v, "datagokr_stock", "005930", X, T, ["A", "A2"]) == entry
        # 시험 자료가 민감한지: 14:00 이라면 12-08 값이 입력에 들어오고, T 뒤에 받은 11-02 도 학습에 들어온다
        later = predict_today.predict_target(k, "datagokr_stock", "005930", X, T.replace(hour=14), ["A", "A2"])
    assert later["last_input_date"] == "2026-12-08" and later["input_sha256"] != entry["input_sha256"]
    assert later["train_days"] == entry["train_days"] + 2  # 11-02·11-03. 12월 정답은 여전히 학습에 없음
    assert later["last_scored_date"] == "2026-11-27"
    # 전날(12-08) 종가는 T 에는 공개 전이라 없고, 14:00 이면 있다. 예측가 갭률은 학습(T0)이 같으므로 T 와 다르지 않다
    assert entry["prev_close"] is None and later["prev_close"] is not None
    # 마지막 종가는 T 에 손에 있던 마지막 날(12-07)의 것. 14:00 이면 12-08
    assert entry["last_close"]["date"] == "2026-12-07" and isinstance(entry["last_close"]["close"], float)
    assert later["last_close"]["date"] == "2026-12-08" and later["last_close"]["close"] == later["prev_close"]
    assert set(entry["price"]["기준 A"]) == {"gap", "low", "high"}
    assert entry["price"]["기준 A"]["low"] <= entry["price"]["기준 A"]["gap"] <= entry["price"]["기준 A"]["high"]


def test_same_probability_as_walk_forward(tmp_path):
    """모든 값을 일찍 받은 DB 에서, 날마다의 예측 확률·예측가가 과거 검증(walk-forward, embargo=1)과 같아야 한다.

    기준 A 와 기준 A2(최근 60개 완료일) 둘 다. A2 가 학습 부족인 달은 둘 다 예측이 없어야 한다.
    """
    import sqlite3
    from kstock import labels
    from kstock.price import GapMedian, RecentGapMedian, gaps_from_labels
    from kstock.walkforward import AlwaysUp, RecentUp, monthly_splits, train_outcomes, walk_forward

    days = [d for d in (datetime.date(2026, 6, 1) + datetime.timedelta(days=i) for i in range(192))
            if is_business_day(d)]
    with store.connect(tmp_path / "w.sqlite") as conn:
        store.save_prices(conn, "datagokr_stock", rows(days), datetime.datetime(2026, 5, 1, tzinfo=KST))
    with sqlite3.connect(tmp_path / "w.sqlite") as conn:
        late = datetime.datetime(2026, 12, 31, tzinfo=KST)
        label_list = labels.make_labels(conn, "datagokr_stock", "005930", days, late)
        outcomes = {lb.date: predict_today.OUTCOME[lb.direction] for lb in label_list if lb.status == labels.READY}
        expected = walk_forward(days, outcomes, AlwaysUp, min_train=1, embargo=1)
        gaps, expected_price, expected_a2, expected_a2_price = gaps_from_labels(label_list), {}, {}, {}
        for split in monthly_splits(days, min_train=1, embargo=1):  # 예측가·A2 도 같은 학습 구간
            train_gaps = {d: gaps[d] for d in split.train if d in gaps}
            expected_price.update(GapMedian().fit(split.train, train_gaps).predict(split.test))
            try:
                expected_a2.update(RecentUp().fit(split.train, train_outcomes(split.train, outcomes))
                                   .predict(split.test))
                expected_a2_price.update(RecentGapMedian().fit(split.train, train_gaps).predict(split.test))
            except ValueError:  # 학습 부족인 달
                pass
        checked = checked_a2 = 0
        for x in days:
            if x not in expected:
                continue
            t = datetime.datetime.combine(x, predict_today.T_TIME, tzinfo=KST)
            got = predict_today.predict_target(conn, "datagokr_stock", "005930", x, t, ["A", "A2"])
            assert got["prob_up"]["기준 A"] == expected[x], x
            assert tuple(got["price"]["기준 A"].values()) == expected_price[x], x
            assert got["prob_up"]["기준 A2"] == expected_a2.get(x), x
            a2_price = got["price"]["기준 A2"]
            assert (a2_price and tuple(a2_price.values())) == expected_a2_price.get(x), x
            if x in expected_a2:
                checked_a2 += 1
            else:
                assert got["error"].startswith("학습 부족") and got["price_error"].startswith("학습 부족"), x
            checked += 1
    assert checked >= 100 and checked_a2 >= 60  # A 는 7~12월, A2 는 완료일 60개가 쌓인 9월부터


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
