from devagent.integrations.jira_client import TicketResolver


def test_free_text_ticket():
    text = "Crear nuevo footer responsive\nDebe contener enlaces a GitHub, LinkedIn y formulario de newsletter."
    ticket = TicketResolver.resolve(text)
    assert ticket.key is None
    assert ticket.summary == "Crear nuevo footer responsive"
    assert "LinkedIn" in ticket.description


def test_jira_key_ticket():
    text = "PROJ-456"
    ticket = TicketResolver.resolve(text)
    assert ticket.key == "PROJ-456"
    assert "PROJ-456" in ticket.summary


def test_extract_adf_text():
    adf_doc = {
        "version": 1,
        "type": "doc",
        "content": [
            {
                "type": "heading",
                "attrs": {"level": 2},
                "content": [{"type": "text", "text": "Requerimientos"}],
            },
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Implementar autenticación con JWT."}
                ],
            },
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "Token expira en 15m"}],
                            }
                        ],
                    }
                ],
            },
        ],
    }

    result = TicketResolver.extract_adf_text(adf_doc)
    assert "## Requerimientos" in result
    assert "Implementar autenticación con JWT." in result
    assert "- Token expira en 15m" in result


def test_github_issue_ticket_hash():
    # Issue ref #42 fallback
    ticket = TicketResolver.resolve("#42")
    assert ticket.key == "GH-42"
    assert "42" in ticket.summary


def test_github_issue_gh_cli_mock():
    from unittest.mock import patch, MagicMock

    mock_res = MagicMock(returncode=0, stdout='{"number": 105, "title": "Fix navbar overflow", "body": "Mobile layout breaks"}')
    with patch("shutil.which", return_value="/usr/bin/gh"), \
         patch("subprocess.run", return_value=mock_res):
        
        ticket = TicketResolver.resolve("#105")
        assert ticket.key == "GH-105"
        assert ticket.summary == "Fix navbar overflow"
        assert "Mobile layout breaks" in ticket.description


