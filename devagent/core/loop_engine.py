from __future__ import annotations
import time
import json
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional, List
from rich.console import Console
from rich.table import Table

from devagent.config import DevAgentConfig
from devagent.core.llm_router import LLMRouter, BudgetExceededError
from devagent.core.codegraph import CodeGraph
from devagent.core.git_manager import GitManager
from devagent.skills.loader import SkillManager
from devagent.agents.planner import PlannerAgent
from devagent.agents.developer import DeveloperAgent
from devagent.agents.reviewers.code_reviewer import CodeReviewer
from devagent.agents.reviewers.ui_reviewer import UIReviewer
from devagent.agents.reviewers.qa_runner import QARunner
from devagent.agents.reviewers import ReviewResult

console = Console()


class LoopEngine:
    """
    Main Orchestrator for the autonomous Project Dev Agent.
    Implements:
    - CodeGraph repository analysis
    - Planner & Developer agents (Tier 1)
    - Parallel Triad of Unbiased Reviewers (Code, UI/UX, QA Runner)
    - Iterative feedback correction loop
    - Automated PR generation with blocked fallback
    """

    def __init__(self, config: Optional[DevAgentConfig] = None, project_root: Optional[str | Path] = None):
        self.root_dir = Path(project_root or (config.project_root if config else ".")).resolve()
        self.config = config or DevAgentConfig.load(root_dir=self.root_dir)
        self.router = LLMRouter(self.config)
        self.graph = CodeGraph(self.root_dir)
        self.skills_mgr = SkillManager(self.root_dir, custom_skills_dir=self.config.skills_dir)
        self.git = GitManager(
            self.root_dir,
            target_branch=self.config.pr.target_branch,
            branch_prefix=self.config.pr.branch_prefix,
            platform=self.config.pr.platform,
        )

        # Agent instantiation
        self.planner = PlannerAgent(self.router, self.graph)
        self.developer = DeveloperAgent(self.router, self.root_dir, graph=self.graph)
        self.code_reviewer = CodeReviewer(self.router)
        self.ui_reviewer = UIReviewer(self.router)
        self.qa_runner = QARunner(
            self.root_dir,
            custom_test_cmd=self.config.loop.test_command,
            custom_build_cmd=self.config.loop.build_command,
            custom_lint_cmd=self.config.loop.lint_command,
            language=self.config.language,
        )
        self.last_run_record: Optional[dict] = None

    async def execute(
        self,
        ticket_text: str,
        ticket_id: Optional[str] = None,
        interactive: bool = False,
        prefer_graphify: bool = True,
    ) -> bool:
        """Run the end-to-end development loop."""
        start_time = time.time()
        console.rule("[bold cyan]🤖 Iniciando Project Dev Agent[/bold cyan]")
        console.print(f"[bold]Requerimiento:[/bold] {ticket_text}\n")

        # 1. Index codebase with CodeGraph (AST & Token optimization)
        with console.status("[bold green]Indexando el repositorio con CodeGraph (AST & Dependencias)..."):
            self.graph.scan_and_index(prefer_graphify=prefer_graphify)
        console.print(f"[green]✔ Repositorio indexado:[/green] {len(self.graph.files_meta)} archivos en el grafo.")

        # 2. Prepare active skills prompt
        skills_prompt = self.skills_mgr.format_skills_prompt(self.config.active_skills)
        if self.config.active_skills:
            console.print(f"[dim]Skills activas:[/dim] {', '.join(self.config.active_skills)}")

        # 3. Plan development with Tier 1 Reasoning Agent
        with console.status("[bold yellow]Planificando solución y criterios de aceptación (Tier 1 LLM)..."):
            plan = await self.planner.create_plan(ticket_text, active_skills_prompt=skills_prompt)

        console.print(f"\n[bold green]📋 Plan de Implementación:[/bold green] {plan.task_summary}")
        for step in plan.step_by_step_plan:
            console.print(f"  • {step}")
        console.print(f"[dim]Archivos a tocar:[/dim] {', '.join(plan.files_to_touch) or 'Auto-detectados'}\n")

        # User confirmation checkpoint if interactive mode requested
        if interactive:
            import typer
            confirm = typer.confirm("¿Deseas proceder con este plan de implementación?", default=True)
            if not confirm:
                console.print("[yellow]Operación cancelada por el usuario antes de modificar archivos.[/yellow]")
                return False

        # 4. Create git branch
        slug = ticket_id or plan.task_summary[:25]
        self.git.create_and_checkout_branch(slug)

        # 5. Iterative Actor-Critic Development Loop
        max_iter = self.config.loop.max_iterations
        feedback = None
        previous_diff = None
        passed = False
        iteration = 0
        best_score: Optional[int] = None
        prev_qa_passed = False
        last_reviews: List[ReviewResult] = []
        unresolved_issues: List[str] = []
        patch_apply_errors_count = 0
        rollbacks_count = 0

        try:
            while iteration < max_iter and not passed:
                iteration += 1
                console.rule(f"[bold blue]🔄 Iteración {iteration} / {max_iter}[/bold blue]")

                # Create safety checkpoint of current working state
                if iteration > 1:
                    self.git.create_checkpoint(f"iter-{iteration - 1}")

                # A. Developer Agent implements changes
                with console.status(f"[bold green]Developer Agent escribiendo código (Iteración {iteration})..."):
                    dev_res = await self.developer.develop(
                        ticket_text=ticket_text,
                        plan=plan,
                        feedback=feedback,
                        previous_diff=previous_diff,
                        active_skills_prompt=skills_prompt,
                    )

                console.print(f"[dim]Explicación del Coder:[/dim] {dev_res.explanation}")
                if dev_res.syntax_errors:
                    for syn_err in dev_res.syntax_errors:
                        console.print(f"[yellow]⚠️ Sintaxis persistente:[/yellow] {syn_err}")
                if dev_res.apply_errors:
                    patch_apply_errors_count += len(dev_res.apply_errors)
                    for app_err in dev_res.apply_errors:
                        console.print(f"[bold red]❌ Error al escribir/parchear archivo:[/bold red] {app_err}")

                # B. Get current Git diff
                current_diff = self.git.get_diff()

                # C. Parallel Triad of Unbiased Reviewers
                console.print("\n[bold]⚖️ Ejecutando Tríada de Revisores Imparciales en Paralelo...[/bold]")
                with console.status("[bold yellow]Evaluando Código, UI/UX y Tests..."):
                    reviews: List[ReviewResult] = await asyncio.gather(
                        self.code_reviewer.review(
                            ticket_text=ticket_text,
                            git_diff=current_diff,
                            acceptance_criteria=plan.acceptance_criteria,
                            skills_prompt=skills_prompt,
                        ),
                        self.ui_reviewer.review(
                            ticket_text=ticket_text,
                            git_diff=current_diff,
                            acceptance_criteria=plan.acceptance_criteria,
                            skills_prompt=skills_prompt,
                        ),
                        self.qa_runner.run_tests(git_diff=current_diff) if self.config.loop.run_qa_tests else self._dummy_qa(),
                    )

                last_reviews = reviews

                # D. Render review table
                table = Table(title=f"Resultados de la Revisión (Iteración {iteration})")
                table.add_column("Revisor", style="cyan")
                table.add_column("Estado", justify="center")
                table.add_column("Score", justify="right")
                table.add_column("Resumen")

                all_passed = True
                current_feedback_items = []

                for rev in reviews:
                    status_str = "[bold green]APROBADO[/bold green]" if rev.passed else "[bold red]RECHAZADO[/bold red]"
                    table.add_row(rev.reviewer_name.upper(), status_str, f"{rev.score}/10", rev.summary)
                    if not rev.passed:
                        all_passed = False
                        for iss in rev.issues:
                            current_feedback_items.append(f"[{rev.reviewer_name.upper()}]: {iss}")

                # If there were file application or patch errors, block approval
                if dev_res.apply_errors:
                    all_passed = False
                    for app_err in dev_res.apply_errors:
                        current_feedback_items.append(f"[PATCH_FAILURE]: {app_err}")

                console.print(table)

                current_score = sum(rev.score for rev in reviews)
                qa_passed = any(rev.reviewer_name == "qa_testing" and rev.passed for rev in reviews)

                if all_passed:
                    passed = True
                    console.print(f"\n[bold green]🎉 ¡Todos los revisores han aprobado los cambios en la iteración {iteration}![/bold green]\n")
                    break
                else:
                    unresolved_issues = current_feedback_items

                    # Check for severe regression requiring rollback to previous checkpoint
                    is_regression = (
                        iteration > 1
                        and best_score is not None
                        and ((best_score - current_score >= 8) or (prev_qa_passed and not qa_passed))
                    )

                    if is_regression:
                        rollbacks_count += 1
                        console.print(
                            f"[bold yellow]⏪ Regresión detectada (Puntaje cayó de {best_score} a {current_score}). "
                            "Restaurando código al checkpoint anterior...[/bold yellow]"
                        )
                        self.git.discard_uncommitted_changes()
                        current_diff = self.git.get_diff()
                        feedback = (
                            f"ALERTA DE REGRESIÓN: Tu último cambio degradó severamente la calidad (puntaje cayó de {best_score} a {current_score} o rompió tests que antes pasaban). "
                            "El código fue restaurado al estado anterior de la iteración previa. Por favor, sé más conservador y no rompas lo que ya funcionaba:\n"
                            + "\n".join([f"- {item}" for item in current_feedback_items])
                        )
                    else:
                        best_score = max(best_score or 0, current_score)
                        prev_qa_passed = qa_passed
                        previous_diff = current_diff
                        feedback = "Corrige los siguientes problemas identificados por los revisores:\n" + "\n".join(
                            [f"- {item}" for item in current_feedback_items]
                        )
                    console.print(f"[yellow]⚠️ Fallos detectados. Devolviendo feedback al Developer Agent...[/yellow]\n")
        except BudgetExceededError as budget_err:
            console.print(f"\n[bold red]⛔ Freno de Presupuesto Activado:[/bold red] {budget_err}")
            unresolved_issues.append(f"Freno de seguridad de presupuesto: {budget_err}")
            passed = False

        # 6. Commit changes to branch
        commit_msg = f"feat: {plan.task_summary}" if passed else f"wip: {plan.task_summary} (unresolved)"
        committed = self.git.commit_all(commit_msg)
        if not committed:
            unresolved_issues.append("Bloqueo de seguridad: Fuga de secretos detectada en los cambios.")
            passed = False

        # 7. Generate Pull Request
        pr_summary = self.git.generate_pr_content(
            ticket_text=ticket_text,
            iterations=iteration,
            passed=passed,
            review_results=last_reviews,
            unresolved_issues=unresolved_issues,
        )
        self.git.publish_pr(pr_summary)

        # 8. Save Execution Audit History (.devagent/runs/run_<timestamp>.json)
        duration_sec = round(time.time() - start_time, 2)
        run_record = {
            "ticket_id": ticket_id,
            "ticket_text": ticket_text,
            "timestamp": datetime.now().isoformat(),
            "duration_seconds": duration_sec,
            "final_status": "APPROVED" if passed else "BLOCKED",
            "iterations_run": iteration,
            "max_iterations": max_iter,
            "patch_apply_errors_count": patch_apply_errors_count,
            "rollbacks_count": rollbacks_count,
            "models": {
                "planner": self.config.models.planner_model,
                "developer": self.config.models.developer_model,
                "reviewers": {
                    "code": self.config.models.code_reviewer_model,
                    "ui": self.config.models.ui_reviewer_model,
                },
            },
            "telemetry": {
                "total_tokens": self.router.total_tokens,
                "total_cost_usd": round(self.router.total_cost, 6),
            },
            "reviews": [rev.model_dump() for rev in last_reviews],
            "unresolved_issues": unresolved_issues,
        }
        self.last_run_record = run_record

        try:
            runs_dir = self.root_dir / ".devagent" / "runs"
            runs_dir.mkdir(parents=True, exist_ok=True)
            run_file = runs_dir / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            run_file.write_text(json.dumps(run_record, indent=2, ensure_ascii=False), encoding="utf-8")
            console.print(f"[cyan]📁 Auditoría de ejecución guardada en:[/cyan] [bold]{run_file}[/bold]")
        except Exception as e:
            console.print(f"[dim]No se pudo guardar log de auditoría: {e}[/dim]")

        # 9. Print LLM Telemetry
        console.rule("[bold cyan]📊 Telemetría y Consumo[/bold cyan]")
        self.router.print_usage_summary()

        return passed

    async def _dummy_qa(self) -> ReviewResult:
        return ReviewResult(
            reviewer_name="qa_testing",
            passed=True,
            score=10,
            summary="QA omitido por configuración.",
        )
