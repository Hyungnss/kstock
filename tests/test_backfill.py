"""backfill 스크립트 시험. 가짜 transport 와 임시 git 저장소(bare origin)만 쓴다. 커밋·push 규칙은 test_records_git.py."""

import datetime
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import backfill  # noqa: E402
from kstock.availability import KST  # noqa: E402
from kstock.sources import datagokr  # noqa: E402

KEY = "FAKE+KEY/abc=="
NOW = datetime.datetime(2026, 12, 8, 9, 0, tzinfo=KST)  # 마지막 공개일 = 12/4
TREASURY = (Path(__file__).parent / "fixtures" / "treasury" / "202611.xml").read_text(encoding="utf-8")
EMPTY_FEED = "<feed xmlns='http://www.w3.org/2005/Atom'/>"
PRICES = ("87654.3", "87655.1", "87601.9", "87700.2", "4321987")  # 로그에 나오면 안 되는 값


def run_git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repos(tmp_path):
    origin, records = tmp_path / "origin.git", tmp_path / "records"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", str(records)], check=True)
    run_git(records, "remote", "add", "origin", str(origin))
    return origin, records


def kr_transport(days):
    """요청한 대상의 days(YYYYMMDD) 중 기간 안의 날마다 한 행을 돌려준다."""
    def transport(url, timeout):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        target = q.get("idxNm") or q.get("likeSrtnCd")
        rows = []
        for day in days:
            if q["beginBasDt"] <= day < q["endBasDt"]:
                row = {"basDt": day, "mkp": PRICES[0], "hipr": PRICES[1], "lopr": PRICES[2], "clpr": PRICES[3],
                       "trqu": PRICES[4], "vs": "0"}
                row.update({"idxNm": target} if "idxNm" in q else {"srtnCd": target, "itmsNm": "가짜"})
                rows.append(row)
        return json.dumps({"response": {"header": {"resultCode": "00"},
                                        "body": {"totalCount": len(rows), "items": {"item": rows} if rows else ""}}})
    return transport


def treasury_transport(url, timeout):
    return TREASURY if "202611" in url else EMPTY_FEED


def run(records, capsys, transport, begin="2026-11-02", end="2026-12-04", treasury=treasury_transport):
    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=transport, sleep=lambda s: None,
                                     now=lambda: NOW)
    code = backfill.main(["--repo", str(records), "--begin", begin, "--end", end], client=client,
                         treasury_transport=treasury, now=NOW, sleep=lambda s: None)
    out = capsys.readouterr()
    return code, out.out + out.err


def test_first_commit_then_continue_on_top(repos, capsys):
    origin, records = repos
    code, text = run(records, capsys, kr_transport(["20261201"]))
    assert code == 0 and "빈 저장소(첫 커밋)" in text
    for secret in (*PRICES, "FAKE", "serviceKey", "http"):  # 공개 로그에 값·키·주소 없음
        assert secret not in text
    assert "코스피: 행 1, inserted 1, unchanged 0, revised 0, 호출 1회" in text
    assert "미 국채 금리: 행 28, inserted 28, unchanged 0, revised 0, 호출 2회" in text  # 11·12월, 2일 × 14 만기
    first = run_git(origin, "rev-parse", "main")
    assert f"커밋 {first}" in text and run_git(origin, "ls-tree", "-r", "--name-only", "main") == "data/kstock.sqlite"

    code, text = run(records, capsys, kr_transport(["20261201"]))  # 같은 자료: 바뀐 것 없음
    assert code == 0 and "바뀐 것이 없어 커밋하지 않았습니다." in text and "unchanged 1" in text

    code, text = run(records, capsys, kr_transport(["20261201", "20261202"]))  # 하루 더: 기존 DB 위에 이어서
    assert code == 0 and "기록 저장소 이어서" in text and "005930: 행 2, inserted 1, unchanged 1, revised 0" in text
    assert run_git(origin, "rev-list", "--count", "main") == "2" and run_git(origin, "rev-parse", "main~1") == first


def test_dashboard_in_same_commit(repos, capsys):
    origin, records = repos
    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=kr_transport(["20261201"]),
                                     sleep=lambda s: None, now=lambda: NOW)
    args = ["--repo", str(records), "--begin", "2026-11-02", "--end", "2026-12-04", "--dashboard"]
    assert backfill.main(args, client=client, treasury_transport=treasury_transport, now=NOW, sleep=lambda s: None) == 0
    files = run_git(origin, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert files == ["README.md", "data/kstock.sqlite"] and run_git(origin, "rev-list", "--count", "main") == "1"
    assert "기준일: 2026-12-08(화)" in (records / "README.md").read_text(encoding="utf-8")
    assert backfill.main(args, client=client, treasury_transport=treasury_transport, now=NOW, sleep=lambda s: None) == 0
    assert run_git(origin, "rev-list", "--count", "main") == "1"  # 같은 날 다시: README 도 그대로라 커밋 없음
    capsys.readouterr()


def test_dashboard_failure_still_commits_data(repos, capsys, monkeypatch):
    origin, records = repos
    import dashboard
    monkeypatch.setattr(dashboard, "build_dashboard", lambda *a: 1 / 0)
    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=kr_transport(["20261201"]),
                                     sleep=lambda s: None, now=lambda: NOW)
    args = ["--repo", str(records), "--begin", "2026-11-02", "--end", "2026-12-04", "--dashboard"]
    assert backfill.main(args, client=client, treasury_transport=treasury_transport, now=NOW, sleep=lambda s: None) == 0
    assert "대시보드 갱신 실패: ZeroDivisionError" in capsys.readouterr().err
    assert run_git(origin, "ls-tree", "-r", "--name-only", "main") == "data/kstock.sqlite"


def test_failed_target_still_commits_and_exits_1(repos, capsys):
    origin, records = repos
    code, text = run(records, capsys, lambda u, t: "<broken")
    assert code == 1 and "코스피: 행 0, inserted 0, unchanged 0, revised 0, 호출 1회, 실패 DataGoKrError" in text
    assert "미 국채 금리: 행 28, inserted 28" in text and run_git(origin, "rev-list", "--count", "main") == "1"


def test_years_without_holiday_list_stop_before_any_call(repos, capsys):
    calls = []
    code, text = run(repos[1], capsys, lambda u, t: calls.append(u), begin="2018-12-28", end="",
                     treasury=lambda u, t: calls.append(u))
    assert code == 2 and calls == [] and "KRX 휴장일 목록이 없는 해가 있습니다: [2018]" in text



def test_unexpected_error_keeps_type_only_and_commits(repos, capsys):
    origin, records = repos

    def boom(url, timeout):
        raise RuntimeError(f"{PRICES[0]} {url}")  # 글에 값·주소가 있어도 남지 않아야 함

    code, text = run(records, capsys, boom)
    assert code == 1 and "코스피: 행 0, inserted 0, unchanged 0, revised 0, 호출 1회, 실패 RuntimeError" in text
    assert "042700: 행 0" in text and "미 국채 금리: 행 28, inserted 28" in text  # 다음 대상으로 넘어감
    assert PRICES[0] not in text and "http" not in text
    assert run_git(origin, "rev-list", "--count", "main") == "1"  # 받은 만큼 커밋


def test_daily_window_and_holiday_skip(repos, capsys, monkeypatch):
    D = datetime.date
    assert backfill.business_days_back(D(2026, 12, 4), 10) == D(2026, 11, 23)
    assert backfill.business_days_back(D(2026, 10, 5), 1) == D(2026, 10, 2)  # 10-05 개천절 대체 휴장
    origin, records = repos
    client = datagokr.DataGoKrClient(environ={"DATA_GO_KR_KEY": KEY}, transport=kr_transport(["20261123", "20261120"]),
                                     sleep=lambda s: None, now=lambda: NOW)
    code = backfill.main(["--repo", str(records), "--last-business-days", "10", "--skip-holiday"], client=client,
                         treasury_transport=treasury_transport, now=NOW, sleep=lambda s: None)
    text = capsys.readouterr().out
    assert code == 0 and "기간 2026-11-23 ~ 2026-12-04" in text and "코스피: 행 1, inserted 1" in text  # 11-20 은 창 밖

    monkeypatch.delenv("DATA_GO_KR_KEY", raising=False)  # 휴장일에는 키도 git 도 쓰지 않음
    holiday = datetime.datetime(2026, 12, 25, 14, 10, tzinfo=KST)
    assert backfill.main(["--repo", str(records), "--last-business-days", "10", "--skip-holiday"], now=holiday) == 0
    assert "KRX 휴장일이라 하지 않습니다" in capsys.readouterr().out
    assert run_git(origin, "rev-list", "--count", "main") == "1"
    with pytest.raises(SystemExit):
        backfill.parse_args(["--repo", "r", "--last-business-days", "0"])
