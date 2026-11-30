from __future__ import annotations
import ast
import json
import stat
from pathlib import Path
from typing import List, Tuple
import yaml
from rich.console import Console

from devagent.core.git_manager import GitManager

console = Console()

HOOK_SCRIPT = """#!/usr/bin/env sh
# DevAgent Pre-Commit Hook: Guard against secret leaks and syntax errors
if command -v devagent >/dev/null 2>&1; then
    devagent hook scan
    exit $?
else
    python -m devagent.cli hook scan
    exit $?
fi
"""


class HookManager:
    """Manages Git pre-commit hooks for secret detection and syntax validation."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).resolve()
        self.git_dir = self.project_root / ".git"
        self.hooks_dir = self.git_dir / "hooks"
        self.pre_commit_path = self.hooks_dir / "pre-commit"

    def install(self) -> bool:
        """Installs the pre-commit hook into .git/hooks/pre-commit."""
        if not self.git_dir.exists():
            console.print(f"[bold red]Error:[/bold red] {self.project_root} no es un repositorio Git válido (falta .git).")
            return False

        self.hooks_dir.mkdir(parents=True, exist_ok=True)
        self.pre_commit_path.write_text(HOOK_SCRIPT, encoding="utf-8")

        # Grant executable permissions on Unix systems
        try:
            current_mode = self.pre_commit_path.stat().st_mode
            self.pre_commit_path.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except Exception:
            pass

        console.print(f"[bold green]✔ Hook pre-commit instalado exitosamente en:[/bold green] {self.pre_commit_path}")
        return True

    def uninstall(self) -> bool:
        """Removes the pre-commit hook from .git/hooks/pre-commit."""
        if self.pre_commit_path.exists():
            self.pre_commit_path.unlink()
            console.print(f"[green]✔ Hook pre-commit desinstalado de:[/green] {self.pre_commit_path}")
            return True
        console.print("[dim]No se encontró ningún hook pre-commit instalado.[/dim]")
        return False

    def scan(self) -> Tuple[bool, List[str]]:
        """
        Executes pre-commit checks:
        1. Secret Leak Guard (API keys, private keys, .env)
        2. Fast syntax check for staged Python, JSON, and YAML files
        """
        errors: List[str] = []
        git_mgr = GitManager(self.project_root)

        # 1. Secret leaks check
        leaks = git_mgr.check_secret_leaks()
        for leak in leaks:
            errors.append(f"Fuga de Secreto: {leak}")

        # 2. Syntax validation for staged files
        staged_files_output = git_mgr._run_git("diff", "--cached", "--name-only")
        staged_files = [line.strip() for line in staged_files_output.splitlines() if line.strip()]

        for rel_path in staged_files:
            file_path = self.project_root / rel_path
            if not file_path.exists():
                continue

            # Python syntax check
            if rel_path.endswith(".py"):
                try:
                    content = file_path.read_text(encoding="utf-8")
                    ast.parse(content, filename=rel_path)
                except SyntaxError as e:
                    errors.append(f"Error de Sintaxis en {rel_path} (Línea {e.lineno}): {e.msg}")
                except Exception as e:
                    errors.append(f"Error leyendo {rel_path}: {e}")

            # JSON syntax check
            elif rel_path.endswith(".json"):
                try:
                    json.loads(file_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as e:
                    errors.append(f"Error de Sintaxis JSON en {rel_path} (Línea {e.lineno}): {e.msg}")

            # YAML syntax check
            elif rel_path.endswith(".yaml") or rel_path.endswith(".yml"):
                try:
                    yaml.safe_load(file_path.read_text(encoding="utf-8"))
                except yaml.YAMLError as e:
                    errors.append(f"Error de Sintaxis YAML en {rel_path}: {e}")

        success = len(errors) == 0
        return success, errors
