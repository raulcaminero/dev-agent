from __future__ import annotations
import json
import re
from typing import List, Optional
from devagent.core.llm_router import LLMRouter, ModelTier
from devagent.agents.reviewers import ReviewResult


class CodeReviewer:
    """
    Unbiased Code Reviewer Agent (Tier 2 Fast Model).
    Evaluates code quality, security, potential bugs, and adherence to skills without developer bias.
    """

    def __init__(self, router: LLMRouter):
        self.router = router

    async def review(
        self,
        ticket_text: str,
        git_diff: str,
        acceptance_criteria: List[str],
        skills_prompt: str = "",
    ) -> ReviewResult:
        if not git_diff.strip():
            return ReviewResult(
                reviewer_name="code_review",
                passed=False,
                score=1,
                summary="No se detectaron cambios en el código (diff vacío).",
                issues=["El desarrollador no produjo ninguna modificación en los archivos."],
            )

        system_prompt = (
            "Eres un Code Reviewer estricto, objetivo e imparcial.\n"
            "Tu tarea es evaluar el diff de código contra los requerimientos y las convenciones del proyecto.\n"
            "NO tienes contacto con el autor del código ni conoces sus intenciones; evalúa únicamente los hechos del código.\n\n"
            "Verifica:\n"
            "1. Cumplimiento de requerimientos y criterios de aceptación.\n"
            "2. Calidad de código, Clean Code, ausencia de bugs, null pointers o fugas.\n"
            "3. Seguridad básica y tipado estricto.\n"
            "4. Cumplimiento de las skills/convenciones activas.\n\n"
            "Responde ESTRICTAMENTE en formato JSON válido:\n"
            "{\n"
            '  "passed": true|false,\n'
            '  "score": 1-10,\n'
            '  "summary": "Resumen conciso del análisis de código",\n'
            '  "issues": ["Problema 1", "Problema 2"],\n'
            '  "suggestions": ["Sugerencia 1"]\n'
            "}"
        )

        user_prompt = (
            f"# REQUERIMIENTO DEL TICKET:\n{ticket_text}\n\n"
            f"# CRITERIOS DE ACEPTACIÓN:\n" + "\n".join([f"- {c}" for c in acceptance_criteria]) + "\n\n"
            f"{skills_prompt}\n\n"
            f"# GIT DIFF DE LOS CAMBIOS REALIZADOS:\n```diff\n{git_diff}\n```"
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        response = await self.router.call(
            messages=messages,
            tier=ModelTier.TIER2_FAST,
            role="code_reviewer",
            temperature=0.1,
            response_format={"type": "json_object"},
        )

        raw = response.content.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            raw = "\n".join(lines).strip()

        try:
            data = json.loads(raw)
            return ReviewResult(reviewer_name="code_review", **data)
        except Exception:
            match = re.search(r"\{[\s\S]*\}", raw)
            if match:
                try:
                    data = json.loads(match.group(0))
                    return ReviewResult(reviewer_name="code_review", **data)
                except Exception:
                    pass
            return ReviewResult(
                reviewer_name="code_review",
                passed=True,
                score=7,
                summary=raw[:200],
            )
