from __future__ import annotations
import os
from pathlib import Path
from typing import List, Dict, Optional, Literal
from pydantic import BaseModel, Field
import yaml


class ModelTierConfig(BaseModel):
    """Configuration for LLM models by tier/role."""
    # Tier 1: High Reasoning (Planning, Complex Code, Architecture)
    planner_model: str = Field(default="gemini/gemini-1.5-pro", description="Model for planning and architecture")
    developer_model: str = Field(default="gemini/gemini-1.5-pro", description="Model for code development")
    
    # Tier 2: Fast & Economical (Triage, Context Filtering, Code Reviews)
    triage_model: str = Field(default="gemini/gemini-1.5-flash", description="Model for ticket triage and parsing")
    code_reviewer_model: str = Field(default="gemini/gemini-1.5-flash", description="Model for code quality review")
    ui_reviewer_model: str = Field(default="gemini/gemini-1.5-flash", description="Model for UI/UX review")
    
    # Temperature defaults
    reasoning_temperature: float = 0.2
    creative_temperature: float = 0.5


class LoopConfig(BaseModel):
    """Control settings for the developer-reviewer iteration loop."""
    max_iterations: int = Field(default=3, description="Maximum number of review-fix iterations before fallback")
    run_qa_tests: bool = Field(default=True, description="Whether to execute real local tests/build")
    test_command: Optional[str] = Field(default=None, description="Custom test command (e.g. 'npm test' or 'pytest')")
    build_command: Optional[str] = Field(default=None, description="Custom build command (e.g. 'npm run build')")
    lint_command: Optional[str] = Field(default=None, description="Custom lint command (e.g. 'npm run lint')")
    max_cost_usd: float = Field(default=2.0, description="Maximum budget in USD before halting the development loop")


class PRConfig(BaseModel):
    """Settings for Pull Request / Merge Request creation."""
    target_branch: str = "main"
    branch_prefix: str = "ai-dev/"
    draft_on_failure: bool = True
    labels: List[str] = Field(default_factory=lambda: ["ai-dev", "needs-human-review"])
    platform: Literal["auto", "github", "gitlab"] = "auto"


class DevAgentConfig(BaseModel):
    """Root configuration for Project Dev Agent."""
    project_name: str = "dev-project"
    project_root: str = "."
    language: Optional[str] = Field(default=None, description="Primary programming language (auto-detected if None)")
    models: ModelTierConfig = Field(default_factory=ModelTierConfig)
    loop: LoopConfig = Field(default_factory=LoopConfig)
    pr: PRConfig = Field(default_factory=PRConfig)
    active_skills: List[str] = Field(default_factory=lambda: ["clean_code", "test_driven_dev"])
    skills_dir: str = ".skills"
    
    @classmethod
    def load(cls, config_path: Optional[Path] = None, root_dir: Optional[Path] = None) -> "DevAgentConfig":
        """Load configuration from .devagent.yaml or default."""
        base_dir = root_dir or Path.cwd()
        target = config_path or (base_dir / ".devagent.yaml")
        
        if target.exists():
            with open(target, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
                return cls(**data)
        return cls(project_root=str(base_dir))

    def save(self, target_path: Path) -> None:
        """Save configuration to YAML."""
        data = self.model_dump()
        with open(target_path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, sort_keys=False, indent=2)
