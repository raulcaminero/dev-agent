from __future__ import annotations
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple, Pattern, Literal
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
    """Handles git branching, commits, secret leak scanning, and Pull Request / Merge Request creation via GitHub or GitLab."""

    SECRET_PATTERNS: List[Tuple[Pattern[str], str]] = [
        (re.compile(r"sk-[a-zA-Z0-9_-]{20,}"), "OpenAI / Claude Secret Key (sk-...)"),
        (re.compile(r"AIza[0-9A-Za-z-_]{35}"), "Google Gemini / Cloud API Key"),
        (re.compile(r"ghp_[a-zA-Z0-9]{36}"), "GitHub Personal Access Token"),
        (re.compile(r"-----BEGIN (?:RSA|EC|OPENSSH|PRIVATE) KEY-----"), "Llave Criptográfica Privada"),
    ]

    def __init__(
        self,
        project_root: str | Path,
        target_branch: str = "main",
        branch_prefix: str = "ai-dev/",
        platform: str = "auto",
    ):
        self.project_root = Path(project_root).resolve()
        self.target_branch = target_branch
        self.branch_prefix = branch_prefix
        self.platform = platform

    def detect_platform(self) -> str:
        """Detect whether repository is hosted on GitHub or GitLab."""
        if self.platform in ("github", "gitlab"):
            return self.platform

        # Check remote URL if origin exists
        try:
            origin_url = self._run_git("remote", "get-url", "origin").lower()
            if "gitlab" in origin_url:
                return "gitlab"
            if "github" in origin_url:
                return "github"
        except Exception:
            pass

        # Check environment variables
        if os.getenv("GITLAB_TOKEN") or os.getenv("CI_SERVER_HOST"):
            return "gitlab"
        if os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN"):
            return "github"

        # Fallback to CLI presence
        if shutil.which("glab") and not shutil.which("gh"):
            return "gitlab"

        return "github"

    def check_secret_leaks(self) -> List[str]:
        """Inspect staged and unstaged diff to detect accidental secret leakage."""
        diff = self.get_diff()
        leaks = []

        # Check if .env or credential files are being tracked/added
        status = self._run_git("status", "--porcelain")
        for line in status.splitlines():
            file_part = line.strip().split()[-1]
            if file_part.endswith(".env") or file_part.endswith(".pem") or file_part.endswith(".key"):
                leaks.append(f"Archivo sensible detectado para commit: {file_part}")

        # Check diff content additions (lines starting with +)
        for pattern, desc in self.SECRET_PATTERNS:
            for line in diff.splitlines():
                if line.startswith("+") and not line.startswith("+++"):
                    if pattern.search(line):
                        leaks.append(f"Posible fuga de secreto detectada ({desc})")
                        break

        return leaks

    def _run_git_proc(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = ["git"] + list(args)
        return subprocess.run(
            cmd,
            cwd=str(self.project_root),
            capture_output=True,
            text=True,
            check=False,
        )

    def _run_git(self, *args: str) -> str:
        result = self._run_git_proc(*args)
        if result.returncode != 0 and result.stderr.strip():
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

    def commit_all(self, message: str) -> bool:
        """Stage all modified and untracked files and commit with secret leak guard."""
        status = self._run_git("status", "--porcelain")
        if not status:
            console.print("[dim]Sin cambios pendientes para confirmar.[/dim]")
            return True

        leaks = self.check_secret_leaks()
        if leaks:
            console.print("[bold red]⛔ BLOQUEO DE SEGURIDAD: Se detectaron posibles secretos en los cambios:[/bold red]")
            for leak in leaks:
                console.print(f"  • [red]{leak}[/red]")
            console.print("[yellow]Aviso: No se confirmó el commit para evitar fugas de credenciales.[/yellow]")
            return False

        self._run_git("add", "-A")
        self._run_git("commit", "-m", message)
        console.print(f"[green]💾 Commit realizado:[/green] {message}")
        return True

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

    def discard_uncommitted_changes(self) -> None:
        """Discard uncommitted changes in working tree, returning cleanly to HEAD."""
        self._run_git("reset", "--hard", "HEAD")
        self._run_git("clean", "-fd")
        console.print("[bold yellow]⏪ Rollback realizado:[/bold yellow] Cambios no confirmados descartados, estado restaurado.")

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
        """Attempt to push branch and publish via GitHub CLI (`gh`), GitLab CLI (`glab`), or write local markdown artifact."""
        # Always save PR description locally for transparency
        pr_dir = self.project_root / ".devagent"
        pr_dir.mkdir(parents=True, exist_ok=True)
        pr_file = pr_dir / "PULL_REQUEST.md"
        pr_file.write_text(f"Title: {pr.title}\nDraft: {pr.is_draft}\n\n{pr.body}", encoding="utf-8")
        console.print(f"[cyan]📄 Resumen de PR/MR guardado en:[/cyan] [bold]{pr_file}[/bold]")

        # 1. Check for remote repository
        remotes = self._run_git("remote").split()
        if "origin" not in remotes:
            console.print("[dim]No se detectó el remoto 'origin'. Rama lista localmente para hacer push manual.[/dim]")
            return

        # 2. Push branch to remote
        console.print(f"[cyan]⬆️ Subiendo rama al remoto 'origin':[/cyan] [bold]{pr.branch_name}[/bold]...")
        push_res = self._run_git_proc("push", "-u", "origin", pr.branch_name)
        if push_res.returncode != 0:
            err_msg = push_res.stderr.strip() or push_res.stdout.strip()
            console.print(f"[yellow]Aviso: No se pudo subir la rama al remoto ({err_msg}). Omitiendo creación de PR/MR.[/yellow]")
            return
        console.print(f"[green]✔ Rama {pr.branch_name} subida exitosamente al remoto.[/green]")

        # 3. Create PR/MR via GitHub CLI (`gh`) or GitLab CLI (`glab`)
        platform = self.detect_platform()
        if platform == "gitlab":
            if shutil.which("glab"):
                try:
                    cmd = [
                        "glab", "mr", "create",
                        "--title", pr.title,
                        "--description", pr.body,
                        "--target-branch", self.target_branch,
                        "--source-branch", pr.branch_name,
                        "--yes",
                    ]
                    if pr.is_draft:
                        cmd.append("--draft")
                    res = subprocess.run(cmd, cwd=str(self.project_root), capture_output=True, text=True)
                    if res.returncode == 0:
                        mr_url = res.stdout.strip()
                        pr.pr_url = mr_url
                        console.print(f"[bold green]🚀 Merge Request creado en GitLab:[/bold green] {mr_url}")
                    else:
                        console.print(f"[yellow]Aviso: No se pudo crear el MR en GitLab ({res.stderr.strip()}). Archivo guardado localmente.[/yellow]")
                except Exception as e:
                    console.print(f"[yellow]Aviso GitLab CLI: {e}[/yellow]")
            else:
                console.print("[dim]GitLab CLI ('glab') no detectado en PATH. Rama subida al remoto para abrir MR desde la web de GitLab.[/dim]")
        else:
            if shutil.which("gh"):
                try:
                    cmd = [
                        "gh", "pr", "create",
                        "--title", pr.title,
                        "--body", pr.body,
                        "--base", self.target_branch,
                        "--head", pr.branch_name,
                    ]
                    if pr.is_draft:
                        cmd.append("--draft")
                    res = subprocess.run(cmd, cwd=str(self.project_root), capture_output=True, text=True)
                    if res.returncode == 0:
                        pr_url = res.stdout.strip()
                        pr.pr_url = pr_url
                        console.print(f"[bold green]🚀 Pull Request creado en GitHub:[/bold green] {pr_url}")
                    else:
                        console.print(f"[yellow]Aviso: No se pudo crear el PR en remoto ({res.stderr.strip()}). Archivo guardado localmente.[/yellow]")
                except Exception as e:
                    console.print(f"[yellow]Aviso GitHub CLI: {e}[/yellow]")
            else:
                console.print("[dim]GitHub CLI ('gh') no detectado en PATH. Rama subida al remoto para abrir PR desde la web.[/dim]")
