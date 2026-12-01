# 🤖 Project Dev Agent

Agente autónomo de desarrollo de software para convertir tickets (Jira, texto libre o issues) en Pull Requests listos para revisión humana. Diseñado para optimizar costes de tokens, ejecutar análisis de código por grafos (CodeGraph AST), implementar revisiones paralelas imparciales (Código, UI/UX, QA real) y aprender mediante un sistema modular de *skills*.

---

## 🌟 Características Principales

1. **Economía de Tokens y Model Tiering**:
   - **Tier 1 (Alto Razonamiento)**: `gemini-1.5-pro`, `claude-3-5-sonnet` o `gpt-4o` para planificación y desarrollo de lógica compleja.
   - **Tier 2 (Económico y Veloz)**: `gemini-1.5-flash`, `claude-3-5-haiku` o `gpt-4o-mini` para triage de tickets, extracción de grafo y revisiones.

2. **CodeGraph (Graphify Engine + Fallback Multilenguaje)**:
   - Indexa el repositorio mediante análisis AST (Tree-sitter vía `graphifyy`) con fallback nativo para Python, TypeScript/JavaScript, Go, Rust, Java, C# y PHP.
   - Inyecta el vecindario de 1-hop (firmas y símbolos exportados relacionados), ahorrando hasta un 80% de tokens de contexto.

3. **Tríada de Revisores Imparciales en Paralelo (`asyncio.gather`)**:
   - Los revisores **no ven las justificaciones del coder**, evaluando únicamente el requerimiento original, criterios de aceptación y el `git diff`.
   - **Code Reviewer**: Seguridad, Clean Code, patrones SOLID y ausencia de bugs.
   - **UI/UX Reviewer**: Componentes JSX/TSX, diseño responsive, clases Tailwind CSS y accesibilidad (a11y).
   - **QA Runner**: Ejecución real en terminal de `npm test`, `npm run lint`, `npm run build` o `pytest`.

4. **Bucle de Corrección con Reintentos y Fallback PR**:
   - Si algún revisor detecta fallos, el agente consolida las observaciones y vuelve a desarrollar.
   - **Éxito**: Genera una rama y un Pull Request listo para aprobación humana.
   - **Bloqueo (límite de iteraciones alcanzado)**: Abre un **Draft PR** documentando con exactitud la problemática encontrada, los errores de compilación/tests pendientes y las decisiones que requieren aprobación humana.

5. **Sistema Extensible de Skills y Convenciones (`.skills/`)**:
   - Biblioteca de skills integradas (`clean_code`, `nextjs_app_router`, `tailwind_patterns`, `test_driven_dev`).
   - Soporte para skills personalizadas por proyecto en formato Markdown con frontmatter YAML.

---

## 🚀 Instalación Rápida

```bash
# 1. Clonar y acceder
git clone https://github.com/raulcaminero/dev-agent.git
cd dev-agent

# 2. Crear y activar entorno virtual
python -m venv .venv
# En Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# En Linux / macOS:
# source .venv/bin/activate

# 3. Instalar dependencias en modo editable
pip install -e ".[dev]"

# 4. Configurar variables de entorno
cp .env.example .env
```

Configura tus claves en `.env`:
```ini
GEMINI_API_KEY=tu_api_key_aqui
# Opcional: ANTHROPIC_API_KEY, OPENAI_API_KEY, JIRA_URL, JIRA_EMAIL, JIRA_API_TOKEN, GITHUB_TOKEN, GITLAB_TOKEN
```

---

## 🛠️ Comandos de la CLI (`devagent`)

### 1. Ejecutar el ciclo de desarrollo sobre un requerimiento
```bash
# Con descripción en texto:
devagent run "Añadir un botón flotante de WhatsApp con diseño responsive en la esquina inferior derecha" --project "../portafolio"

# O pasando una clave de Jira (con soporte para Jira Cloud ADF):
devagent run "PORT-104" --project "../portafolio" --max-iterations 3

# O pasando un issue de GitHub (por número o URL):
devagent run "#42" --project "../portafolio"
devagent run "https://github.com/org/repo/issues/105"

# Modo Interactivo (pausa para confirmar el plan antes de escribir código):
devagent run "#42" --project "../portafolio" --interactive

# Especificar lenguaje objetivo (auto-detectado por defecto):
devagent run "#42" --project "../mi-api" --language go
```

### 2. Inspeccionar el Grafo de Código de cualquier proyecto
```bash
# Vista en tabla de terminal con símbolos exportados:
devagent graph --project "../portafolio"

# Generar grafo interactivo en HTML (Tree-sitter AST + Comunidades):
devagent graphify --project "../portafolio"
```

### 3. Consultar Historial y Telemetría de Auditoría
```bash
# Ver las últimas ejecuciones, estado, iteraciones, duración, tokens y coste en USD:
devagent history

# Limitar el historial a las últimas 5 ejecuciones:
devagent history --limit 5
```

### 4. Listar Skills disponibles
```bash
devagent skills
```

### 5. Inicializar configuración en un repositorio nuevo
```bash
devagent init --project "../otro-proyecto"
```
Crea automáticamente `.devagent.yaml` y la carpeta `.skills/`.

### 6. Instalar y gestionar Git Pre-Commit Hook
Protege el repositorio interceptando commits que contengan secretos o errores de sintaxis:
```bash
# Instalar el hook en .git/hooks/pre-commit:
devagent hook install

# Ejecutar manualmente el escáner sobre archivos preparados (staged):
devagent hook scan

# Desinstalar el hook si ya no se requiere:
devagent hook uninstall
```

### 7. Evaluaciones de Agentes (`devagent eval`)
Mide la precisión real de `PlannerAgent` (File Recall/Precision/F1), la calibración de `CodeReviewer` / `UIReviewer` (Bug Catch Rate y False Positive Rate) sobre `evals/datasets/`, y el **Pass@1 End-to-End** de `LoopEngine` en sandboxes aislados con tests ocultos (`evals/benchmarks/`):
```bash
# Listar todos los casos de evaluación disponibles (componentes + E2E):
devagent eval list

# Fase 1 — Suite de componentes (Planner + CodeReviewer + UIReviewer):
devagent eval run --suite component --max-cost 1.0

# Fase 2 — Benchmarks End-to-End en sandbox Git aislado (Pass@1 con tests ocultos):
devagent eval run --suite e2e --max-cost 2.0
devagent eval run --suite e2e --case py_bugfix_discount

# Ejecutar todas las suites juntas o probar otro modelo:
devagent eval run --suite all --tier1-model claude-3-5-sonnet --tier2-model gpt-4o-mini

# Comparar dos reportes para detectar regresiones o mejoras:
devagent eval compare evals/results/baseline.json evals/results/latest.json
```

---

## 🐳 Ejecución con Docker

Si prefieres ejecutar el agente en un contenedor aislado con todas las herramientas (Git, Node.js, GitHub CLI, Python 3.12) preinstaladas:

```bash
# Construir la imagen:
docker compose build

# Ejecutar el agente sobre el repositorio actual:
docker compose run --rm devagent run "#42" --interactive

# O consultar historial:
docker compose run --rm devagent history
```

---

## 🛡️ Mecanismos de Seguridad y Resiliencia

* **Secret Leak Guard**: Previo al commit o envío del PR, inspecciona el `git diff` buscando claves de API (`sk-...`, `AIza...`, `ghp_...`), llaves privadas `.pem` y archivos `.env` accidentales, bloqueando el commit si detecta una fuga.
* **Soporte Dual GitHub y GitLab**: Detecta automáticamente si el remoto aloja en GitHub o GitLab (o mediante configuración `pr.platform`), subiendo la rama al remoto y creando Pull Requests con `gh` o Merge Requests con `glab mr create`.
* **Auto-instalación de Dependencias**: Si el agente añade dependencias a `package.json`, `requirements.txt`, `pyproject.toml`, `go.mod` o `Cargo.toml`, el `QARunner` ejecuta automáticamente la instalación (`npm install`, `pip install`, etc.) antes de correr los tests.
* **Rollback Inteligente por Regresión**: Si una iteración degrada significativamente la calidad o rompe pruebas que antes funcionaban, restaura el código al checkpoint anterior y exige una solución quirúrgica.
* **Freno de Presupuesto (`max_cost_usd`)**: Detiene de inmediato el bucle si el gasto acumulado de tokens supera el límite configurado (por defecto `$2.00 USD`).

---

## 🧪 Tests y CI (GitHub Actions)

* **Tests Unitarios ([`.github/workflows/ci.yml`](.github/workflows/ci.yml))**: Se ejecuta automáticamente en Python 3.10, 3.11 y 3.12 en cada push o PR hacia `main` y `develop`.
* **Agent Evals bajo demanda ([`.github/workflows/evals.yml`](.github/workflows/evals.yml))**: Flujo manual (`workflow_dispatch`, nunca consume API en pushes regulares) que permite elegir suite (`component`, `e2e`, `all`), sobrescribir modelos, fijar presupuesto máximo (`max_cost`), publicar el scorecard en Markdown en el Step Summary de GitHub y descargar el JSON como artefacto.

Para ejecutar los tests localmente:
```bash
pytest
```

### Flujo de Ramas
* `main`: Rama estable lista para producción.
* `develop`: Rama principal de integración y desarrollo activo.
