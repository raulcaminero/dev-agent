from __future__ import annotations
import subprocess
import asyncio
from pathlib import Path
from typing import Optional, List
from devagent.agents.reviewers import ReviewResult


class QARunner:
    """
    Automated QA & Test Execution Agent.
    Runs real test suites, linters, and build commands directly against the workspace.
    """

    def __init__(self, project_root: str | Path, custom_test_cmd: Optional[str] = None):
        self.project_root = Path(project_root).resolve()
        self.custom_test_cmd = custom_test_cmd

    def _detect_commands(self) -> List[str]:
        if self.custom_test_cmd:
            return [self.custom_test_cmd]

        cmds = []
        pkg_json = self.project_root / "package.json"
        pyproject = self.project_root / "pyproject.toml"

        if pkg_json.exists():
            # Check package.json scripts
            content = pkg_json.read_text(encoding="utf-8")
            if '"lint"' in content:
                cmds.append("npm run lint")
            if '"test"' in content:
                cmds.append("npm test -- --watchAll=false --passWithNoTests")
            if '"build"' in content:
                cmds.append("npm run build")
        elif pyproject.exists() or (self.project_root / "pytest.ini").exists():
            cmds.append("pytest")

        return cmds

    async def run_tests(self) -> ReviewResult:
        commands = self._detect_commands()
        if not commands:
            return ReviewResult(
                reviewer_name="qa_testing",
                passed=True,
                score=10,
                summary="No se detectó suite de pruebas configurada (npm test / pytest).",
                issues=[],
            )

        all_passed = True
        issues = []
        logs = []

        for cmd in commands:
            # Run async subprocess in project_root
            try:
                proc = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=str(self.project_root),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await proc.communicate()
                out_str = stdout.decode("utf-8", errors="ignore")
                err_str = stderr.decode("utf-8", errors="ignore")
                combined = (out_str + "\n" + err_str).strip()

                if proc.returncode != 0:
                    all_passed = False
                    # Extract last 10 lines of error
                    tail = "\n".join(combined.splitlines()[-10:])
                    issues.append(f"Comando `{cmd}` falló con código {proc.returncode}:\n{tail}")
                else:
                    logs.append(f"✅ `{cmd}` completado exitosamente.")
            except Exception as e:
                all_passed = False
                issues.append(f"Error al ejecutar `{cmd}`: {e}")

        summary = "Todas las pruebas y verificaciones pasaron exitosamente." if all_passed else (
            f"Se detectaron fallos durante la ejecución de las pruebas ({len(issues)} problemas)."
        )

        return ReviewResult(
            reviewer_name="qa_testing",
            passed=all_passed,
            score=10 if all_passed else 3,
            summary=summary,
            issues=issues,
            suggestions=["Corregir errores de tipado o aserciones fallidas mostradas en el log."] if not all_passed else [],
        )
