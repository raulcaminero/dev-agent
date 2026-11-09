from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, List, Optional
from pydantic import BaseModel
import yaml


class Skill(BaseModel):
    name: str
    description: str = ""
    category: str = "general"
    content: str
    file_path: str


class SkillManager:
    """Manages skill discovery, loading, and prompt formatting."""

    def __init__(self, project_root: str | Path, custom_skills_dir: Optional[str] = ".skills"):
        self.project_root = Path(project_root).resolve()
        self.custom_skills_dir = self.project_root / (custom_skills_dir or ".skills")
        self.builtin_dir = Path(__file__).parent / "library"
        self._skills: Dict[str, Skill] = {}
        self.reload()

    def reload(self) -> None:
        """Scan and load all built-in and user-defined skills."""
        self._skills.clear()

        # 1. Load built-in library skills
        if self.builtin_dir.exists():
            self._load_from_dir(self.builtin_dir)

        # 2. Load custom project skills (takes precedence)
        if self.custom_skills_dir.exists():
            self._load_from_dir(self.custom_skills_dir)

    def _load_from_dir(self, directory: Path) -> None:
        for file in directory.glob("*.md"):
            try:
                raw = file.read_text(encoding="utf-8", errors="replace")
                name = file.stem
                description = ""
                category = "general"
                body = raw

                # Parse optional YAML frontmatter
                if raw.startswith("---"):
                    parts = raw.split("---", 2)
                    if len(parts) >= 3:
                        frontmatter = yaml.safe_load(parts[1]) or {}
                        name = frontmatter.get("name", name)
                        description = frontmatter.get("description", "")
                        category = frontmatter.get("category", "general")
                        body = parts[2].strip()

                self._skills[name] = Skill(
                    name=name,
                    description=description,
                    category=category,
                    content=body,
                    file_path=str(file),
                )
            except Exception as e:
                continue

    def get_skill(self, name: str) -> Optional[Skill]:
        return self._skills.get(name)

    def list_skills(self) -> List[Skill]:
        return list(self._skills.values())

    def format_skills_prompt(self, active_names: List[str]) -> str:
        """Format requested skills for inclusion in LLM prompt."""
        if not active_names:
            return ""

        sections = ["## Convenciones y Skills Obligatorias:"]
        for name in active_names:
            skill = self.get_skill(name)
            if skill:
                desc_str = f" ({skill.description})" if skill.description else ""
                sections.append(f"### Skill: {skill.name}{desc_str}\n{skill.content.strip()}\n")
        return "\n".join(sections)

