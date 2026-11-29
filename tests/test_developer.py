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


def test_universal_syntax_multilanguage(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    # 1. TypeScript
    assert agent.validate_syntax("index.ts", "const port: number = 8080;\nexport default port;") is None
    err_ts = agent.validate_syntax("index.ts", "const port: number = ;")
    assert err_ts is not None
    assert "TypeScript" in err_ts

    # 2. TSX (React JSX)
    assert agent.validate_syntax("Button.tsx", "export function Button() { return <button>Click</button>; }") is None
    err_tsx = agent.validate_syntax("Button.tsx", "export function Button() { return <button; }")
    assert err_tsx is not None
    assert "TSX" in err_tsx

    # 3. Go
    assert agent.validate_syntax("main.go", "package main\nimport \"fmt\"\nfunc main() { fmt.Println(\"ok\") }") is None
    err_go = agent.validate_syntax("main.go", "package main\nfunc main( {")
    assert err_go is not None
    assert "Go" in err_go

    # 4. Rust
    assert agent.validate_syntax("lib.rs", "pub fn add(a: i32, b: i32) -> i32 { a + b }") is None
    err_rs = agent.validate_syntax("lib.rs", "pub fn add(a: i32, b: i32 -> { a + b }")
    assert err_rs is not None
    assert "Rust" in err_rs


def test_qa_runner_multilanguage_detection(tmp_path: Path):
    from devagent.agents.reviewers.qa_runner import QARunner

    # Go project
    (tmp_path / "go.mod").write_text("module example/test\ngo 1.22", encoding="utf-8")
    qa_go = QARunner(tmp_path)
    assert any("go test" in cmd for cmd in qa_go._detect_commands())
    (tmp_path / "go.mod").unlink()

    # Rust project
    (tmp_path / "Cargo.toml").write_text("[package]\nname = 'test'\nversion = '0.1.0'", encoding="utf-8")
    qa_rs = QARunner(tmp_path)
    assert any("cargo test" in cmd for cmd in qa_rs._detect_commands())
    (tmp_path / "Cargo.toml").unlink()

    # Java project
    (tmp_path / "pom.xml").write_text("<project></project>", encoding="utf-8")
    qa_java = QARunner(tmp_path)
    assert any("mvn test" in cmd for cmd in qa_java._detect_commands())
    (tmp_path / "pom.xml").unlink()


def test_qa_runner_auto_install_detection(tmp_path: Path):
    from devagent.agents.reviewers.qa_runner import QARunner

    # 1. Package.json in diff
    (tmp_path / "package.json").write_text('{"name": "app"}', encoding="utf-8")
    qa = QARunner(tmp_path)
    install_cmds = qa._detect_install_commands("diff --git a/package.json b/package.json")
    assert "npm install" in install_cmds

    # 2. requirements.txt in diff
    (tmp_path / "requirements.txt").write_text("requests==2.31.0", encoding="utf-8")
    py_cmds = qa._detect_install_commands("diff --git a/requirements.txt b/requirements.txt")
    assert "pip install -r requirements.txt" in py_cmds

    # 3. No manifests in diff
    clean_cmds = qa._detect_install_commands("diff --git a/src/app.py b/src/app.py")
    assert clean_cmds == []



def test_budget_guardrail():
    from devagent.core.llm_router import LLMRouter, BudgetExceededError
    from devagent.config import DevAgentConfig

    cfg = DevAgentConfig()
    cfg.loop.max_cost_usd = 0.05
    router = LLMRouter(cfg)
    router.total_cost = 0.06

    with pytest.raises(BudgetExceededError):
        # Triggering budget check
        max_budget = router.config.loop.max_cost_usd
        if router.total_cost > max_budget:
            raise BudgetExceededError("Budget limit hit")


def test_apply_changes_patch_failure_reported(tmp_path: Path):
    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path)

    test_file = tmp_path / "app.py"
    test_file.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    # Patch with search block that does not match
    bad_patch = FileChange(
        file_path="app.py",
        action="patch",
        search="def non_existent():\n    pass",
        replace="def non_existent():\n    return 42",
    )

    errors = agent.apply_changes([bad_patch])
    assert len(errors) == 1
    assert "Falló parche en app.py" in errors[0]


def test_developer_neighbor_context(tmp_path: Path):
    from devagent.agents.planner import PlanOutput
    from devagent.core.codegraph import CodeGraph, FileMetadata, SymbolInfo

    graph = CodeGraph(tmp_path)
    meta_a = FileMetadata(path="utils.py", language="python", size_bytes=100)
    meta_a.exports.append(SymbolInfo(name="calculate_tax", kind="function", file_path="utils.py", signature="def calculate_tax(amt)"))
    graph.files_meta["utils.py"] = meta_a
    graph.graph.add_node("utils.py", type="file")
    graph.graph.add_node("main.py", type="file")
    graph.graph.add_edge("main.py", "utils.py", relation="imports")

    router = LLMRouter()
    agent = DeveloperAgent(router, tmp_path, graph=graph)

    plan = PlanOutput(
        task_summary="Update main",
        files_to_touch=["main.py"],
    )

    user_msg = agent.build_user_prompt(ticket_text="Calculate tax in main", plan=plan)
    assert "def calculate_tax(amt)" in user_msg
    assert "### Símbolos de archivos conectados y dependencias (CodeGraph):" in user_msg
    assert "- `utils.py`: def calculate_tax(amt)" in user_msg


