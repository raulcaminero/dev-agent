from __future__ import annotations
import json
import re
from pathlib import Path
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from rich.console import Console

from devagent.core.llm_router import LLMRouter, ModelTier
from devagent.agents.planner import PlanOutput

console = Console()


class FileChange(BaseModel):
    file_path: str
    action: str = "write"  # "write" or "delete"
    content: str


class DeveloperResult(BaseModel):
    changes: List[FileChange] = Field(default_factory=list)
    explanation: str = ""


class DeveloperAgent:
    """
    Tier 1 Reasoning Agent.
    Implements source code modifications and tests based on plan and reviewer feedback.
    """

    def __init__(self, router: LLMRouter, project_root: str | Path):
        self.router = router
        self.project_root = Path(project_root).resolve()

    def _read_file_safe(self, rel_path: str) -> str:
        target = self.project_root / rel_path
        if target.exists() and target.is_file():
            try:
                return target.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return ""
        return ""

    async def develop(
        self,
        ticket_text: str,
        plan: PlanOutput,
        feedback: Optional[str] = None,
        active_skills_prompt: str = "",
    ) -> DeveloperResult:
        # Load relevant context files
        context_files_data = []
        all_relevant = list(set(plan.files_to_read + plan.files_to_touch))
        for fpath in all_relevant:
            content = self._read_file_safe(fpath)
            if content:
                context_files_data.append(f"### Archivo: `{fpath}`\n```\n{content}\n```")

        context_block = "\n\n".join(context_files_data) if context_files_data else "No se leyeron archivos previos."

        system_prompt = (
            "Eres el Senior Developer del equipo. Tu responsabilidad es escribir código limpio, "
            "robusto, con tests y totalmente funcional, respetando la arquitectura y convenciones.\n\n"
            "INSTRUCCIONES DE RESPUESTA:\n"
            "Debes responder en formato JSON válido con los cambios de archivos a aplicar. Estructura exacta:\n"
            "{\n"
            '  "explanation": "Breve explicación de las decisiones técnicas y cambios realizados",\n'
            '  "changes": [\n'
            '    {\n'
            '      "file_path": "ruta/relativa/al/archivo.ext",\n'
            '      "action": "write",\n'
            '      "content": "CODIGO COMPLETO DEL ARCHIVO SIN TRUNCAR"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "IMPORTANTE: Proporciona el archivo completo en 'content'. No uses comentarios tipo '// resto del código igual'."
        )

        user_content_parts = [
            f"# TICKET ORIGINAL:\n{ticket_text}",
            f"# PLAN APROBADO:\n{plan.model_dump_json(indent=2)}",
            f"# CONTEXTO DE ARCHIVOS ACTUALES:\n{context_block}",
        ]

        if feedback:
            user_content_parts.append(
                f"# FEEDBACK DE REVISIÓN ANTERIOR (DEBES CORREGIR ESTO):\n{feedback}"
            )

        if active_skills_prompt:
            user_content_parts.append(f"{active_skills_prompt}")

        user_prompt = "\n\n".join(user_content_parts)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        response = await self.router.call(
            messages=messages,
            tier=ModelTier.TIER1_REASONING,
            role="developer",
            temperature=0.2,
            max_tokens=8192,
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
            result = DeveloperResult(**data)
        except Exception:
            # Fallback regex extraction if model wraps JSON inside narrative
            json_match = re.search(r"\{[\s\S]*\}", raw)
            if json_match:
                try:
                    data = json.loads(json_match.group(0))
                    result = DeveloperResult(**data)
                except Exception:
                    result = DeveloperResult(explanation="Failed to parse JSON", changes=[])
            else:
                result = DeveloperResult(explanation="Raw output: " + raw[:300], changes=[])

        # Apply changes to workspace
        self.apply_changes(result.changes)
        return result

    def apply_changes(self, changes: List[FileChange]) -> None:
        """Write modified/new files directly to the working tree."""
        for change in changes:
            target = self.project_root / change.file_path
            if change.action == "delete":
                if target.exists():
                    target.unlink()
                    console.print(f"[red]🗑️ Eliminado:[/red] {change.file_path}")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(change.content, encoding="utf-8")
                console.print(f"[green]✏️ Actualizado/Creado:[/green] {change.file_path}")
