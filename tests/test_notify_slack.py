"""notify_slack 시험. 로컬 가짜 HTTP 서버로 본문을 받는다. 숫자는 모두 가짜다."""

import http.server
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import eval_report  # noqa: E402
import notify_slack  # noqa: E402
from kstock.briefing import DISCLAIMER  # noqa: E402
from test_dashboard import prediction, score, write  # noqa: E402
from test_eval_report import NOW as EVAL_NOW, make_db  # noqa: E402

REAL_URLOPEN = urllib.request.urlopen  # conftest 가 막기 전의 것. 로컬 가짜 서버에만 쓴다
SECRET_PATH = "/services/T000/B000/fake-secret-path"


@pytest.fixture
def slack(monkeypatch):
    """가짜 webhook. 받은 본문을 bodies 에 모은다. status·delay 를 바꿀 수 있다."""
    state = {"bodies": [], "status": 200, "delay": 0.0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(state["delay"])
            state["bodies"].append({"path": self.path, "type": self.headers["Content-Type"],
                                    "json": json.loads(body.decode("utf-8"))})
            self.send_response(state["status"])
            self.end_headers()
            self.wfile.write(b"ok" if state["status"] == 200 else b"no_service " + SECRET_PATH.encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(urllib.request, "urlopen", REAL_URLOPEN)
    url = f"http://127.0.0.1:{server.server_address[1]}{SECRET_PATH}"
    monkeypatch.setenv(notify_slack.ENV, url)
    state["url"] = url
    yield state
    server.shutdown()
    server.server_close()


def records(root, status="예측"):
    write(root, "predictions/2026/2026-12-10.json", prediction(status))
    scored = score("2026-12-08")
    scored["targets"]["005930"]["price"]["기준 A2"]["open"] = 71_500  # 채점 파일의 예상 시가(가짜)
    write(root, "scores/2026/2026-12-08.json", scored)
    write(root, "scores/2026/2026-12-09.json", score("2026-12-09", "미실행"))
    return root


def run(capsys, *argv):
    code = notify_slack.main(list(argv))
    return code, capsys.readouterr()


def assert_no_url(out, slack):
    text = out.out + out.err
    assert "127.0.0.1" not in text and "fake-secret-path" not in text and slack["url"] not in text


# --- 전송 ---------------------------------------------------------------

def test_morning_body(tmp_path, capsys, slack):
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and "HTTP 200" in out.out
    assert_no_url(out, slack)
    [sent] = slack["bodies"]
    assert sent["path"] == SECRET_PATH and sent["type"].startswith("application/json")
    text = sent["json"]["text"]
    assert text.startswith("*kstock 아침 예측 · 2026-12-10(목)*\n오늘 시가가 어제 종가보다 오를까요?\n\n")
    assert ("*삼성전자*  ▼ 내림 예상  (오를 확률 45.2%, 장기 평균 61%)\n"
            "      시가 등락 예상 +0.00%  ·  80% 확률 범위 -1.41% ~ +1.27%") in text
    assert "*코스피*  최근 60일 예측 없음  (장기 평균 60%)\n" in text  # A2 학습 부족
    assert "_읽는 법_\n• 최근 60일 = " in text and "• 장기 평균 = " in text
    assert "기준 A" not in text and " A2 " not in text
    assert text.endswith(DISCLAIMER)
    assert "61%" not in out.out  # 화면에는 내용이 나오지 않음


def test_morning_rule_only_listed_predictors():
    """규칙 줄은 기록의 predictors 에 있는 예측기만 쓴다."""
    rec = prediction("예측")
    rec["predictors"] = ["기준 A2"]
    text = notify_slack.morning_text("2026-12-10", rec)
    assert "• 최근 60일 = " in text and "장기 평균" not in text
    rec["predictors"] = []
    assert "_읽는 법_" not in notify_slack.morning_text("2026-12-10", rec)


def test_morning_not_run(tmp_path, capsys, slack):
    run(capsys, "morning", "--records", str(records(tmp_path, "미실행")), "--date", "2026-12-10")
    assert slack["bodies"][0]["json"]["text"].splitlines() == [
        "*kstock 아침 예측 · 2026-12-10(목)*", "오늘 예측 미실행: 08:50 KST 까지 시작하지 못함", DISCLAIMER]
    run(capsys, "morning", "--records", str(tmp_path), "--date", "2026-12-11")  # 기록 파일 자체가 없음
    assert "오늘 예측 미실행: 예측 기록 없음" in slack["bodies"][1]["json"]["text"]


def test_scores_body(tmp_path, capsys, slack):
    rec = records(tmp_path)
    code, out = run(capsys, "scores", "--records", str(rec), "scores/2026/2026-12-08.json", "scores/2026/2026-12-09.json")
    assert code == 0
    assert_no_url(out, slack)
    lines = slack["bodies"][0]["json"]["text"].splitlines()
    assert lines[:7] == [
        "*kstock 채점 · 2026-12-08(화) 예측 결과*",
        "*삼성전자*  실제 ▲ 오름  |  최근 60일 ❌ 틀림 · 장기 평균 ⭕ 맞음",
        "      예상 시가 71,500원 → 실제와 1.50% 차이 (80% 범위 밖)",
        "*SK하이닉스*  확인 필요 (기준가가 조정된 날)",
        "",
        "*kstock 채점 · 2026-12-09(수)* 미실행: 예측 기록 없음(실행되지 않음)",
        "",
    ]
    # 누적은 채점 파일 전체(score_predictions.cumulative)에서. 가짜 기록은 A 적중 1/1, A2 0/1
    assert lines[7:] == ["*누적 성적* (5개 품목 합계)",
                         "• 최근 60일: 1번 중 0번 맞음 (0%, 채점 1일)", "• 장기 평균: 1번 중 1번 맞음 (100%, 채점 1일)",
                         "_120거래일이 쌓이기 전에는 운의 영향이 커서 어느 쪽이 나은지 판단하지 않습니다._",
                         DISCLAIMER]


def test_scores_nothing_new_sends_nothing(tmp_path, capsys, slack):
    code, out = run(capsys, "scores", "--records", str(records(tmp_path)))
    assert code == 0 and "보낼 내용이 없어" in out.out and slack["bodies"] == []


def test_weekly_from_real_report(tmp_path, capsys, slack):
    db, report = tmp_path / "k.sqlite", tmp_path / "eval-20261208.md"
    make_db(db)
    assert eval_report.main(["--db", str(db), "--out", str(report), "--now", EVAL_NOW, "--n-boot", "200"]) == 0
    capsys.readouterr()
    code, out = run(capsys, "weekly", "--report", str(report))
    assert code == 0
    lines = slack["bodies"][0]["json"]["text"].splitlines()
    assert lines[0] == "*kstock 주간 비교표* (eval-20261208.md)"
    assert "*코스피*  자료 없음" in lines
    samsung = "\n".join(lines[lines.index("*삼성전자*"):lines.index("*삼성전자*") + 5])
    for part in ("실제 오른 날 ", "맞힌 비율 최근 60일 ", " · 장기 평균 ", "확률 정확도: ", "80% 범위 적중 최근 60일 "):
        assert part in samsung, part
    assert lines[-1] == DISCLAIMER


def test_weekly_parses_known_lines():
    report = "\n".join([
        "# 1단계 비교표", "## 000660", "", "시가 갭 오른 날 비율(보합 제외): 0.5500 (11/20일). 설명",
        "| 기준 A2 | 10 | 9 | 0.2500 | 0.4444 | 1 |", "| 기준 A | 10 | 9 | 0.2400 | 0.5556 | 0 |",
        "| 동전 던지기 | 10 | 9 | 0.2500 | 0.5556 | 0 |",
        "짝 비교 (Brier, A = 기준 A2, B = 기준 A, 차이 = A - B)", "", "| n | 평균 차이 |",
        "|---|---|", "| 9 | 0.0100 | [-0.0100, 0.0300] | 차이 없음 | 1 | 0 | 0 |",
        "짝 비교 (Brier, A = 기준 A2, B = 동전 던지기, 차이 = A - B)", "",
        "| 9 | -0.0100 | [-0.0200, -0.0010] | A 가 나음 | 1 | 0 | 0 |",
        "| 기준 A vs 갭 0 | 9 | 0.7000 | 0.7100 | -0.0100 | [-0.02, 0.00] | 차이 없음 |",
        "| 기준 A | 9 | 0.7778 | [0.5000, 1.0000] | 맞음 |", "| 기준 A2 | 9 | 0.6667 | [0.3000, 0.9000] | 구간이 좁음 |"])
    text = notify_slack.weekly_text("eval-x.md", report)
    assert ("*SK하이닉스*\n      실제 오른 날 55%\n      맞힌 비율 최근 60일 44% · 장기 평균 56%\n"
            "      확률 정확도: 차이 없음\n"
            "      80% 범위 적중 최근 60일 67%(구간이 좁음) · 장기 평균 78%(맞음)") in text



@pytest.mark.parametrize("verdict, shown", [("A 가 나음", "최근 60일이 나음"), ("B 가 나음", "장기 평균이 나음"),
                                            ("차이 없음", "차이 없음")])
def test_weekly_pair_verdict_named(verdict, shown):
    """비교표의 A/B(= A2/A)를 슬랙에서는 예측기 이름으로 쓴다."""
    report = "\n".join([
        "## 000660", "짝 비교 (Brier, A = 기준 A2, B = 기준 A, 차이 = A - B)", "",
        f"| 9 | 0.0300 | [0.0100, 0.0500] | {verdict} | 1 | 0 | 0 |"])
    text = notify_slack.weekly_text("eval-x.md", report)
    assert f"*SK하이닉스*\n      확률 정확도: {shown}\n" in text
    line = text.split("*SK하이닉스*")[1].split("\n\n")[0]
    assert " B " not in line


def test_score_target_reasons():
    no_pred = {"label_status": "완료", "direction": "내림", "predictions": {}, "reason": "T 에 알던 값이 없음"}
    assert notify_slack._score_target("코스피", no_pred) == "*코스피*  실제 ▼ 내림  |  예측 없음 (T 에 알던 값이 없음)"
    del no_pred["reason"]
    assert notify_slack._score_target("코스피", no_pred) == "*코스피*  실제 ▼ 내림  |  예측 없음"
    assert notify_slack._score_target("코스닥", {"label_status": "대기"}) == "*코스닥*  대기"


# --- 건너뜀·실패 --------------------------------------------------------

def test_no_url_skips(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv(notify_slack.ENV, raising=False)
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and "건너뜁니다" in out.out
    monkeypatch.setenv(notify_slack.ENV, "   ")
    assert run(capsys, "weekly", "--report", str(tmp_path / "없음.md"))[0] == 0  # 빈 값도 건너뜀(파일도 안 읽음)


def test_http_error_is_warning_only(tmp_path, capsys, slack):
    slack["status"] = 404
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and out.out.strip() == "경고: 슬랙 전송 실패 (HTTP 404)."
    assert_no_url(out, slack)


def test_timeout_is_warning_only(tmp_path, capsys, slack, monkeypatch):
    monkeypatch.setattr(notify_slack, "TIMEOUT", 0.3)
    slack["delay"] = 1.5
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and out.out.startswith("경고: 슬랙 전송 실패")
    assert_no_url(out, slack)


def test_connection_refused_is_warning_only(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", REAL_URLOPEN)
    monkeypatch.setenv(notify_slack.ENV, "http://127.0.0.1:9/services/secret-xyz")  # 닫힌 포트
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and out.out.startswith("경고: 슬랙 전송 실패") and "secret-xyz" not in out.out + out.err


def test_bad_url_and_broken_input(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv(notify_slack.ENV, "ftp://example.invalid/secret-abc")
    code, out = run(capsys, "morning", "--records", str(records(tmp_path)), "--date", "2026-12-10")
    assert code == 0 and "형식이 맞지 않아" in out.out and "secret-abc" not in out.out + out.err
    write(tmp_path, "scores/2026/2026-12-10.json", "{깨진 json")
    code, out = run(capsys, "scores", "--records", str(tmp_path), "scores/2026/2026-12-10.json")
    assert code == 0 and out.out.startswith("경고: 슬랙 메시지를 만들지 못했습니다")


def test_morning_reference_price():
    """전날 종가가 없으면 마지막 종가로 '참고 가격'(날짜 표시), 있으면 '예상 시가'. 숫자는 가짜."""
    rec = prediction("예측")
    entry = rec["targets"]["005930"]
    entry["price"]["기준 A2"] = {"gap": 0.01, "low": -0.02, "high": 0.03}
    entry["prev_close"], entry["last_close"] = None, {"date": "2026-12-08", "close": 70_000.0}
    text = notify_slack.morning_text("2026-12-10", rec)
    assert "      참고 가격 약 70,700원  ·  80% 범위 68,600 ~ 72,100원  (12-08 종가 기준)" in text
    assert "• 참고 가격 = 아침에 가진 마지막 종가" in text
    entry["prev_close"] = 70_000.0
    text = notify_slack.morning_text("2026-12-10", rec)
    assert "      예상 시가 70,700원  ·  80% 범위 68,600 ~ 72,100원\n" in text
    assert "참고 가격" not in text
    entry["prev_close"], entry["last_close"] = None, None  # 옛 기록(last_close 없음)은 % 만
    assert "원  ·  80% 범위" not in notify_slack.morning_text("2026-12-10", rec).split("*삼성전자*")[1].split("*")[0]
