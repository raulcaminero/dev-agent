from __future__ import annotations
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional
from pydantic import BaseModel
from rich.console import Console

from devagent.agents.reviewers import ReviewResult

console = Console()


class PRSummary(BaseModel):
    branch_name: str
    title: str
    body: str
    is_draft: bool
    pr_url: Optional[str] = None


class GitManager:
    """Handles git branching, commits, and Pull Request creation via GitHub CLI or local PR files."""

    def __init__(self, project_root: str | Path, target_branch: str = "main", branch_prefix: str = "ai-dev/"):
        self.project_root = Path(project_root).resolve()
        self.target_branch = target_branch
        self.branch_prefix = branch_prefix

    def _run_git(self, *args: str) -> str:
        cmd = ["git"] + list(args)
        result = subprocess.run(
            cmd,
            cwd=str(self.project_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            console.print(f"[dim yellow]Git notice: {result.stderr.strip()}[/dim yellow]")
        return result.stdout.strip()

    def get_diff(self) -> str:
        """Get unstaged and staged diff of current changes."""
        diff_staged = self._run_git("diff", "--cached")
        diff_unstaged = self._run_git("diff")
        return (diff_staged + "\n" + diff_unstaged).strip()

    def create_and_checkout_branch(self, slug: str) -> str:
        """Create a new isolated feature branch for the task."""
        clean_slug = "".join(c if c.isalnum() or c in "-_" else "-" for c in slug.lower())[:30]
        branch_name = f"{self.branch_prefix}{clean_slug}"
        self._run_git("checkout", "-B", branch_name)
        console.print(f"[cyan]🌿 Rama creada y seleccionada:[/cyan] [bold]{branch_name}[/bold]")
        return branch_name

    def commit_all(self, message: str) -> None:
        """Stage all modified and untracked files and commit."""
        status = self._run_git("status", "--porcelain")
        if not status:
            console.print("[dim]Sin cambios pendientes para confirmar.[/dim]")
            return
        self._run_git("add", "-A")
        self._run_git("commit", "-m", message)
        console.print(f"[green]💾 Commit realizado:[/green] {message}")

    def create_checkpoint(self, tag: str) -> bool:
        """Create a lightweight git checkpoint for iteration rollback safety."""
        status = self._run_git("status", "--porcelain")
        if not status:
            return False
        self._run_git("add", "-A")
        self._run_git("commit", "-m", f"checkpoint: {tag}", "--no-verify")
        console.print(f"[dim cyan]📌 Checkpoint creado:[/dim cyan] {tag}")
        return True

    def rollback_to_checkpoint(self, steps: int = 1) -> None:
        """Revert working tree to the state of previous checkpoint."""
        self._run_git("reset", "--hard", f"HEAD~{steps}")
        console.print(f"[bold yellow]⏪ Rollback realizado:[/bold yellow] Restaurado estado previo.")

    def generate_pr_content(
        self,
        ticket_text: str,
        iterations: int,
        passed: bool,
        review_results: List[ReviewResult],
        unresolved_issues: Optional[List[str]] = None,
    ) -> PRSummary:
        """Compose PR title, body, and status."""
        title_prefix = "feat(ai)" if passed else "wip(blocked)"
        first_line = ticket_text.splitlines()[0] if ticket_text else "AI Dev Task"
        title = f"{title_prefix}: {first_line[:60]}"

        body_lines = [
            f"# {title}",
            "",
            "## 📋 Requerimiento Original",
            f"> {ticket_text}",
            "",
            f"**Iteraciones del Bucle:** {iterations}",
            f"**Estado del Agente:** {'✅ APROBADO POR REVISORES' if passed else '⚠️ BLOQUEADO / REQUIERE INTERVENCIÓN HUMANA'}",
            "",
            "---",
            "## 🔍 Resultados de la Tríada de Revisión Imparcial",
            "",
        ]

        for res in review_results:
            icon = "✅" if res.passed else "❌"
            body_lines.append(f"### {icon} {res.reviewer_name.upper()} (Puntaje: {res.score}/10)")
            body_lines.append(f"- **Resumen:** {res.summary}")
            if res.issues:
                body_lines.append("- **Puntos señalados:**")
                for iss in res.issues:
                    body_lines.append(f"  - {iss}")
            body_lines.append("")

        if not passed:
            body_lines.extend([
                "---",
                "## ⚠️ Problemática Encontrada Durante el Desarrollo",
                "El agente alcanzó el límite de intentos sin lograr resolver los siguientes puntos:",
                "",
            ])
            for issue in (unresolved_issues or []):
                body_lines.append(f"- {issue}")

            body_lines.extend([
                "",
                "### 💡 Sugerencias para el Desarrollador Humano:",
                "- Revisar los logs de compilación o aserciones fallidas señaladas arriba.",
                "- Ajustar la implementación manual o redefinir los criterios de aceptación.",
                "",
            ])

        body_lines.extend([
            "---",
            "> [!IMPORTANT]",
            "> **Aprobación Obligatoria:** Este Pull Request fue generado automáticamente por el Dev Agent. "
            "Debe ser revisado y aprobado por un desarrollador humano antes de mergear.",
        ])

        body = "\n".join(body_lines)
        current_branch = self._run_git("branch", "--show-current") or "ai-dev/current"

        return PRSummary(
            branch_name=current_branch,
            title=title,
            body=body,
            is_draft=not passed,
        )

    def publish_pr(self, pr: PRSummary) -> None:
        """Attempt to publish via GitHub CLI (`gh`), or write local markdown artifact."""
        # Always save PR description locally for transparency
        pr_dir = self.project_root / ".devagent"
        pr_dir.mkdir(parents=True, exist_ok=True)
        pr_file = pr_dir / "PULL_REQUEST.md"
        pr_file.write_text(f"Title: {pr.title}\nDraft: {pr.is_draft}\n\n{pr.body}", encoding="utf-8")
        console.print(f"[cyan]📄 Resumen de PR guardado en:[/cyan] [bold]{pr_file}[/bold]")

        # Check if `gh` CLI exists
        if shutil.which("gh"):
            try:
                cmd = [
                    "gh", "pr", "create",
                    "--title", pr.title,
                    "--body", pr.body,
                    "--base", self.target_branch,
                ]
                if pr.is_draft:
                    cmd.append("--draft")
                res = subprocess.run(cmd, cwd=str(self.project_root), capture_output=True, text=True)
                if res.returncode == 0:
                    console.print(f"[bold green]🚀 Pull Request creado en GitHub:[/bold green] {res.stdout.strip()}")
                else:
                    console.print(f"[yellow]Aviso: No se pudo crear el PR en remoto ({res.stderr.strip()}). Archivo guardado localmente.[/yellow]")
            except Exception as e:
                console.print(f"[yellow]Aviso GitHub CLI: {e}[/yellow]")
        else:
            console.print("[dim]GitHub CLI ('gh') no detectado en PATH. Rama lista localmente para hacer push manual.[/dim]")
