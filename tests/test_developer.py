import pytest
from pathlib import Path
from devagent.agents.developer import DeveloperAgent, FileChange
from devagent.core.llm_router import LLMRouter


def test_resolve_safe_path(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    # Valid internal paths
    safe = agent._resolve_safe_path("src/index.ts")
    assert safe is not None
    assert tmp_path in safe.parents

    # Path traversal attempts
    unsafe1 = agent._resolve_safe_path("../../secrets.env")
    assert unsafe1 is None

    unsafe2 = agent._resolve_safe_path("../other_folder/file.txt")
    assert unsafe2 is None


def test_syntax_validation(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    # Valid python
    assert agent.validate_syntax("models.py", "def add(a, b):\n    return a + b\n") is None

    # Invalid python
    err_py = agent.validate_syntax("models.py", "def add(a, b\n    return a + b\n")
    assert err_py is not None
    assert "Error de sintaxis Python" in err_py

    # Valid JSON
    assert agent.validate_syntax("data.json", '{"name": "agent", "version": 1}') is None

    # Invalid JSON
    err_json = agent.validate_syntax("data.json", '{"name": "agent", "version": }')
    assert err_json is not None
    assert "JSON inválido" in err_json


def test_apply_changes_write_and_delete(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    # 1. Write file
    change_write = FileChange(
        file_path="utils/math.py",
        action="write",
        content="def multiply(x, y):\n    return x * y\n",
    )
    agent.apply_changes([change_write])

    target = tmp_path / "utils" / "math.py"
    assert target.exists()
    assert "def multiply" in target.read_text(encoding="utf-8")

    # 2. Delete file
    change_delete = FileChange(
        file_path="utils/math.py",
        action="delete",
    )
    agent.apply_changes([change_delete])
    assert not target.exists()


def test_apply_changes_patch(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    target = tmp_path / "app.py"
    target.write_text(
        "def main():\n"
        "    print('Hello Old World')\n"
        "    return 0\n",
        encoding="utf-8",
    )

    change_patch = FileChange(
        file_path="app.py",
        action="patch",
        search="print('Hello Old World')",
        replace="print('Hello New World')",
    )
    agent.apply_changes([change_patch])

    updated = target.read_text(encoding="utf-8")
    assert "Hello New World" in updated
    assert "Hello Old World" not in updated
    assert "def main():" in updated


def test_smart_truncation_large_file(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    large_file = tmp_path / "large.py"
    lines = [f"# Line {i}" for i in range(400)]
    large_file.write_text("\n".join(lines), encoding="utf-8")

    content = agent._read_file_safe("large.py")
    assert "Truncado para ahorro de contexto" in content
    assert "# Line 0" in content
    assert "# Line 399" in content
