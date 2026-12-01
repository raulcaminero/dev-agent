from __future__ import annotations
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from rich.console import Console
from rich.table import Table

from devagent.config import DevAgentConfig
from devagent.core.codegraph import CodeGraph
from devagent.core.llm_router import BudgetExceededError, LLMRouter
from devagent.agents.planner import PlannerAgent
from devagent.agents.reviewers.code_reviewer import CodeReviewer
from devagent.agents.reviewers.ui_reviewer import UIReviewer
from devagent.evals.schemas import (
    CaseEvalResult,
    ComparisonSummary,
    EvalReport,
    PlannerEvalCase,
    ReviewerEvalCase,
)
from devagent.evals.graders import (
    compute_suite_summary,
    grade_planner_output,
    grade_reviewer_output,
)

console = Console()

VALID_SUITES = ("component", "planner", "code_reviewer", "ui_reviewer")


def get_default_evals_dir() -> Path:
    """Locate the evals/ directory at repo root or current working directory."""
    cwd_evals = Path.cwd() / "evals"
    if (cwd_evals / "datasets").exists():
        return cwd_evals
    repo_evals = Path(__file__).resolve().parents[2] / "evals"
    return repo_evals


class EvalRunner:
    """Executes Phase 1 component evals against real PlannerAgent, CodeReviewer, and UIReviewer."""

    def __init__(
        self,
        evals_dir: Optional[Path] = None,
        config: Optional[DevAgentConfig] = None,
        tier1_model: Optional[str] = None,
        tier2_model: Optional[str] = None,
        max_cost_usd: float = 1.0,
    ):
        self.evals_dir = Path(evals_dir) if evals_dir else get_default_evals_dir()
        self.datasets_dir = self.evals_dir / "datasets"
        self.results_dir = self.evals_dir / "results"

        self.config = config or DevAgentConfig()
        self.config.loop.max_cost_usd = max_cost_usd

        self.model_overrides: Dict[str, str] = {}
        if tier1_model:
            self.config.models.planner_model = tier1_model
            self.config.models.developer_model = tier1_model
            self.model_overrides["tier1"] = tier1_model
        if tier2_model:
            self.config.models.triage_model = tier2_model
            self.config.models.code_reviewer_model = tier2_model
            self.config.models.ui_reviewer_model = tier2_model
            self.model_overrides["tier2"] = tier2_model

        self.router = LLMRouter(self.config)

    def load_planner_cases(self) -> List[PlannerEvalCase]:
        path = self.datasets_dir / "planner_cases.json"
        if not path.exists():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [PlannerEvalCase(**item) for item in raw]

    def load_reviewer_cases(self, reviewer_type: str) -> List[ReviewerEvalCase]:
        filename = "code_reviewer_cases.json" if reviewer_type == "code" else "ui_reviewer_cases.json"
        path = self.datasets_dir / filename
        if not path.exists():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [ReviewerEvalCase(**item) for item in raw]

    def list_all_cases(self) -> List[Tuple[str, str, str]]:
        """Return list of (suite, case_id, description) tuples for all available datasets."""
        items: List[Tuple[str, str, str]] = []
        for c in self.load_planner_cases():
            items.append(("planner", c.id, c.description))
        for c in self.load_reviewer_cases("code"):
            items.append(("code_reviewer", c.id, c.description))
        for c in self.load_reviewer_cases("ui"):
            items.append(("ui_reviewer", c.id, c.description))
        return items

    async def _run_planner_case(self, case: PlannerEvalCase) -> CaseEvalResult:
        tokens_before = self.router.total_tokens
        cost_before = self.router.total_cost
        t0 = time.perf_counter()

        try:
            with tempfile.TemporaryDirectory(prefix=f"devagent_eval_{case.id}_") as tmp:
                tmp_root = Path(tmp)
                for rel_path, content in case.repo_files.items():
                    file_path = tmp_root / rel_path
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    file_path.write_text(content, encoding="utf-8")

                graph = CodeGraph(tmp_root)
                graph.scan_and_index(prefer_graphify=False)

                planner = PlannerAgent(self.router, graph)
                plan = await planner.create_plan(case.ticket)

            passed, score, metrics, details = grade_planner_output(case, plan)
            err = None
        except BudgetExceededError:
            raise
        except Exception as exc:
            passed, score, metrics, details = False, 0.0, {}, f"Exception: {exc}"
            err = str(exc)

        latency = round(time.perf_counter() - t0, 2)
        return CaseEvalResult(
            case_id=case.id,
            suite="planner",
            passed=passed,
            score=score,
            metrics=metrics,
            details=details,
            tokens=self.router.total_tokens - tokens_before,
            cost_usd=round(self.router.total_cost - cost_before, 6),
            latency_sec=latency,
            error=err,
        )

    async def _run_reviewer_case(self, case: ReviewerEvalCase) -> CaseEvalResult:
        suite_name = "code_reviewer" if case.reviewer_type == "code" else "ui_reviewer"
        tokens_before = self.router.total_tokens
        cost_before = self.router.total_cost
        t0 = time.perf_counter()

        try:
            reviewer = CodeReviewer(self.router) if case.reviewer_type == "code" else UIReviewer(self.router)
            review = await reviewer.review(
                ticket_text=case.ticket,
                git_diff=case.git_diff,
                acceptance_criteria=case.acceptance_criteria,
                skills_prompt=case.skills_prompt,
            )
            passed, score, metrics, details = grade_reviewer_output(case, review)
            err = None
        except BudgetExceededError:
            raise
        except Exception as exc:
            passed, score, metrics, details = False, 0.0, {}, f"Exception: {exc}"
            err = str(exc)

        latency = round(time.perf_counter() - t0, 2)
        return CaseEvalResult(
            case_id=case.id,
            suite=suite_name,
            passed=passed,
            score=score,
            metrics=metrics,
            details=details,
            tokens=self.router.total_tokens - tokens_before,
            cost_usd=round(self.router.total_cost - cost_before, 6),
            latency_sec=latency,
            error=err,
        )

    async def run(
        self,
        suite: str = "component",
        case_filter: Optional[str] = None,
        save_report: bool = True,
        output_path: Optional[Path] = None,
    ) -> Tuple[EvalReport, Optional[Path]]:
        """Run selected evaluation suite and return (EvalReport, saved_path)."""
        if suite not in VALID_SUITES:
            raise ValueError(f"Suite inválida '{suite}'. Opciones válidas: {', '.join(VALID_SUITES)}")

        results: List[CaseEvalResult] = []
        filter_lc = case_filter.lower() if case_filter else None

        suites_to_run = (
            ["planner", "code_reviewer", "ui_reviewer"] if suite == "component" else [suite]
        )

        budget_halted = False
        for current_suite in suites_to_run:
            if budget_halted:
                break

            if current_suite == "planner":
                cases = self.load_planner_cases()
                if filter_lc:
                    cases = [c for c in cases if filter_lc in c.id.lower() or filter_lc in c.description.lower()]
                for case in cases:
                    try:
                        res = await self._run_planner_case(case)
                        results.append(res)
                    except BudgetExceededError as e:
                        console.print(f"[bold red]⛔ Presupuesto de eval excedido:[/bold red] {e}")
                        budget_halted = True
                        break
            else:
                rev_type = "code" if current_suite == "code_reviewer" else "ui"
                cases = self.load_reviewer_cases(rev_type)
                if filter_lc:
                    cases = [c for c in cases if filter_lc in c.id.lower() or filter_lc in c.description.lower()]
                for case in cases:
                    try:
                        res = await self._run_reviewer_case(case)
                        results.append(res)
                    except BudgetExceededError as e:
                        console.print(f"[bold red]⛔ Presupuesto de eval excedido:[/bold red] {e}")
                        budget_halted = True
                        break

        total_cases = len(results)
        passed_cases = sum(1 for r in results if r.passed)
        pass_rate = round(passed_cases / total_cases, 4) if total_cases else 0.0
        avg_score = round(sum(r.score for r in results) / total_cases, 4) if total_cases else 0.0
        total_tokens = sum(r.tokens for r in results)
        total_cost = round(sum(r.cost_usd for r in results), 6)
        total_latency = round(sum(r.latency_sec for r in results), 2)

        report = EvalReport(
            timestamp=datetime.now().isoformat(),
            suite=suite,
            model_overrides=self.model_overrides,
            total_cases=total_cases,
            passed_cases=passed_cases,
            pass_rate=pass_rate,
            avg_score=avg_score,
            summary_metrics=compute_suite_summary(results),
            total_tokens=total_tokens,
            total_cost_usd=total_cost,
            total_latency_sec=total_latency,
            results=results,
        )

        saved_path: Optional[Path] = None
        if save_report:
            if output_path:
                saved_path = Path(output_path)
                saved_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                self.results_dir.mkdir(parents=True, exist_ok=True)
                ts_slug = datetime.now().strftime("%Y%m%d_%H%M%S")
                saved_path = self.results_dir / f"eval_{suite}_{ts_slug}.json"
            saved_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")

        return report, saved_path


def render_report(report: EvalReport, saved_path: Optional[Path] = None) -> None:
    """Display an EvalReport as a formatted Rich scorecard in the terminal."""
    table = Table(title=f"DevAgent Eval Scorecard — Suite: {report.suite}")
    table.add_column("Suite", style="magenta")
    table.add_column("Case ID", style="cyan")
    table.add_column("Status", justify="center")
    table.add_column("Score", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("Cost", justify="right", style="yellow")
    table.add_column("Latency", justify="right")
    table.add_column("Details", style="white")

    for r in report.results:
        badge = "[bold green]PASS[/bold green]" if r.passed else "[bold red]FAIL[/bold red]"
        table.add_row(
            r.suite,
            r.case_id,
            badge,
            f"{r.score:.2f}",
            str(r.tokens),
            f"${r.cost_usd:.4f}",
            f"{r.latency_sec:.1f}s",
            r.details[:75],
        )

    console.print(table)
    console.print(
        f"[bold]Summary:[/bold] {report.passed_cases}/{report.total_cases} passed "
        f"([bold cyan]{report.pass_rate * 100:.1f}%[/bold cyan]) | "
        f"Avg Score: [bold]{report.avg_score:.2f}[/bold] | "
        f"Tokens: {report.total_tokens} | "
        f"Cost: [bold yellow]${report.total_cost_usd:.4f} USD[/bold yellow] | "
        f"Time: {report.total_latency_sec:.1f}s"
    )
    if report.summary_metrics:
        console.print("[bold]Aggregate Metrics:[/bold]")
        for k, v in report.summary_metrics.items():
            console.print(f"  • {k}: [cyan]{v}[/cyan]")
    if saved_path:
        console.print(f"[dim]Report saved to: {saved_path}[/dim]")


def compare_reports(baseline_path: Path, current_path: Path) -> ComparisonSummary:
    """Compare two saved EvalReport JSON files to detect regressions or improvements."""
    base = EvalReport.model_validate_json(Path(baseline_path).read_text(encoding="utf-8"))
    curr = EvalReport.model_validate_json(Path(current_path).read_text(encoding="utf-8"))

    base_map = {r.case_id: r for r in base.results}
    curr_map = {r.case_id: r for r in curr.results}

    regressions: List[str] = []
    improvements: List[str] = []
    unchanged: List[str] = []

    for cid in sorted(set(base_map.keys()).union(curr_map.keys())):
        b = base_map.get(cid)
        c = curr_map.get(cid)
        if b and c:
            if b.passed and not c.passed:
                regressions.append(f"{cid} (PASS -> FAIL, score {b.score:.2f} -> {c.score:.2f})")
            elif not b.passed and c.passed:
                improvements.append(f"{cid} (FAIL -> PASS, score {b.score:.2f} -> {c.score:.2f})")
            elif c.score < b.score - 0.15:
                regressions.append(f"{cid} (score drop {b.score:.2f} -> {c.score:.2f})")
            elif c.score > b.score + 0.15:
                improvements.append(f"{cid} (score gain {b.score:.2f} -> {c.score:.2f})")
            else:
                unchanged.append(cid)
        elif c and not b:
            improvements.append(f"{cid} (new case: {'PASS' if c.passed else 'FAIL'})")

    return ComparisonSummary(
        baseline_file=str(baseline_path),
        current_file=str(current_path),
        pass_rate_delta=round(curr.pass_rate - base.pass_rate, 4),
        avg_score_delta=round(curr.avg_score - base.avg_score, 4),
        cost_delta_usd=round(curr.total_cost_usd - base.total_cost_usd, 6),
        latency_delta_sec=round(curr.total_latency_sec - base.total_latency_sec, 2),
        tokens_delta=curr.total_tokens - base.total_tokens,
        regressions=regressions,
        improvements=improvements,
        unchanged=unchanged,
    )


def render_comparison(summary: ComparisonSummary) -> None:
    """Render a Rich comparison summary table between baseline and current eval reports."""
    table = Table(title="Eval Regression Comparison")
    table.add_column("Metric", style="cyan")
    table.add_column("Delta (Current - Baseline)", justify="right")

    def _fmt_delta(val: float, fmt: str, higher_is_better: bool = True) -> str:
        sign = "+" if val > 0 else ""
        text = f"{sign}{fmt.format(val)}"
        if val == 0:
            return f"[dim]{text}[/dim]"
        good = (val > 0) if higher_is_better else (val < 0)
        color = "bold green" if good else "bold red"
        return f"[{color}]{text}[/{color}]"

    table.add_row("Pass Rate", _fmt_delta(summary.pass_rate_delta * 100, "{:.1f}%", higher_is_better=True))
    table.add_row("Avg Score", _fmt_delta(summary.avg_score_delta, "{:.3f}", higher_is_better=True))
    table.add_row("Total Tokens", _fmt_delta(float(summary.tokens_delta), "{:.0f}", higher_is_better=False))
    table.add_row("Total Cost (USD)", _fmt_delta(summary.cost_delta_usd, "${:.4f}", higher_is_better=False))
    table.add_row("Latency (sec)", _fmt_delta(summary.latency_delta_sec, "{:.2f}s", higher_is_better=False))

    console.print(table)
    if summary.regressions:
        console.print("[bold red]Regressions detected:[/bold red]")
        for item in summary.regressions:
            console.print(f"  - [red]{item}[/red]")
    if summary.improvements:
        console.print("[bold green]Improvements:[/bold green]")
        for item in summary.improvements:
            console.print(f"  + [green]{item}[/green]")
    if not summary.regressions and not summary.improvements:
        console.print("[dim]No significant case-level regressions or improvements detected.[/dim]")
