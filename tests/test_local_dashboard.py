"""local_dashboard 시험. 가짜 숫자로 만든 임시 기록 폴더만 쓴다."""

import datetime
import http.client
import socket
import sys
import threading
import time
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


def get(port, path, method="GET", host=None, headers=None, raw=False):
    """127.0.0.1 의 시험 서버에만 붙는다(conftest 의 urlopen 차단과 별개). 303 이면 Location 을 따라간다.

    raw 면 (상태, 본문, 응답 헤더) 를 돌려준다."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers={**({"Host": host} if host else {}), **(headers or {})})
        res = conn.getresponse()
        body = res.read().decode("utf-8")
        if res.status == 303:
            return get(port, res.getheader("Location"), raw=raw)
        return (res.status, body, res.headers) if raw else (res.status, body)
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
    monkeypatch.setattr(ld, "git_pull", lambda records: calls.append(records) or "새로 받기 완료")
    srv = ld.make_server(root, 0, now=NOW, pull=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = srv.server_port
    try:
        assert "새로 받기" in get(base, "/")[1]
        status, body = get(base, "/pull", "POST", headers={"Origin": f"http://127.0.0.1:{base}",
                                                          "Sec-Fetch-Site": "same-origin"})  # 303 → / 로 따라감
        assert status == 200 and "새로 받기 완료" in body
        assert calls == [root]
        # 같은 출처가 아니거나 출처 표시가 없으면 git pull 을 부르지 않는다
        for headers in ({}, {"Origin": "http://evil.example"}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                        {"Origin": f"http://127.0.0.1:{base}", "Sec-Fetch-Site": "cross-site"},
                        {"Origin": f"http://localhost:{base}"}):  # Host 는 127.0.0.1 → 다른 출처
            assert get(base, "/pull", "POST", headers=headers)[0] == 403
        assert get(base, "/pull", "POST", headers={"Sec-Fetch-Site": "same-origin"})[0] == 200
        assert len(calls) == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_git_pull_command_and_missing_git(monkeypatch, tmp_path):
    seen = {}

    class FakeProc:
        def __init__(self, cmd, **kw):
            seen.update(kw, cmd=cmd)

        def wait(self, timeout=None):
            return 0

    with monkeypatch.context() as m:  # 이 안에서만 가짜 Popen
        m.setattr(ld.subprocess, "Popen", FakeProc)
        assert ld.git_pull(tmp_path) == "새로 받기 완료"
        assert seen["cmd"] == ["git", "-C", str(tmp_path), "pull", "--ff-only"]
        assert all(seen[k] is ld.subprocess.DEVNULL for k in ("stdin", "stdout", "stderr"))  # 파이프 없음
        assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert ld.git_pull(tmp_path, cmd=["kstock-no-such-command-xyz"]) == "새로 받기 실패 (git 을 찾을 수 없음)"


GRANDPARENT = """
import subprocess, sys
# 손자: 출력(상속)을 쥔 채 오래 살다가, 끝까지 살아남으면 표시 파일을 남긴다
subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(3); open(sys.argv[1], 'w').write('alive')", sys.argv[1]])
import time; time.sleep(30)
"""


def test_git_pull_timeout_kills_process_tree(tmp_path):
    """실제 프로세스: 자식이 손자를 띄우고 멈춰 있어도 timeout 에 돌아오고, 손자까지 끝낸다."""
    marker = tmp_path / "grandchild-alive"
    start = time.monotonic()
    msg = ld.git_pull(tmp_path, cmd=[sys.executable, "-c", GRANDPARENT, str(marker)], timeout=1)
    assert msg == "새로 받기 실패 (1초 안에 끝나지 않음)"
    assert time.monotonic() - start < 10
    time.sleep(4)  # 손자가 살아 있었다면 3초 뒤 표시 파일을 남겼을 것
    assert not marker.exists()


def test_idle_connection_does_not_block_other_requests(server):
    base, _ = server
    idle = socket.create_connection(("127.0.0.1", base))  # 브라우저의 미리 열어 둔 연결처럼 아무것도 보내지 않음
    try:
        start = time.monotonic()
        assert get(base, "/")[0] == 200
        assert time.monotonic() - start < 5
    finally:
        idle.close()


def test_every_response_has_csp(server):
    base, _ = server
    for path, method in (("/", "GET"), ("/target/005930", "GET"), ("/x", "GET"), ("/pull", "POST")):
        _, _, headers = get(base, path, method, raw=True)
        assert headers["Content-Security-Policy"] == "default-src 'none'; style-src 'unsafe-inline'"
    _, _, headers = get(base, "/", host="evil.example", raw=True)
    assert headers["Content-Security-Policy"] == "default-src 'none'; style-src 'unsafe-inline'"
    # 그래프는 인라인 SVG 요소(CSP 의 img-src 와 무관)이고 외부 참조·스크립트·style 속성 밖 리소스가 없다
    body = get(base, "/target/005930")[1]
    assert "<svg" in body and "<polyline" in body and "<circle" in body
    for banned in ("<script", "<img", "<link", "src=", "url(", "xlink:href", "@import"):
        assert banned not in body
