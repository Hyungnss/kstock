"""기록 저장소(kstock-records)에 DB 파일을 새 커밋 하나로 더해 일반 push 한다(scripts/backfill.py 가 쓴다).

- force push, reset 등 히스토리를 바꾸는 명령은 쓰지 않는다. 기록 저장소는 보호 규칙을 걸 수 없어 코드로만 지킨다.
- push 가 거절되면 다시 시도하지 않고 RecordsGitError 로 끝낸다.
- origin 에 main 이 없으면(빈 저장소) 첫 커밋이 main 이 된다.
- 인증은 이 코드가 다루지 않는다. kstock-records 워크플로의 actions/checkout 이 남긴 GITHUB_TOKEN(contents: write)을 쓴다.
"""

import re
import subprocess
from pathlib import Path

DB_PATH = Path("data") / "kstock.sqlite"
BRANCH = "main"
BOT = ("kstock-backfill", "41898282+github-actions[bot]@users.noreply.github.com")


class RecordsGitError(Exception):
    pass


def git(repo, *args):
    """git 명령을 돌린다. 실패하면 마지막 오류 줄(주소는 가림)만 담아 RecordsGitError."""
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        reason = re.sub(r"\w+://\S+", "<URL>", lines[-1]) if lines else ""
        raise RecordsGitError(f"git {args[0]} 실패 (종료 코드 {done.returncode}): {reason}")
    return done.stdout.strip()


def prepare_branch(repo):
    """origin 의 main 을 받아 그 위에서 시작한다. origin 이 비어 있으면 첫 커밋을 만들 main 을 준비한다.

    돌려주는 값: "existing"(이어서) 또는 "empty"(첫 커밋).
    """
    git(repo, "fetch", "origin")
    if git(repo, "ls-remote", "--heads", "origin", BRANCH):
        if git(repo, "branch", "--list", BRANCH):
            git(repo, "checkout", BRANCH)
            git(repo, "merge", "--ff-only", f"origin/{BRANCH}")  # 앞으로만 감기. 갈라졌으면 실패
        else:
            git(repo, "checkout", "-b", BRANCH, f"origin/{BRANCH}")
        return "existing"
    git(repo, "symbolic-ref", "HEAD", f"refs/heads/{BRANCH}")  # 빈 저장소: 첫 커밋이 main 이 된다
    return "empty"


def commit_and_push(repo, message, path=DB_PATH):
    """path 를 새 커밋 하나로 더해 일반 push 한다. 바뀐 것이 없으면 커밋하지 않고 None, 있으면 커밋 해시."""
    git(repo, "add", "--", Path(path).as_posix())
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--quiet"]).returncode
    if diff == 0:
        return None
    if diff != 1:  # 0 = 바뀐 것 없음, 1 = 바뀜. 그 밖은 git 오류
        raise RecordsGitError(f"git diff 실패 (종료 코드 {diff})")
    git(repo, "-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}", "commit", "-q", "-m", message)
    git(repo, "push", "origin", f"HEAD:refs/heads/{BRANCH}")  # force 없음. 거절되면 예외로 끝남(다시 시도 안 함)
    return git(repo, "rev-parse", "HEAD")
