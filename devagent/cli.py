import sys
import asyncio
from pathlib import Path
from typing import Optional, List
import typer
from rich.console import Console
from rich.table import Table
from dotenv import load_dotenv

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Load local environment variables from .env
load_dotenv()

from devagent.config import DevAgentConfig
from devagent.core.loop_engine import LoopEngine
from devagent.core.codegraph import CodeGraph
from devagent.core.hooks import HookManager
from devagent.skills.loader import SkillManager
from devagent.integrations.jira_client import TicketResolver

app = typer.Typer(
    name="devagent",
    help="Autonomous Project Dev Agent: Ticket-to-PR with CodeGraph, Tiered LLMs, Parallel Reviews & Skills.",
    add_completion=False,
)

console = Console()


@app.command()
def run(
    ticket: str = typer.Argument(..., help="Texto del feature o clave de Jira (ej: 'PROJ-101' o 'Crear componente X')"),
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto destino sobre el que trabajar"),
    max_iterations: int = typer.Option(3, "--max-iterations", "-i", help="Máximo de ciclos de desarrollo-revisión"),
    skills: Optional[List[str]] = typer.Option(None, "--skill", "-s", help="Skills específicas a activar"),
    language: Optional[str] = typer.Option(None, "--language", "-l", help="Lenguaje objetivo (ej: go, rust, python, typescript, java, csharp, php)"),
    interactive: bool = typer.Option(False, "--interactive", "-it", help="Pausa para confirmar el plan antes de iniciar el desarrollo"),
):
    """Ejecuta el ciclo autónomo de desarrollo sobre un requerimiento."""
    target_path = Path(project_root).resolve()
    if not target_path.exists():
        console.print(f"[bold red]Error:[/bold red] La ruta especificada no existe: {target_path}")
        raise typer.Exit(code=1)

    # Load project configuration
    config = DevAgentConfig.load(root_dir=target_path)
    config.loop.max_iterations = max_iterations
    if language:
        config.language = language
    if skills:
        config.active_skills = skills

    ticket_data = TicketResolver.resolve(ticket)

    engine = LoopEngine(config=config, project_root=target_path)
    success = asyncio.run(
        engine.execute(
            ticket_data.to_full_text(),
            ticket_id=ticket_data.key,
            interactive=interactive,
        )
    )

    if success:
        console.print("[bold green]✔ Tarea completada y aprobada con éxito.[/bold green]")
    else:
        console.print("[bold yellow]⚠ Tarea finalizada con problemas no resueltos (PR en borrador generado).[/bold yellow]")


@app.command()
def graph(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto para indexar"),
):
    """Indexa el proyecto usando CodeGraph (AST & Dependencias) y muestra el resumen."""
    target_path = Path(project_root).resolve()
    cg = CodeGraph(target_path)
    with console.status("[green]Indexando símbolos y relaciones..."):
        cg.scan_and_index()

    table = Table(title=f"CodeGraph de {target_path.name}")
    table.add_column("Archivo", style="cyan")
    table.add_column("Lenguaje", style="magenta")
    table.add_column("Símbolos Exportados", style="green")

    for fpath, meta in sorted(cg.files_meta.items())[:30]:
        sym_names = ", ".join([s.name for s in meta.exports]) or "[dim]ninguno[/dim]"
        table.add_row(fpath, meta.language, sym_names)

    console.print(table)
    console.print(f"[dim]Total archivos indexados: {len(cg.files_meta)} | Nodos en grafo: {cg.graph.number_of_nodes()} | Aristas: {cg.graph.number_of_edges()}[/dim]")


@app.command()
def graphify(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto para generar el grafo completo"),
):
    """Ejecuta Graphify completo (Tree-sitter AST) y genera graph.json y graph.html interactivo."""
    target_path = Path(project_root).resolve()
    cg = CodeGraph(target_path)
    console.print(f"[cyan]Iniciando Graphify sobre {target_path.name}...[/cyan]")
    success = cg.run_graphify_extract(generate_html=True)
    if success:
        html_path = target_path / "graphify-out" / "graph.html"
        json_path = target_path / "graphify-out" / "graph.json"
        console.print("[bold green]✔ Graphify completado exitosamente.[/bold green]")
        console.print(f"  • Datos del grafo: [bold]{json_path}[/bold]")
        console.print(f"  • Visualización interactiva en navegador: [bold]{html_path}[/bold]")
    else:
        console.print("[bold red]Error al ejecutar Graphify.[/bold red] Verifica que `graphifyy` esté instalado en tu entorno.")



@app.command()
def skills(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto"),
):
    """Lista las skills disponibles en la biblioteca y en el proyecto."""
    target_path = Path(project_root).resolve()
    mgr = SkillManager(target_path)
    all_skills = mgr.list_skills()

    table = Table(title="Skills Disponibles para el Dev Agent")
    table.add_column("Nombre", style="bold cyan")
    table.add_column("Categoría", style="magenta")
    table.add_column("Descripción", style="white")
    table.add_column("Ubicación", style="dim")

    for s in all_skills:
        table.add_row(s.name, s.category, s.description, s.file_path)

    console.print(table)


@app.command()
def init(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto donde inicializar la configuración"),
):
    """Inicializa .devagent.yaml y la carpeta de skills en un repositorio."""
    target_path = Path(project_root).resolve()
    config_file = target_path / ".devagent.yaml"
    skills_dir = target_path / ".skills"

    if config_file.exists():
        console.print("[yellow]Aviso: .devagent.yaml ya existe en este proyecto.[/yellow]")
    else:
        cfg = DevAgentConfig(project_name=target_path.name, project_root=".")
        cfg.save(config_file)
        console.print(f"[green]✔ Creado archivo de configuración:[/green] {config_file}")

    skills_dir.mkdir(parents=True, exist_ok=True)
    sample_skill = skills_dir / "project_conventions.md"
    if not sample_skill.exists():
        sample_skill.write_text(
            "---\nname: project_conventions\ndescription: Reglas y estilo propios de este proyecto\ncategory: general\n---\n"
            "- Añade aquí tus estándares de nombrado, arquitectura y librerías preferidas.\n",
            encoding="utf-8",
        )
        console.print(f"[green]✔ Creada carpeta de skills:[/green] {skills_dir}")


@app.command()
def history(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al proyecto"),
    limit: int = typer.Option(10, "--limit", "-n", help="Número de ejecuciones recientes a mostrar"),
):
    """Muestra el historial y telemetría de ejecuciones anteriores."""
    import json
    target_path = Path(project_root).resolve()
    runs_dir = target_path / ".devagent" / "runs"

    if not runs_dir.exists():
        console.print("[dim]No se encontraron ejecuciones registradas en .devagent/runs/[/dim]")
        return

    run_files = sorted(runs_dir.glob("run_*.json"), reverse=True)[:limit]
    if not run_files:
        console.print("[dim]No hay archivos de ejecución en .devagent/runs/[/dim]")
        return

    table = Table(title="Historial de Ejecuciones del Dev Agent")
    table.add_column("Fecha / Hora", style="cyan")
    table.add_column("Ticket / Tarea", style="white")
    table.add_column("Estado", justify="center")
    table.add_column("Iteraciones", justify="center")
    table.add_column("Duración", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("Coste USD", justify="right", style="bold yellow")

    for rf in run_files:
        try:
            data = json.loads(rf.read_text(encoding="utf-8"))
            ts = data.get("timestamp", rf.stem).replace("T", " ")[:19]
            ticket = (data.get("ticket_id") or data.get("ticket_text", "Tarea"))[:35]
            status = data.get("final_status", "UNKNOWN")
            status_badge = "[bold green]APPROVED[/bold green]" if status == "APPROVED" else f"[bold yellow]{status}[/bold yellow]"
            iters = f"{data.get('iterations_run', 1)}/{data.get('max_iterations', 3)}"
            dur = f"{data.get('duration_seconds', 0):.1f}s"
            tokens = str(data.get("telemetry", {}).get("total_tokens", 0))
            cost = f"${data.get('telemetry', {}).get('total_cost_usd', 0.0):.4f}"

            table.add_row(ts, ticket, status_badge, iters, dur, tokens, cost)
        except Exception:
            continue

    console.print(table)


hook_app = typer.Typer(
    help="Gestiona hooks de Git para escaneo de secretos y validación de sintaxis previa a commits.",
    no_args_is_help=True,
)
app.add_typer(hook_app, name="hook")


@hook_app.command("install")
def hook_install(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al repositorio Git"),
):
    """Instala el hook pre-commit de DevAgent en .git/hooks/pre-commit."""
    mgr = HookManager(project_root)
    success = mgr.install()
    if not success:
        raise typer.Exit(code=1)


@hook_app.command("uninstall")
def hook_uninstall(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al repositorio Git"),
):
    """Desinstala el hook pre-commit de DevAgent."""
    mgr = HookManager(project_root)
    mgr.uninstall()


@hook_app.command("scan")
def hook_scan(
    project_root: str = typer.Option(".", "--project", "-p", help="Ruta al repositorio Git"),
):
    """Ejecuta los chequeos de pre-commit (secretos y sintaxis) en cambios preparados (staged)."""
    mgr = HookManager(project_root)
    success, errors = mgr.scan()
    if not success:
        console.print("[bold red]⛔ Pre-commit bloqueado por los siguientes problemas:[/bold red]")
        for err in errors:
            console.print(f"  • [red]{err}[/red]")
        raise typer.Exit(code=1)

    console.print("[bold green]✔ Todos los chequeos de pre-commit pasaron exitosamente (sin secretos ni errores de sintaxis).[/bold green]")


if __name__ == "__main__":
    app()
