import pytest
from pathlib import Path
from devagent.core.codegraph import CodeGraph


def test_codegraph_indexing(tmp_path: Path):
    # Create sample TypeScript file
    ts_file = tmp_path / "components" / "Button.tsx"
    ts_file.parent.mkdir(parents=True)
    ts_file.write_text(
        'import React from "react";\n'
        'export function Button({ label }: { label: string }) {\n'
        '  return <button className="p-2">{label}</button>;\n'
        '}\n'
        'export const DefaultVariant = "primary";\n'
    )

    # Create sample Python file
    py_file = tmp_path / "utils" / "helper.py"
    py_file.parent.mkdir(parents=True)
    py_file.write_text(
        'import math\n'
        'def calculate_tax(amount: float) -> float:\n'
        '    return amount * 0.18\n'
    )

    cg = CodeGraph(tmp_path)
    graph = cg.scan_and_index()

    assert "components/Button.tsx" in cg.files_meta
    assert "utils/helper.py" in cg.files_meta

    ts_meta = cg.files_meta["components/Button.tsx"]
    assert any(sym.name == "Button" for sym in ts_meta.exports)
    assert any(sym.name == "DefaultVariant" for sym in ts_meta.exports)

    py_meta = cg.files_meta["utils/helper.py"]
    assert any(sym.name == "calculate_tax" for sym in py_meta.exports)

    summary = cg.get_compact_summary()
    assert "Button" in summary
    assert "calculate_tax" in summary


def test_codegraph_native_fallback(tmp_path: Path):
    py_file = tmp_path / "models.py"
    py_file.write_text(
        "import os\n"
        "class UserModel:\n"
        "    pass\n"
        "def get_user():\n"
        "    return UserModel()\n"
    )

    cg = CodeGraph(tmp_path)
    cg.scan_and_index(prefer_graphify=False)

    assert "models.py" in cg.files_meta
    meta = cg.files_meta["models.py"]
    export_names = [s.name for s in meta.exports]
    assert "UserModel" in export_names
    assert "get_user" in export_names
