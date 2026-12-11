"""슬랙 알림 (Incoming Webhook). 기록 저장소 workflow 가 부른다.

    python scripts/notify_slack.py morning --records records --date 2026-12-11
    python scripts/notify_slack.py scores --records records scores/2026/2026-12-11.json [...]
    python scripts/notify_slack.py weekly --report records/reports/eval-20261211.md

- 주소는 환경변수 SLACK_WEBHOOK_URL 에서만 읽는다. 없으면 '건너뜀'을 출력하고 종료 코드 0.
- 주소는 어디에도 출력하지 않는다(성공·실패·오류 메시지 모두). 실패하면 경고 한 줄만 내고 종료 코드 0
  (알림 실패로 workflow 를 실패시키지 않는다). 메시지 내용(확률·가격)도 화면에 내지 않는다.
- 표준 라이브러리 urllib 로 JSON {"text": ...} 을 POST 한다. 시간 제한 10초.
- 중복 방지는 부르는 쪽(workflow)이 한다: 새 커밋이 생겼을 때만, 새로 생긴 채점 파일만 넘긴다.
- 메시지(Slack mrkdwn, 표 대신 줄 단위). 끝에 '참고 정보이며 투자 판단은 본인이 합니다.'
  1. morning: 예측일, 판단 규칙 한 줄, 대상별(한글 이름) 기준 A2·A 의 '시가가 전날 종가보다 높을 확률', 예상 갭 %, A2 80% 구간.
     미실행이면 '오늘 예측 미실행: 이유' 한 줄.
  2. scores: 넘겨받은 새 채점 파일마다 대상별 실제 방향, 예측기별 적중, 예상 시가 오차 %, 구간 안/밖.
     그 뒤에 누적 적중률(채점 일수). 넘겨받은 파일이 없으면 보내지 않는다.
  3. weekly: 비교표(eval_report.py 결과)에서 대상별 오른 날 비율, A2·A 적중률, 짝 비교 판정(A2/A 이름으로), 80% 구간 적중.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import score_predictions  # noqa: E402
from kstock.briefing import DISCLAIMER, INDEX_CODES, PROB_LABEL, _day, _missing, _num, _pct  # noqa: E402

ENV = "SLACK_WEBHOOK_URL"
TIMEOUT = 10
NAMES = {"코스피": "코스피", "코스닥": "코스닥", "005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체"}
MAIN, OTHER = "기준 A2", "기준 A"
SHORT = {MAIN: "A2", OTHER: "A"}
RULE = {MAIN: "A2 는 50% 이상이면 '오름' 예측",
        OTHER: "A 는 확률과 상관없이 늘 '오름'(A 의 확률은 지금까지 오른 날 비율)"}
# 비교표 짝 비교(A = 기준 A2, B = 기준 A)의 판정을 슬랙에서 바로 읽히게 바꾼다
PAIR_VERDICT = {"A 가 나음": "A2 가 나음", "B 가 나음": "A 가 나음", "차이 없음": "차이 없음"}


def _name(code):
    return NAMES.get(code, code)


def _gap(g):
    return f"{g * 100:+.2f}%"


# --- 메시지 ---------------------------------------------------------------

def morning_text(x, prediction):
    """아침 예측 메시지. prediction 은 predictions/YYYY/X.json 내용(없으면 None)."""
    head = f"*kstock 아침 예측* {_day(x)}"
    if prediction is None or prediction.get("status") != "예측":
        status = "미실행" if prediction is None else prediction.get("status", "미실행")
        reason = "예측 기록 없음" if prediction is None else prediction.get("reason") or "이유 없음"
        return "\n".join([head, f"오늘 예측 {status}: {reason}", DISCLAIMER])
    names = [n for n in (MAIN, OTHER) if n in prediction.get("predictors", [])]
    lines = [head, f"{PROB_LABEL} ({' · '.join(SHORT[n] for n in names)})"]
    if names:  # 기록의 predictors 에 있는 예측기 규칙만
        lines.append("판단: " + ", ".join(RULE[n] for n in names) + ".")
    for code, entry in prediction.get("targets", {}).items():
        probs = entry.get("prob_up", {})
        if all(probs.get(n) is None for n in names):
            lines.append(f"• *{_name(code)}*: {_missing(entry)}")
            continue
        parts = [" · ".join(f"{SHORT[n]} {_pct(probs.get(n))}" for n in names)]
        prices = entry.get("price") or {}
        gaps = [f"{SHORT[n]} {_gap(prices[n]['gap'])}" for n in names if prices.get(n)]
        if gaps:
            parts.append("예상 갭 " + " · ".join(gaps))
        if prices.get(MAIN):
            parts.append(f"A2 80% 구간 {_gap(prices[MAIN]['low'])} ~ {_gap(prices[MAIN]['high'])}")
        lines.append(f"• *{_name(code)}*: " + " | ".join(parts))
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def _price_text(code, s):
    unit = "" if code in INDEX_CODES else "원"
    head = f"예상 시가 {_num(s['open'], code)}{unit}, " if s.get("open") is not None else ""
    return f"{head}실제 시가 대비 오차 {s['abs_err_pct']:.2f}% (80% 구간 {'안' if s['in_interval'] else '밖'})"


def _why(target):
    reason = target.get("reason")
    return f" ({reason})" if reason else ""


def _score_target(code, target):
    if target.get("label_status") != "완료":
        return f"• *{_name(code)}*: {target.get('label_status') or '채점 못 함'}{_why(target)}"
    parts = []
    for name in (MAIN, OTHER):
        p = target.get("predictions", {}).get(name)
        if p is None:
            continue
        if p.get("prob_up") is None:
            parts.append(f"{SHORT[name]} 예측 없음")
        elif p.get("hit") is None:
            parts.append(f"{SHORT[name]} 보합(채점 제외)")
        else:
            parts.append(f"{SHORT[name]} {'적중' if p['hit'] else '빗나감'}")
    price = (target.get("price") or {}).get(MAIN)
    if price:
        parts.append(f"A2 {_price_text(code, price)}")
    return f"• *{_name(code)}*: 실제 {target['direction']} → " + (", ".join(parts) or "예측 없음" + _why(target))


def scores_text(scores, cumulative):
    """새 채점 메시지. scores 는 새로 생긴 채점 파일 내용 목록, cumulative 는 score_predictions.cumulative()."""
    lines = ["*kstock 채점*"]
    for score in sorted(scores, key=lambda s: s["x"]):
        if score.get("status") != "채점":
            lines.append(f"{_day(score['x'])} {score.get('status')}: {score.get('reason') or '이유 없음'}")
            continue
        lines.append(f"{_day(score['x'])}")
        lines += [_score_target(code, t) for code, t in score.get("targets", {}).items()]
    for name in (MAIN, OTHER):
        total = (cumulative or {}).get(name, {}).get("전체")
        if total is None:
            lines.append(f"누적 ({SHORT[name]}): 채점된 날 없음")
        else:
            lines.append(f"누적 ({SHORT[name]}): 적중률 {total['hit_rate'] * 100:.0f}% "
                         f"(채점 {total['days']}일, {total['verdict']})")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


_UP = re.compile(r"^시가 갭 오른 날 비율\(보합 제외\): ([\d.]+)")
_ROW = re.compile(r"^\| (기준 A2?) \| (\d+) \| (\d+) \| ([\d.]+|-) \| ([\d.]+|-) \|")
_PAIR = re.compile(r"^짝 비교 \(Brier, A = 기준 A2, B = 기준 A,")
_PAIR_ROW = re.compile(r"^\| \d+ \| [-\d.]+ \| \[[^]]*\] \| ([^|]+) \|")
_COV = re.compile(r"^\| (기준 A2?) \| (\d+) \| ([\d.]+) \| \[[^]]*\] \| ([^|]+) \|")


def weekly_text(report_name, report):
    """비교표 마크다운에서 대상별 핵심 몇 줄. 형식은 scripts/eval_report.py 가 만든 것."""
    sections, cur, in_pair = {}, None, False
    for line in report.splitlines():
        if line.startswith("## "):
            cur = sections.setdefault(line[3:].strip(), {})
            in_pair = False
            continue
        if cur is None:
            continue
        if m := _UP.match(line):
            cur["up"] = float(m.group(1))
        elif _PAIR.match(line):
            in_pair = True
        elif in_pair and (m := _PAIR_ROW.match(line)):
            cur["pair"] = m.group(1).strip()
            in_pair = False
        elif m := _COV.match(line):
            cur.setdefault("cov", {})[m.group(1)] = (float(m.group(3)), m.group(4).strip())
        elif (m := _ROW.match(line)) and m.group(5) != "-":
            cur.setdefault("hit", {})[m.group(1)] = float(m.group(5))
    lines = [f"*kstock 주간 비교표* ({report_name}, 과거 재현)"]
    for code, s in sections.items():
        if not s:
            lines.append(f"• *{_name(code)}*: 자료 없음")
            continue
        parts = []
        if "up" in s:
            parts.append(f"오른 날 {s['up'] * 100:.0f}%")
        hit = s.get("hit", {})
        if hit:
            parts.append("적중률 " + " · ".join(f"{SHORT[n]} {hit[n] * 100:.0f}%" for n in (MAIN, OTHER) if n in hit))
        if "pair" in s:
            parts.append(f"A2 vs A(Brier): {PAIR_VERDICT.get(s['pair'], s['pair'])}")
        cov = s.get("cov", {})
        if cov:
            parts.append("80% 구간 " + " · ".join(f"{SHORT[n]} {cov[n][0] * 100:.0f}%({cov[n][1]})"
                                                for n in (MAIN, OTHER) if n in cov))
        lines.append(f"• *{_name(code)}*: " + " | ".join(parts))
    if len(lines) == 1:
        lines.append("요약할 대상이 없습니다. 비교표 파일을 직접 보세요.")
    lines.append("기준 A 는 늘 '오름'이라 적중률은 50% 가 아니라 오른 날 비율과 비교합니다.")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


# --- 전송 -----------------------------------------------------------------

def send(text, url):
    """보내고 결과 한 줄을 돌려준다. 주소·응답 본문·예외 문구는 결과에 넣지 않는다."""
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1:")):
        return "경고: SLACK_WEBHOOK_URL 형식이 맞지 않아 보내지 않았습니다."
    body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return f"슬랙으로 보냈습니다 (HTTP {resp.status})."
    except urllib.error.HTTPError as e:
        return f"경고: 슬랙 전송 실패 (HTTP {e.code})."
    except urllib.error.URLError as e:
        return f"경고: 슬랙 전송 실패 ({type(e.reason).__name__})."
    except Exception as e:  # 시간 초과 등. 문구에 주소가 들어갈 수 있어 종류만 낸다
        return f"경고: 슬랙 전송 실패 ({type(e).__name__})."


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build(args):
    """보낼 글. 보낼 것이 없으면 None."""
    if args.kind == "morning":
        x = datetime.date.fromisoformat(args.date)
        path = args.records / "predictions" / f"{x.year:04d}" / f"{x.isoformat()}.json"
        return morning_text(x.isoformat(), _load(path) if path.exists() else None)
    if args.kind == "scores":
        if not args.files:
            return None
        scores = [_load(args.records / f) for f in args.files]
        return scores_text(scores, score_predictions.cumulative(args.records))
    return weekly_text(args.report.name, args.report.read_text(encoding="utf-8"))


def parse_args(argv):
    parser = argparse.ArgumentParser(description="슬랙 Incoming Webhook 알림 (주소는 SLACK_WEBHOOK_URL).")
    sub = parser.add_subparsers(dest="kind", required=True)
    m = sub.add_parser("morning", help="아침 예측")
    m.add_argument("--records", type=Path, required=True)
    m.add_argument("--date", required=True, help="예측일 YYYY-MM-DD")
    s = sub.add_parser("scores", help="새 채점")
    s.add_argument("--records", type=Path, required=True)
    s.add_argument("files", nargs="*", help="새로 생긴 채점 파일(records 기준 경로)")
    w = sub.add_parser("weekly", help="주간 비교표 요약")
    w.add_argument("--report", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    url = os.environ.get(ENV, "").strip()
    if not url:
        print(f"{ENV} 가 없어 슬랙 알림을 건너뜁니다.")
        return 0
    try:
        text = build(args)
    except Exception as e:  # 알림 때문에 workflow 를 실패시키지 않는다
        print(f"경고: 슬랙 메시지를 만들지 못했습니다 ({type(e).__name__}).")
        return 0
    if text is None:
        print("보낼 내용이 없어 건너뜁니다.")
        return 0
    print(send(text, url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
