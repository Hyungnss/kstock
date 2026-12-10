"""local_dashboard 시험. 가짜 숫자로 만든 임시 기록 폴더만 쓴다."""

import datetime
import http.client
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import local_dashboard as ld  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at  # noqa: E402
from test_dashboard import make_records  # noqa: E402

NOW = datetime.datetime(2026, 12, 10, 14, 30, tzinfo=KST)


def row(code, day, open_, close):
    return {"code": code, "base_date": day, "open": open_, "high": open_, "low": open_, "close": close, "volume": 1,
            "base_price": close, "available_at": datagokr_available_at(day)}


@pytest.fixture
def server(tmp_path):
    make_records(tmp_path)
    with store.connect(tmp_path / "data" / "kstock.sqlite") as conn:  # 12-07(월) 종가 100 → 12-08 시가 102 (갭 +2%)
        store.save_prices(conn, "datagokr_stock", [row("005930", datetime.date(2026, 12, 7), 100, 100),
                                                   row("005930", datetime.date(2026, 12, 8), 102, 101)],
                          datetime.datetime(2026, 12, 9, 13, 30, tzinfo=KST))
    conn.close()
    srv = ld.make_server(tmp_path, 0, now=NOW)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port, tmp_path
    srv.shutdown()
    srv.server_close()


def get(port, path, method="GET", host=None):
    """127.0.0.1 의 시험 서버에만 붙는다(conftest 의 urlopen 차단과 별개). 303 이면 Location 을 따라간다."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers={"Host": host} if host else {})
        res = conn.getresponse()
        body = res.read().decode("utf-8")
        if res.status == 303:
            return get(port, res.getheader("Location"))
        return res.status, body
    finally:
        conn.close()


def test_index_page(server):
    base, _ = server
    status, body = get(base, "/")
    assert status == 200 and "오늘 예측 2026-12-10(목)" in body
    assert "005930 삼성전자" in body and "000660 SK하이닉스" in body and "042700 한미반도체" in body
    assert "<td>기준 A</td><td>61.0%</td><td>+0.28%</td><td>71,200원</td>" in body  # 기록의 전날 종가로 예상 시가
    assert "<td>기준 A2</td><td>-</td><td>-</td><td>-</td><td>-</td>" in body  # 코스피 A2 예측 없음
    # 누적: 품목 × 예측기
    assert "<td>005930 삼성전자</td><td>기준 A</td><td>1</td><td>100.0%</td><td>0.160</td><td>0.50% (1.00%)</td>" \
           "<td>100.0%</td><td>판단 보류</td>" in body
    assert "eval-20261210.md" in body and "briefing-2026-12-10.md" in body
    assert "새로 받기" not in body  # --pull 이 아니면 버튼 없음
    assert "http" not in body  # 외부 주소 없음


def test_target_page_has_history_and_chart(server):
    base, _ = server
    status, body = get(base, "/target/005930")
    assert status == 200 and "<h1>005930 삼성전자</h1>" in body and "<svg" in body
    assert "<td>2026-12-08(화)</td><td>60.0%</td><td>40.0%</td><td>오름</td><td>+2.00%</td>" \
           "<td>기준 A 0.50% / 기준 A2 1.50%</td><td>기준 A 안 / 기준 A2 밖</td>" in body
    assert "<td>2026-12-09(수)</td><td>-</td><td>-</td><td>미실행</td>" in body
    assert "<td>2026-12-10(목)</td><td>61.0%</td><td>45.2%</td><td>대기</td>" in body
    status, body = get(base, "/target/%EC%BD%94%EC%8A%A4%ED%94%BC")  # 코스피
    assert status == 200 and "<td>2026-12-10(목)</td><td>60.0%</td><td>-</td><td>대기</td>" in body


def test_files_and_unknown_paths(server):
    base, root = server
    status, body = get(base, "/file/reports/eval-20261210.md")
    assert status == 200 and "<pre># 표</pre>" in body
    assert get(base, "/file/reports/briefings/briefing-2026-12-10.md")[0] == 200
    for bad in ("/file/predictions/2026/2026-12-10.json", "/file/../README.md", "/target/999999", "/x"):
        assert get(base, bad)[0] == 404
    assert get(base, "/pull", "POST")[0] == 403  # --pull 이 아니면 거부
    before = sorted(p.relative_to(root) for p in root.rglob("*"))
    get(base, "/")
    assert sorted(p.relative_to(root) for p in root.rglob("*")) == before  # 기록 폴더에 아무것도 쓰지 않음


def test_other_host_is_refused(server):
    base, _ = server
    assert get(base, "/", host="evil.example") == (403, "")


def test_pull_button_runs_git_pull(server, monkeypatch, tmp_path):
    _, root = server
    calls = []
    monkeypatch.setattr(ld.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0})())
    srv = ld.make_server(root, 0, now=NOW, pull=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = srv.server_port
    try:
        assert "새로 받기" in get(base, "/")[1]
        status, body = get(base, "/pull", "POST")  # 303 → / 로 따라감
        assert status == 200 and "새로 받기 완료" in body
        assert calls == [["git", "-C", str(root), "pull", "--ff-only"]]
    finally:
        srv.shutdown()
        srv.server_close()
