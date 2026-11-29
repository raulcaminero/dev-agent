from __future__ import annotations
import os
import re
import json
import shutil
import subprocess
from typing import Optional, Any, Union, Dict, List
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
    """Resolves input string into TicketData, fetching from Jira REST API or GitHub Issues if applicable."""

    JIRA_KEY_REGEX = re.compile(r"^[A-Z0-9]+-\d+$", re.IGNORECASE)
    GITHUB_ISSUE_REGEX = re.compile(r"^(?:(?:https?://github\.com/)?([\w.-]+/[\w.-]+)/(?:issues/))?#?(\d+)$|^https?://github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)$")

    @classmethod
    def resolve(cls, input_text: str) -> TicketData:
        trimmed = input_text.strip()
        # 1. Jira Key: e.g. "PORT-42"
        if cls.JIRA_KEY_REGEX.match(trimmed):
            jira_data = cls._fetch_jira_issue(trimmed.upper())
            if jira_data:
                return jira_data

        # 2. GitHub Issue: e.g. "#42", "owner/repo#42", or URL
        if trimmed.startswith("#") or "github.com/" in trimmed or re.match(r"^[\w.-]+/[\w.-]+#\d+$", trimmed):
            gh_data = cls._fetch_github_issue(trimmed)
            if gh_data:
                return gh_data

        # 3. Otherwise treat as free-form feature/bug description
        lines = trimmed.splitlines()
        summary = lines[0] if lines else "Tarea de desarrollo"
        description = "\n".join(lines[1:]).strip() if len(lines) > 1 else trimmed

        return TicketData(
            key=None,
            summary=summary,
            description=description,
        )

    @classmethod
    def _fetch_github_issue(cls, issue_ref: str) -> Optional[TicketData]:
        """Fetch issue details via `gh issue view` or GitHub REST API."""
        clean_ref = issue_ref.strip()

        # Try GitHub CLI (`gh`) first
        if shutil.which("gh"):
            try:
                cmd = ["gh", "issue", "view", clean_ref, "--json", "title,body,number,labels"]
                res = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if res.returncode == 0:
                    data = json.loads(res.stdout)
                    issue_num = data.get("number", clean_ref.lstrip("#"))
                    return TicketData(
                        key=f"GH-{issue_num}",
                        summary=data.get("title", f"Issue #{issue_num}"),
                        description=data.get("body", "") or "",
                    )
            except Exception as e:
                console.print(f"[dim]gh issue view fallback: {e}[/dim]")

        # Fallback for full GitHub issue URLs via REST API
        url_match = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+)/issues/(\d+)", clean_ref)
        if url_match:
            owner, repo, num = url_match.group(1), url_match.group(2), url_match.group(3)
            headers = {"Accept": "application/vnd.github.v3+json"}
            token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                resp = requests.get(f"https://api.github.com/repos/{owner}/{repo}/issues/{num}", headers=headers, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    return TicketData(
                        key=f"GH-{num}",
                        summary=data.get("title", f"Issue #{num}"),
                        description=data.get("body", "") or "",
                    )
            except Exception:
                pass

        # If it matches #number pattern, return placeholder TicketData
        num_match = re.search(r"#?(\d+)$", clean_ref)
        if num_match:
            num = num_match.group(1)
            return TicketData(key=f"GH-{num}", summary=f"GitHub Issue #{num}", description=clean_ref)

        return None

    @classmethod
    def extract_adf_text(cls, node: Any) -> str:
        """Recursively extract clean plain text / Markdown from Atlassian Document Format (ADF)."""
        if not node:
            return ""
        if isinstance(node, str):
            return node
        if isinstance(node, list):
            return "\n".join(filter(None, [cls.extract_adf_text(item) for item in node]))
        if isinstance(node, dict):
            node_type = node.get("type", "")
            if node_type == "text":
                return node.get("text", "")

            children = node.get("content", [])
            extracted = [cls.extract_adf_text(child) for child in children]

            if node_type in ("paragraph", "heading"):
                combined = "".join(extracted)
            else:
                combined = "\n".join(filter(None, extracted))

            if node_type == "listItem":
                return f"- {combined}"
            elif node_type.startswith("heading"):
                level = node.get("attrs", {}).get("level", 2)
                return f"{'#' * level} {combined}"
            elif node_type == "codeBlock":
                lang = node.get("attrs", {}).get("language", "")
                return f"```{lang}\n{combined}\n```"
            return combined
        return str(node)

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
                raw_desc = fields.get("description")
                desc_str = cls.extract_adf_text(raw_desc).strip()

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
