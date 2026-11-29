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

    def __init__(
        self,
        project_root: str | Path,
        custom_test_cmd: Optional[str] = None,
        custom_build_cmd: Optional[str] = None,
        custom_lint_cmd: Optional[str] = None,
        language: Optional[str] = None,
    ):
        self.project_root = Path(project_root).resolve()
        self.custom_test_cmd = custom_test_cmd
        self.custom_build_cmd = custom_build_cmd
        self.custom_lint_cmd = custom_lint_cmd
        self.language = language.lower() if language else None

    def _detect_commands(self) -> List[str]:
        cmds = []
        if self.custom_lint_cmd:
            cmds.append(self.custom_lint_cmd)
        if self.custom_build_cmd:
            cmds.append(self.custom_build_cmd)
        if self.custom_test_cmd:
            cmds.append(self.custom_test_cmd)
            return cmds

        # 1. Go
        if self.language == "go" or (self.project_root / "go.mod").exists():
            cmds.append("go test -v ./...")
            return cmds

        # 2. Rust
        if self.language == "rust" or (self.project_root / "Cargo.toml").exists():
            cmds.append("cargo test")
            return cmds

        # 3. Node.js / TypeScript / JavaScript
        pkg_json = self.project_root / "package.json"
        if self.language in ("typescript", "javascript", "node") or pkg_json.exists():
            if pkg_json.exists():
                try:
                    content = pkg_json.read_text(encoding="utf-8")
                    if '"lint"' in content and not self.custom_lint_cmd:
                        cmds.append("npm run lint")
                    if '"test"' in content:
                        cmds.append("npm test -- --watchAll=false --passWithNoTests")
                    if '"build"' in content and not self.custom_build_cmd:
                        cmds.append("npm run build")
                except Exception:
                    pass
            if not cmds:
                cmds.append("npm test -- --passWithNoTests")
            return cmds

        # 4. Java / Kotlin
        if self.language in ("java", "kotlin") or (self.project_root / "pom.xml").exists() or (self.project_root / "build.gradle").exists():
            if (self.project_root / "pom.xml").exists():
                cmds.append("mvn test")
            elif (self.project_root / "gradlew").exists() or (self.project_root / "gradlew.bat").exists():
                cmds.append("./gradlew test")
            else:
                cmds.append("gradle test")
            return cmds

        # 5. C# / .NET
        if self.language in ("csharp", "dotnet") or list(self.project_root.glob("*.csproj")) or list(self.project_root.glob("*.sln")):
            cmds.append("dotnet test")
            return cmds

        # 6. PHP
        if self.language == "php" or (self.project_root / "composer.json").exists():
            phpunit_bin = self.project_root / "vendor" / "bin" / "phpunit"
            if phpunit_bin.exists():
                cmds.append(str(phpunit_bin))
            else:
                cmds.append("composer test")
            return cmds

        # 7. Python (default or auto-detected)
        py_indicators = [
            self.project_root / "pyproject.toml",
            self.project_root / "requirements.txt",
            self.project_root / "pytest.ini",
            self.project_root / "setup.py",
        ]
        if self.language == "python" or any(p.exists() for p in py_indicators):
            cmds.append("pytest")
            return cmds

        return cmds

    def _detect_install_commands(self, git_diff: Optional[str] = None) -> List[str]:
        """Detect package install/restore commands if dependency manifests were touched in the diff."""
        if not git_diff:
            return []

        install_cmds = []

        # 1. Node.js
        if any(m in git_diff for m in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")):
            if (self.project_root / "pnpm-lock.yaml").exists():
                install_cmds.append("pnpm install")
            elif (self.project_root / "yarn.lock").exists():
                install_cmds.append("yarn install")
            else:
                install_cmds.append("npm install")

        # 2. Python
        if any(m in git_diff for m in ("requirements.txt", "pyproject.toml", "setup.py")):
            if (self.project_root / "requirements.txt").exists():
                install_cmds.append("pip install -r requirements.txt")
            elif (self.project_root / "pyproject.toml").exists():
                install_cmds.append("pip install -e .")

        # 3. Go
        if any(m in git_diff for m in ("go.mod", "go.sum")):
            install_cmds.append("go mod tidy")

        # 4. Rust
        if "Cargo.toml" in git_diff:
            install_cmds.append("cargo check")

        # 5. PHP
        if "composer.json" in git_diff:
            install_cmds.append("composer install")

        return install_cmds

    async def run_tests(self, git_diff: Optional[str] = None) -> ReviewResult:
        # Pre-execution: auto-install dependencies if manifests were updated
        install_commands = self._detect_install_commands(git_diff)
        for cmd in install_commands:
            try:
                proc = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=str(self.project_root),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await proc.communicate()
                if proc.returncode != 0:
                    combined = (stdout.decode("utf-8", errors="ignore") + "\n" + stderr.decode("utf-8", errors="ignore")).strip()
                    tail = "\n".join(combined.splitlines()[-10:])
                    return ReviewResult(
                        reviewer_name="qa_testing",
                        passed=False,
                        score=2,
                        summary=f"Fallo al instalar nuevas dependencias con `{cmd}`.",
                        issues=[f"Error en instalación de dependencias (`{cmd}`):\n{tail}"],
                        suggestions=["Verificar nombres y versiones de paquetes en el manifiesto de dependencias."],
                    )
            except Exception as e:
                return ReviewResult(
                    reviewer_name="qa_testing",
                    passed=False,
                    score=2,
                    summary=f"Error al ejecutar `{cmd}`.",
                    issues=[f"Excepción al instalar dependencias: {e}"],
                )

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
