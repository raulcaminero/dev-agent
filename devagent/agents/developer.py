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


class UniversalSyntaxValidator:
    """
    Universal multi-language AST & Tree-sitter syntax validator for pre-flight checking.
    Validates Python, TypeScript, TSX, JavaScript, JSX, Go, Rust, Java, C#, PHP, C, C++, Ruby, and JSON.
    """

    _parsers: Dict[str, Any] = {}

    @classmethod
    def _get_tree_sitter_parser(cls, ext: str):
        if ext in cls._parsers:
            return cls._parsers[ext]

        try:
            import tree_sitter
            lang_fn = None
            if ext == ".ts":
                import tree_sitter_typescript
                lang_fn = tree_sitter_typescript.language_typescript
            elif ext == ".tsx":
                import tree_sitter_typescript
                lang_fn = tree_sitter_typescript.language_tsx
            elif ext in (".js", ".jsx"):
                import tree_sitter_javascript
                lang_fn = tree_sitter_javascript.language
            elif ext == ".go":
                import tree_sitter_go
                lang_fn = tree_sitter_go.language
            elif ext == ".rs":
                import tree_sitter_rust
                lang_fn = tree_sitter_rust.language
            elif ext == ".java":
                import tree_sitter_java
                lang_fn = tree_sitter_java.language
            elif ext == ".cs":
                import tree_sitter_c_sharp
                lang_fn = tree_sitter_c_sharp.language
            elif ext == ".php":
                import tree_sitter_php
                lang_fn = tree_sitter_php.language_php
            elif ext == ".rb":
                import tree_sitter_ruby
                lang_fn = tree_sitter_ruby.language
            elif ext in (".cpp", ".cc", ".cxx", ".hpp"):
                import tree_sitter_cpp
                lang_fn = tree_sitter_cpp.language
            elif ext in (".c", ".h"):
                import tree_sitter_c
                lang_fn = tree_sitter_c.language

            if lang_fn:
                language = tree_sitter.Language(lang_fn())
                parser = tree_sitter.Parser(language)
                cls._parsers[ext] = parser
                return parser
        except Exception:
            pass
        return None

    @classmethod
    def validate(cls, file_path: str, content: str) -> Optional[str]:
        """Validate code syntax across any supported language. Returns error description if invalid."""
        suffix = Path(file_path).suffix.lower()

        # 1. Python (Native AST provides highest-fidelity syntax error messages)
        if suffix == ".py":
            try:
                ast.parse(content)
                return None
            except SyntaxError as e:
                return f"{file_path}: Error de sintaxis Python en L{e.lineno}:{e.offset or 1}: {e.msg}"

        # 2. JSON
        if suffix == ".json":
            try:
                json.loads(content)
                return None
            except json.JSONDecodeError as e:
                return f"{file_path}: JSON inválido en L{e.lineno}:{e.colno}: {e.msg}"

        # 3. Universal Tree-sitter for all other languages
        parser = cls._get_tree_sitter_parser(suffix)
        if parser:
            try:
                tree = parser.parse(content.encode("utf-8", errors="ignore"))
                if tree.root_node.has_error:
                    def _find_err(node):
                        if not node.has_error:
                            return None
                        if node.type == "ERROR" or node.is_missing:
                            return f"L{node.start_point.row + 1}:{node.start_point.column + 1}"
                        for child in node.children:
                            r = _find_err(child)
                            if r:
                                return r
                        return f"L{node.start_point.row + 1}:{node.start_point.column + 1}"

                    loc = _find_err(tree.root_node) or "inicio"
                    friendly_names = {
                        ".ts": "TypeScript",
                        ".tsx": "TSX",
                        ".js": "JavaScript",
                        ".jsx": "JSX",
                        ".go": "Go",
                        ".rs": "Rust",
                        ".java": "Java",
                        ".cs": "C#",
                        ".php": "PHP",
                        ".py": "Python",
                        ".rb": "Ruby",
                        ".cpp": "C++",
                        ".c": "C",
                        ".json": "JSON",
                    }
                    lang_name = friendly_names.get(suffix, suffix.lstrip(".").upper())
                    return f"{file_path}: Error de sintaxis {lang_name} detectado cerca de {loc}"
            except Exception:
                pass

        return None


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
    apply_errors: List[str] = Field(default_factory=list)


class DeveloperAgent:
    """
    Tier 1 Reasoning Agent.
    Implements source code modifications, targeted patches, and tests across any programming language.
    Features:
    - Universal multi-language syntax checking via Tree-sitter and AST.
    - Automatic pre-flight self-healing loop (corrects syntax errors before touching disk).
    - Path traversal security validation.
    - Full-file write or targeted search/replace patching to conserve token budget.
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
        """Validate code syntax across all supported programming languages."""
        return UniversalSyntaxValidator.validate(file_path, content)

    def _extract_content_for_validation(self, change: FileChange) -> Optional[str]:
        target = self._resolve_safe_path(change.file_path)
        if change.action == "write" and change.content:
            return change.content
        elif change.action == "patch" and change.search and change.replace is not None:
            if target and target.exists():
                orig = target.read_text(encoding="utf-8", errors="ignore")
                if change.search in orig:
                    return orig.replace(change.search, change.replace, 1)
            elif change.content:
                return change.content
        return None

    def _find_syntax_errors(self, changes: List[FileChange]) -> List[str]:
        errors = []
        for change in changes:
            content_to_check = self._extract_content_for_validation(change)
            if content_to_check:
                err = self.validate_syntax(change.file_path, content_to_check)
                if err:
                    errors.append(err)
        return errors

    def build_user_prompt(
        self,
        ticket_text: str,
        plan: PlanOutput,
        feedback: Optional[str] = None,
        previous_diff: Optional[str] = None,
        active_skills_prompt: str = "",
    ) -> str:
        # Load relevant context files
        context_files_data = []
        all_relevant = list(set(plan.files_to_read + plan.files_to_touch))
        for fpath in all_relevant:
            content = self._read_file_safe(fpath)
            if content:
                context_files_data.append(f"### Archivo: `{fpath}`\n```\n{content}\n```")

        context_block = "\n\n".join(context_files_data) if context_files_data else "No se leyeron archivos previos."

        # Enrich context with 1-hop neighbor symbol signatures (AST exports) from CodeGraph
        neighbor_context = ""
        if self.graph:
            clean_targets = [str(Path(p)).replace("\\", "/") for p in all_relevant]
            neighborhood = self.graph.find_neighborhood(clean_targets, hops=1)
            neighbor_files = neighborhood - set(clean_targets)
            sig_lines = []
            for n_file in sorted(neighbor_files):
                if n_file in self.graph.files_meta:
                    meta = self.graph.files_meta[n_file]
                    if meta.exports:
                        sigs = [s.signature or f"{s.kind} {s.name}" for s in meta.exports[:8]]
                        sig_lines.append(f"- `{n_file}`: " + ", ".join(sigs))
            if sig_lines:
                neighbor_context = (
                    "### Símbolos de archivos conectados y dependencias (CodeGraph):\n"
                    + "\n".join(sig_lines)
                )

        user_content_parts = [
            f"# TICKET ORIGINAL:\n{ticket_text}",
            f"# PLAN APROBADO:\n{plan.model_dump_json(indent=2)}",
            f"# CONTEXTO DE ARCHIVOS ACTUALES:\n{context_block}",
        ]

        if neighbor_context:
            user_content_parts.append(f"# ARQUITECTURA / DEPENDENCIAS CERCANAS:\n{neighbor_context}")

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

        return "\n\n".join(user_content_parts)

    async def develop(
        self,
        ticket_text: str,
        plan: PlanOutput,
        feedback: Optional[str] = None,
        previous_diff: Optional[str] = None,
        active_skills_prompt: str = "",
    ) -> DeveloperResult:
        user_prompt = self.build_user_prompt(
            ticket_text=ticket_text,
            plan=plan,
            feedback=feedback,
            previous_diff=previous_diff,
            active_skills_prompt=active_skills_prompt,
        )

        system_prompt = (
            "Eres el Senior Developer del equipo. Tu responsabilidad es escribir código limpio, "
            "robusto, con tests y totalmente funcional, respetando la arquitectura, el lenguaje y las convenciones del proyecto.\n\n"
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
            "IMPORTANTE:\n"
            "- Proporciona código real y sintácticamente impecable en 'content' o 'replace'.\n"
            "- Incluye o actualiza las pruebas unitarias correspondientes para la nueva funcionalidad."
        )

        user_content_parts = [
            f"# TICKET ORIGINAL:\n{ticket_text}",
            f"# PLAN APROBADO:\n{plan.model_dump_json(indent=2)}",
            f"# CONTEXTO DE ARCHIVOS ACTUALES:\n{context_block}",
        ]

        if neighbor_context:
            user_content_parts.append(f"# ARQUITECTURA / DEPENDENCIAS CERCANAS:\n{neighbor_context}")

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

        result, raw = self._parse_developer_response(response.content)

        # -------------------------------------------------------------
        # Pre-flight Syntax Check & 1-Turn Automatic Self-Healing Loop
        # -------------------------------------------------------------
        syntax_errors = self._find_syntax_errors(result.changes)
        if syntax_errors:
            console.print(f"[bold yellow]⚠️ Sintaxis inválida en pre-flight ({len(syntax_errors)} fallos). Iniciando auto-corrección inmediata...[/bold yellow]")
            for err in syntax_errors:
                console.print(f"  • {err}")

            healing_messages = messages + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": (
                        "ATENCIÓN: Tu código anterior contiene los siguientes errores de sintaxis en el pre-flight check:\n"
                        + "\n".join([f"- {e}" for e in syntax_errors])
                        + "\nPor favor, corrige de inmediato los errores de sintaxis y devuelve nuevamente el JSON completo y corregido."
                    ),
                },
            ]

            try:
                heal_resp = await self.router.call(
                    messages=healing_messages,
                    tier=ModelTier.TIER1_REASONING,
                    role="developer",
                    temperature=0.1,
                    max_tokens=8192,
                    response_format={"type": "json_object"},
                )
                healed_result, _ = self._parse_developer_response(heal_resp.content)
                remaining_errors = self._find_syntax_errors(healed_result.changes)
                if not remaining_errors:
                    console.print("[bold green]✔ Auto-corrección pre-flight exitosa: sintaxis reparada antes de escribir a disco.[/bold green]")
                    result = healed_result
                    syntax_errors = []
                else:
                    console.print(f"[yellow]Aviso: La auto-corrección resolvió parte pero persisten {len(remaining_errors)} errores.[/yellow]")
                    result = healed_result
                    syntax_errors = remaining_errors
            except Exception as e:
                console.print(f"[dim]No se pudo completar el reintento de auto-corrección: {e}[/dim]")

        result.syntax_errors = syntax_errors

        # Apply changes to workspace
        apply_errors = self.apply_changes(result.changes)
        result.apply_errors = apply_errors
        return result

    def _parse_developer_response(self, raw_content: str) -> tuple[DeveloperResult, str]:
        raw = raw_content.strip()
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
            return DeveloperResult(explanation="Failed to parse JSON: " + raw[:200], changes=[]), raw
        return DeveloperResult(**data), raw

    def apply_changes(self, changes: List[FileChange]) -> List[str]:
        """Write or patch files directly into the workspace with strict path security. Returns list of errors."""
        errors: List[str] = []
        for change in changes:
            target = self._resolve_safe_path(change.file_path)
            if not target:
                err_msg = f"Ruta insegura o fuera del proyecto rechazada: {change.file_path}"
                console.print(f"[bold red]Omitiendo cambio no seguro:[/bold red] {change.file_path}")
                errors.append(err_msg)
                continue

            try:
                if change.action == "delete":
                    if target.exists():
                        target.unlink()
                        console.print(f"[red]🗑️ Eliminado:[/red] {change.file_path}")
                elif change.action == "patch":
                    patch_err = self._apply_patch(target, change)
                    if patch_err:
                        errors.append(patch_err)
                else:  # "write"
                    content = change.content or change.replace or ""
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                    console.print(f"[green]✏️ Actualizado/Creado:[/green] {change.file_path}")
            except Exception as e:
                err_msg = f"Error al aplicar cambio en {change.file_path}: {e}"
                console.print(f"[bold red]{err_msg}[/bold red]")
                errors.append(err_msg)
        return errors

    def _apply_patch(self, target: Path, change: FileChange) -> Optional[str]:
        """Apply targeted search and replace patch with normalized fallback. Returns error message if failed."""
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            content = change.replace or change.content or ""
            target.write_text(content, encoding="utf-8")
            console.print(f"[green]✏️ Creado (nuevo archivo vía parche):[/green] {change.file_path}")
            return None

        original = target.read_text(encoding="utf-8", errors="ignore")
        search_block = change.search or ""
        replace_block = change.replace or ""

        if search_block and search_block in original:
            updated = original.replace(search_block, replace_block, 1)
            target.write_text(updated, encoding="utf-8")
            console.print(f"[green]🧩 Parche aplicado:[/green] {change.file_path}")
            return None
        elif change.content:
            target.write_text(change.content, encoding="utf-8")
            console.print(f"[yellow]⚠️ Búsqueda no exacta; sobrescrito con contenido:[/yellow] {change.file_path}")
            return None
        else:
            # Fallback: whitespace-normalized matching
            norm_orig = "\n".join(l.rstrip() for l in original.splitlines())
            norm_search = "\n".join(l.rstrip() for l in search_block.splitlines())
            if norm_search and norm_search in norm_orig:
                updated = norm_orig.replace(norm_search, replace_block, 1)
                target.write_text(updated, encoding="utf-8")
                console.print(f"[green]🧩 Parche aplicado (normalizado):[/green] {change.file_path}")
                return None
            else:
                err_msg = (
                    f"Falló parche en {change.file_path}: el bloque 'search' no coincide con el archivo existente. "
                    "Usa 'write' para sobrescribir o ajusta 'search' exactamente al código actual."
                )
                console.print(f"[bold red]❌ {err_msg}[/bold red]")
                return err_msg
