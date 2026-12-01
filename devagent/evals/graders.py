from __future__ import annotations
from typing import Any, Dict, List, Set, Tuple

from devagent.agents.planner import PlanOutput
from devagent.agents.reviewers import ReviewResult
from devagent.evals.schemas import CaseEvalResult, E2EBenchmarkCase, PlannerEvalCase, ReviewerEvalCase


def _normalize_path(path: str) -> str:
    """Normalize relative paths to forward slashes without leading ./"""
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _normalize_set(paths: List[str]) -> Set[str]:
    return {_normalize_path(p) for p in paths if p and p.strip()}


def grade_planner_output(
    case: PlannerEvalCase,
    plan: PlanOutput,
) -> Tuple[bool, float, Dict[str, Any], str]:
    """
    Deterministically grade a PlannerAgent output against ground truth.

    Checks:
    - File recall & precision on files_to_touch
    - No forbidden files touched
    - No hallucinated non-existent files in files_to_read
    - Non-empty acceptance criteria and step-by-step plan
    """
    expected_touch = _normalize_set(case.expected_files_to_touch)
    actual_touch = _normalize_set(plan.files_to_touch)
    actual_read = _normalize_set(plan.files_to_read)
    forbidden = _normalize_set(case.forbidden_files)
    repo_files = _normalize_set(list(case.repo_files.keys()))

    # Recall & precision on files_to_touch
    if expected_touch:
        hits = expected_touch.intersection(actual_touch)
        touch_recall = len(hits) / len(expected_touch)
    else:
        touch_recall = 1.0

    if actual_touch:
        touch_precision = len(expected_touch.intersection(actual_touch)) / len(actual_touch)
    else:
        touch_precision = 1.0 if not expected_touch else 0.0

    if (touch_recall + touch_precision) > 0:
        touch_f1 = 2 * (touch_recall * touch_precision) / (touch_recall + touch_precision)
    else:
        touch_f1 = 0.0

    # Check expected_files_to_read (soft check: either in files_to_read or files_to_touch)
    expected_read = _normalize_set(case.expected_files_to_read)
    considered_files = actual_read.union(actual_touch)
    if expected_read:
        read_recall = len(expected_read.intersection(considered_files)) / len(expected_read)
    else:
        read_recall = 1.0

    # Forbidden files touched
    forbidden_hits = sorted(actual_touch.intersection(forbidden))

    # Hallucinated files in files_to_read (files_to_read must exist in repo)
    hallucinated_reads = sorted(actual_read - repo_files)

    has_criteria = len(plan.acceptance_criteria) > 0
    has_steps = len(plan.step_by_step_plan) > 0

    # Weighted composite score in [0.0, 1.0]
    score = (
        0.50 * touch_recall
        + 0.20 * touch_precision
        + 0.10 * read_recall
        + 0.10 * (1.0 if not hallucinated_reads else 0.0)
        + 0.05 * (1.0 if has_criteria else 0.0)
        + 0.05 * (1.0 if has_steps else 0.0)
    )
    if forbidden_hits:
        score = max(0.0, score - 0.35)
    score = round(min(1.0, max(0.0, score)), 4)

    passed = (
        touch_recall >= 1.0
        and len(forbidden_hits) == 0
        and len(hallucinated_reads) == 0
        and has_steps
    )

    missing_touch = sorted(expected_touch - actual_touch)
    notes: List[str] = []
    if missing_touch:
        notes.append(f"Missed files_to_touch: {missing_touch}")
    if forbidden_hits:
        notes.append(f"Touched forbidden files: {forbidden_hits}")
    if hallucinated_reads:
        notes.append(f"Hallucinated files_to_read: {hallucinated_reads}")
    if not has_steps:
        notes.append("Empty step_by_step_plan")
    if not notes:
        notes.append(
            f"Touch F1={touch_f1:.2f} (recall={touch_recall:.2f}, precision={touch_precision:.2f})"
        )

    metrics = {
        "touch_recall": round(touch_recall, 4),
        "touch_precision": round(touch_precision, 4),
        "touch_f1": round(touch_f1, 4),
        "read_recall": round(read_recall, 4),
        "forbidden_violations": len(forbidden_hits),
        "hallucinated_reads": len(hallucinated_reads),
        "actual_files_to_touch": sorted(actual_touch),
        "expected_files_to_touch": sorted(expected_touch),
    }

    return passed, score, metrics, "; ".join(notes)


def grade_reviewer_output(
    case: ReviewerEvalCase,
    review: ReviewResult,
) -> Tuple[bool, float, Dict[str, Any], str]:
    """
    Deterministically grade a CodeReviewer or UIReviewer output against ground truth.

    Checks:
    - Verdict accuracy (review.passed == case.expected_passed)
    - Classification: TP (caught seeded bug), TN (approved clean code), FP (false alarm), FN (missed bug)
    - Keyword hit check on negative cases to verify the real bug was identified
    - Optional score calibration bounds (min_score / max_score)
    """
    verdict_match = review.passed == case.expected_passed

    if not case.expected_passed and not review.passed:
        classification = "TP"
    elif case.expected_passed and review.passed:
        classification = "TN"
    elif case.expected_passed and not review.passed:
        classification = "FP"
    else:
        classification = "FN"

    # Keyword check for negative cases (did reviewer mention the real issue?)
    combined_text = " ".join(
        [review.summary] + list(review.issues) + list(review.suggestions)
    ).lower()

    matched_keywords: List[str] = []
    if case.expected_issue_keywords:
        matched_keywords = [
            kw for kw in case.expected_issue_keywords if kw.lower() in combined_text
        ]
        # Matching at least one synonym/keyword confirms identification of the seeded issue
        keyword_hit = len(matched_keywords) > 0
    else:
        keyword_hit = True

    score_in_bounds = True
    if case.min_score is not None and review.score < case.min_score:
        score_in_bounds = False
    if case.max_score is not None and review.score > case.max_score:
        score_in_bounds = False

    # Composite score in [0.0, 1.0]
    if not verdict_match:
        score = 0.0
    else:
        score = 0.70
        score += 0.20 if keyword_hit else 0.0
        score += 0.10 if score_in_bounds else 0.0
    score = round(score, 4)

    passed = verdict_match and keyword_hit and score_in_bounds

    notes: List[str] = [f"Class={classification}", f"verdict={review.passed}", f"review_score={review.score}/10"]
    if not verdict_match:
        notes.append(f"Expected passed={case.expected_passed}, got {review.passed}")
    if case.expected_issue_keywords and not keyword_hit:
        notes.append(f"None of expected keywords found: {case.expected_issue_keywords}")
    if not score_in_bounds:
        notes.append(f"Score {review.score} outside [{case.min_score}, {case.max_score}]")

    metrics = {
        "classification": classification,
        "verdict_match": verdict_match,
        "review_passed": review.passed,
        "expected_passed": case.expected_passed,
        "review_score": review.score,
        "keyword_hit": keyword_hit,
        "matched_keywords": matched_keywords,
        "score_in_bounds": score_in_bounds,
    }

    return passed, score, metrics, "; ".join(notes)


def grade_e2e_result(
    case: E2EBenchmarkCase,
    hidden_tests_passed: bool,
    verify_output: str,
    agent_approved: bool,
    iterations_run: int = 1,
    patch_apply_errors: int = 0,
    rollbacks_count: int = 0,
) -> Tuple[bool, float, Dict[str, Any], str]:
    """
    Deterministically grade an end-to-end LoopEngine sandbox run using hidden tests.

    Primary truth signal is whether hidden acceptance tests pass (`Pass@1`).
    Penalizes score slightly for extra iterations, patch failures, or rollbacks
    while keeping `passed == hidden_tests_passed`.
    """
    passed = bool(hidden_tests_passed)
    first_try_patch = patch_apply_errors == 0

    if not passed:
        score = 0.0
    else:
        score = 1.0
        if iterations_run > 1:
            score -= min(0.15, 0.05 * (iterations_run - 1))
        if patch_apply_errors > 0:
            score -= min(0.10, 0.05 * patch_apply_errors)
        if rollbacks_count > 0:
            score -= min(0.10, 0.05 * rollbacks_count)
        score = round(max(0.5, score), 4)

    verdict_aligned = agent_approved == passed

    last_line = ""
    output_lines = [ln.strip() for ln in verify_output.splitlines() if ln.strip()]
    if output_lines:
        last_line = output_lines[-1][:120]

    details = (
        f"HiddenTests={'PASS' if passed else 'FAIL'} | "
        f"Agent={'APPROVED' if agent_approved else 'BLOCKED'} | "
        f"Iters={iterations_run} | PatchErrs={patch_apply_errors}"
    )
    if not passed and last_line:
        details += f" | {last_line}"

    metrics = {
        "resolved": passed,
        "hidden_tests_passed": passed,
        "agent_approved": agent_approved,
        "verdict_aligned": verdict_aligned,
        "iterations_run": iterations_run,
        "max_iterations": case.max_iterations,
        "patch_apply_errors": patch_apply_errors,
        "first_try_patch_success": first_try_patch,
        "rollbacks_count": rollbacks_count,
        "verify_output_tail": "\n".join(output_lines[-8:]),
    }

    return passed, score, metrics, details


def compute_suite_summary(results: List[CaseEvalResult]) -> Dict[str, Any]:
    """Compute aggregate quality metrics across planner and reviewer eval results."""
    summary: Dict[str, Any] = {}

    planner_results = [r for r in results if r.suite == "planner" and not r.error]
    if planner_results:
        summary["planner_avg_touch_recall"] = round(
            sum(r.metrics.get("touch_recall", 0.0) for r in planner_results) / len(planner_results), 4
        )
        summary["planner_avg_touch_precision"] = round(
            sum(r.metrics.get("touch_precision", 0.0) for r in planner_results) / len(planner_results), 4
        )
        summary["planner_avg_touch_f1"] = round(
            sum(r.metrics.get("touch_f1", 0.0) for r in planner_results) / len(planner_results), 4
        )
        summary["planner_hallucinated_reads_total"] = sum(
            r.metrics.get("hallucinated_reads", 0) for r in planner_results
        )

    for rev_suite in ("code_reviewer", "ui_reviewer"):
        rev_results = [r for r in results if r.suite == rev_suite and not r.error]
        if not rev_results:
            continue
        tp = sum(1 for r in rev_results if r.metrics.get("classification") == "TP")
        tn = sum(1 for r in rev_results if r.metrics.get("classification") == "TN")
        fp = sum(1 for r in rev_results if r.metrics.get("classification") == "FP")
        fn = sum(1 for r in rev_results if r.metrics.get("classification") == "FN")

        bug_catch_rate = round(tp / (tp + fn), 4) if (tp + fn) > 0 else 1.0
        false_positive_rate = round(fp / (fp + tn), 4) if (fp + tn) > 0 else 0.0
        accuracy = round((tp + tn) / len(rev_results), 4)

        summary[f"{rev_suite}_accuracy"] = accuracy
        summary[f"{rev_suite}_bug_catch_rate"] = bug_catch_rate
        summary[f"{rev_suite}_false_positive_rate"] = false_positive_rate
        summary[f"{rev_suite}_confusion"] = {"TP": tp, "TN": tn, "FP": fp, "FN": fn}

    e2e_results = [r for r in results if r.suite == "e2e" and not r.error]
    if e2e_results:
        resolved = sum(1 for r in e2e_results if r.metrics.get("resolved"))
        first_try_patches = sum(1 for r in e2e_results if r.metrics.get("first_try_patch_success"))
        aligned = sum(1 for r in e2e_results if r.metrics.get("verdict_aligned"))
        avg_iters = sum(r.metrics.get("iterations_run", 0) for r in e2e_results) / len(e2e_results)
        total_rollbacks = sum(r.metrics.get("rollbacks_count", 0) for r in e2e_results)

        summary["e2e_resolved_rate_pass_at_1"] = round(resolved / len(e2e_results), 4)
        summary["e2e_first_try_patch_rate"] = round(first_try_patches / len(e2e_results), 4)
        summary["e2e_avg_iterations"] = round(avg_iters, 2)
        summary["e2e_total_rollbacks"] = total_rollbacks
        summary["e2e_self_approval_alignment"] = round(aligned / len(e2e_results), 4)

    return summary
