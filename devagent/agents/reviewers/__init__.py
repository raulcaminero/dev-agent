from __future__ import annotations
from typing import List
from pydantic import BaseModel, Field


class ReviewResult(BaseModel):
    reviewer_name: str
    passed: bool
    score: int = Field(default=10, ge=1, le=10)
    summary: str
    issues: List[str] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)
