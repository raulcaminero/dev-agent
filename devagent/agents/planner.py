from __future__ import annotations
import json
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

from devagent.core.llm_router import LLMRouter, ModelTier
from devagent.core.codegraph import CodeGraph


class PlanOutput(BaseModel):
    task_summary: str
    acceptance_criteria: List[str] = Field(default_factory=list)
    files_to_read: List[str] = Field(default_factory=list)
    files_to_touch: List[str] = Field(default_factory=list)
    step_by_step_plan: List[str] = Field(default_factory=list)


class PlannerAgent:
    """
    Tier 1 Reasoning Agent.
    Analyzes ticket requirements + CodeGraph summary to craft an actionable implementation plan.
    """

    def __init__(self, router: LLMRouter, graph: CodeGraph):
        self.router = router
        self.graph = graph

    async def create_plan(
        self,
        ticket_text: str,
        active_skills_prompt: str = "",
    ) -> PlanOutput:
        graph_summary = self.graph.get_compact_summary()

        system_prompt = (
            "Eres el Arquitecto y Planner Principal del equipo de software.\n"
            "Tu misión es analizar el requerimiento del ticket y la estructura del repositorio (CodeGraph) "
            "para diseñar un plan de desarrollo quirúrgico, eficiente y limpio.\n\n"
            "Debes responder ESTRICTAMENTE en formato JSON válido con la siguiente estructura:\n"
            "{\n"
            '  "task_summary": "Resumen conciso",\n'
            '  "acceptance_criteria": ["Criterio 1", "Criterio 2"],\n'
            '  "files_to_read": ["ruta/archivo1.ext"],\n'
            '  "files_to_touch": ["ruta/archivo_a_modificar.ext", "ruta/nuevo_archivo.ext"],\n'
            '  "step_by_step_plan": ["Paso 1: ...", "Paso 2: ..."]\n'
            "}"
        )

        user_prompt = (
            f"# TICKET / REQUERIMIENTO:\n{ticket_text}\n\n"
            f"{graph_summary}\n\n"
            f"{active_skills_prompt}\n\n"
            "Analiza qué archivos existentes se relacionan o deben crearse y devuelve el plan en JSON."
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        response = await self.router.call(
            messages=messages,
            tier=ModelTier.TIER1_REASONING,
            role="planner",
            temperature=0.1,
            response_format={"type": "json_object"},
        )

        content = response.content.strip()
        # Clean markdown codeblocks if model wraps output in ```json ... ```
        if content.startswith("```"):
            lines = content.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            content = "\n".join(lines).strip()

        try:
            data = json.loads(content)
            return PlanOutput(**data)
        except Exception:
            # Fallback if parsing fails
            return PlanOutput(
                task_summary="Desarrollo solicitado según ticket",
                acceptance_criteria=["Cumplir los requerimientos del ticket"],
                files_to_read=[],
                files_to_touch=[],
                step_by_step_plan=[content],
            )
