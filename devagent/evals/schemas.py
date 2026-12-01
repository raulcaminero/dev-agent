from __future__ import annotations
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class PlannerEvalCase(BaseModel):
    """Evaluation test case for PlannerAgent + CodeGraph indexing."""

    id: str
    description: str
    ticket: str
    repo_files: Dict[str, str] = Field(
        description="Relative file path -> file content used to build a temporary repo for CodeGraph"
    )
    expected_files_to_touch: List[str] = Field(default_factory=list)
    expected_files_to_read: List[str] = Field(default_factory=list)
    forbidden_files: List[str] = Field(default_factory=list)
    active_skills: List[str] = Field(default_factory=list)


class ReviewerEvalCase(BaseModel):
    """Evaluation test case for CodeReviewer or UIReviewer."""

    id: str
    description: str
    reviewer_type: Literal["code", "ui"]
    ticket: str
    acceptance_criteria: List[str] = Field(default_factory=list)
    git_diff: str
    expected_passed: bool
    expected_issue_keywords: List[str] = Field(
        default_factory=list,
        description="Optional keywords expected in reviewer issues/summary when expected_passed is False",
    )
    min_score: Optional[int] = None
    max_score: Optional[int] = None
    skills_prompt: str = ""


class E2EBenchmarkCase(BaseModel):
    """End-to-end sandbox benchmark task (mini SWE-bench style)."""

    id: str
    description: str
    ticket: str
    language: Optional[str] = "python"
    max_iterations: int = 3
    max_cost_usd: float = 0.50
    test_command: Optional[str] = None
    verify_command: str = "{python} -m pytest test_eval_hidden.py -q"
    run_qa_tests: bool = True
    benchmark_dir: Optional[str] = Field(
        default=None,
        description="Filesystem path to the benchmark folder containing repo/ and hidden/",
    )


class CaseEvalResult(BaseModel):
    """Result for a single evaluated case."""

    case_id: str
    suite: str
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    metrics: Dict[str, Any] = Field(default_factory=dict)
    details: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    latency_sec: float = 0.0
    error: Optional[str] = None


class EvalReport(BaseModel):
    """Aggregated evaluation scorecard for a run."""

    timestamp: str
    suite: str
    model_overrides: Dict[str, str] = Field(default_factory=dict)
    total_cases: int = 0
    passed_cases: int = 0
    pass_rate: float = 0.0
    avg_score: float = 0.0
    summary_metrics: Dict[str, Any] = Field(default_factory=dict)
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    total_latency_sec: float = 0.0
    results: List[CaseEvalResult] = Field(default_factory=list)


class ComparisonSummary(BaseModel):
    """Delta comparison between a baseline EvalReport and a current EvalReport."""

    baseline_file: str
    current_file: str
    pass_rate_delta: float
    avg_score_delta: float
    cost_delta_usd: float
    latency_delta_sec: float
    tokens_delta: int
    regressions: List[str] = Field(default_factory=list)
    improvements: List[str] = Field(default_factory=list)
    unchanged: List[str] = Field(default_factory=list)
