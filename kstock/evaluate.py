"""과거 검증 지표 (계획서 5-3). 표준 라이브러리만 쓴다.

- 확률 p 는 "오른다"의 확률, 결과 o 는 1(오름)·0(내림)·None(보합). 보합인 날은 평가에서 빼고 그 수를 돌려준다.
- 주 지표는 Brier 점수(낮을수록 좋음). 보조로 방향 적중률(p >= 0.5 를 "오른다"로 봄), 보정 표.
- 두 방법 비교: 둘 다 예측한 날끼리만 짝지어 하루 손실의 차이(A - B, 음수면 A 가 나음)를 보고,
  이동 블록 부트스트랩(연속 block 일 묶음, seed 고정)으로 신뢰구간을 낸다. 구간이 0 을 넘지 않으면 "차이 없음".
"""

import random
from statistics import fmean

LOSSES = {
    "brier": lambda p, o: (p - o) ** 2,
    "miss": lambda p, o: float((p >= 0.5) != bool(o)),  # 방향을 틀리면 1
}


def _pairs(probs, outcomes):
    """(확률, 결과) 짝 목록과 보합으로 뺀 날 수. probs·outcomes 는 같은 날짜 키의 dict."""
    pairs = [(probs[d], outcomes[d]) for d in sorted(probs) if d in outcomes and outcomes[d] is not None]
    flat = sum(1 for d in probs if d in outcomes and outcomes[d] is None)
    return pairs, flat


def brier(probs, outcomes):
    pairs, _ = _pairs(probs, outcomes)
    return fmean(LOSSES["brier"](p, o) for p, o in pairs)


def hit_rate(probs, outcomes):
    pairs, _ = _pairs(probs, outcomes)
    return 1 - fmean(LOSSES["miss"](p, o) for p, o in pairs)


def calibration_table(probs, outcomes, bins=10):
    """확률 구간별 [lo, hi) (마지막 구간은 1.0 포함) 예측 수, 평균 확률, 실제 오른 비율. 빈 구간은 뺀다."""
    pairs, _ = _pairs(probs, outcomes)
    table = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        inside = [(p, o) for p, o in pairs if lo <= p < hi or (i == bins - 1 and p == 1.0)]
        if inside:
            table.append({"lo": lo, "hi": hi, "n": len(inside), "mean_prob": fmean(p for p, _ in inside),
                          "actual_rate": fmean(o for _, o in inside)})
    return table


def block_bootstrap_ci(values, block=10, n_boot=2000, seed=0, level=0.95):
    """이동 블록 부트스트랩으로 평균의 신뢰구간 (lo, hi). 블록은 연속 block 개(값이 그보다 적으면 전체)."""
    n = len(values)
    if n == 0:
        raise ValueError("값이 없습니다.")
    size = min(block, n)
    rng = random.Random(seed)
    means = []
    for _ in range(n_boot):
        sample = []
        while len(sample) < n:
            start = rng.randrange(n - size + 1)
            sample.extend(values[start:start + size])
        means.append(fmean(sample[:n]))
    means.sort()
    alpha = (1 - level) / 2
    return means[int(alpha * n_boot)], means[min(n_boot - 1, int((1 - alpha) * n_boot))]


def paired_comparison(probs_a, probs_b, outcomes, loss="brier", block=10, n_boot=2000, seed=0, level=0.95):
    """두 방법을 같은 날끼리 비교한다. 결과 dict: n, 평균 차이, 신뢰구간, 판정과 뺀 날 수.

    뺀 날 수는 둘 중 하나라도 예측한 날을 모두 설명한다: excluded(한쪽만 예측), flat(보합),
    no_outcome(정답이 아직 없음: 라벨 대기·없음·확인 필요).
    """
    predicted = set(probs_a) | set(probs_b)
    days = [d for d in sorted(set(probs_a) & set(probs_b)) if d in outcomes and outcomes[d] is not None]
    either = {d for d in predicted if d in outcomes and outcomes[d] is not None}
    flat = sum(1 for d in predicted if d in outcomes and outcomes[d] is None)
    if not days:
        raise ValueError("둘 다 예측한 날이 없습니다.")
    fn = LOSSES[loss]
    diffs = [fn(probs_a[d], outcomes[d]) - fn(probs_b[d], outcomes[d]) for d in days]
    lo, hi = block_bootstrap_ci(diffs, block, n_boot, seed, level)
    verdict = "차이 없음" if lo <= 0 <= hi else ("A 가 나음" if hi < 0 else "B 가 나음")
    return {"n": len(days), "excluded": len(either) - len(days), "flat": flat,
            "no_outcome": sum(1 for d in predicted if d not in outcomes), "mean_diff": fmean(diffs),
            "ci_low": lo, "ci_high": hi, "verdict": verdict}


def paired_loss_comparison(loss_a, loss_b, block=10, n_boot=2000, seed=0, level=0.95):
    """하루 손실 dict 두 개({날짜: 손실})를 같은 날끼리 비교한다(예측가 MAE 등). 차이 = A - B, 음수면 A 가 나음."""
    days = sorted(set(loss_a) & set(loss_b))
    if not days:
        raise ValueError("둘 다 있는 날이 없습니다.")
    diffs = [loss_a[d] - loss_b[d] for d in days]
    lo, hi = block_bootstrap_ci(diffs, block, n_boot, seed, level)
    verdict = "차이 없음" if lo <= 0 <= hi else ("A 가 나음" if hi < 0 else "B 가 나음")
    return {"n": len(days), "excluded": len(set(loss_a) ^ set(loss_b)), "mean_a": fmean(loss_a[d] for d in days),
            "mean_b": fmean(loss_b[d] for d in days), "mean_diff": fmean(diffs), "ci_low": lo, "ci_high": hi,
            "verdict": verdict}


def interval_coverage(inside, target=0.8, block=10, n_boot=2000, seed=0, level=0.95):
    """구간 적중 비율({날짜: 안에 들었는지})이 target 에 가까운지. 블록 부트스트랩 구간이 target 을 품으면 '맞음'."""
    days = sorted(inside)
    if not days:
        raise ValueError("값이 없습니다.")
    values = [float(inside[d]) for d in days]
    lo, hi = block_bootstrap_ci(values, block, n_boot, seed, level)
    verdict = "맞음" if lo <= target <= hi else ("구간이 좁음" if hi < target else "구간이 넓음")
    return {"n": len(days), "rate": fmean(values), "ci_low": lo, "ci_high": hi, "verdict": verdict}
