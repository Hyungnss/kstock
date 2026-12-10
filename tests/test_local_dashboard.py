"""local_dashboard 시험. 가짜 숫자로 만든 임시 기록 폴더와 DB 만 쓴다."""

import datetime
import http.client
import json
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import local_dashboard as ld  # noqa: E402
import local_dashboard_data as data  # noqa: E402
from kstock import store  # noqa: E402
from kstock.availability import KST, datagokr_available_at, is_business_day, previous_business_day  # noqa: E402
from test_dashboard import make_records, write  # noqa: E402

NOW = datetime.datetime(2026, 12, 10, 14, 30, tzinfo=KST)
FETCHED = datetime.datetime(2026, 12, 10, 13, 30, tzinfo=KST)
CSP = re.compile(r"^default-src 'none'; script-src 'nonce-([A-Za-z0-9_-]{16,})'; style-src 'unsafe-inline'; img-src data:$")


def fake_rows(code, start, end, base):
    """가짜 일봉. 갭과 등락은 날짜 순번으로 정한 작은 값. 기준가(base_price)는 전날 종가."""
    rows, day, prev, i = [], start, base, 0
    while day <= end:
        if is_business_day(day):
            open_ = round(prev * (1 + ((i * 37) % 11 - 5) / 1000))
            close = round(open_ * (1 + ((i * 53) % 13 - 6) / 1000))
            rows.append({"code": code, "base_date": day, "open": open_, "high": max(open_, close) + 3,
                         "low": min(open_, close) - 3, "close": close, "volume": 1000 + i, "base_price": prev,
                         "available_at": datagokr_available_at(day)})
            prev, i = close, i + 1
        day += datetime.timedelta(days=1)
    return rows


def make_db(root):
    with store.connect(root / "data" / "kstock.sqlite") as conn:  # 005930 은 12-09 까지, 코스피는 12-08 까지
        store.save_prices(conn, "datagokr_stock", fake_rows("005930", datetime.date(2026, 5, 4),
                                                            datetime.date(2026, 12, 9), 70_000), FETCHED)
        store.save_prices(conn, "datagokr_index", fake_rows("코스피", datetime.date(2026, 5, 4),
                                                            datetime.date(2026, 12, 8), 2_500), FETCHED)
    conn.close()


@pytest.fixture
def records(tmp_path):
    root = tmp_path / "records"
    make_records(root)
    make_db(root)
    return root


@pytest.fixture
def server(records, tmp_path):
    bt = data.load_backtest(records, tmp_path / "cache", NOW)
    srv = ld.make_server(records, 0, now=NOW, backtest=bt)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port, records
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


def page_data(body):
    """페이지의 인라인 스크립트에 든 DATA JSON."""
    return json.loads(re.search(r"const DATA = (.*?);\n", body).group(1))


def test_pages_respond(server):
    base, _ = server
    for path in ("/", "/target/005930", "/target/%EC%BD%94%EC%8A%A4%ED%94%BC", "/target/000660", "/reports"):
        status, body = get(base, path)
        assert status == 200 and "<canvas" not in body  # 차트는 스크립트가 만든다
        d = page_data(body)
        assert [t["code"] for t in d["ticker"]] == ["코스피", "코스닥", "005930", "000660", "042700"]
        assert [t["name"] for t in d["ticker"]] == ["코스피", "코스닥", "삼성전자", "SK하이닉스", "한미반도체"]
    assert page_data(get(base, "/")[1])["target"]["code"] == "코스피"
    assert page_data(get(base, "/reports")[1])["target"] is None
    assert "eval-20261210.md" in get(base, "/reports")[1]


def test_target_data_real_and_backtest_are_separate(server):
    base, _ = server
    t = page_data(get(base, "/target/005930")[1])["target"]
    assert t["candles"][0][0] == "2026-05-04" and t["candles"][-1][0] == "2026-12-09"
    assert list(t["real"]) == ["2026-12-10"] and t["real"]["2026-12-10"]["src"] == "real"
    a2 = t["real"]["2026-12-10"]["기준 A2"]
    # 기록의 전날 종가 71,000 과 갭 0 → 호가 단위 가격 71,000, 구간 -1.41%·+1.27% → 70,000·71,900
    assert (a2["prob"], a2["open"], a2["low"], a2["high"]) == (0.452, 71_000, 70_000, 71_900)
    assert t["bt"] and all(p["src"] == "bt" and set(p) <= {"src", "기준 A", "기준 A2"} for p in t["bt"].values())
    assert sum("기준 A2" in p for p in t["bt"].values()) and sum("기준 A" in p for p in t["bt"].values())
    assert max(t["bt"]) < "2026-12-10" and not set(t["bt"]) & set(t["real"])  # 실제 기록 시작 전만, 겹치지 않음
    # 12-10 14:30 이면 다음 거래일은 12-11(기록 없음 → 미리보기), 마지막 일봉(12-09)과 사이의 12-10 은 시세 미공개
    assert t["next"]["date"] == "2026-12-11" and t["next"]["src"] == "preview" and t["pending"] == ["2026-12-10"]
    assert t["next"]["pred"]["src"] == "preview" and {"기준 A", "기준 A2"} <= set(t["next"]["pred"])
    opens = {c[0]: c[1] for c in t["candles"]}
    scored = {d: p["기준 A2"] for d, p in t["bt"].items() if "err" in p.get("기준 A2", {})}
    assert scored and all(isinstance(p["inside"], bool) for p in scored.values())
    for d, p in scored.items():  # 오차 = (실제 - 예상) / 실제 × 100
        assert p["err"] == pytest.approx((opens[d] - p["open"]) / opens[d] * 100)
    names = {s["name"] for s in t["stats"]["real"]}, {s["name"] for s in t["stats"]["bt"]}
    assert names == ({"기준 A", "기준 A2"}, {"기준 A", "기준 A2"})
    # 코스피: 12-08 까지만 있어 12-09·12-10 이 시세 미공개, 12-10 실제 기록은 전날 종가를 몰라 갭 % 만
    k = page_data(get(base, "/target/%EC%BD%94%EC%8A%A4%ED%94%BC")[1])["target"]
    assert k["pending"] == ["2026-12-09", "2026-12-10"] and k["next"]["date"] == "2026-12-11"
    real = k["real"]["2026-12-10"]["기준 A"]
    assert real["gap"] == 0.001 and real["open"] is None and real["low"] is None
    ticker = {x["code"]: x for x in page_data(get(base, "/")[1])["ticker"]}
    assert ticker["005930"]["next"]["src"] == "preview" and ticker["005930"]["next"]["date"] == "2026-12-11"


@pytest.mark.parametrize("now, expected", [
    ("2026-12-10T08:59+09:00", "2026-12-10"),  # 거래일 시가 전이면 오늘
    ("2026-12-10T09:00+09:00", "2026-12-11"),
    ("2026-12-10T14:30+09:00", "2026-12-11"),
    ("2026-12-11T20:00+09:00", "2026-12-14"),  # 금요일 저녁 → 월요일
    ("2026-12-12T08:00+09:00", "2026-12-14"),  # 토요일
    ("2026-12-24T16:00+09:00", "2026-12-28"),  # 성탄절(휴장)과 주말을 건너뜀
])
def test_next_target_day(now, expected):
    assert data.next_target_day(datetime.datetime.fromisoformat(now)).isoformat() == expected


def test_next_slot_uses_real_record_then_preview_same_as_predict_today(records):
    import predict_today
    conn = data.connect(records)
    try:
        morning = datetime.datetime(2026, 12, 10, 8, 0, tzinfo=KST)  # 12-10 기록이 있는 날 시가 전
        slot = data.next_slot(records, conn, "005930", data.real_predictions(records, conn, "005930", morning), morning)
        assert slot["date"] == "2026-12-10" and slot["src"] == "real" and slot["pred"]["기준 A2"]["prob"] == 0.452
        slot = data.next_slot(records, conn, "005930", {}, NOW)
        x = datetime.date(2026, 12, 11)
        entry = predict_today.predict_target(conn, "datagokr_stock", "005930", x,
                                             datetime.datetime(2026, 12, 11, 7, 40, tzinfo=KST), ["A", "A2"])
        for name in ("기준 A", "기준 A2"):  # predict_today 와 같은 값(시간 규칙·학습 마감 그대로)
            f = slot["pred"][name]
            assert f["prob"] == entry["prob_up"][name]
            assert (f["gap"], f["glow"], f["ghigh"]) == tuple(entry["price"][name][k] for k in ("gap", "low", "high"))
            assert f["open"] is None  # 12-10 종가는 아직 공개 전 → 갭 % 만
    finally:
        conn.close()


def test_backtest_uses_only_data_known_at_month_start(records, tmp_path):
    """10월 과거 재현은 9월 마지막 거래일(embargo)과 그 뒤 값이 바뀌어도 같고, 그 전 학습 값이 바뀌면 달라진다."""
    oct_day = datetime.date(2026, 10, 15)
    last_sep = previous_business_day(datetime.date(2026, 10, 1))

    def forecast(mutate=None):
        db = tmp_path / f"copy-{mutate}.sqlite"
        shutil.copy(records / "data" / "kstock.sqlite", db)
        with sqlite3.connect(db) as conn:
            if mutate:
                conn.execute("UPDATE raw_prices SET open = open * 1.5 WHERE code='005930' AND date=?", (mutate,))
            result = data.backtest(conn, "005930", NOW, datetime.date(2026, 12, 10))
        conn.close()
        f = result[oct_day.isoformat()]["기준 A2"]
        return f["prob"], f["gap"], f["glow"], f["ghigh"]

    base = forecast()
    assert forecast(last_sep.isoformat()) == base  # 10월 첫 T0 에는 아직 모르는 정답
    assert forecast(oct_day.isoformat()) == base  # 예측하는 날 자신
    assert forecast(previous_business_day(last_sep).isoformat()) != base  # 학습에 든 날


def test_backtest_cache_is_outside_records(records, tmp_path, monkeypatch):
    before = sorted(p.relative_to(records) for p in records.rglob("*"))
    cache = tmp_path / "cache"
    first = data.load_backtest(records, cache, NOW)
    assert len(list(cache.glob("backtest-*.json"))) == 1
    assert sorted(p.relative_to(records) for p in records.rglob("*")) == before  # 기록 폴더는 그대로
    monkeypatch.setattr(data, "backtest", lambda *a: pytest.fail("캐시가 있으면 다시 계산하지 않는다"))
    assert data.load_backtest(records, cache, NOW) == first
    for inside in (records / ".cache", records, records / "data"):
        with pytest.raises(ValueError, match="밖"):
            data.load_backtest(records, inside, NOW)
    assert not (records / ".cache").exists()


def test_csp_nonce_is_new_per_response(server):
    base, _ = server
    nonces = []
    for _ in range(2):
        status, body, headers = get(base, "/target/005930", raw=True)
        nonce = CSP.match(headers["Content-Security-Policy"]).group(1)
        assert body.count("<script") == 1 and f"<script nonce='{nonce}'>" in body  # 인라인 스크립트 하나만
        nonces.append(nonce)
    assert nonces[0] != nonces[1]
    for path, method in (("/x", "GET"), ("/pull", "POST")):
        assert CSP.match(get(base, path, method, raw=True)[2]["Content-Security-Policy"])
    assert CSP.match(get(base, "/", host="evil.example", raw=True)[2]["Content-Security-Policy"])
    for banned in ("http://", "https://", "<link", "<img", "@import", "src="):  # 외부 리소스 없음
        assert banned not in body


def test_json_in_script_cannot_break_out(records, tmp_path):
    evil = "</script><script>alert(1)</script><!--&\u2028"
    rec = json.loads((records / "predictions/2026/2026-12-10.json").read_text(encoding="utf-8"))
    (records / "predictions/2026/2026-12-10.json").unlink()
    write(records, "predictions/2026/2026-12-10.json", dict(rec, status="미실행", reason=evil, targets={}))
    status, body = ld.render(records, "/target/005930", NOW, "N0nce", {})
    assert status == 200
    assert body.count("</script>") == 1 and body.count("<script") == 1 and "<!--" not in body
    assert "\\u003c/script\\u003e" in body and "\u2028" not in body
    assert page_data(body)["target"]["real"]["2026-12-10"]["reason"] == evil  # 값은 그대로 돌아온다
    assert ld.script_json({"a": evil}) == '{"a": "\\u003c/script\\u003e\\u003cscript\\u003ealert(1)\\u003c/script' \
                                           '\\u003e\\u003c!--\\u0026\\u2028"}'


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


def test_main_refuses_cache_inside_records(records, capsys):
    with pytest.raises(SystemExit):
        ld.main(["--records", str(records), "--cache", str(records / ".cache"), "--port", "0"])
    assert "밖" in capsys.readouterr().err
