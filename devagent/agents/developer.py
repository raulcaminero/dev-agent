from __future__ import annotations
import ast
import json
import re
from pathlib import Path
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from rich.console import Console

from devagent.core.llm_router import LLMRouter, ModelTier
from devagent.agents.planner import PlanOutput
from devagent.core.codegraph import CodeGraph

console = Console()


class FileChange(BaseModel):
    file_path: str
    action: str = "write"  # "write", "patch", "delete"
    content: Optional[str] = None
    search: Optional[str] = None
    replace: Optional[str] = None


class DeveloperResult(BaseModel):
    changes: List[FileChange] = Field(default_factory=list)
    explanation: str = ""
    syntax_errors: List[str] = Field(default_factory=list)


class DeveloperAgent:
    """
    Tier 1 Reasoning Agent.
    Implements source code modifications, targeted patches, and tests based on plan and reviewer feedback.
    Features:
    - Path traversal security validation.
    - Full-file write or targeted search/replace patching to conserve token budget.
    - Pre-flight syntax validation before committing changes to disk.
    - Context-aware smart reading leveraging CodeGraph metadata.
    """

    def __init__(self, router: LLMRouter, project_root: str | Path, graph: Optional[CodeGraph] = None):
        self.router = router
        self.project_root = Path(project_root).resolve()
        self.graph = graph

    def _resolve_safe_path(self, rel_path: str) -> Optional[Path]:
        """Ensure path is strictly within project_root to prevent path traversal attacks."""
        try:
            clean_rel = rel_path.lstrip("/\\")
            target = (self.project_root / clean_rel).resolve()
            if target == self.project_root or self.project_root in target.parents:
                return target
            console.print(f"[bold red]Seguridad bloqueada:[/bold red] Intento de acceso fuera del proyecto: {rel_path}")
            return None
        except Exception as e:
            console.print(f"[bold red]Error al resolver ruta:[/bold red] {rel_path}: {e}")
            return None

    def _read_file_safe(self, rel_path: str) -> str:
        """Safely read file within project with smart truncation for large files."""
        target = self._resolve_safe_path(rel_path)
        if not target or not target.exists() or not target.is_file():
            return ""
        try:
            content = target.read_text(encoding="utf-8", errors="ignore")
            lines = content.splitlines()

            # If file is very large (> 250 lines), summarize to conserve context window
            if len(lines) > 250:
                prefix = "\n".join(lines[:120])
                suffix = "\n".join(lines[-40:])
                symbols_summary = ""
                clean_rel = str(Path(rel_path)).replace("\\", "/")
                if self.graph and clean_rel in self.graph.files_meta:
                    exports = self.graph.files_meta[clean_rel].exports
                    if exports:
                        sigs = [s.signature or f"{s.kind} {s.name}" for s in exports[:10]]
                        symbols_summary = "\n# Símbolos exportados en este archivo:\n# - " + "\n# - ".join(sigs) + "\n"
                return (
                    f"{prefix}\n\n"
                    f"/* ... [Truncado para ahorro de contexto: {len(lines) - 160} líneas omitidas] ... */\n"
                    f"{symbols_summary}\n"
                    f"{suffix}"
                )
            return content
        except Exception:
            return ""

    def validate_syntax(self, file_path: str, content: str) -> Optional[str]:
        """Validate code syntax before applying changes."""
        suffix = Path(file_path).suffix.lower()
        if suffix == ".py":
            try:
                ast.parse(content)
            except SyntaxError as e:
                return f"{file_path}: Error de sintaxis Python en L{e.lineno}: {e.msg}"
        elif suffix == ".json":
            try:
                json.loads(content)
            except json.JSONDecodeError as e:
                return f"{file_path}: JSON inválido en L{e.lineno}: {e.msg}"
        return None

    async def develop(
        self,
        ticket_text: str,
        plan: PlanOutput,
        feedback: Optional[str] = None,
        previous_diff: Optional[str] = None,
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
            "ACCIONES DISPONIBLES:\n"
            "1. 'write': Para archivos nuevos o pequeños (< 150 líneas), escribe el archivo completo en 'content'.\n"
            "2. 'patch': Para modificar archivos existentes grandes, especifica 'search' (el fragmento exacto de líneas a reemplazar) y 'replace' (el nuevo código). Esto evita truncamiento y preserva el resto del archivo.\n"
            "3. 'delete': Para eliminar un archivo obsoleto.\n\n"
            "INSTRUCCIONES DE RESPUESTA:\n"
            "Debes responder ESTRICTAMENTE en formato JSON válido con la siguiente estructura:\n"
            "{\n"
            '  "explanation": "Breve explicación de las decisiones técnicas y cambios realizados",\n'
            '  "changes": [\n'
            '    {\n'
            '      "file_path": "ruta/relativa/al/archivo.ext",\n'
            '      "action": "patch",\n'
            '      "search": "código exacto existente",\n'
            '      "replace": "código nuevo modificado"\n'
            '    },\n'
            '    {\n'
            '      "file_path": "ruta/nuevo_archivo.ext",\n'
            '      "action": "write",\n'
            '      "content": "CODIGO COMPLETO DEL NUEVO ARCHIVO"\n'
            '    }\n'
            '  ]\n'
            "}\n"
            "IMPORTANTE: Proporciona código real y completo en 'content' o 'replace'. No uses comentarios tipo '// resto del código igual'."
        )

        user_content_parts = [
            f"# TICKET ORIGINAL:\n{ticket_text}",
            f"# PLAN APROBADO:\n{plan.model_dump_json(indent=2)}",
            f"# CONTEXTO DE ARCHIVOS ACTUALES:\n{context_block}",
        ]

        if previous_diff:
            user_content_parts.append(
                f"# TU INTENTO DE LA ITERACIÓN ANTERIOR (GIT DIFF):\n```diff\n{previous_diff}\n```"
            )

        if feedback:
            user_content_parts.append(
                f"# OBSERVACIONES Y FEEDBACK DE LOS REVISORES (DEBES RESOLVER ESTO):\n{feedback}"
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

        data = None
        try:
            data = json.loads(raw)
        except Exception:
            json_match = re.search(r"\{[\s\S]*\}", raw)
            if json_match:
                try:
                    data = json.loads(json_match.group(0))
                except Exception:
                    pass

        if not data:
            result = DeveloperResult(explanation="Failed to parse JSON: " + raw[:200], changes=[])
        else:
            result = DeveloperResult(**data)

        # Pre-flight syntax validation before disk write
        syntax_errors = []
        for change in result.changes:
            target = self._resolve_safe_path(change.file_path)
            content_to_check = None

            if change.action == "write" and change.content:
                content_to_check = change.content
            elif change.action == "patch" and change.search and change.replace is not None:
                if target and target.exists():
                    orig = target.read_text(encoding="utf-8", errors="ignore")
                    if change.search in orig:
                        content_to_check = orig.replace(change.search, change.replace, 1)
                elif change.content:
                    content_to_check = change.content

            if content_to_check:
                err = self.validate_syntax(change.file_path, content_to_check)
                if err:
                    syntax_errors.append(err)
                    console.print(f"[bold yellow]⚠️ Advertencia Pre-flight:[/bold yellow] {err}")

        result.syntax_errors = syntax_errors

        # Apply changes to workspace
        self.apply_changes(result.changes)
        return result

    def apply_changes(self, changes: List[FileChange]) -> None:
        """Write or patch files directly into the workspace with strict path security."""
        for change in changes:
            target = self._resolve_safe_path(change.file_path)
            if not target:
                console.print(f"[bold red]Omitiendo cambio no seguro:[/bold red] {change.file_path}")
                continue

            try:
                if change.action == "delete":
                    if target.exists():
                        target.unlink()
                        console.print(f"[red]🗑️ Eliminado:[/red] {change.file_path}")
                elif change.action == "patch":
                    self._apply_patch(target, change)
                else:  # "write"
                    content = change.content or change.replace or ""
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                    console.print(f"[green]✏️ Actualizado/Creado:[/green] {change.file_path}")
            except Exception as e:
                console.print(f"[bold red]Error al aplicar cambio en {change.file_path}:[/bold red] {e}")

    def _apply_patch(self, target: Path, change: FileChange) -> None:
        """Apply targeted search and replace patch with normalized fallback."""
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            content = change.replace or change.content or ""
            target.write_text(content, encoding="utf-8")
            console.print(f"[green]✏️ Creado (nuevo archivo vía parche):[/green] {change.file_path}")
            return

        original = target.read_text(encoding="utf-8", errors="ignore")
        search_block = change.search or ""
        replace_block = change.replace or ""

        if search_block and search_block in original:
            updated = original.replace(search_block, replace_block, 1)
            target.write_text(updated, encoding="utf-8")
            console.print(f"[green]🧩 Parche aplicado:[/green] {change.file_path}")
        elif change.content:
            target.write_text(change.content, encoding="utf-8")
            console.print(f"[yellow]⚠️ Búsqueda no exacta; sobrescrito con contenido:[/yellow] {change.file_path}")
        else:
            # Fallback: whitespace-normalized matching
            norm_orig = "\n".join(l.rstrip() for l in original.splitlines())
            norm_search = "\n".join(l.rstrip() for l in search_block.splitlines())
            if norm_search and norm_search in norm_orig:
                updated = norm_orig.replace(norm_search, replace_block, 1)
                target.write_text(updated, encoding="utf-8")
                console.print(f"[green]🧩 Parche aplicado (normalizado):[/green] {change.file_path}")
            else:
                console.print(f"[bold red]❌ Falló parche en {change.file_path}: bloque de búsqueda no encontrado.[/bold red]")
