"""정답 라벨 시험. 임시 DB 와 손으로 넣은 값만 쓴다."""

import datetime

import pytest

from kstock import labels, store
from kstock.availability import KST, datagokr_available_at

D = datetime.date
SRC = "datagokr_stock"


def kst(*args):
    return datetime.datetime(*args, tzinfo=KST)


@pytest.fixture
def conn(tmp_path):
    conn = store.connect(tmp_path / "k.sqlite")
    prices = {  # 날짜: (시가, 종가)
        D(2026, 9, 22): (100, 100), D(2026, 9, 23): (101, 200),  # 9/24~25 추석 휴장
        D(2026, 9, 28): (210, 190), D(2026, 9, 29): (190, 195), D(2026, 9, 30): (194, 196),
        D(2026, 10, 1): (0, 196),  # 거래정지 등으로 시가 0
    }
    rows = [{"code": "005930", "base_date": d, "open": o, "high": o, "low": o, "close": c, "volume": 1,
             "available_at": datagokr_available_at(d)} for d, (o, c) in prices.items()]
    store.save_prices(conn, SRC, rows, kst(2026, 10, 5, 9, 0))
    return conn


LATE = kst(2026, 10, 5, 9, 0)


def test_up_down_flat_against_previous_business_day_close(conn):
    up = labels.make_label(conn, SRC, "005930", D(2026, 9, 28), LATE)  # 직전 거래일은 9/23 (추석 건너뜀)
    assert (up.status, up.direction, up.prev_close, up.open, up.close) == ("완료", "오름", 200, 210, 190)
    assert up.gap_rate == pytest.approx(0.05) and up.close_rate == pytest.approx(-0.05)
    flat = labels.make_label(conn, SRC, "005930", D(2026, 9, 29), LATE)
    assert (flat.direction, flat.gap_rate) == ("보합", 0.0)  # 시가 190 = 전날 종가 190
    assert labels.make_label(conn, SRC, "005930", D(2026, 9, 30), LATE).direction == "내림"  # 194 < 195
    assert labels.direction(0.001, threshold=0.002) == "보합"


def test_holiday_makes_no_label(conn):
    assert labels.make_label(conn, SRC, "005930", D(2026, 9, 24), LATE) is None
    days = [D(2026, 9, 23), D(2026, 9, 24), D(2026, 9, 25), D(2026, 9, 28)]
    assert [label.date for label in labels.make_labels(conn, SRC, "005930", days, LATE)] == [D(2026, 9, 23), D(2026, 9, 28)]


def test_pending_until_available(conn):
    x = D(2026, 9, 28)  # 9/28 값 공개 = 9/29 13:00
    assert labels.make_label(conn, SRC, "005930", x, kst(2026, 9, 29, 12, 59)).status == "대기"  # 값은 DB 에 있어도
    assert labels.make_label(conn, SRC, "005930", x, kst(2026, 9, 29, 13, 0)).status == "완료"
    no_row = D(2026, 10, 2)  # 공개 = 10/6(화) 13:00 (10/5 개천절 대체 휴장)
    assert labels.make_label(conn, SRC, "005930", no_row, kst(2026, 10, 6, 12, 59)).status == "대기"  # 아직 공개 전
    assert labels.make_label(conn, SRC, "005930", no_row, kst(2026, 10, 6, 13, 0)).status == "없음"  # 지났는데 없음


def test_gap_beyond_price_limit_needs_check(conn):
    rows = [{"code": "000660", "base_date": d, "open": o, "high": o, "low": o, "close": c, "volume": 1,
             "available_at": datagokr_available_at(d)} for d, o, c in
            [(D(2026, 9, 23), 50000, 50000), (D(2026, 9, 28), 1000, 1010)]]  # 50:1 액면분할 같은 날
    store.save_prices(conn, SRC, rows, LATE)
    split = labels.make_label(conn, SRC, "000660", D(2026, 9, 28), LATE)
    assert (split.status, split.direction, split.gap_rate) == ("확인 필요", None, pytest.approx(-0.98))
    store.save_prices(conn, "datagokr_index", rows, LATE)  # 지수에는 적용하지 않음
    assert labels.make_label(conn, "datagokr_index", "000660", D(2026, 9, 28), LATE).direction == "내림"


@pytest.mark.parametrize("code,open_,expected", [("000001", 13000, "오름"), ("000002", 7000, "내림")])
def test_exact_price_limit_is_ready(conn, code, open_, expected):
    rows = [{"code": code, "base_date": d, "open": o, "high": o, "low": o, "close": o, "volume": 1,
             "available_at": datagokr_available_at(d)} for d, o in [(D(2026, 9, 23), 10000), (D(2026, 9, 28), open_)]]
    store.save_prices(conn, SRC, rows, LATE)  # 상·하한가 시가: 13000/10000 - 1 은 부동소수로 0.30 보다 큼
    label = labels.make_label(conn, SRC, code, D(2026, 9, 28), LATE)
    assert (label.status, label.direction) == ("완료", expected)


def test_missing_and_bad_values(conn):
    assert labels.make_label(conn, SRC, "005930", D(2026, 9, 22), LATE).status == "없음"  # 전 거래일 9/21 없음
    assert labels.make_label(conn, SRC, "005930", D(2026, 10, 1), LATE).status == "없음"  # 시가 0
    with pytest.raises(ValueError, match="시간대"):
        labels.make_label(conn, SRC, "005930", D(2026, 9, 28), datetime.datetime(2026, 10, 5))


def save(conn, source, code, rows):
    store.save_prices(conn, source, [{"code": code, "base_date": d, "open": o, "high": o, "low": o, "close": c,
                                      "volume": 1, "base_price": b, "available_at": datagokr_available_at(d)}
                                     for d, o, c, b in rows], LATE)


def test_base_price_marks_adjusted_day(conn):
    x = D(2026, 9, 28)
    save(conn, SRC, "000003", [(D(2026, 9, 23), 10000, 10000, None), (x, 9900, 9950, 9800)])  # 배당락: 기준가 9800
    adjusted = labels.make_label(conn, SRC, "000003", x, LATE)
    assert (adjusted.status, adjusted.direction, adjusted.open) == ("확인 필요", None, 9900)  # 갭 -1% 라도
    save(conn, SRC, "000004", [(D(2026, 9, 23), 10000, 10000, None), (x, 9900, 9950, 10000)])  # 기준가 = 전날 종가
    assert labels.make_label(conn, SRC, "000004", x, LATE).direction == "내림"
    save(conn, "datagokr_index", "000003", [(D(2026, 9, 23), 10000, 10000, None), (x, 9900, 9950, 9800)])
    assert labels.make_label(conn, "datagokr_index", "000003", x, LATE).status == "완료"  # 지수에는 적용 안 함
