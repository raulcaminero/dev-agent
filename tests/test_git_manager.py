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


def test_git_manager_detect_platform(tmp_path):
    # 1. Explicit platform
    gm_custom = GitManager(project_root=tmp_path, platform="gitlab")
    assert gm_custom.detect_platform() == "gitlab"

    # 2. Remote URL matching gitlab
    gm_auto = GitManager(project_root=tmp_path, platform="auto")
    with patch.object(gm_auto, "_run_git", return_value="git@gitlab.com:org/repo.git"):
        assert gm_auto.detect_platform() == "gitlab"

    # 3. Remote URL matching github
    with patch.object(gm_auto, "_run_git", return_value="https://github.com/org/repo.git"):
        assert gm_auto.detect_platform() == "github"


def test_git_manager_publish_pr_gitlab(tmp_path):
    gm = GitManager(project_root=tmp_path, platform="gitlab")
    pr = PRSummary(
        branch_name="ai-dev/fix-login",
        title="fix: resolve login bug",
        body="Body details",
        is_draft=False,
    )

    mock_push = MagicMock(returncode=0, stdout="", stderr="")
    mock_glab_res = MagicMock(returncode=0, stdout="https://gitlab.com/org/repo/-/merge_requests/42", stderr="")

    with patch.object(gm, "_run_git", return_value="origin"), \
         patch.object(gm, "_run_git_proc", return_value=mock_push) as mock_push_call, \
         patch("shutil.which", return_value="/usr/bin/glab"), \
         patch("subprocess.run", return_value=mock_glab_res) as mock_subproc:

        gm.publish_pr(pr)
        mock_push_call.assert_called_once_with("push", "-u", "origin", "ai-dev/fix-login")
        assert pr.pr_url == "https://gitlab.com/org/repo/-/merge_requests/42"
        # Check arguments passed to glab mr create
        call_args = mock_subproc.call_args[0][0]
        assert call_args[0] == "glab"
        assert call_args[1] == "mr"
        assert call_args[2] == "create"
        assert "--target-branch" in call_args
        assert "--source-branch" in call_args
        assert "--yes" in call_args



