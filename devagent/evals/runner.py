from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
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
from devagent.core.loop_engine import LoopEngine
from devagent.agents.planner import PlannerAgent
from devagent.agents.reviewers.code_reviewer import CodeReviewer
from devagent.agents.reviewers.ui_reviewer import UIReviewer
from devagent.evals.schemas import (
    CaseEvalResult,
    ComparisonSummary,
    E2EBenchmarkCase,
    EvalReport,
    PlannerEvalCase,
    ReviewerEvalCase,
)
from devagent.evals.graders import (
    compute_suite_summary,
    grade_e2e_result,
    grade_planner_output,
    grade_reviewer_output,
)

console = Console()

VALID_SUITES = ("component", "planner", "code_reviewer", "ui_reviewer", "e2e", "all")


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
        self.benchmarks_dir = self.evals_dir / "benchmarks"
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

    def load_e2e_benchmarks(self) -> List[E2EBenchmarkCase]:
        """Discover all E2E sandbox benchmarks under evals/benchmarks/*/benchmark.json."""
        if not self.benchmarks_dir.exists():
            return []
        cases: List[E2EBenchmarkCase] = []
        for meta_file in sorted(self.benchmarks_dir.glob("*/benchmark.json")):
            raw = json.loads(meta_file.read_text(encoding="utf-8"))
            raw["benchmark_dir"] = str(meta_file.parent.resolve())
            cases.append(E2EBenchmarkCase(**raw))
        return cases

    def list_all_cases(self) -> List[Tuple[str, str, str]]:
        """Return list of (suite, case_id, description) tuples for all available datasets & benchmarks."""
        items: List[Tuple[str, str, str]] = []
        for c in self.load_planner_cases():
            items.append(("planner", c.id, c.description))
        for c in self.load_reviewer_cases("code"):
            items.append(("code_reviewer", c.id, c.description))
        for c in self.load_reviewer_cases("ui"):
            items.append(("ui_reviewer", c.id, c.description))
        for c in self.load_e2e_benchmarks():
            items.append(("e2e", c.id, c.description))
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

    @staticmethod
    def _init_sandbox_git(sandbox_root: Path) -> None:
        """Initialize an isolated local Git repository with an initial commit."""
        cmds = [
            ["git", "init"],
            ["git", "config", "user.email", "eval@devagent.local"],
            ["git", "config", "user.name", "DevAgent Eval"],
            ["git", "add", "-A"],
            ["git", "commit", "-m", "chore: initial benchmark snapshot"],
        ]
        for cmd in cmds:
            subprocess.run(cmd, cwd=str(sandbox_root), capture_output=True, text=True, check=False)

    @staticmethod
    def run_verify_command(sandbox_root: Path, verify_command: str, timeout: int = 60) -> Tuple[bool, str]:
        """Run a benchmark's hidden verification command inside the sandbox."""
        py_exe = f'"{sys.executable}"'
        resolved_cmd = verify_command.replace("{python}", py_exe)

        env = os.environ.copy()
        repo_pkg_root = str(Path(__file__).resolve().parents[2])
        existing_pp = env.get("PYTHONPATH", "")
        pp_parts = [str(sandbox_root), repo_pkg_root]
        if existing_pp:
            pp_parts.append(existing_pp)
        env["PYTHONPATH"] = os.pathsep.join(pp_parts)

        try:
            proc = subprocess.run(
                resolved_cmd,
                shell=True,
                cwd=str(sandbox_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            return proc.returncode == 0, combined
        except subprocess.TimeoutExpired:
            return False, f"Verification timed out after {timeout}s"
        except Exception as exc:
            return False, f"Verification execution error: {exc}"

    async def _run_e2e_benchmark(self, case: E2EBenchmarkCase) -> CaseEvalResult:
        """Execute full LoopEngine inside an isolated temp Git sandbox and verify with hidden tests."""
        t0 = time.perf_counter()
        if not case.benchmark_dir:
            return CaseEvalResult(
                case_id=case.id,
                suite="e2e",
                passed=False,
                score=0.0,
                details="Missing benchmark_dir",
                error="Missing benchmark_dir",
            )

        bench_path = Path(case.benchmark_dir)
        repo_src = bench_path / "repo"
        hidden_src = bench_path / "hidden"

        remaining_budget = max(0.0, self.config.loop.max_cost_usd - self.router.total_cost)
        if remaining_budget <= 0.0:
            raise BudgetExceededError("Eval run budget already exhausted before starting E2E benchmark.")

        task_budget = min(case.max_cost_usd, remaining_budget)
        tokens_used = 0
        cost_used = 0.0

        try:
            with tempfile.TemporaryDirectory(prefix=f"devagent_e2e_{case.id}_") as tmp:
                sandbox_root = Path(tmp) / "workspace"
                shutil.copytree(repo_src, sandbox_root)
                self._init_sandbox_git(sandbox_root)

                task_cfg = self.config.model_copy(deep=True)
                task_cfg.project_name = case.id
                task_cfg.project_root = str(sandbox_root)
                task_cfg.language = case.language
                task_cfg.loop.max_iterations = case.max_iterations
                task_cfg.loop.max_cost_usd = task_budget
                task_cfg.loop.run_qa_tests = case.run_qa_tests
                if case.test_command:
                    task_cfg.loop.test_command = case.test_command.replace("{python}", f'"{sys.executable}"')

                engine = LoopEngine(config=task_cfg, project_root=sandbox_root)
                agent_approved = await engine.execute(
                    ticket_text=case.ticket,
                    ticket_id=case.id,
                    interactive=False,
                    prefer_graphify=False,
                )

                tokens_used = engine.router.total_tokens
                cost_used = engine.router.total_cost
                self.router.total_tokens += tokens_used
                self.router.total_cost += cost_used

                rec = engine.last_run_record or {}
                iterations_run = int(rec.get("iterations_run", 1))
                patch_errors = int(rec.get("patch_apply_errors_count", 0))
                rollbacks = int(rec.get("rollbacks_count", 0))

                # Inject hidden verification files ONLY AFTER LoopEngine finishes
                if hidden_src.exists():
                    for item in hidden_src.rglob("*"):
                        if item.is_file():
                            rel = item.relative_to(hidden_src)
                            dest = sandbox_root / rel
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(item, dest)

                hidden_passed, verify_out = self.run_verify_command(sandbox_root, case.verify_command)

            passed, score, metrics, details = grade_e2e_result(
                case=case,
                hidden_tests_passed=hidden_passed,
                verify_output=verify_out,
                agent_approved=agent_approved,
                iterations_run=iterations_run,
                patch_apply_errors=patch_errors,
                rollbacks_count=rollbacks,
            )
            err = None
        except BudgetExceededError:
            raise
        except Exception as exc:
            passed, score, metrics, details = False, 0.0, {}, f"Exception: {exc}"
            err = str(exc)

        latency = round(time.perf_counter() - t0, 2)
        return CaseEvalResult(
            case_id=case.id,
            suite="e2e",
            passed=passed,
            score=score,
            metrics=metrics,
            details=details,
            tokens=tokens_used,
            cost_usd=round(cost_used, 6),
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

        if suite == "component":
            suites_to_run = ["planner", "code_reviewer", "ui_reviewer"]
        elif suite == "all":
            suites_to_run = ["planner", "code_reviewer", "ui_reviewer", "e2e"]
        else:
            suites_to_run = [suite]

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
            elif current_suite == "e2e":
                cases = self.load_e2e_benchmarks()
                if filter_lc:
                    cases = [c for c in cases if filter_lc in c.id.lower() or filter_lc in c.description.lower()]
                for case in cases:
                    try:
                        res = await self._run_e2e_benchmark(case)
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


def render_markdown_summary(report: EvalReport) -> str:
    """Render an EvalReport as GitHub-Flavored Markdown (ideal for $GITHUB_STEP_SUMMARY)."""
    lines = [
        f"## 🧪 DevAgent Eval Scorecard (`{report.suite}`)",
        "",
        f"- **Pass Rate:** `{report.passed_cases}/{report.total_cases}` (**{report.pass_rate * 100:.1f}%**)",
        f"- **Average Score:** `{report.avg_score:.2f}`",
        f"- **Total Tokens:** `{report.total_tokens}`",
        f"- **Total Cost:** `${report.total_cost_usd:.4f} USD`",
        f"- **Total Latency:** `{report.total_latency_sec:.1f}s`",
    ]
    if report.model_overrides:
        overrides_str = ", ".join(f"{k}={v}" for k, v in report.model_overrides.items())
        lines.append(f"- **Model Overrides:** `{overrides_str}`")

    if report.summary_metrics:
        lines.extend(["", "### Aggregate Metrics", ""])
        for k, v in report.summary_metrics.items():
            lines.append(f"- **{k}:** `{v}`")

    lines.extend([
        "",
        "### Case Results",
        "",
        "| Suite | Case ID | Status | Score | Tokens | Cost | Latency | Details |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ])
    for r in report.results:
        status_icon = "✅ PASS" if r.passed else "❌ FAIL"
        safe_details = r.details.replace("|", "\\|").replace("\n", " ")[:120]
        lines.append(
            f"| `{r.suite}` | `{r.case_id}` | {status_icon} | {r.score:.2f} | "
            f"{r.tokens} | `${r.cost_usd:.4f}` | {r.latency_sec:.1f}s | {safe_details} |"
        )

    lines.append("")
    return "\n".join(lines)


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
