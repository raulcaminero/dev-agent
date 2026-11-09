from __future__ import annotations
import os
import re
from typing import Optional
from pydantic import BaseModel
import requests
from rich.console import Console

console = Console()


class TicketData(BaseModel):
    key: Optional[str] = None
    summary: str
    description: str = ""
    acceptance_criteria: str = ""

    def to_full_text(self) -> str:
        parts = [f"Título: {self.summary}"]
        if self.description:
            parts.append(f"Descripción:\n{self.description}")
        if self.acceptance_criteria:
            parts.append(f"Criterios de Aceptación:\n{self.acceptance_criteria}")
        return "\n\n".join(parts)


class TicketResolver:
    """Resolves input string into TicketData, fetching from Jira REST API if it is an issue key."""

    JIRA_KEY_REGEX = re.compile(r"^[A-Z0-9]+-\d+$", re.IGNORECASE)

    @classmethod
    def resolve(cls, input_text: str) -> TicketData:
        trimmed = input_text.strip()
        # If it looks like a Jira Key: e.g. "PORT-42"
        if cls.JIRA_KEY_REGEX.match(trimmed):
            jira_data = cls._fetch_jira_issue(trimmed.upper())
            if jira_data:
                return jira_data

        # Otherwise treat as free-form feature/bug description
        lines = trimmed.splitlines()
        summary = lines[0] if lines else "Tarea de desarrollo"
        description = "\n".join(lines[1:]).strip() if len(lines) > 1 else trimmed

        return TicketData(
            key=None,
            summary=summary,
            description=description,
        )

    @classmethod
    def _fetch_jira_issue(cls, issue_key: str) -> Optional[TicketData]:
        jira_url = os.environ.get("JIRA_URL")
        jira_email = os.environ.get("JIRA_EMAIL")
        jira_token = os.environ.get("JIRA_API_TOKEN")

        if not (jira_url and jira_email and jira_token):
            console.print(
                f"[yellow]Aviso: Se proporcionó clave Jira '{issue_key}' pero faltan variables JIRA_URL / JIRA_EMAIL / JIRA_API_TOKEN. "
                "Usando como descripción de texto.[/yellow]"
            )
            return TicketData(key=issue_key, summary=f"Ticket {issue_key}", description=f"Desarrollo para {issue_key}")

        endpoint = f"{jira_url.rstrip('/')}/rest/api/3/issue/{issue_key}"
        try:
            resp = requests.get(
                endpoint,
                auth=(jira_email, jira_token),
                headers={"Accept": "application/json"},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                fields = data.get("fields", {})
                summary = fields.get("summary", issue_key)
                # Description can be Atlassian Document Format (ADF) or plain string
                raw_desc = fields.get("description")
                desc_str = str(raw_desc) if raw_desc else ""

                return TicketData(
                    key=issue_key,
                    summary=summary,
                    description=desc_str,
                )
            else:
                console.print(f"[red]Error Jira API ({resp.status_code}): {resp.text[:200]}[/red]")
        except Exception as e:
            console.print(f"[red]Fallo al conectar con Jira: {e}[/red]")

        return None
