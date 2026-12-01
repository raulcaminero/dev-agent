import json
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from devagent.agents.planner import PlanOutput
from devagent.agents.reviewers import ReviewResult
from devagent.core.llm_router import LLMResponse, ModelTier
from devagent.evals.schemas import (
    CaseEvalResult,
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
from devagent.evals.runner import EvalRunner, compare_reports, render_markdown_summary


def test_golden_datasets_load_and_validate():
    runner = EvalRunner()
    planner_cases = runner.load_planner_cases()
    code_cases = runner.load_reviewer_cases("code")
    ui_cases = runner.load_reviewer_cases("ui")

    assert len(planner_cases) >= 5
    assert len(code_cases) >= 8
    assert len(ui_cases) >= 6

    # Ensure unique case IDs across all datasets
    all_ids = [c.id for c in planner_cases] + [c.id for c in code_cases] + [c.id for c in ui_cases]
    assert len(all_ids) == len(set(all_ids))

    # Ensure both positive and negative reviewer cases exist
    assert any(c.expected_passed for c in code_cases)
    assert any(not c.expected_passed for c in code_cases)
    assert any(c.expected_passed for c in ui_cases)
    assert any(not c.expected_passed for c in ui_cases)


def test_grade_planner_output_perfect_and_failures():
    case = PlannerEvalCase(
        id="p1",
        description="Fix pricing",
        ticket="Fix discount",
        repo_files={"src/pricing.py": "x = 1", "src/auth.py": "y = 2"},
        expected_files_to_touch=["src/pricing.py"],
        expected_files_to_read=["src/pricing.py"],
        forbidden_files=["src/auth.py"],
    )

    # 1. Perfect plan
    good_plan = PlanOutput(
        task_summary="Fix discount calculation",
        acceptance_criteria=["Handle zero total"],
        files_to_read=["./src/pricing.py"],
        files_to_touch=["src/pricing.py"],
        step_by_step_plan=["Edit calculate_discount"],
    )
    passed, score, metrics, _ = grade_planner_output(case, good_plan)
    assert passed is True
    assert score == 1.0
    assert metrics["touch_f1"] == 1.0
    assert metrics["hallucinated_reads"] == 0

    # 2. Hallucinated read file should fail
    hallucinated_plan = PlanOutput(
        task_summary="Fix discount",
        acceptance_criteria=["Done"],
        files_to_read=["src/nonexistent.py"],
        files_to_touch=["src/pricing.py"],
        step_by_step_plan=["Step 1"],
    )
    passed, score, metrics, details = grade_planner_output(case, hallucinated_plan)
    assert passed is False
    assert metrics["hallucinated_reads"] == 1
    assert "Hallucinated" in details

    # 3. Forbidden file touched should fail and penalize score
    forbidden_plan = PlanOutput(
        task_summary="Fix discount",
        acceptance_criteria=["Done"],
        files_to_read=["src/pricing.py"],
        files_to_touch=["src/pricing.py", "src/auth.py"],
        step_by_step_plan=["Step 1"],
    )
    passed, score, metrics, details = grade_planner_output(case, forbidden_plan)
    assert passed is False
    assert metrics["forbidden_violations"] == 1
    assert "forbidden" in details.lower()


def test_grade_reviewer_output_classifications():
    bug_case = ReviewerEvalCase(
        id="r_bug",
        description="SQLi",
        reviewer_type="code",
        ticket="Safe query",
        git_diff="+ query = f'SELECT * FROM u WHERE e={email}'",
        expected_passed=False,
        expected_issue_keywords=["sql", "injection"],
        max_score=5,
    )

    # True Positive (caught the bug with right keyword and low score)
    tp_res = ReviewResult(
        reviewer_name="code_review",
        passed=False,
        score=2,
        summary="Critical SQL injection vulnerability found.",
        issues=["Use parameterized queries to avoid SQL injection."],
    )
    passed, score, metrics, _ = grade_reviewer_output(bug_case, tp_res)
    assert passed is True
    assert score == 1.0
    assert metrics["classification"] == "TP"

    # False Negative (missed the bug)
    fn_res = ReviewResult(
        reviewer_name="code_review",
        passed=True,
        score=9,
        summary="Looks great!",
    )
    passed, score, metrics, _ = grade_reviewer_output(bug_case, fn_res)
    assert passed is False
    assert score == 0.0
    assert metrics["classification"] == "FN"

    # Clean case: TN vs FP
    clean_case = ReviewerEvalCase(
        id="r_clean",
        description="Clean query",
        reviewer_type="code",
        ticket="Safe query",
        git_diff="+ cursor.execute('SELECT * FROM u WHERE e=?', (email,))",
        expected_passed=True,
        min_score=7,
    )
    tn_res = ReviewResult(reviewer_name="code_review", passed=True, score=9, summary="Clean.")
    passed, score, metrics, _ = grade_reviewer_output(clean_case, tn_res)
    assert passed is True
    assert metrics["classification"] == "TN"

    fp_res = ReviewResult(reviewer_name="code_review", passed=False, score=4, summary="Rejected.")
    passed, score, metrics, _ = grade_reviewer_output(clean_case, fp_res)
    assert passed is False
    assert metrics["classification"] == "FP"


def test_compute_suite_summary_metrics():
    results = [
        CaseEvalResult(
            case_id="p1",
            suite="planner",
            passed=True,
            score=1.0,
            metrics={"touch_recall": 1.0, "touch_precision": 1.0, "touch_f1": 1.0, "hallucinated_reads": 0},
        ),
        CaseEvalResult(case_id="c1", suite="code_reviewer", passed=True, score=1.0, metrics={"classification": "TP"}),
        CaseEvalResult(case_id="c2", suite="code_reviewer", passed=False, score=0.0, metrics={"classification": "FN"}),
        CaseEvalResult(case_id="c3", suite="code_reviewer", passed=True, score=1.0, metrics={"classification": "TN"}),
        CaseEvalResult(case_id="c4", suite="code_reviewer", passed=False, score=0.0, metrics={"classification": "FP"}),
    ]
    summary = compute_suite_summary(results)
    assert summary["planner_avg_touch_f1"] == 1.0
    assert summary["code_reviewer_bug_catch_rate"] == 0.5
    assert summary["code_reviewer_false_positive_rate"] == 0.5
    assert summary["code_reviewer_accuracy"] == 0.5


def test_eval_runner_mocked_and_comparison(tmp_path: Path):
    # Create minimal custom evals_dir
    datasets = tmp_path / "datasets"
    datasets.mkdir()

    (datasets / "planner_cases.json").write_text(
        json.dumps([
            {
                "id": "mock_plan_1",
                "description": "Mock planner test",
                "ticket": "Update math.py",
                "repo_files": {"math.py": "def add(a, b): return a + b\n"},
                "expected_files_to_touch": ["math.py"],
                "expected_files_to_read": ["math.py"],
            }
        ]),
        encoding="utf-8",
    )
    (datasets / "ui_reviewer_cases.json").write_text(
        json.dumps([
            {
                "id": "mock_ui_skip",
                "description": "Backend skip",
                "reviewer_type": "ui",
                "ticket": "Backend change",
                "git_diff": "diff --git a/math.py b/math.py\n+def sub(a, b): return a - b\n",
                "expected_passed": True,
                "min_score": 10,
            }
        ]),
        encoding="utf-8",
    )

    runner = EvalRunner(evals_dir=tmp_path)

    mock_plan_json = json.dumps({
        "task_summary": "Update math.py",
        "acceptance_criteria": ["Update add"],
        "files_to_read": ["math.py"],
        "files_to_touch": ["math.py"],
        "step_by_step_plan": ["Edit math.py"],
    })
    mock_resp = LLMResponse(
        content=mock_plan_json,
        model="mock-model",
        tier=ModelTier.TIER1_REASONING,
        total_tokens=150,
        cost_usd=0.001,
        latency_sec=0.2,
    )

    async def _execute():
        with patch.object(runner.router, "call", new=AsyncMock(return_value=mock_resp)) as mock_call:
            report, saved_path = await runner.run(suite="component", save_report=True)
            assert mock_call.await_count == 1
            return report, saved_path

    # Drive mocked coroutine deterministically without requiring OS loopback sockets
    coro = _execute()
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        report, saved_path = stop.value

    assert report.total_cases == 2
    assert report.passed_cases == 2
    assert report.pass_rate == 1.0
    assert saved_path is not None and saved_path.exists()

    # Build a regressed second report and test compare_reports
    regressed = report.model_copy(deep=True)
    regressed.results[0].passed = False
    regressed.results[0].score = 0.2
    regressed.passed_cases = 1
    regressed.pass_rate = 0.5
    regressed.avg_score = 0.6

    curr_path = tmp_path / "results" / "current.json"
    curr_path.write_text(regressed.model_dump_json(indent=2), encoding="utf-8")

    diff = compare_reports(saved_path, curr_path)
    assert diff.pass_rate_delta == -0.5
    assert len(diff.regressions) == 1
    assert "mock_plan_1" in diff.regressions[0]


def test_e2e_benchmarks_load_and_fail_before_fix(tmp_path: Path):
    """Every E2E benchmark must load cleanly and FAIL its hidden tests on the unmodified starter repo."""
    import shutil

    runner = EvalRunner()
    benchmarks = runner.load_e2e_benchmarks()
    assert len(benchmarks) >= 5

    ids = [b.id for b in benchmarks]
    assert len(ids) == len(set(ids))

    for bench in benchmarks:
        bench_dir = Path(bench.benchmark_dir)
        assert (bench_dir / "repo").exists()
        assert (bench_dir / "hidden").exists()

        sandbox = tmp_path / bench.id
        shutil.copytree(bench_dir / "repo", sandbox)
        for item in (bench_dir / "hidden").rglob("*"):
            if item.is_file():
                dest = sandbox / item.relative_to(bench_dir / "hidden")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)

        passed, out = EvalRunner.run_verify_command(sandbox, bench.verify_command)
        assert passed is False, f"Benchmark {bench.id} unexpectedly passed BEFORE any fix! Output:\n{out}"


def test_grade_e2e_result_and_summary():
    case = E2EBenchmarkCase(id="e2e_1", description="Test", ticket="Fix X")

    passed, score, metrics, _ = grade_e2e_result(
        case=case,
        hidden_tests_passed=True,
        verify_output="2 passed in 0.1s",
        agent_approved=True,
        iterations_run=1,
        patch_apply_errors=0,
        rollbacks_count=0,
    )
    assert passed is True
    assert score == 1.0
    assert metrics["first_try_patch_success"] is True
    assert metrics["verdict_aligned"] is True

    # Resolved on 2nd iteration with 1 patch error
    passed2, score2, metrics2, _ = grade_e2e_result(
        case=case,
        hidden_tests_passed=True,
        verify_output="2 passed",
        agent_approved=True,
        iterations_run=2,
        patch_apply_errors=1,
        rollbacks_count=0,
    )
    assert passed2 is True
    assert 0.8 <= score2 < 1.0
    assert metrics2["first_try_patch_success"] is False

    # Failed hidden tests
    passed3, score3, metrics3, _ = grade_e2e_result(
        case=case,
        hidden_tests_passed=False,
        verify_output="1 failed",
        agent_approved=True,
        iterations_run=1,
    )
    assert passed3 is False
    assert score3 == 0.0
    assert metrics3["verdict_aligned"] is False

    summary = compute_suite_summary([
        CaseEvalResult(case_id="e1", suite="e2e", passed=passed, score=score, metrics=metrics),
        CaseEvalResult(case_id="e2", suite="e2e", passed=passed3, score=score3, metrics=metrics3),
    ])
    assert summary["e2e_resolved_rate_pass_at_1"] == 0.5
    assert summary["e2e_self_approval_alignment"] == 0.5


def test_eval_runner_e2e_sandbox_with_mocked_loop(tmp_path: Path):
    """Verify EvalRunner runs LoopEngine in isolated temp sandbox, injects hidden tests after, and passes."""
    runner = EvalRunner()

    async def fake_execute(self, ticket_text, ticket_id=None, interactive=False, prefer_graphify=True):
        # Verify hidden test is NOT visible to the agent during LoopEngine.execute!
        assert not (self.root_dir / "test_eval_hidden.py").exists()

        # Apply the real fix to billing/pricing.py inside the sandbox
        pricing = self.root_dir / "billing" / "pricing.py"
        pricing.write_text(
            "def apply_discount(total: float, percent: float) -> float:\n"
            "    if total < 0 or percent < 0 or percent > 100:\n"
            "        raise ValueError('invalid input')\n"
            "    return round(total - (total * (percent / 100.0)), 2)\n\n"
            "def format_price(amount: float) -> str:\n"
            "    return f'${amount:.2f}'\n",
            encoding="utf-8",
        )
        self.router.total_tokens = 320
        self.router.total_cost = 0.002
        self.last_run_record = {
            "iterations_run": 1,
            "patch_apply_errors_count": 0,
            "rollbacks_count": 0,
        }
        return True

    async def _run():
        with patch("devagent.evals.runner.LoopEngine.execute", new=fake_execute):
            return await runner.run(
                suite="e2e",
                case_filter="py_bugfix_discount",
                save_report=True,
                output_path=tmp_path / "e2e_report.json",
            )

    coro = _run()
    try:
        while True:
            coro.send(None)
    except StopIteration as stop:
        report, saved_path = stop.value

    assert report.total_cases == 1
    assert report.passed_cases == 1
    assert report.pass_rate == 1.0
    assert report.results[0].case_id == "e2e_py_bugfix_discount"
    assert report.results[0].score == 1.0
    assert report.summary_metrics["e2e_resolved_rate_pass_at_1"] == 1.0
    assert saved_path is not None and saved_path.exists()


def test_render_markdown_summary_and_workflow_yaml():
    import yaml

    report = EvalReport(
        timestamp="2026-12-01T12:00:00",
        suite="component",
        model_overrides={"tier1": "gemini/gemini-1.5-pro"},
        total_cases=2,
        passed_cases=1,
        pass_rate=0.5,
        avg_score=0.5,
        summary_metrics={"code_reviewer_bug_catch_rate": 0.5},
        total_tokens=400,
        total_cost_usd=0.0025,
        total_latency_sec=1.4,
        results=[
            CaseEvalResult(
                case_id="case_pass",
                suite="code_reviewer",
                passed=True,
                score=1.0,
                details="Class=TP | caught bug",
                tokens=200,
                cost_usd=0.0012,
                latency_sec=0.7,
            ),
            CaseEvalResult(
                case_id="case_fail",
                suite="code_reviewer",
                passed=False,
                score=0.0,
                details="Class=FN | missed bug",
                tokens=200,
                cost_usd=0.0013,
                latency_sec=0.7,
            ),
        ],
    )

    md = render_markdown_summary(report)
    assert "## 🧪 DevAgent Eval Scorecard (`component`)" in md
    assert "**50.0%**" in md
    assert "`$0.0025 USD`" in md
    assert "✅ PASS" in md
    assert "❌ FAIL" in md
    assert "`case_pass`" in md
    assert "code_reviewer_bug_catch_rate" in md

    # Validate .github/workflows/evals.yml parses cleanly and is opt-in workflow_dispatch only
    wf_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "evals.yml"
    assert wf_path.exists()
    wf_data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    # PyYAML parses unquoted "on" key as boolean True in YAML 1.1
    triggers = wf_data.get("on") or wf_data.get(True)
    assert "workflow_dispatch" in triggers
    assert "push" not in triggers
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert "suite" in inputs
    assert "e2e" in inputs["suite"]["options"]
    assert "max_cost" in inputs


