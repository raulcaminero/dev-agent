import json
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from devagent.agents.planner import PlanOutput
from devagent.agents.reviewers import ReviewResult
from devagent.core.llm_router import LLMResponse, ModelTier
from devagent.evals.schemas import CaseEvalResult, EvalReport, PlannerEvalCase, ReviewerEvalCase
from devagent.evals.graders import compute_suite_summary, grade_planner_output, grade_reviewer_output
from devagent.evals.runner import EvalRunner, compare_reports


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
