"""The assistant.

Code picks the tool when the message is clearly about a server or a ticket. The language model picks it otherwise,
and writes a short answer to general questions. Server facts, severity levels, repair steps and tickets are always
worded by code, because a model this small can get them wrong.
"""
import re
from dataclasses import dataclass, field

from .guides import Note, tokenize
from .health import SEVERITIES, Finding, check, overall
from .tickets import TicketError, TicketStore

ROUTER_PROMPT = """You help people look after servers. Choose one tool for the user's message.
- Questions about how to do something, or what something means: search_guides.
- Questions about the state of the user's own server: check_health.
- Questions about several servers: list_servers.
- Requests to contact support or open a ticket: draft_ticket.
- Anything that has nothing to do with servers: off_topic."""

JUDGE_PROMPT = "Decide whether the note answers the question. Reply with only yes or no."

ANSWER_PROMPT = """Answer the question in one or two short sentences, using only the note.
Don't add anything that isn't in the note."""

HELP_TEXT = (
    "I can help with server problems. Ask how to fix something, or choose a server and ask what's wrong with it."
)
FORCED_CALL = '<tool_call>\n{"name": "'  # small models often skip the tool and answer from memory, so start the call for them
NOT_COVERED = "My guide notes don't cover that, so I won't guess. Check the HPE guide for your server, or ask HPE support."
MAX_ANSWER_CHARS = 400
NO_SERVER = "Which server do you mean? Choose one from the list, or include its ID, such as SRV-02."

COMPONENTS = {
    "drive": r"drives?|disks?|ssds?|hdds?|storage|raid",
    "fan": r"fans?|noisy|noise|loud",
    "temperature": r"hot|heat|heating|overheat\w*|temperatures?|warm|cooling",
    "power": r"power|psus?|redundan\w+",
    "memory": r"memory|dimms?|ram",
    "firmware": r"firmware|ilo|bios",
}
_PART = "|".join(COMPONENTS.values())
_SERVER_ID = re.compile(r"\bSRV[-\s]?(\d{1,3})\b", re.I)
_TICKET = re.compile(
    r"\b(?:open|create|raise|draft|log|file|submit|make|start|prepare)\b[^.?!]{0,40}\b(?:ticket|case|incident)\b", re.I
)
_QUESTION = re.compile(r"^\s*(?:how|what|when|where|why|which|should|do|does|is|are|(?:will|would)(?! you))\b", re.I)
_HOW_TO = re.compile(r"^\s*how (?:do|can|should) i\b", re.I)
_REFUSAL = re.compile(r"\b(?:don'?t|do not|never|without)\b", re.I)
_SEVERAL = re.compile(r"\b(?:which|what|any|all|every|list|show)\b[^.?!]{0,20}\bservers\b|\bwhich server\b", re.I)
_OWN_SERVER = re.compile(
    rf"\b(?:my|this|our|that) (?:server|machine|box|host)\b"
    rf"|\bmy (?:{_PART})\b"
    rf"|\b(?:the|this|that) (?:failed|failing|bad|broken|faulty|dead|worn) (?:{_PART})\b"
    rf"|\bwhat(?:'s| is|s) wrong\b|\bis it (?:ok|okay|healthy|fine)\b(?! to\b)"
    rf"|\bit\b[^.?!]*\b(?:{_PART})\b",  # such as "why is it so hot?"
    re.I,
)
_STATUS = re.compile(r"\b(?:ok|okay|healthy|health|status|fine|wrong|check|look at)\b", re.I)
_OUTSIDE_HELP = re.compile(r"\b(?:hpe|support)\b", re.I)
_TOOL_NAME = re.compile(r'<tool_call>\s*\{"name": "(\w+)"')


@dataclass
class Reply:
    answer: str
    tools_used: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    server_id: str | None = None
    ticket: dict | None = None


def _tool(name: str, description: str) -> dict:
    parameters = {"type": "object", "properties": {}}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


SEARCH = _tool("search_guides", "Find repair steps and explanations in the server guides.")
LIST = _tool("list_servers", "Show the health of all the servers.")
OFF_TOPIC = _tool("off_topic", "The message has nothing to do with servers.")
SERVER_TOOLS = [
    _tool("check_health", "Check what is wrong with the server the user chose."),
    _tool("draft_ticket", "Prepare a support ticket for the server the user chose. The user must confirm it afterwards."),
]


def components_in(message: str) -> set[str]:
    return {name for name, words in COMPONENTS.items() if re.search(rf"\b(?:{words})\b", message, re.I)}


def supported_by(answer: str, note: Note, question: str) -> bool:
    """A rough check that the model stayed with the note: no new numbers, and few new words."""
    if not answer or len(answer) > MAX_ANSWER_CHARS:
        return False
    known = " ".join([note.text, note.caution])
    if not set(re.findall(r"\d+", answer)) <= set(re.findall(r"\d+", known)):
        return False
    words = tokenize(answer)
    allowed = set(tokenize(f"{known} {question}"))
    return bool(words) and sum(w in allowed for w in words) / len(words) >= 0.75


def format_steps(note: Note) -> str:
    lines = [f"From the guide notes: {note.title}", *(f"{i}. {step}" for i, step in enumerate(note.steps, start=1))]
    if note.caution:
        lines.append(f"Be careful: {note.caution}")
    return "\n".join(lines)


def format_findings(findings: list[Finding]) -> str:
    return "\n".join(f"- {f.severity.upper()}: {f.message}" for f in findings)


class Agent:
    def __init__(self, llm, guides, servers: dict[str, dict], tickets: TicketStore):
        self.llm, self.guides, self.servers, self.tickets = llm, guides, servers, tickets

    def ask(self, message: str, server_id: str | None = None) -> Reply:
        named = _SERVER_ID.search(message)
        if named:
            server_id = f"SRV-{int(named.group(1)):02}"
        if server_id and server_id not in self.servers:
            return Reply(f"I don't know a server called {server_id}. I know: {', '.join(self.servers)}.")

        tool = self._route(message, server_id, named=bool(named))
        if tool is None:
            return Reply(HELP_TEXT, server_id=server_id)
        if tool in ("check_health", "draft_ticket") and not server_id:
            return Reply(NO_SERVER)
        reply = getattr(self, "_" + tool)(message, server_id)
        reply.tools_used.insert(0, tool)
        reply.server_id = server_id
        return reply

    def _route(self, message: str, server_id: str | None, named: bool) -> str | None:
        if _TICKET.search(message) and not _QUESTION.search(message) and not _REFUSAL.search(message):
            return "draft_ticket"
        if named:
            return "check_health"
        if _SEVERAL.search(message):
            return "list_servers"
        # A message that mentions HPE or support may be asking for a ticket, so the model decides.
        if _OWN_SERVER.search(message) and not _OUTSIDE_HELP.search(message):
            about_state = _STATUS.search(message) and not _HOW_TO.search(message)
            return "check_health" if server_id or about_state else "search_guides"

        tools = [SEARCH, LIST, OFF_TOPIC] + (SERVER_TOOLS if server_id else [])
        text = self.llm.chat(
            [{"role": "system", "content": ROUTER_PROMPT}, {"role": "user", "content": message}],
            tools=tools, max_new_tokens=10, start=FORCED_CALL,
        )
        choice = _TOOL_NAME.match(text)
        name = choice.group(1) if choice else None
        if name == "draft_ticket" and _QUESTION.search(message):
            return "search_guides"  # asking about tickets isn't asking for one
        if name == "off_topic" or name not in {t["function"]["name"] for t in tools}:
            # The model sometimes rejects real server questions, or picks a tool that needs a chosen server.
            return "search_guides" if self.find_notes(message) else None
        return name

    def find_notes(self, message: str) -> list[Note]:
        """The notes that answer the message, best first, or an empty list if none do."""
        notes, clear_match = self.guides.search(message)
        if clear_match:
            return notes
        verdict = self.llm.chat([
            {"role": "system", "content": JUDGE_PROMPT},
            {"role": "user", "content": f"Note: {notes[0].title}. {notes[0].summary}\n\nQuestion: {message}\n\n"
                                        "Does the note answer the question?"},
        ], max_new_tokens=3)
        return notes if verdict.lower().startswith("yes") else []

    def _search_guides(self, message: str, server_id: str | None) -> Reply:
        notes = self.find_notes(message)
        if not notes:
            close, _ = self.guides.search(message)
            topics = "".join(f"\n- {n.title}" for n in close)
            return Reply(NOT_COVERED + (f"\n\nThe closest topics I have are:{topics}" if topics else ""))
        best = notes[0]
        written = self.llm.chat([
            {"role": "system", "content": ANSWER_PROMPT},
            {"role": "user", "content": f"Note:\n{best.text}\n{best.caution}\n\nQuestion: {message}"},
        ])
        short = written if supported_by(written, best, message) else best.summary
        related = "\n".join(f"- {n.title}" for n in notes[1:])
        return Reply(f"{short}\n\n{format_steps(best)}\n\nRelated notes:\n{related}", sources=list(best.sources))

    def _check_health(self, message: str, server_id: str) -> Reply:
        server = self.servers[server_id]
        system, findings = server["System"], check(server)
        name = f"{server_id} ({system['HostName']}, {system['Model']})"
        asked = components_in(message)
        relevant = [f for f in findings if f.component in asked] if asked else findings
        others = [f for f in findings if f not in relevant]

        parts, notes = [], []
        if relevant:
            parts.append(f"{name} has {len(relevant)} problem{'s' if len(relevant) > 1 else ''}:\n{format_findings(relevant)}")
            notes = [self.guides.notes[i] for i in dict.fromkeys(f.guide_id for f in relevant)]
        elif findings:
            parts.append(f"The health checks found no {' or '.join(sorted(asked))} problem on {name}.")
        else:
            parts.append(f"The health checks found no problems on {name}.")
        if others:
            parts.append(f"{'It also has' if relevant else 'They did find'}:\n{format_findings(others)}")

        reply = Reply("")
        if not relevant and (asked or not findings) and not _STATUS.search(message):
            # The data shows nothing, but the user may still see a problem, such as a server that won't turn on.
            notes = self.find_notes(message)[:1]
            if notes:
                reply.tools_used.append("search_guides")
                parts.append("If you still see a problem, this may help.")
        parts += [format_steps(n) for n in notes]
        if findings:
            parts.append("I can draft a support ticket for this server. It won't be created until you confirm it.")
        reply.answer = "\n\n".join(parts)
        for source in (s for n in notes for s in n.sources):
            if source not in reply.sources:
                reply.sources.append(source)
        return reply

    def _list_servers(self, message: str, server_id: str | None) -> Reply:
        asked = components_in(message)
        rows = []
        for sid, server in self.servers.items():
            findings = check(server)
            if asked:
                findings = [f for f in findings if f.component in asked]
            rows.append((sid, server["System"]["HostName"], findings))
        broken = sorted((r for r in rows if r[2]), key=lambda r: SEVERITIES.index(overall(r[2])))
        kind = f"{' or '.join(sorted(asked))} " if asked else ""
        if not broken:
            return Reply(f"None of the {len(rows)} servers has a {kind}problem.")
        lines = [f"- {sid} ({host}), {overall(f).upper()}: {' '.join(x.message for x in f)}" for sid, host, f in broken]
        verb = "has" if len(broken) == 1 else "have"
        return Reply(f"{len(broken)} of {len(rows)} servers {verb} a {kind}problem, worst first:\n" + "\n".join(lines))

    def _draft_ticket(self, message: str, server_id: str) -> Reply:
        server = self.servers[server_id]
        try:
            ticket = self.tickets.draft(server, check(server))
        except TicketError as error:
            return Reply(str(error))
        note = self.guides.notes["ahs-log"]
        return Reply(
            "I've drafted this ticket. It won't be created until you confirm it.\n\n"
            f"{ticket['title']}\n{ticket['details']}",
            sources=list(note.sources),
            ticket={"id": ticket["id"], "title": ticket["title"], "severity": ticket["severity"]},
        )
