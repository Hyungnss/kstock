"""평가 지표 시험. 손으로 계산할 수 있는 작은 예시만 쓴다."""

import pytest

from kstock import evaluate

# 날짜 대신 1~5 를 쓴다. 4 는 보합.
OUT = {1: 1, 2: 0, 3: 0, 4: None, 5: 1}
A = {1: 0.8, 2: 0.4, 3: 0.6, 4: 0.7}
B = {1: 0.5, 2: 0.5, 3: 0.5, 5: 0.5}


def test_brier_and_hit_rate_by_hand():
    # A: (0.2² + 0.4² + 0.6²) / 3 = (0.04 + 0.16 + 0.36) / 3, 보합인 4 는 뺌
    assert evaluate.brier(A, OUT) == pytest.approx(0.56 / 3)
    assert evaluate.hit_rate(A, OUT) == pytest.approx(2 / 3)  # 1 맞음, 2 맞음, 3 틀림(0.6 → 오름)
    assert evaluate.brier(B, OUT) == pytest.approx(0.25)
    assert evaluate.hit_rate(B, OUT) == pytest.approx(0.5)  # 0.5 는 "오른다": 1·5 맞음, 2·3 틀림


def test_calibration_table():
    probs = {1: 0.05, 2: 0.15, 3: 0.12, 4: 1.0, 5: 0.95}
    table = evaluate.calibration_table(probs, {1: 0, 2: 1, 3: 0, 4: 1, 5: 0}, bins=10)
    assert [(r["lo"], r["n"]) for r in table] == [(0.0, 1), (0.1, 2), (0.9, 2)]  # 1.0 은 마지막 구간
    assert table[1]["mean_prob"] == pytest.approx(0.135) and table[1]["actual_rate"] == 0.5
    assert table[2]["actual_rate"] == 0.5


def test_block_bootstrap():
    assert evaluate.block_bootstrap_ci([0.1] * 30) == pytest.approx((0.1, 0.1))  # 값이 모두 같으면 구간도 한 점
    values = [1, 2, 3, 4]
    assert evaluate.block_bootstrap_ci(values, block=4) == (2.5, 2.5)  # 블록 = 전체 → 늘 원래 평균
    first = evaluate.block_bootstrap_ci(list(range(50)), block=5, seed=1)
    assert first == evaluate.block_bootstrap_ci(list(range(50)), block=5, seed=1)  # seed 고정이면 같음
    assert first[0] < 24.5 < first[1]
    with pytest.raises(ValueError):
        evaluate.block_bootstrap_ci([])


def test_paired_comparison_only_common_days():
    r = evaluate.paired_comparison(A, B, OUT, block=1, n_boot=200)
    # 둘 다 예측한 날: 1, 2, 3 (4 는 보합, 5 는 B 만). 하루 차이 = A 손실 - B 손실
    # 1: 0.04 - 0.25, 2: 0.16 - 0.25, 3: 0.36 - 0.25 → 평균 (-0.21 - 0.09 + 0.11) / 3
    assert (r["n"], r["excluded"], r["flat"]) == (3, 1, 1)
    assert r["mean_diff"] == pytest.approx(-0.19 / 3)
    assert r["ci_low"] <= r["mean_diff"] <= r["ci_high"]
    assert r["verdict"] == "차이 없음"  # 하루씩 뽑으면 (0.11 이 많이 뽑힌) 양수 평균이 7/27 확률로 나와 구간이 0 을 넘음
    # 블록 2: 뽑을 수 있는 묶음은 [-0.21, -0.09], [-0.09, 0.11] 뿐이라 3개를 채운 평균은 모두 음수
    assert evaluate.paired_comparison(A, B, OUT, block=2, n_boot=200)["verdict"] == "A 가 나음"
    sure = evaluate.paired_comparison({d: 1.0 for d in range(20)}, {d: 0.5 for d in range(20)}, {d: 1 for d in range(20)})
    assert sure["verdict"] == "A 가 나음" and sure["ci_high"] == pytest.approx(-0.25)
    with_pending = evaluate.paired_comparison({**A, 6: 0.5}, B, OUT, block=1)  # 6 은 정답 없음(대기)
    assert (with_pending["n"], with_pending["excluded"], with_pending["flat"], with_pending["no_outcome"]) == (3, 1, 1, 1)
    with pytest.raises(ValueError, match="둘 다 예측한 날이 없습니다"):
        evaluate.paired_comparison({1: 0.5}, {2: 0.5}, OUT)
    miss = evaluate.paired_comparison(A, B, OUT, loss="miss", block=3)
    assert miss["mean_diff"] == pytest.approx((0 - 0 + 0 - 1 + 1 - 1) / 3)  # 1: 둘 다 맞음, 2: B 틀림, 3: 둘 다 틀림
