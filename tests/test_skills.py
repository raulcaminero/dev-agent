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
