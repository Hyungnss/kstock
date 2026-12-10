"""dashboard 시험. 가짜 숫자로 만든 기록 폴더만 쓴다."""

import datetime
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import dashboard  # noqa: E402
from kstock.briefing import DISCLAIMER  # noqa: E402

NOW = "2026-12-10T14:30+09:00"  # 목요일


def write(root, rel, data):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False) if isinstance(data, dict) else data, encoding="utf-8")


def prediction(status="예측"):
    rec = {"x": "2026-12-10", "t": "2026-12-10T07:40:00+09:00", "status": status, "predictors": ["기준 A", "기준 A2"],
           "train_cutoff": "2026-12-01T07:40:00+09:00", "targets": {}}
    if status != "예측":
        return dict(rec, reason="08:50 KST 까지 시작하지 못함")
    rec["targets"] = {
        "005930": {"prob_up": {"기준 A": 0.61, "기준 A2": 0.452}, "prev_close": 71_000,
                   "price": {"기준 A": {"gap": 0.0028, "low": -0.007, "high": 0.0127},
                             "기준 A2": {"gap": 0.0, "low": -0.0141, "high": 0.0127}}},
        "코스피": {"prob_up": {"기준 A": 0.6, "기준 A2": None}, "prev_close": None,
                "price": {"기준 A": {"gap": 0.001, "low": -0.01, "high": 0.01}, "기준 A2": None}}}
    return rec


def score(x, status="채점"):
    if status != "채점":
        return {"x": x, "status": status, "reason": "예측 기록 없음(실행되지 않음)", "targets": {}}
    return {"x": x, "status": "채점", "targets": {
        "005930": {"label_status": "완료", "direction": "오름",
                   "predictions": {"기준 A": {"prob_up": 0.6, "called": "오름", "hit": True, "brier": 0.16},
                                   "기준 A2": {"prob_up": 0.4, "called": "내림", "hit": False, "brier": 0.36}},
                   "price": {"기준 A": {"abs_err_pct": 0.5, "base_abs_err_pct": 1.0, "in_interval": True},
                             "기준 A2": {"abs_err_pct": 1.5, "base_abs_err_pct": 1.0, "in_interval": False}}},
        "000660": {"label_status": "확인 필요", "reason": "기준가가 조정된 날"}}}


def make_records(root, status="예측"):
    write(root, "predictions/2026/2026-12-10.json", prediction(status))
    write(root, "scores/2026/2026-12-08.json", score("2026-12-08"))
    write(root, "scores/2026/2026-12-09.json", score("2026-12-09", "미실행"))
    write(root, "reports/eval-20261209.md", "# 표")
    write(root, "reports/eval-20261210.md", "# 표")
    write(root, "reports/briefings/briefing-2026-12-10.md", "브리핑")


def test_full_dashboard(tmp_path, capsys):
    make_records(tmp_path)
    assert dashboard.main(["--records", str(tmp_path), "--now", NOW]) == 0
    assert "005930" not in capsys.readouterr().out  # 화면에는 경로만
    lines = (tmp_path / "README.md").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# kstock 대시보드" and "## 오늘 예측 2026-12-10(목)" in lines
    assert "| 대상 | 기준 A 시가가 전날 종가보다 높을 확률 | 기준 A2 시가가 전날 종가보다 높을 확률 | " \
           "기준 A 예상 시가(갭) | 기준 A2 예상 시가(갭) | 기준 A2 80% 구간 |" in lines
    # 전날 종가가 있으면 그날 호가 단위(100원)로 반올림한 원 단위, 없으면 갭 % 만
    assert "| 005930 | 61.0% | 45.2% | 71,200원 (+0.28%) | 71,000원 (+0.00%) | " \
           "70,000원 ~ 71,900원 (-1.41% ~ +1.27%) |" in lines
    assert "| 코스피 | 60.0% | - | +0.10% | - | - |" in lines
    assert "| 2026-12-09(수) | - | - | 미실행 | - | - |" in lines  # 최근이 위
    assert lines.index("| 2026-12-09(수) | - | - | 미실행 | - | - |") < next(
        i for i, line in enumerate(lines) if line.startswith("| 2026-12-08(화) | 005930"))
    assert "| 2026-12-08(화) | 005930 | 기준 A 60.0% / 기준 A2 40.0% | 오름 | 기준 A 0.50% / 기준 A2 1.50% | " \
           "기준 A 안 / 기준 A2 밖 |" in lines
    assert "| 2026-12-08(화) | 000660 | - | 확인 필요 | - | - |" in lines
    assert "| 기준 A | 1/120 | 100.0% | 0.160 | 0.50% (1.00%) | 100.0% | 판단 보류 |" in lines
    assert "| 기준 A2 | 1/120 | 0.0% | 0.360 | 1.50% (1.00%) | 0.0% | 판단 보류 |" in lines
    assert "- 최신 비교표: [reports/eval-20261210.md](reports/eval-20261210.md)" in lines
    assert "- 최신 브리핑: [reports/briefings/briefing-2026-12-10.md](reports/briefings/briefing-2026-12-10.md)" in lines
    assert lines[-1] == DISCLAIMER


def test_judgement_after_min_days(tmp_path):
    make_records(tmp_path)
    text = dashboard.build_dashboard(tmp_path, datetime.datetime.fromisoformat(NOW), min_days=1)
    assert "| 기준 A | 1/1 | 100.0% | 0.160 | 0.50% (1.00%) | 100.0% | 판단 가능 |" in text


def test_not_run_holiday_and_empty(tmp_path):
    make_records(tmp_path, status="미실행")
    text = dashboard.build_dashboard(tmp_path, datetime.datetime.fromisoformat(NOW))
    assert "미실행: 08:50 KST 까지 시작하지 못함" in text
    holiday = dashboard.build_dashboard(tmp_path, datetime.datetime.fromisoformat("2026-12-12T10:00+09:00"))
    assert "## 오늘 예측 2026-12-12(토)\n\nKRX 휴장일이라 예측하지 않습니다." in holiday
    empty = tmp_path / "empty"
    empty.mkdir()
    text = dashboard.build_dashboard(empty, datetime.datetime.fromisoformat(NOW))
    assert "예측 기록 없음 (미실행 또는 아직 실행 전)" in text and text.count("채점된 날이 아직 없습니다.") == 2
    assert "- 최신 비교표: 없음" in text and text.rstrip().endswith(DISCLAIMER)
