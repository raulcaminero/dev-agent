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
