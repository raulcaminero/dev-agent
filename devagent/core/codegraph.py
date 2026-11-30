import os
import re
import ast
import json
import shutil
import subprocess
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
    Supports:
    1. Native Graphify (Graphify-Labs / graphifyy) Tree-sitter AST extraction, communities, and call-graphs.
    2. Built-in fallback AST parser for zero-setup token-efficient analysis.
    """

    IGNORE_DIRS = {
        ".git", ".next", "node_modules", ".venv", "venv", "__pycache__",
        "dist", "build", ".turbo", ".cache", "coverage", "graphify-out"
    }

    IGNORE_EXTS = {
        ".png", ".jpg", ".jpeg", ".svg", ".ico", ".woff", ".woff2",
        ".ttf", ".eot", ".mp4", ".lock", ".tsbuildinfo", ".map"
    }

    def __init__(self, root_dir: str | Path):
        self.root_dir = Path(root_dir).resolve()
        self.graph = nx.DiGraph()
        self.files_meta: Dict[str, FileMetadata] = {}
        self.graphify_out_dir = self.root_dir / "graphify-out"

    def run_graphify_extract(self, generate_html: bool = True) -> bool:
        """Run graphify CLI tool if available in PATH or venv."""
        graphify_cmd = shutil.which("graphify") or shutil.which("graphify.exe")
        if not graphify_cmd:
            venv_bin = Path(__file__).resolve().parents[2] / ".venv" / "Scripts" / "graphify.exe"
            if venv_bin.exists():
                graphify_cmd = str(venv_bin)

        if not graphify_cmd:
            return False

        try:
            # Run code-only extraction (local tree-sitter, no LLM required)
            cmd = [graphify_cmd, "extract", str(self.root_dir), "--code-only"]
            subprocess.run(cmd, check=True, capture_output=True, text=True)

            # Optionally emit interactive graph.html
            if generate_html:
                graph_json = self.graphify_out_dir / "graph.json"
                if graph_json.exists():
                    html_cmd = [graphify_cmd, "export", "html", "--graph", str(graph_json)]
                    subprocess.run(html_cmd, cwd=str(self.root_dir), capture_output=True, text=True)
            return True
        except Exception:
            return False

    def scan_and_index(self, prefer_graphify: bool = True) -> nx.DiGraph:
        """Scan repository files and construct dependency graph using Graphify or fallback."""
        if prefer_graphify:
            # Try to run or load existing graphify-out/graph.json
            graph_json = self.graphify_out_dir / "graph.json"
            if not graph_json.exists():
                self.run_graphify_extract(generate_html=True)

            if graph_json.exists():
                try:
                    self._load_from_graphify_json(graph_json)
                    if self.graph.number_of_nodes() > 0:
                        return self.graph
                except Exception:
                    pass

        # Fallback native scanning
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
        elif lang in ("go", "rust", "java", "csharp", "php"):
            self._parse_multilang_fallback(content, rel_path, meta, lang)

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
            ".go": "go",
            ".rs": "rust",
            ".java": "java",
            ".cs": "csharp",
            ".php": "php",
            ".rb": "ruby",
            ".c": "c",
            ".cpp": "cpp",
            ".cc": "cpp",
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

    def _parse_multilang_fallback(self, content: str, rel_path: str, meta: FileMetadata, lang: str) -> None:
        """Lightweight regex-based AST symbol and import extraction for Go, Rust, Java, C#, PHP."""
        if lang == "go":
            for m in re.finditer(r"func\s+(?:\([^)]+\)\s+)?([A-Z][A-Za-z0-9_]*)\s*\(([^)]*)\)", content):
                name, params = m.group(1), m.group(2).strip()
                meta.exports.append(SymbolInfo(name=name, kind="function", file_path=rel_path, signature=f"func {name}({params})"))
            for m in re.finditer(r"type\s+([A-Z][A-Za-z0-9_]*)\s+(struct|interface)", content):
                name, kind = m.group(1), m.group(2)
                meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=f"type {name} {kind}"))
            for m in re.finditer(r'"([^"]+)"', content[:1000]):
                if "/" in m.group(1):
                    meta.imports.append(m.group(1))

        elif lang == "rust":
            for m in re.finditer(r"pub\s+(?:async\s+)?fn\s+([a-zA-Z0-9_]+)\s*\(([^)]*)\)", content):
                name, params = m.group(1), m.group(2).strip()
                meta.exports.append(SymbolInfo(name=name, kind="function", file_path=rel_path, signature=f"pub fn {name}({params})"))
            for m in re.finditer(r"pub\s+(struct|enum|trait)\s+([a-zA-Z0-9_]+)", content):
                kind, name = m.group(1), m.group(2)
                meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=f"pub {kind} {name}"))
            for m in re.finditer(r"use\s+([^;]+);", content):
                meta.imports.append(m.group(1).strip())

        elif lang in ("java", "csharp"):
            for m in re.finditer(r"public\s+(?:static\s+)?(?:final\s+|abstract\s+)?(class|interface|record|enum)\s+([A-Za-z0-9_]+)", content):
                kind, name = m.group(1), m.group(2)
                meta.exports.append(SymbolInfo(name=name, kind=kind, file_path=rel_path, signature=f"public {kind} {name}"))
            for m in re.finditer(r"public\s+(?:static\s+)?(?:async\s+)?(?:[\w<>\[\],?]+\s+)+([A-Za-z0-9_]+)\s*\(([^)]*)\)", content):
                name, params = m.group(1), m.group(2).strip()
                if name not in ("if", "for", "while", "switch"):
                    meta.exports.append(SymbolInfo(name=name, kind="function", file_path=rel_path, signature=f"{name}({params})"))
            for m in re.finditer(r"(?:import|using)\s+([^;]+);", content):
                meta.imports.append(m.group(1).strip())

        elif lang == "php":
            for m in re.finditer(r"(?:abstract\s+|final\s+)?class\s+([A-Za-z0-9_]+)", content):
                name = m.group(1)
                meta.exports.append(SymbolInfo(name=name, kind="class", file_path=rel_path, signature=f"class {name}"))
            for m in re.finditer(r"(?:public\s+)?function\s+([A-Za-z0-9_]+)\s*\(([^)]*)\)", content):
                name, params = m.group(1), m.group(2).strip()
                meta.exports.append(SymbolInfo(name=name, kind="function", file_path=rel_path, signature=f"function {name}({params})"))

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

    def _load_from_graphify_json(self, graph_json_path: Path) -> None:
        """Parse graph.json generated by Graphify CLI into networkx graph."""
        self.graph.clear()
        self.files_meta.clear()
        with open(graph_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        nodes = data.get("nodes", [])
        links = data.get("links", [])

        for n in nodes:
            nid = n.get("id")
            label = n.get("label", "")
            src_file = n.get("source_file", "").replace("\\", "/")
            community = n.get("community", 0)
            file_type = n.get("file_type", "")
            loc = n.get("source_location", "L1")

            self.graph.add_node(
                nid,
                label=label,
                source_file=src_file,
                community=community,
                file_type=file_type,
                location=loc,
            )

            if src_file and src_file not in self.files_meta:
                lang = self._detect_language(Path(src_file).suffix)
                self.files_meta[src_file] = FileMetadata(
                    path=src_file,
                    language=lang,
                    size_bytes=0,
                )

            if src_file and label != Path(src_file).name and label != src_file:
                clean_name = label.replace("()", "")
                kind = "component" if ("(" in label and label[0].isupper()) else (
                    "function" if "(" in label else "symbol"
                )
                sym = SymbolInfo(
                    name=clean_name,
                    kind=kind,
                    file_path=src_file,
                    line_number=int(loc.lstrip("L")) if loc.startswith("L") and loc[1:].isdigit() else 1,
                    signature=label,
                )
                self.files_meta[src_file].exports.append(sym)


        for l in links:
            src = l.get("source")
            tgt = l.get("target")
            rel = l.get("relation", "connected")
            self.graph.add_edge(src, tgt, relation=rel)

