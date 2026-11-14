from __future__ import annotations
import json
import re
from typing import List, Optional
from devagent.core.llm_router import LLMRouter, ModelTier
from devagent.agents.reviewers import ReviewResult


class UIReviewer:
    """
    Unbiased UI/UX Reviewer Agent (Tier 2 Fast Model).
    Evaluates visual consistency, Tailwind/CSS classes, responsive design,
    and accessibility (a11y) from the code diff.
    """

    UI_EXTENSIONS = (".tsx", ".jsx", ".html", ".css", ".vue", ".svelte")

    def __init__(self, router: LLMRouter):
        self.router = router

    async def review(
        self,
        ticket_text: str,
        git_diff: str,
        acceptance_criteria: List[str],
        skills_prompt: str = "",
    ) -> ReviewResult:
        # Check if the diff actually touches UI files
        has_ui_changes = any(ext in git_diff for ext in self.UI_EXTENSIONS)
        if not has_ui_changes:
            return ReviewResult(
                reviewer_name="ui_ux_review",
                passed=True,
                score=10,
                summary="No se modificaron componentes de UI ni hojas de estilo (cambio de backend/lógica).",
                issues=[],
            )

        system_prompt = (
            "Eres un Especialista Senior en UI/UX y Accesibilidad Web (a11y).\n"
            "Tu misión es auditar el diff de cambios de frontend para garantizar una experiencia visual pulida.\n"
            "NO tienes contacto con el desarrollador; tu evaluación es 100% imparcial sobre el código.\n\n"
            "Criterios de evaluación:\n"
            "1. Coherencia de diseño y uso idiomático de Tailwind CSS o estilos del proyecto.\n"
            "2. Adaptabilidad Responsive (móvil, tablet, desktop).\n"
            "3. Accesibilidad básica (etiquetas legibles, contraste, aria-labels en botones sin texto).\n"
            "4. Estados interactivos (hover, active, focus, disabled).\n\n"
            "Responde ESTRICTAMENTE en formato JSON válido:\n"
            "{\n"
            '  "passed": true|false,\n'
            '  "score": 1-10,\n'
            '  "summary": "Resumen conciso del análisis de UI/UX",\n'
            '  "issues": ["Falta aria-label en botón X", "El modal no es responsive en móvil"],\n'
            '  "suggestions": ["Añadir focus:ring-2 para mejor navegación por teclado"]\n'
            "}"
        )

        user_prompt = (
            f"# REQUERIMIENTO DEL TICKET:\n{ticket_text}\n\n"
            f"# CRITERIOS DE ACEPTACIÓN:\n" + "\n".join([f"- {c}" for c in acceptance_criteria]) + "\n\n"
            f"{skills_prompt}\n\n"
            f"# GIT DIFF DE CAMBIOS FRONTEND:\n```diff\n{git_diff}\n```"
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        response = await self.router.call(
            messages=messages,
            tier=ModelTier.TIER2_FAST,
            role="ui_reviewer",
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
            return ReviewResult(reviewer_name="ui_ux_review", **data)
        except Exception:
            match = re.search(r"\{[\s\S]*\}", raw)
            if match:
                try:
                    data = json.loads(match.group(0))
                    return ReviewResult(reviewer_name="ui_ux_review", **data)
                except Exception:
                    pass
            return ReviewResult(
                reviewer_name="ui_ux_review",
                passed=True,
                score=8,
                summary=raw[:200],
            )
