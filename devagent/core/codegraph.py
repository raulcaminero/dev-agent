from __future__ import annotations
import os
import re
import ast
from pathlib import Path
from typing import Dict, List, Set, Any, Optional
import networkx as nx
from pydantic import BaseModel, Field


class SymbolInfo(BaseModel):
    name: str
    kind: str  # function, class, interface, component, variable
    file_path: str
    line_number: int = 1
    is_exported: bool = True
    signature: Optional[str] = None


class FileMetadata(BaseModel):
    path: str
    language: str
    size_bytes: int
    exports: List[SymbolInfo] = Field(default_factory=list)
    imports: List[str] = Field(default_factory=list)


class CodeGraph:
    """
    Codebase Knowledge Graph (Graphify engine).
    Indexes symbols, dependencies, and imports into a directed graph for
    fast, token-efficient repository analysis.
    """

    IGNORE_DIRS = {
        ".git", ".next", "node_modules", ".venv", "venv", "__pycache__",
        "dist", "build", ".turbo", ".cache", "coverage"
    }

    IGNORE_EXTS = {
        ".png", ".jpg", ".jpeg", ".svg", ".ico", ".woff", ".woff2",
        ".ttf", ".eot", ".mp4", ".lock", ".tsbuildinfo", ".map"
    }

    def __init__(self, root_dir: str | Path):
        self.root_dir = Path(root_dir).resolve()
        self.graph = nx.DiGraph()
        self.files_meta: Dict[str, FileMetadata] = {}

    def scan_and_index(self) -> nx.DiGraph:
        """Scan repository files and construct dependency graph."""
        self.graph.clear()
        self.files_meta.clear()

        # Step 1: Scan all files
        for root, dirs, files in os.walk(self.root_dir):
            dirs[:] = [d for d in dirs if d not in self.IGNORE_DIRS and not d.startswith(".")]
            for f in files:
                p = Path(root) / f
                if p.suffix.lower() in self.IGNORE_EXTS:
                    continue
                rel_path = str(p.relative_to(self.root_dir)).replace("\\", "/")
                self._index_file(p, rel_path)

        # Step 2: Resolve cross-file import edges
        self._resolve_import_edges()
        return self.graph

    def _index_file(self, full_path: Path, rel_path: str) -> None:
        try:
            content = full_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return

        size = len(content.encode("utf-8"))
        suffix = full_path.suffix.lower()
        lang = self._detect_language(suffix)

        meta = FileMetadata(path=rel_path, language=lang, size_bytes=size)

        if lang == "python":
            self._parse_python(content, rel_path, meta)
        elif lang in ("typescript", "javascript", "tsx", "jsx"):
            self._parse_ts_js(content, rel_path, meta)

        self.files_meta[rel_path] = meta
        self.graph.add_node(rel_path, type="file", language=lang, size=size)

        for sym in meta.exports:
            sym_id = f"{rel_path}::{sym.name}"
            self.graph.add_node(
                sym_id,
                type="symbol",
                kind=sym.kind,
                name=sym.name,
                file=rel_path,
                signature=sym.signature,
            )
            self.graph.add_edge(rel_path, sym_id, relation="defines")

    def _detect_language(self, suffix: str) -> str:
        mapping = {
            ".py": "python",
            ".ts": "typescript",
            ".tsx": "tsx",
            ".js": "javascript",
            ".jsx": "jsx",
            ".json": "json",
            ".md": "markdown",
            ".html": "html",
            ".css": "css",
            ".yaml": "yaml",
            ".yml": "yaml",
        }
        return mapping.get(suffix, "unknown")

    def _parse_python(self, content: str, rel_path: str, meta: FileMetadata) -> None:
        try:
            tree = ast.parse(content)
        except Exception:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for name in node.names:
                    meta.imports.append(name.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                meta.imports.append(mod)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    args = [a.arg for a in node.args.args]
                    sig = f"def {node.name}({', '.join(args)})"
                    meta.exports.append(
                        SymbolInfo(name=node.name, kind="function", file_path=rel_path, line_number=node.lineno, signature=sig)
                    )
            elif isinstance(node, ast.ClassDef):
                sig = f"class {node.name}"
                meta.exports.append(
                    SymbolInfo(name=node.name, kind="class", file_path=rel_path, line_number=node.lineno, signature=sig)
                )

    def _parse_ts_js(self, content: str, rel_path: str, meta: FileMetadata) -> None:
        # Match imports: import { X } from './Y' or import X from 'Z'
        import_pattern = re.compile(r"""(?:import\s+.*?from\s+['"]([^'"]+)['"]|require\(['"]([^'"]+)['"]\))""")
        for match in import_pattern.finditer(content):
            target = match.group(1) or match.group(2)
            if target:
                meta.imports.append(target)

        # Match exported functions/components: export function Name(...) or export const Name = (...)
        export_func_pattern = re.compile(r"""export\s+(?:default\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)""")
        for match in export_func_pattern.finditer(content):
            name = match.group(1)
            params = match.group(2).strip()
            sig = f"function {name}({params})"
            kind = "component" if (name[0].isupper() and rel_path.endswith(("tsx", "jsx"))) else "function"
            meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=sig))

        # Match exported const/let/var: export const X = ...
        export_const_pattern = re.compile(r"""export\s+(?:default\s+)?const\s+([A-Za-z0-9_$]+)\s*=""")
        for match in export_const_pattern.finditer(content):
            name = match.group(1)
            kind = "component" if (name[0].isupper() and rel_path.endswith(("tsx", "jsx"))) else "variable"
            meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=f"const {name}"))

        # Match interfaces & types: export interface X / export type X
        type_pattern = re.compile(r"""export\s+(interface|type)\s+([A-Za-z0-9_$]+)""")
        for match in type_pattern.finditer(content):
            kind, name = match.group(1), match.group(2)
            meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=f"{kind} {name}"))

    def _resolve_import_edges(self) -> None:
        """Link files by matching relative or package imports."""
        for src_path, meta in self.files_meta.items():
            src_dir = Path(src_path).parent
            for raw_import in meta.imports:
                # Handle relative imports: ./components/Button, ../utils
                if raw_import.startswith("."):
                    candidates = [
                        (src_dir / raw_import).as_posix(),
                        (src_dir / f"{raw_import}.ts").as_posix(),
                        (src_dir / f"{raw_import}.tsx").as_posix(),
                        (src_dir / f"{raw_import}.js").as_posix(),
                        (src_dir / f"{raw_import}.jsx").as_posix(),
                        (src_dir / raw_import / "index.ts").as_posix(),
                        (src_dir / raw_import / "index.tsx").as_posix(),
                    ]
                    for cand in candidates:
                        clean_cand = str(Path(cand)).replace("\\", "/")
                        if clean_cand in self.files_meta:
                            self.graph.add_edge(src_path, clean_cand, relation="imports")
                            break
                else:
                    # Match aliases or subpath matches (e.g. "@/components/Hero")
                    clean = raw_import.lstrip("@/").lstrip("~")
                    for potential_file in self.files_meta:
                        if potential_file.startswith(clean) or clean in potential_file:
                            self.graph.add_edge(src_path, potential_file, relation="imports")
                            break

    def get_compact_summary(self) -> str:
        """Generate a token-optimized structural overview of the repo."""
        lines = ["# Estructura del Proyecto e Índices de Código (CodeGraph)"]
        for fpath, meta in sorted(self.files_meta.items()):
            if not meta.exports:
                lines.append(f"- `{fpath}` ({meta.language})")
            else:
                syms = ", ".join([f"{s.name} ({s.kind})" for s in meta.exports[:5]])
                if len(meta.exports) > 5:
                    syms += f" ... +{len(meta.exports) - 5} más"
                lines.append(f"- `{fpath}`: {syms}")
        return "\n".join(lines)

    def find_neighborhood(self, file_paths: List[str], hops: int = 1) -> Set[str]:
        """Find all files directly connected to target files (imports and imported by)."""
        related = set(file_paths)
        for path in file_paths:
            if path not in self.graph:
                continue
            # Files imported by this file
            successors = nx.descendants_at_distance(self.graph, path, hops)
            # Files that import this file
            predecessors = set(self.graph.predecessors(path))
            for p in predecessors:
                if self.graph.nodes[p].get("type") == "file":
                    related.add(p)
            for s in successors:
                if self.graph.nodes[s].get("type") == "file":
                    related.add(s)
        return related
