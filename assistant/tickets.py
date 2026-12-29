"""Support tickets for the demo. Nothing is sent to HPE.

A draft becomes a real ticket only through confirm(), which the language model cannot call.
"""
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from .health import Finding, overall


class TicketError(Exception):
    pass


class TicketStore:
    def __init__(self, path: Path):
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, number INTEGER UNIQUE, server_id TEXT NOT NULL,"
                " severity TEXT NOT NULL, title TEXT NOT NULL, details TEXT NOT NULL,"
                " status TEXT NOT NULL DEFAULT 'draft', created_at TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path)
        db.row_factory = sqlite3.Row
        return db

    def draft(self, server: dict, findings: list[Finding]) -> dict:
        """Save a draft built only from the server's data and the health checks."""
        if not findings:
            raise TicketError(f"The health checks found no problem on {server['Id']}, so there is nothing to put in a ticket.")
        system = server["System"]
        extra = f" (and {len(findings) - 1} more)" if len(findings) > 1 else ""
        details = [
            f"Server: {server['Id']} ({system['HostName']})",
            f"Model: {system['Model']}",
            f"Serial number: {system['SerialNumber']}",
            f"Firmware: {server['Manager']['FirmwareVersion']}, BIOS {system['BiosVersion']}",
            "Problems found:",
            *[f"- {f.severity.upper()}: {f.message}" for f in findings],
            "To attach: Active Health System log",
        ]
        ticket_id = secrets.token_hex(8)
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO tickets (id, server_id, severity, title, details) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, server["Id"], overall(findings), f"{server['Id']}: {findings[0].message}{extra}", "\n".join(details)),
            )
        return self.get(ticket_id)

    def get(self, ticket_id: str) -> dict:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if row is None:
            raise TicketError("There is no draft with that ID.")
        return dict(row)

    def confirm(self, ticket_id: str) -> dict:
        with closing(self._connect()) as db, db:
            changed = db.execute(
                "UPDATE tickets SET status = 'created', created_at = datetime('now'),"
                " number = (SELECT COALESCE(MAX(number), 0) + 1 FROM tickets) WHERE id = ? AND status = 'draft'",
                (ticket_id,),
            ).rowcount
        ticket = self.get(ticket_id)
        if not changed:
            raise TicketError(f"This ticket was already created as number {ticket['number']}.")
        return ticket

    def created(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM tickets WHERE status = 'created' ORDER BY number")]
