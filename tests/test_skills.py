import pytest
from pathlib import Path
from devagent.skills.loader import SkillManager


def test_builtin_skills_loaded(tmp_path: Path):
    mgr = SkillManager(tmp_path)
    skills = mgr.list_skills()
    names = [s.name for s in skills]

    assert "clean_code" in names
    assert "nextjs_app_router" in names
    assert "tailwind_patterns" in names
    assert "test_driven_dev" in names

    prompt = mgr.format_skills_prompt(["clean_code", "tailwind_patterns"])
    assert "clean_code" in prompt
    assert "tailwind_patterns" in prompt
    assert "SOLID" in prompt


def test_custom_project_skill(tmp_path: Path):
    skills_dir = tmp_path / ".skills"
    skills_dir.mkdir(parents=True)
    custom_file = skills_dir / "my_custom_rule.md"
    custom_file.write_text(
        "---\nname: my_custom_rule\ndescription: Regla personalizada\n---\nSiempre usa nombres en español.\n",
        encoding="utf-8",
    )

    mgr = SkillManager(tmp_path)
    skill = mgr.get_skill("my_custom_rule")
    assert skill is not None
    assert "Siempre usa nombres en" in skill.content


def test_cli_history_empty(tmp_path: Path):
    from typer.testing import CliRunner
    from devagent.cli import app
    runner = CliRunner()
    result = runner.invoke(app, ["history", "--project", str(tmp_path)])
    assert result.exit_code == 0
    assert "No se encontraron ejecuciones registradas" in result.output


def test_cli_history_with_runs(tmp_path: Path):
    import json
    from typer.testing import CliRunner
    from devagent.cli import app
    runs_dir = tmp_path / ".devagent" / "runs"
    runs_dir.mkdir(parents=True)
    sample_run = {
        "ticket_id": "GH-10",
        "ticket_text": "Implement login",
        "timestamp": "2026-11-28T12:00:00",
        "duration_seconds": 15.5,
        "final_status": "APPROVED",
        "iterations_run": 1,
        "max_iterations": 3,
        "telemetry": {"total_tokens": 1200, "total_cost_usd": 0.005},
    }
    (runs_dir / "run_20261128_120000.json").write_text(json.dumps(sample_run), encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(app, ["history", "--project", str(tmp_path)])
    assert result.exit_code == 0
    assert "GH-10" in result.output
    assert "APPROVED" in result.output

