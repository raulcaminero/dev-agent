import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest
from devagent.core.git_manager import GitManager, PRSummary


def test_git_manager_init(tmp_path):
    gm = GitManager(project_root=tmp_path, target_branch="main", branch_prefix="test-ai/")
    assert gm.target_branch == "main"
    assert gm.branch_prefix == "test-ai/"


def test_git_manager_publish_pr_no_remote(tmp_path):
    gm = GitManager(project_root=tmp_path)
    pr = PRSummary(
        branch_name="test-ai/task",
        title="feat: test task",
        body="Body content",
        is_draft=False,
    )
    with patch.object(gm, "_run_git", return_value=""):
        # Without remote origin, it saves the local file and exits cleanly
        gm.publish_pr(pr)
        pr_file = tmp_path / ".devagent" / "PULL_REQUEST.md"
        assert pr_file.exists()
        assert "Title: feat: test task" in pr_file.read_text(encoding="utf-8")


def test_git_manager_publish_pr_with_remote_and_gh(tmp_path):
    gm = GitManager(project_root=tmp_path)
    pr = PRSummary(
        branch_name="test-ai/task",
        title="feat: test task",
        body="Body content",
        is_draft=False,
    )

    mock_push = MagicMock(returncode=0, stdout="", stderr="")
    mock_gh_res = MagicMock(returncode=0, stdout="https://github.com/org/repo/pull/1", stderr="")

    with patch.object(gm, "_run_git", return_value="origin"), \
         patch.object(gm, "_run_git_proc", return_value=mock_push) as mock_run_push, \
         patch("shutil.which", return_value="/usr/bin/gh"), \
         patch("subprocess.run", return_value=mock_gh_res):
        
        gm.publish_pr(pr)
        mock_run_push.assert_called_once_with("push", "-u", "origin", "test-ai/task")
        assert pr.pr_url == "https://github.com/org/repo/pull/1"


def test_git_manager_secret_leak_blocked(tmp_path):
    gm = GitManager(project_root=tmp_path)

    # 1. Simulating an API key in git diff
    with patch.object(gm, "get_diff", return_value="+ OPENAI_API_KEY = 'sk-abcdef1234567890abcdef1234567890'"), \
         patch.object(gm, "_run_git", return_value="M app.py"):
        
        leaks = gm.check_secret_leaks()
        assert len(leaks) >= 1
        assert "OpenAI / Claude Secret Key" in leaks[0]
        
        # Commit must be blocked
        committed = gm.commit_all("feat: add key")
        assert committed is False

    # 2. Clean diff should pass
    with patch.object(gm, "get_diff", return_value="+ def calculate(): return 42"), \
         patch.object(gm, "_run_git", return_value="M app.py"), \
         patch.object(gm, "_run_git_proc") as mock_proc:
        
        leaks = gm.check_secret_leaks()
        assert len(leaks) == 0
        committed = gm.commit_all("feat: clean code")
        assert committed is True


def test_git_manager_discard_uncommitted_changes(tmp_path):
    gm = GitManager(project_root=tmp_path)
    with patch.object(gm, "_run_git") as mock_git:
        gm.discard_uncommitted_changes()
        assert mock_git.call_count == 2
        mock_git.assert_any_call("reset", "--hard", "HEAD")
        mock_git.assert_any_call("clean", "-fd")


