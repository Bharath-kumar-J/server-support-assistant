"""Web service and chat page. Run with: uvicorn assistant.api:app --port 8001"""
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import config
from .agent import Agent
from .health import check, load_servers, overall
from .tickets import TicketError, TicketStore


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    server_id: str | None = Field(default=None, max_length=20)


def _load_agent() -> Agent:
    from .guides import GuideSearch
    from .llm import LocalLLM

    return Agent(LocalLLM(), GuideSearch(), load_servers(), TicketStore(config.TICKETS_DB))


def create_app(agent: Agent | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.agent = agent or _load_agent()
        yield

    app = FastAPI(title="Server Support Assistant (personal demo)", lifespan=lifespan)

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(config.CHAT_PAGE)

    @app.get("/servers")
    def servers():
        return [
            {
                "id": sid,
                "host": s["System"]["HostName"],
                "model": s["System"]["Model"],
                "status": overall(check(s)),
                "problems": len(check(s)),
            }
            for sid, s in app.state.agent.servers.items()
        ]

    @app.post("/chat")
    def chat(request: ChatRequest):
        return asdict(app.state.agent.ask(request.message, request.server_id))

    @app.get("/tickets")
    def tickets():
        return app.state.agent.tickets.created()

    @app.post("/tickets/{ticket_id}/confirm")
    def confirm(ticket_id: str):
        """The only way a ticket is created. The language model cannot call this."""
        try:
            return app.state.agent.tickets.confirm(ticket_id)
        except TicketError as error:
            raise HTTPException(409, str(error))

    return app


app = create_app()
