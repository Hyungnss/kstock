"""예측가 시험. 가짜 숫자만 쓴다."""

import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import eval_report  # noqa: E402
from kstock import evaluate, labels  # noqa: E402
from kstock.price import (GapMedian, RecentGapMedian, gaps_from_labels, limit_prices, price_from_gap, score_price,  # noqa: E402
                          tick_size)

OLD, NEW = datetime.date(2023, 1, 20), datetime.date(2023, 1, 25)  # 호가 단위 개편 전·당일


@pytest.mark.parametrize("price_, market, old, new", [
    (999, "KOSPI", 1, 1), (1_500, "KOSPI", 5, 1), (15_000, "KOSPI", 50, 10), (60_000, "KOSPI", 100, 100),
    (150_000, "KOSPI", 500, 100), (600_000, "KOSPI", 1_000, 1_000), (1_500, "KOSDAQ", 5, 1),
    (150_000, "KOSDAQ", 100, 100), (600_000, "KOSDAQ", 100, 1_000)])
def test_tick_size_by_date_and_market(price_, market, old, new):
    assert tick_size(price_, OLD, market) == old and tick_size(price_, NEW, market) == new


def test_price_rounds_to_tick_of_that_day():
    assert price_from_gap(10_000, 0.0123, NEW, "datagokr_stock", "005930") == 10_120  # 10,123 → 10원 단위
    assert price_from_gap(10_000, 0.0123, OLD, "datagokr_stock", "005930") == 10_100  # 개편 전 50원 단위
    assert price_from_gap(10_000, 0.0125, NEW, "datagokr_stock", "005930") == 10_130  # 0.5 는 올림
    assert price_from_gap(19_990, 0.0004, NEW, "datagokr_stock", "005930") == 20_000  # 구간 경계
    assert price_from_gap(2_500, 0.001234, NEW, "datagokr_index", "코스피") == 2_503.09  # 지수는 소수 둘째


def test_price_stays_inside_daily_limit():
    assert price_from_gap(10_000, 0.5, NEW, "datagokr_stock", "005930") == 13_000
    assert price_from_gap(10_000, -0.5, NEW, "datagokr_stock", "005930") == 7_000
    assert price_from_gap(10_050, 0.5, NEW, "datagokr_stock", "005930") == 13_060  # 13,065 → 내림
    assert price_from_gap(10_050, -0.5, NEW, "datagokr_stock", "005930") == 7_040  # 7,035 → 10원 단위로 올림
    assert price_from_gap(10_050, 0.5, OLD, "datagokr_stock", "005930") == 13_050  # 50원 단위
    assert price_from_gap(10_050, -0.5, OLD, "datagokr_stock", "005930") == 7_050  # 폭 3,015 → 기준가 단위 50 으로 3,000
    assert price_from_gap(2_500, 0.5, NEW, "datagokr_index", "코스피") == 3_750.0  # 지수는 제한 없음


def test_limit_prices_follow_krx_example():
    """KRX 안내의 예: 기준가 9,980 → 9,980 × 0.3 = 2,994 → 10원 미만 절사 2,990 → 12,970 / 6,990."""
    assert limit_prices(9_980, NEW, "KOSPI") == (6_990, 12_970)
    assert limit_prices(10_050, OLD, "KOSPI") == (7_050, 13_050)  # 개편 전: 기준가 단위 50
    assert limit_prices(1_990, NEW, "KOSPI") == (1_393, 2_585)  # 폭 597(단위 1), 2,587 → 그 가격대 단위 5 로 내림


def test_gap_median_and_deciles():
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(12)]
    gaps = {d: i / 100 for i, d in enumerate(days[:11])}  # 0.00 ~ 0.10
    gaps[days[11]] = 9.0  # 학습 날짜가 아니면 쓰지 않아야 함
    model = GapMedian().fit(days[:11], gaps)
    assert model.predict([days[11]])[days[11]] == pytest.approx((0.05, 0.01, 0.09))
    with pytest.raises(ValueError):
        GapMedian().fit(days[:1], gaps)


def test_score_price():
    label = labels.Label(NEW, "005930", labels.READY, labels.UP, 10_200, 10_300, 10_000, 0.02, 0.03)
    s = score_price(label, (0.01, -0.01, 0.03), "datagokr_stock", "005930")
    assert (s["open"], s["low"], s["high"], s["in_interval"]) == (10_100, 9_900, 10_300, True)
    assert s["abs_err_pct"] == pytest.approx(100 / 10_200 * 100)
    assert s["base_abs_err_pct"] == pytest.approx(200 / 10_200 * 100)


def test_gaps_skip_unready_labels():
    d1, d2, d3 = (datetime.date(2026, 1, i) for i in (5, 6, 7))
    got = gaps_from_labels([labels.Label(d1, "x", labels.READY, labels.FLAT, gap_rate=0.0),
                            labels.Label(d2, "x", labels.CHECK, None, gap_rate=0.4),
                            labels.Label(d3, "x", labels.MISSING)])
    assert got == {d1: 0.0}


def test_paired_loss_and_coverage():
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(50)]
    r = evaluate.paired_loss_comparison({d: 1.0 for d in days}, {d: 2.0 for d in days[:40]}, n_boot=200)
    assert (r["n"], r["excluded"], r["mean_diff"], r["verdict"]) == (40, 10, -1.0, "A 가 나음")
    assert evaluate.interval_coverage({d: True for d in days}, n_boot=200)["verdict"] == "구간이 넓음"
    mixed = evaluate.interval_coverage({d: i % 5 != 0 for i, d in enumerate(days)}, n_boot=200)
    assert mixed["rate"] == 0.8 and mixed["verdict"] == "맞음"


def test_eval_report_price_uses_only_train_months():
    """2월 갭이 아무리 커도 2월 예측은 1월 갭(중앙값 0.01)으로만 만든다."""
    jan = [d for d in eval_report.business_days(datetime.date(2026, 1, 2), datetime.date(2026, 1, 30))]
    feb = eval_report.business_days(datetime.date(2026, 2, 2), datetime.date(2026, 2, 6))
    label_list = [labels.Label(d, "005930", labels.READY, labels.UP, 10_100, 10_100, 10_000, 0.01, 0.01) for d in jan]
    label_list += [labels.Label(d, "005930", labels.READY, labels.UP, 12_000, 12_000, 10_000, 0.2, 0.2) for d in feb]
    by_name = eval_report.run_price("datagokr_stock", "005930", label_list, min_train=5)
    assert by_name["기준 A2"] == {}  # 1월 완료일이 60개가 안 됨 → 학습 부족
    scored = by_name["기준 A"]
    assert set(scored) == set(feb) and {(s["open"], s["high"]) for s in scored.values()} == {(10_100, 10_100)}
    assert all(s["recent_vol"] == pytest.approx(0.01) for s in scored.values())  # 진단용 변동성도 1월(T0 까지) 갭률만
    lines = eval_report.price_section(by_name, n_boot=100)
    assert "80% 구간 적중 진단: 연도별" in lines and "| 2026 | 5 | 0.0000 |" in lines
    assert any(line.startswith("| 기준 A vs 갭 0 | 5 |") for line in lines)
    assert not any(line.startswith("| 기준 A2") for line in lines)  # 채점된 날이 없는 A2 는 표에 없음
    assert "| EWY 변화율 | - | - | - | - | - | 미정 (미국 시세 출처 미정) |" in lines


def test_coverage_by_year_and_volatility():
    days = [datetime.date(2025, 12, 17) + datetime.timedelta(days=i) for i in range(30)]  # 15일·15일
    scored = {}
    for i, d in enumerate(days):  # 변동성 세 단계 × 10일. 적중: 낮음 10/10, 중간 8/10, 높음 5/10
        level = i // 10
        scored[d] = {"recent_vol": (level + 1) / 1000, "in_interval": (i % 10) < (10, 8, 5)[level]}
    years = eval_report.coverage_by_year(scored)
    dec = [d for d in days if d.year == 2025]
    assert [(y, n) for y, n, _ in years] == [(2025, len(dec)), (2026, 30 - len(dec))]
    assert years[0][2] == pytest.approx(sum(scored[d]["in_interval"] for d in dec) / len(dec))
    rows = eval_report.coverage_by_volatility(scored)
    assert [(name, n, r) for name, _, _, n, r in rows] == [("낮음", 10, 1.0), ("중간", 10, 0.8), ("높음", 10, 0.5)]
    assert rows[0][1] == 0.001 and rows[-1][2] == 0.003
    assert eval_report.coverage_by_volatility({d: {"recent_vol": 0.01, "in_interval": True} for d in days}) == []


def test_recent_gap_median_uses_last_60_only():
    days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=i) for i in range(81)]
    gaps = {d: (0.5 if i < 20 else (i - 20) / 1000) for i, d in enumerate(days[:80])}  # 오래된 20개는 큰 갭
    gaps[days[80]] = 9.0  # 학습 날짜가 아님
    a2 = RecentGapMedian().fit(days[:80], gaps).predict([days[80]])[days[80]]
    recent = sorted(gaps[d] for d in days[20:80])
    assert a2 == pytest.approx((sum(recent[29:31]) / 2, 0.0059, 0.0531))  # 0~0.059 의 중앙값·10%·90% 분위
    assert GapMedian().fit(days[:80], gaps).predict([days[80]])[days[80]][2] == pytest.approx(0.5)  # A 는 옛 갭도 씀
    with pytest.raises(ValueError, match="학습 부족"):
        RecentGapMedian().fit(days[:59], gaps)


def test_eval_report_a2_price_against_a():
    """오래된 큰 갭은 A 의 구간만 넓히고 A2 는 최근 60개로만 만든다. 표에 A2 vs A, A2 vs 갭 0 이 나온다."""
    days = eval_report.business_days(datetime.date(2025, 9, 1), datetime.date(2026, 1, 30))
    label_list = [labels.Label(d, "005930", labels.READY, labels.UP, 10_100, 10_100, 10_000,
                               0.3 if d.month == 9 else 0.01, 0.01) for d in days]
    by_name = eval_report.run_price("datagokr_stock", "005930", label_list, min_train=5)
    jan = [d for d in days if d.year == 2026]
    assert set(jan) <= set(by_name["기준 A2"]) and min(by_name["기준 A2"]) >= datetime.date(2025, 12, 1)
    assert {by_name["기준 A2"][d]["high"] for d in jan} == {10_100}  # 9월 큰 갭은 최근 60개 밖
    assert {by_name["기준 A"][d]["high"] for d in jan} == {13_000}  # 확장형 창은 9월 갭이 10% 넘게 남음
    lines = eval_report.price_section(by_name, n_boot=100)
    assert any(line.startswith("| 기준 A2 vs 기준 A |") for line in lines)
    assert any(line.startswith("| 기준 A2 vs 갭 0 |") for line in lines)
    assert "| 연도 | 기준 A n | 기준 A 비율 | 기준 A2 n | 기준 A2 비율 |" in lines
