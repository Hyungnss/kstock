"""tools/mac/setup-mac.sh 점검: 문법, 토큰 처리 방식, loop 의 시각 판정.

Mac 이 없어도 돌도록 했다.
- 문법: zsh 가 있으면 zsh -n. 없으면 bash -n 으로 구문만 보고(zsh 전용 확장은 실행 때만 해석됨) 정적 점검을 더한다.
- 시각 판정: 설치 스크립트 안의 loop.sh 를 꺼내 --pick/--tick 으로 시각을 넣어 돌린다.
  loop.sh 의 판정 부분은 POSIX sh 문법만 쓰므로 zsh 가 없으면 bash 로 돌린다.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "mac" / "setup-mac.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")
SHELL = shutil.which("zsh") or shutil.which("bash")
needs_shell = pytest.mark.skipif(SHELL is None, reason="zsh 와 bash 가 모두 없음")

PREDICT, COLLECT, EVAL = "daily-predict.yml", "daily-collect.yml", "eval-report.yml"


def heredoc(name):
    """설치 스크립트가 $DIR/<name> 으로 쓰는 here-document 본문."""
    m = re.search(r"cat > \"\$DIR/%s\" <<'EOF'\n(.*?)\nEOF\n" % re.escape(name), TEXT, re.S)
    assert m, name
    return m.group(1) + "\n"


def cron_schedule():
    """crontab 줄에서 {(요일, "HH:MM"): workflow}."""
    out = {}
    for mi, hr, days, wf in re.findall(r'echo "(\d+) (\d+) \* \* ([\d-]+) /bin/zsh \$T ([\w.-]+)"', TEXT):
        lo, _, hi = days.partition("-")
        for d in range(int(lo), int(hi or lo) + 1):
            out[(d, f"{int(hr):02d}:{int(mi):02d}")] = wf
    return out


def agent_schedule():
    """--agent 의 spec 에서 {(요일, "HH:MM"): workflow}."""
    out = {}
    for _name, wf, days, times in re.findall(r'"(\w+) ([\w.-]+\.yml) ([\d,]+) ([\d: ]+)"', TEXT):
        for d in days.split(","):
            for t in times.split():
                out[(int(d), t)] = wf
    return out


EXPECTED = {(d, t): PREDICT for d in range(1, 6) for t in ("07:40", "08:10")}
EXPECTED |= {(d, t): COLLECT for d in range(1, 6) for t in ("14:20", "15:00")}
EXPECTED[(5, "15:40")] = EVAL


@pytest.fixture
def home(tmp_path):
    """가짜 HOME: loop.sh 와, 받은 workflow 이름만 적는 가짜 trigger.sh."""
    d = tmp_path / ".config" / "kstock"
    d.mkdir(parents=True)
    (d / "loop.sh").write_text(heredoc("loop.sh"), encoding="utf-8", newline="\n")
    trig = d / "trigger.sh"
    trig.write_text('#!/bin/sh\necho "$1" >> "$HOME/calls"\n', encoding="utf-8", newline="\n")
    trig.chmod(0o700)
    return tmp_path


def run_loop(home, *args):
    env = dict(os.environ, HOME=str(home))
    r = subprocess.run([SHELL, str(home / ".config" / "kstock" / "loop.sh"), *args],
                       env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def calls(home):
    f = home / "calls"
    return f.read_text().split() if f.exists() else []


# --- 문법 ---------------------------------------------------------------

def test_syntax():
    zsh = shutil.which("zsh")
    if zsh:
        r = subprocess.run([zsh, "-n", str(SCRIPT)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        for name in ("trigger.sh", "loop.sh"):
            r = subprocess.run([zsh, "-n"], input=heredoc(name), capture_output=True, text=True)
            assert r.returncode == 0, (name, r.stderr)
        return
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("zsh 와 bash 가 모두 없음")
    r = subprocess.run([bash, "-n", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_static_shape():
    raw = SCRIPT.read_bytes()
    assert b"\r" not in raw, "줄 끝은 LF 여야 함"
    assert TEXT.startswith("#!/bin/zsh\n")
    assert "\nset -eu\n" in TEXT
    # here-document 는 모두 닫혀 있고, 만들어지는 스크립트도 zsh 로 시작한다.
    assert TEXT.count("<<'EOF'") == len(re.findall(r"^EOF$", TEXT, re.M)) == 2
    for name in ("trigger.sh", "loop.sh"):
        assert heredoc(name).startswith("#!/bin/zsh\n")
    # 따옴표 짝: 주석을 뺀 각 줄에서 큰따옴표 수가 짝수.
    for line in TEXT.splitlines():
        code = line if not line.lstrip().startswith("#") else ""
        assert code.count('"') % 2 == 0, line


# --- 토큰 처리와 개인 정보 ----------------------------------------------

def test_token_handling_unchanged():
    assert "read -rs TOK" in TEXT                      # 화면에 보이지 않는 입력
    assert "umask 077" in TEXT and 'chmod 600 "$DIR/auth-header"' in TEXT
    assert "unset TOK" in TEXT
    trig = heredoc("trigger.sh")
    assert '-H @"$HOME/.config/kstock/auth-header"' in trig   # 토큰은 파일로만 넘김
    assert "TOK" not in trig and "Bearer" not in trig
    # 로그에는 시각·이름·코드만.
    logs = [ln for ln in TEXT.splitlines() if '>> "$LOG"' in ln]
    assert logs == ["echo \"$(date '+%F %T %Z') $WF $CODE\" >> \"$LOG\""]


def test_no_secret_or_personal_path():
    assert not re.search(r"github_pat_[A-Za-z0-9]", TEXT)
    assert not re.search(r"gh[pousr]_[A-Za-z0-9]{20,}", TEXT)
    assert "/Users/" not in TEXT and "/home/" not in TEXT
    # 경로는 모두 $HOME 기준.
    assert 'DIR="$HOME/.config/kstock"' in TEXT


# --- 시각 판정 ----------------------------------------------------------

def test_schedules_agree():
    assert cron_schedule() == EXPECTED
    assert agent_schedule() == EXPECTED


@needs_shell
def test_pick_matches_schedule(home):
    times = sorted({t for _, t in EXPECTED} | {"07:39", "08:11", "15:39", "15:41", "00:00"})
    for d in range(1, 8):
        for t in times:
            assert run_loop(home, "--pick", str(d), t) == EXPECTED.get((d, t), ""), (d, t)


@needs_shell
@pytest.mark.parametrize("day,dow,hm,want", [
    ("2026-12-11", "5", "15:40", [EVAL]),      # 금 15:40 주간 비교표
    ("2026-12-10", "4", "15:40", []),          # 목요일에는 없음
    ("2026-12-12", "6", "07:40", []),          # 주말
    ("2026-12-07", "1", "07:40", [PREDICT]),
    ("2026-12-07", "1", "15:00", [COLLECT]),
    ("2026-12-07", "1", "07:41", []),
])
def test_tick(home, day, dow, hm, want):
    run_loop(home, "--tick", day, dow, hm)
    assert calls(home) == want


@needs_shell
def test_tick_once_per_day(home):
    for _ in range(3):  # 30초 간격이라 같은 분에 두세 번 깬다
        run_loop(home, "--tick", "2026-12-11", "5", "15:40")
    assert calls(home) == [EVAL]
    run_loop(home, "--tick", "2026-12-18", "5", "15:40")
    assert calls(home) == [EVAL, EVAL]
    assert (home / ".config" / "kstock" / "loop.done").read_text().split("\n")[:2] == [
        "2026-12-11 15:40", "2026-12-18 15:40"]


def test_loop_uses_local_clock():
    loop = heredoc("loop.sh")
    assert 'tick "$(date +%F)" "$(date +%u)" "$(date +%H:%M)"' in loop
    assert "sleep 30" in loop
