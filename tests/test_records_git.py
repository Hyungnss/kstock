"""기록 저장소 커밋·push 시험. 임시 git 저장소(bare origin)만 쓴다."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import records_git  # noqa: E402


def run_git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def clone_dir(origin, path):
    """워크플로처럼 git init + origin 만 둔 빈 폴더."""
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    run_git(path, "remote", "add", "origin", str(origin))
    return path


@pytest.fixture
def origin(tmp_path):
    path = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return path


def write_db(repo, data):
    path = repo / records_git.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_first_commit_then_new_commit_on_top(origin, tmp_path):
    first_run = clone_dir(origin, tmp_path / "a")
    assert records_git.prepare_branch(first_run) == "empty"
    write_db(first_run, b"v1")
    first = records_git.commit_and_push(first_run, "first")
    assert run_git(origin, "rev-parse", "main") == first
    assert run_git(origin, "ls-tree", "-r", "--name-only", "main") == "data/kstock.sqlite"
    assert records_git.commit_and_push(first_run, "same") is None  # 바뀐 것 없음

    next_run = clone_dir(origin, tmp_path / "b")  # 새 runner 처럼 빈 폴더에서 다시 시작
    assert records_git.prepare_branch(next_run) == "existing"
    assert (next_run / records_git.DB_PATH).read_bytes() == b"v1"
    write_db(next_run, b"v2")
    second = records_git.commit_and_push(next_run, "second")
    assert run_git(origin, "rev-list", "--count", "main") == "2" and run_git(origin, "rev-parse", "main~1") == first
    assert run_git(origin, "log", "-1", "--format=%an", "main") == "kstock-backfill" and second


def test_push_rejected_is_not_retried(origin, tmp_path):
    ours = clone_dir(origin, tmp_path / "ours")
    records_git.prepare_branch(ours)
    write_db(ours, b"v1")
    records_git.commit_and_push(ours, "first")
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", "main", str(origin), str(other)], check=True)
    (other / "note.txt").write_text("x", encoding="utf-8")
    run_git(other, "add", "note.txt")
    run_git(other, "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "-m", "other")
    run_git(other, "push", "-q", "origin", "HEAD:main")
    theirs = run_git(origin, "rev-parse", "main")
    write_db(ours, b"v2")  # ours 는 other 의 커밋을 모른 채 커밋
    with pytest.raises(records_git.RecordsGitError, match="git push 실패"):
        records_git.commit_and_push(ours, "late")
    assert run_git(origin, "rev-parse", "main") == theirs  # 남의 커밋은 그대로(force 없음)


def test_git_error_hides_url(tmp_path):
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    with pytest.raises(records_git.RecordsGitError, match="git checkout 실패") as info:  # 네트워크 없이 주소가 든 오류
        records_git.git(repo, "checkout", "https://example.invalid/x/kstock-records.git")
    assert "://" not in str(info.value) and "<URL>" in str(info.value)


def test_diff_error_is_not_taken_as_change(tmp_path, monkeypatch):
    monkeypatch.setattr(records_git, "git", lambda repo, *args: "")
    monkeypatch.setattr(records_git.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 128))
    with pytest.raises(records_git.RecordsGitError, match="git diff 실패 \\(종료 코드 128\\)"):
        records_git.commit_and_push(tmp_path, "m")
