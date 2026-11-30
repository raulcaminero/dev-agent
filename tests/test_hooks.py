from pathlib import Path
from unittest.mock import patch
import pytest
from devagent.core.hooks import HookManager


def test_hook_install_non_git_dir(tmp_path: Path):
    mgr = HookManager(tmp_path)
    # No .git directory
    assert mgr.install() is False


def test_hook_install_and_uninstall(tmp_path: Path):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()

    mgr = HookManager(tmp_path)
    assert mgr.install() is True

    hook_file = git_dir / "hooks" / "pre-commit"
    assert hook_file.exists()
    assert "devagent hook scan" in hook_file.read_text(encoding="utf-8")

    # Uninstall
    assert mgr.uninstall() is True
    assert not hook_file.exists()

    # Second uninstall when already removed
    assert mgr.uninstall() is False


def test_hook_scan_clean(tmp_path: Path):
    mgr = HookManager(tmp_path)
    with patch("devagent.core.hooks.GitManager.check_secret_leaks", return_value=[]), \
         patch("devagent.core.hooks.GitManager._run_git", return_value=""):
        success, errors = mgr.scan()
        assert success is True
        assert len(errors) == 0


def test_hook_scan_detects_secret(tmp_path: Path):
    mgr = HookManager(tmp_path)
    with patch("devagent.core.hooks.GitManager.check_secret_leaks", return_value=["OpenAI / Claude Secret Key (sk-...)"]), \
         patch("devagent.core.hooks.GitManager._run_git", return_value=""):
        success, errors = mgr.scan()
        assert success is False
        assert any("Fuga de Secreto" in err for err in errors)


def test_hook_scan_detects_python_syntax_error(tmp_path: Path):
    mgr = HookManager(tmp_path)
    bad_py = tmp_path / "broken.py"
    bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")

    with patch("devagent.core.hooks.GitManager.check_secret_leaks", return_value=[]), \
         patch("devagent.core.hooks.GitManager._run_git", return_value="broken.py"):
        success, errors = mgr.scan()
        assert success is False
        assert any("Error de Sintaxis en broken.py" in err for err in errors)


def test_hook_scan_detects_json_syntax_error(tmp_path: Path):
    mgr = HookManager(tmp_path)
    bad_json = tmp_path / "invalid.json"
    bad_json.write_text("{ broken: true, }", encoding="utf-8")

    with patch("devagent.core.hooks.GitManager.check_secret_leaks", return_value=[]), \
         patch("devagent.core.hooks.GitManager._run_git", return_value="invalid.json"):
        success, errors = mgr.scan()
        assert success is False
        assert any("Error de Sintaxis JSON en invalid.json" in err for err in errors)
