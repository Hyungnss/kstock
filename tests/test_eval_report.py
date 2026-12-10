"""eval_report 시험. 임시 DB 에 손으로 만든 작은 예시만 쓴다."""

import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import eval_report  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at  # noqa: E402

NOW = "2026-12-08T09:00+09:00"
SPECIAL = {datetime.date(2026, 11, 10): "flat", datetime.date(2026, 11, 11): "adjusted"}


def make_db(path):
    """005930 만 2026-08-03 ~ 12-04 영업일 값. 세 날 중 두 날은 시가가 전날 종가보다 오르고 하루는 내림."""
    days = eval_report.business_days(datetime.date(2026, 8, 3), datetime.date(2026, 12, 4))
    rows, close = [], 10000
    for i, day in enumerate(days):
        kind = SPECIAL.get(day)
        open_ = close if kind == "flat" else close + (100 if i % 3 else -100)
        base = close - 500 if kind == "adjusted" else close  # 기준가 조정일 → 확인 필요
        rows.append({"code": "005930", "base_date": day, "open": open_, "high": open_, "low": open_,
                     "close": open_, "volume": 1, "base_price": base, "available_at": datagokr_available_at(day)})
        close = open_
    with store.connect(path) as conn:
        store.save_prices(conn, "datagokr_stock", rows, datetime.datetime(2026, 12, 8, 8, 0, tzinfo=KST))
    conn.close()
    return days


def test_report_written_to_file_only(tmp_path, capsys):
    db, out = tmp_path / "k.sqlite", tmp_path / "out" / "report.md"
    days = make_db(db)
    assert eval_report.main(["--db", str(db), "--out", str(out), "--now", NOW, "--n-boot", "200"]) == 0
    printed = capsys.readouterr().out
    assert printed.strip() == "보고서를 썼습니다 (대상 1/5)."  # 화면에는 값 없음
    text = out.read_text(encoding="utf-8")
    assert "## 코스피\n\n자료 없음" in text and "## 005930" in text
    # 12-07·08 은 값이 없고 공개 전이라 대기. 첫 날(08-03)은 전날 값이 없어 없음
    assert f"영업일 {len(days) + 2}일: 완료 {len(days) - 2}(보합 1), 확인 필요 1, 없음 1, 대기 2" in text
    assert "| 기준 A |" in text and "| 동전 던지기 |" in text and "보정 표 (기준 A)" in text
    # 보합(11-10)·확인 필요·없음·대기를 뺀 날 중 오른 날. 값은 i % 3 규칙에서 나옴
    ups = sum(1 for i, d in enumerate(days) if i and d not in SPECIAL and i % 3)
    downs = sum(1 for i, d in enumerate(days) if i and d not in SPECIAL and not i % 3)
    assert f"시가 갭 오른 날 비율(보합 제외): {ups / (ups + downs):.4f} ({ups}/{ups + downs}일)." in text
    assert "기준 A 의 적중률은 50% 가 아니라 이 값과 비교해야" in text and "정답: 시가가 전날 종가보다 높은지" in text
    assert "| 기준 A2 |" in text and "| 정답 없음 |" in text
    assert "짝 비교 (Brier, A = 기준 A2, B = 기준 A, 차이 = A - B)" in text
    assert "짝 비교 (Brier, A = 기준 A2, B = 동전 던지기, 차이 = A - B)" in text
    assert "| 기준 A2 vs 기준 A |" in text and "| 기준 A2 vs 갭 0 |" in text


def test_outcomes_follow_label_contract(tmp_path):
    db = tmp_path / "k.sqlite"
    make_db(db)
    import sqlite3
    conn = sqlite3.connect(db)
    now = datetime.datetime.fromisoformat(NOW)
    label_list = eval_report.target_labels(conn, "datagokr_stock", "005930", now)
    outcomes = eval_report.to_outcomes(label_list)
    assert outcomes[datetime.date(2026, 11, 10)] is None  # 보합 = None
    assert datetime.date(2026, 11, 11) not in outcomes  # 확인 필요 = 키 없음
    assert datetime.date(2026, 8, 3) not in outcomes  # 없음 = 키 없음
    results = eval_report.run_predictors([lb.date for lb in label_list], outcomes, ["A", "coin"], 20)
    name, probs, directions, skipped = results["A"]
    assert name == "기준 A" and set(directions.values()) == {1.0} and min(probs) >= datetime.date(2026, 9, 1)
    assert set(results["coin"][1].values()) == {0.5}
    conn.close()


def test_price_failure_does_not_stop_report(tmp_path, monkeypatch):
    db, out = tmp_path / "k.sqlite", tmp_path / "out" / "report.md"
    make_db(db)

    def boom(*args):
        raise ValueError("시험용 실패")

    monkeypatch.setattr(eval_report, "run_price", boom)
    assert eval_report.main(["--db", str(db), "--out", str(out), "--now", NOW, "--n-boot", "200"]) == 0
    text = out.read_text(encoding="utf-8")
    assert "예측가 계산 못 함: ValueError: 시험용 실패" in text and "| 기준 A |" in text  # 방향 비교표는 그대로


def test_bad_args(tmp_path):
    with pytest.raises(SystemExit):
        eval_report.parse_args(["--db", "x", "--out", "y", "--now", "2026-12-08T09:00"])  # 시간대 없음
    assert eval_report.main(["--db", str(tmp_path / "none.sqlite"), "--out", str(tmp_path / "r.md")]) == 2
