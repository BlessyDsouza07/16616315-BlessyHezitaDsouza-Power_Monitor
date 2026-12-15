"""PIN login, DB-backed sessions and role permissions."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from . import config, timeutil


def _public(row) -> dict:
    return {
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def authenticate(conn, pin: str) -> dict | None:
    row = conn.execute("SELECT * FROM users WHERE pin = ?", (str(pin),)).fetchone()
    return _public(row) if row else None


def create_session(conn, username: str) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token, username, created_at) VALUES (?, ?, ?)",
        (token, username, timeutil.fmt_utc(datetime.now(timezone.utc))),
    )
    conn.commit()
    return token


def get_session_user(conn, token: str | None) -> dict | None:
    if not token:
        return None
    row = conn.execute(
        """SELECT u.username, u.display_name, u.role
           FROM sessions s JOIN users u ON u.username = s.username
           WHERE s.token = ?""",
        (token,),
    ).fetchone()
    return _public(row) if row else None


def delete_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()


def permissions(role: str) -> dict:
    return {
        "can_ack": role in config.ACK_ROLES,
        "can_correct": role in config.CORRECTION_ROLES,
        "can_view": True,
        "can_ingest": True,
    }


def with_permissions(user: dict) -> dict:
    return {**user, "permissions": permissions(user["role"])}
