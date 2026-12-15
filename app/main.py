"""FastAPI application: ingest, alerts, reports, corrections and the UI."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import alerts, analytics, auth, config, db, ingest, timeutil

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="CNC Power & Energy Monitor — Unit-2",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
class _Conn:
    def __enter__(self):
        self.conn = db.connect()
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.close()
        return False


def db_session() -> _Conn:
    return _Conn()


def _token_from_request(request: Request) -> str | None:
    token = request.cookies.get("session")
    if token:
        return token
    token = request.headers.get("x-session-token")
    if token:
        return token
    authz = request.headers.get("authorization", "")
    if authz.lower().startswith("bearer "):
        return authz[7:].strip()
    return None


def current_user(request: Request) -> dict:
    with db_session() as conn:
        user = auth.get_session_user(conn, _token_from_request(request))
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _require_role(user: dict, allowed: set[str]) -> None:
    if user["role"] not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{user['role']}' is not allowed to perform this action",
        )


class LoginBody(BaseModel):
    pin: str


class AckBody(BaseModel):
    note: str = ""


class CorrectionBody(BaseModel):
    packet_id: str
    field: Literal["kw", "kwh_total"]
    corrected_value: float
    reason: str


# ---------------------------------------------------------------------------
# UI + health
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/api/health")
def health():
    with db_session() as conn:
        packets = conn.execute("SELECT COUNT(*) AS n FROM raw_packets").fetchone()["n"]
        faults = conn.execute(
            "SELECT COUNT(*) AS n FROM raw_packets WHERE is_fault = 1"
        ).fetchone()["n"]
    return {
        "status": "ok",
        "time_utc": timeutil.fmt_utc(datetime.now(timezone.utc)),
        "packets": packets,
        "faults": faults,
        "db": str(db.db_path()),
    }


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@app.post("/api/login")
def login(body: LoginBody, response: Response):
    with db_session() as conn:
        user = auth.authenticate(conn, body.pin)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid PIN")
        token = auth.create_session(conn, user["username"])
    response.set_cookie(
        key="session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=12 * 3600,
    )
    return {"user": auth.with_permissions(user), "token": token}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = _token_from_request(request)
    with db_session() as conn:
        auth.delete_session(conn, token)
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    user = current_user(request)
    return {"user": auth.with_permissions(user)}


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------
@app.post("/api/ingest")
async def api_ingest(request: Request):
    try:
        payload = await request.json()
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(status_code=400, detail="Body must be valid JSON")
    with db_session() as conn:
        try:
            summary = ingest.ingest_packets(conn, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return summary


@app.post("/api/sample/load")
def api_load_sample():
    with db_session() as conn:
        summary = ingest.ingest_packets(conn, config.SAMPLE_FEED)
    return {"sample_entries": len(config.SAMPLE_FEED), "result": summary}


# ---------------------------------------------------------------------------
# Machines / alerts
# ---------------------------------------------------------------------------
@app.get("/api/machines")
def api_machines(user: dict = Depends(current_user)):
    with db_session() as conn:
        return {"machines": analytics.current_machines(conn)}


@app.get("/api/alerts")
def api_alerts(
    user: dict = Depends(current_user),
    type: str | None = None,
    machine_id: str | None = None,
):
    with db_session() as conn:
        items = alerts.derive_alerts(conn)
    if type:
        items = [a for a in items if a["type"] == type.upper()]
    if machine_id:
        items = [a for a in items if a["machine_id"] == machine_id]
    return {"alerts": items, "count": len(items)}


@app.post("/api/alerts/{alert_id}/ack")
def api_ack_alert(
    alert_id: str,
    body: AckBody,
    user: dict = Depends(current_user),
):
    _require_role(user, config.ACK_ROLES)
    with db_session() as conn:
        try:
            alert = alerts.ack_alert(conn, alert_id, user["username"], body.note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
    return {"alert": alert}


# ---------------------------------------------------------------------------
# Faults / corrections / meters / raw
# ---------------------------------------------------------------------------
@app.get("/api/faults")
def api_faults(user: dict = Depends(current_user)):
    with db_session() as conn:
        return ingest.fault_summary(conn)


@app.get("/api/corrections")
def api_list_corrections(user: dict = Depends(current_user)):
    with db_session() as conn:
        return {"corrections": ingest.list_corrections(conn)}


@app.post("/api/corrections")
def api_add_correction(
    body: CorrectionBody,
    user: dict = Depends(current_user),
):
    _require_role(user, config.CORRECTION_ROLES)
    with db_session() as conn:
        try:
            entry = ingest.add_correction(
                conn,
                packet_id=body.packet_id.strip(),
                field=body.field,
                corrected_value=body.corrected_value,
                reason=body.reason,
                created_by=user["username"],
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return {"correction": entry}


@app.get("/api/meters")
def api_meters(user: dict = Depends(current_user)):
    with db_session() as conn:
        return {
            "assignments": ingest.list_assignments(conn),
            "machines": list(db.get_machines(conn).values()),
        }


@app.get("/api/raw")
def api_raw(user: dict = Depends(current_user)):
    with db_session() as conn:
        machines = db.get_machines(conn)
        packets = ingest.effective_packets(conn)
        out = []
        for p in packets:
            dt = timeutil.parse_ts(p["ts_utc"])
            out.append(
                {
                    "seq": p["seq"],
                    "packet_id": p["packet_id"],
                    "meter_id": p["meter_id"],
                    "machine_id": ingest.assignment_at(conn, p["meter_id"], p["ts_utc"]),
                    "ts_raw": p["ts_raw"],
                    "ts_utc": p["ts_utc"],
                    "ts_ist": timeutil.fmt_ist(dt),
                    "kw": p["raw_kw"],
                    "kwh_total": p["raw_kwh_total"],
                    "effective_kw": p["kw"],
                    "effective_kwh_total": p["kwh_total"],
                    "raw_is_fault": p["raw_is_fault"],
                    "effective_is_fault": p["effective_is_fault"],
                    "corrected_fields": p["corrected_fields"],
                    "received_at": p["received_at"],
                }
            )
    return {"packets": out, "machine_count": len(machines)}


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
@app.get("/api/reports/summary")
def api_report_summary(
    date: str | None = None,
    user: dict = Depends(current_user),
):
    with db_session() as conn:
        try:
            report = analytics.build_report(conn, date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return report


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, reload=False)
