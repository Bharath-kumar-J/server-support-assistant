"""These tests use a stand-in for the language model, so they run in seconds."""
import pytest
from fastapi.testclient import TestClient

from assistant.agent import HELP_TEXT, NO_SERVER, NOT_COVERED, Agent, supported_by
from assistant.api import create_app
from assistant.demo_servers import build_servers
from assistant.guides import load_notes
from assistant.tickets import TicketError, TicketStore

NOTES = load_notes()


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.tools_offered = list(replies), []

    def chat(self, messages, tools=None, max_new_tokens=80, start=""):
        self.tools_offered.append([t["function"]["name"] for t in tools or []])
        return self.replies.pop(0)


class FakeGuides:
    notes = NOTES

    def __init__(self, *ids, clear_match=True):
        self.ids, self.clear_match = ids, clear_match

    def search(self, query, top_k=3):
        return [NOTES[i] for i in self.ids], self.clear_match


def tool(name):
    return f'<tool_call>\n{{"name": "{name}", "argu'  # cut off early, like the real calls


@pytest.fixture
def make(tmp_path):
    def build(*replies, guides=(), clear_match=True):
        servers = {s["Id"]: s for s in build_servers()}
        return Agent(FakeLLM(*replies), FakeGuides(*guides, clear_match=clear_match), servers, TicketStore(tmp_path / "tickets.db"))
    return build


@pytest.mark.parametrize("message, server, expected", [
    ("What's wrong with this server?", "SRV-02", "check_health"),
    ("My drive has a warning", "SRV-03", "check_health"),
    ("How do I replace the failed drive?", "SRV-02", "check_health"),
    ("Is SRV-07 ok?", None, "check_health"),
    ("is srv 7 ok?", None, "check_health"),
    ("Which servers are broken?", "SRV-02", "list_servers"),
    ("Please open a ticket", "SRV-02", "draft_ticket"),
    ("Create a support case for srv-02", None, "draft_ticket"),
])
def test_clear_messages_are_routed_without_the_model(make, message, server, expected):
    agent = make()  # the stand-in has no replies, so asking it would fail
    assert agent.ask(message, server).tools_used[0] == expected


@pytest.mark.parametrize("message", [
    "How do I open a support case?", "Don't open a ticket yet", "Will HPE need logs if I open a case?",
])
def test_talking_about_tickets_does_not_draft_one(make, message):
    agent = make(tool("search_guides"), "", guides=["before-support"])
    assert agent.ask(message, "SRV-02").ticket is None


def test_a_question_never_drafts_a_ticket_even_if_the_model_wants_to(make):
    agent = make(tool("draft_ticket"), "", guides=["before-support"])
    reply = agent.ask("What should I collect before I open a support case?", "SRV-02")
    assert reply.ticket is None and reply.tools_used == ["search_guides"]


@pytest.mark.parametrize("choice", ["off_topic", "check_health"])
def test_a_wrong_tool_choice_still_checks_the_notes(make, choice):
    agent = make(tool(choice), "", guides=["no-power"])
    assert "circuit breaker" in agent.ask("What if a server won't power on?").answer


def test_own_server_without_choosing_one(make):
    assert make().ask("Is my server healthy?").answer == NO_SERVER
    assert make().ask("Check my server please").answer == NO_SERVER
    general = make(tool("search_guides"), "", guides=["overheating"]).ask("Is it ok to run the server with the cover off?")
    assert "cover off" in general.answer
    assert "circuit breaker" in make("", guides=["no-power"]).ask("My server won't turn on").answer


def test_the_model_decides_when_hpe_is_mentioned(make):
    assert make(tool("draft_ticket")).ask("I need HPE to look at this server", "SRV-06").ticket


def test_the_model_only_sees_server_tools_when_a_server_is_chosen(make):
    agent = make("hello", "hello")
    agent.ask("hello")
    agent.ask("hello", "SRV-01")
    assert "draft_ticket" not in agent.llm.tools_offered[0]
    assert "draft_ticket" in agent.llm.tools_offered[1]


def test_unknown_tools_and_broken_calls_are_ignored(make):
    assert make(tool("delete_server")).ask("hello").answer == HELP_TEXT
    assert make(tool("check_health")).ask("hello").answer == HELP_TEXT  # not offered without a server
    assert make(tool("off_topic")).ask("hello").answer == HELP_TEXT
    assert make("I think the answer is 42").ask("hello").answer == HELP_TEXT


def test_unknown_server(make):
    assert "don't know a server called SRV-42" in make().ask("What's wrong with SRV-42?").answer


def test_ticket_without_a_server_asks_which_one(make):
    assert make().ask("Open a ticket").answer == NO_SERVER


def test_question_about_another_part_still_reports_the_real_problem(make):
    answer = make().ask("Does my server have a fan problem?", "SRV-03").answer
    assert "no fan problem" in answer and "bay 5 is predicted to fail" in answer


def test_healthy_server_with_a_symptom_gets_a_guide(make):
    reply = make(guides=["no-power"]).ask("My server won't turn on", "SRV-01")
    assert "no problems" in reply.answer and "circuit breaker" in reply.answer


def test_questions_outside_the_notes_are_declined(make):
    assert make(tool("search_guides")).ask("How do I set up a VLAN?").answer == NOT_COVERED


def test_the_model_decides_close_calls(make):
    declined = make(tool("search_guides"), "No", guides=["firmware-update"], clear_match=False)
    answer = declined.ask("How do I reset my iLO password?").answer
    assert answer.startswith(NOT_COVERED) and "- Updating firmware" in answer
    accepted = make(tool("search_guides"), "Yes", "", guides=["before-support"], clear_match=False)
    assert "operating system's logs" in accepted.ask("Support wants logs").answer


def test_unsupported_model_answers_are_replaced(make):
    note = NOTES["fan-loud"]
    invented = "Fans get loud after 5000 hours, so buy new ones."
    answer = make(tool("search_guides"), invented, guides=["fan-loud"]).ask("Why do fans get loud?").answer
    assert invented not in answer and answer.startswith(note.summary)
    assert supported_by("Fans speed up when a sensor is close to its caution level.", note, "Why?")
    assert not supported_by("", note, "Why?")


def test_health_answers_show_their_sources(make):
    reply = make().ask("What's wrong with this server?", "SRV-08")
    assert {"SSD Smart Wear error", "Updating the firmware"} <= {s["section"] for s in reply.sources}
    assert len(reply.sources) == len({(s["title"], s["section"]) for s in reply.sources})


def test_ticket_is_created_only_by_confirming_and_only_once(make):
    agent = make()
    ticket = agent.ask("Open a ticket", "SRV-02").ticket
    assert agent.tickets.created() == []
    assert agent.tickets.confirm(ticket["id"])["number"] == 1
    with pytest.raises(TicketError, match="already created"):
        agent.tickets.confirm(ticket["id"])
    second = agent.ask("Open a ticket", "SRV-08").ticket
    assert agent.tickets.confirm(second["id"])["number"] == 2


def test_healthy_server_gets_no_ticket(make):
    reply = make().ask("Open a ticket", "SRV-01")
    assert reply.ticket is None and "no problem" in reply.answer


def test_api(make):
    with TestClient(create_app(make())) as client:
        assert "Server support" in client.get("/").text
        assert [s["status"] for s in client.get("/servers").json()][:2] == ["healthy", "critical"]
        reply = client.post("/chat", json={"message": "Open a ticket", "server_id": "SRV-02"}).json()
        assert client.get("/tickets").json() == []
        url = f"/tickets/{reply['ticket']['id']}/confirm"
        assert client.post(url).json()["status"] == "created"
        assert client.post(url).status_code == 409
        assert client.post("/tickets/nope/confirm").status_code == 409
        assert len(client.get("/tickets").json()) == 1
        assert client.post("/chat", json={"message": ""}).status_code == 422
        assert client.post("/chat", json={"message": "x" * 1001}).status_code == 422
