import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

APP_ENV = os.getenv("APP_ENV", "development").lower()
SIGNING_SECRET = os.getenv("SARVAM_SIGNING_SECRET", "")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
DATABASE_PATH = os.getenv("DATABASE_PATH", "calls.db")
MAX_CLOCK_SKEW_SECONDS = int(os.getenv("MAX_CLOCK_SKEW_SECONDS", "300"))

app = FastAPI(
    title="Meera Dental Clinic Call Records API",
    description="Receives signed inbound call-completion webhooks from Sarvam Voice Agents.",
    version="1.0.0",
)


@contextmanager
def db_connection():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialise_database() -> None:
    with db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS call_records (
                interaction_id TEXT PRIMARY KEY,
                app_id TEXT,
                app_version INTEGER,
                deployment_id TEXT,
                caller_phone TEXT,
                agent_phone TEXT,
                duration_seconds REAL,
                call_disposition TEXT,
                appointment_details_json TEXT,
                transcript_json TEXT,
                payload_json TEXT NOT NULL,
                received_at_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


@app.on_event("startup")
def startup_event() -> None:
    initialise_database()


def verify_sarvam_signature(
    raw_body: bytes,
    timestamp: str | None,
    signature: str | None,
) -> bool:
    if not SIGNING_SECRET or not timestamp or not signature:
        return False

    try:
        timestamp_int = int(timestamp)
    except (TypeError, ValueError):
        return False

    if abs(time.time() - timestamp_int) > MAX_CLOCK_SKEW_SECONDS:
        return False

    expected_digest = hmac.new(
        SIGNING_SECRET.encode("utf-8"),
        timestamp.encode("utf-8") + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    expected_signature = f"sha256={expected_digest}"
    return hmac.compare_digest(expected_signature, signature)


def extract_call_fields(payload: dict[str, Any]) -> dict[str, Any]:
    final_vars = payload.get("final_agent_variables") or {}
    output_vars = payload.get("output_agent_variables") or {}

    # Prefer final variables, then output variables. These names should be
    # configured in the Sarvam agent to match your prompt/variable schema.
    merged_vars = {**output_vars, **final_vars}

    disposition = (
        merged_vars.get("call_disposition")
        or merged_vars.get("call_outcome")
        or merged_vars.get("disposition")
    )

    appointment_keys = (
        "customer_name",
        "patient_name",
        "appointment_date",
        "preferred_date",
        "appointment_time",
        "preferred_time",
        "appointment_status",
        "reason_for_visit",
        "follow_up_required",
    )
    appointment_details = {
        key: merged_vars[key]
        for key in appointment_keys
        if key in merged_vars
    }

    return {
        "interaction_id": payload["interaction_id"],
        "app_id": payload.get("app_id"),
        "app_version": payload.get("app_version"),
        "deployment_id": payload.get("deployment_id"),
        "caller_phone": payload.get("user_phone_number"),
        "agent_phone": payload.get("agent_phone_number"),
        "duration_seconds": payload.get("duration", 0),
        "call_disposition": disposition,
        "appointment_details_json": json.dumps(appointment_details, ensure_ascii=False),
        "transcript_json": json.dumps(
            payload.get("interaction_transcript") or [], ensure_ascii=False
        ),
        "payload_json": json.dumps(payload, ensure_ascii=False),
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "meera-webhook"}


@app.post("/webhooks/sarvam")
async def receive_sarvam_webhook(
    request: Request,
    sarvam_timestamp: str | None = Header(default=None, alias="Sarvam-Timestamp"),
    sarvam_signature: str | None = Header(default=None, alias="Sarvam-Signature"),
):
    raw_body = await request.body()

    # Require signed requests. Do not expose an unsigned production endpoint.
    if not verify_sarvam_signature(raw_body, sarvam_timestamp, sarvam_signature):
        raise HTTPException(status_code=401, detail="Invalid or missing Sarvam signature")

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON body must be an object")

    interaction_id = payload.get("interaction_id")
    if not isinstance(interaction_id, str) or not interaction_id.strip():
        raise HTTPException(status_code=422, detail="Missing required interaction_id")

    fields = extract_call_fields(payload)

    with db_connection() as conn:
        conn.execute(
            """
            INSERT INTO call_records (
                interaction_id, app_id, app_version, deployment_id,
                caller_phone, agent_phone, duration_seconds, call_disposition,
                appointment_details_json, transcript_json, payload_json
            ) VALUES (
                :interaction_id, :app_id, :app_version, :deployment_id,
                :caller_phone, :agent_phone, :duration_seconds, :call_disposition,
                :appointment_details_json, :transcript_json, :payload_json
            )
            ON CONFLICT(interaction_id) DO UPDATE SET
                app_id=excluded.app_id,
                app_version=excluded.app_version,
                deployment_id=excluded.deployment_id,
                caller_phone=excluded.caller_phone,
                agent_phone=excluded.agent_phone,
                duration_seconds=excluded.duration_seconds,
                call_disposition=excluded.call_disposition,
                appointment_details_json=excluded.appointment_details_json,
                transcript_json=excluded.transcript_json,
                payload_json=excluded.payload_json
            """,
            fields,
        )

    return JSONResponse(
        status_code=200,
        content={"received": True, "interaction_id": interaction_id},
    )


def require_admin_token(authorization: str | None) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="ADMIN_TOKEN is not configured")
    expected = f"Bearer {ADMIN_TOKEN}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/admin/calls")
def list_calls(
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    require_admin_token(authorization)
    limit = max(1, min(limit, 200))
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT interaction_id, caller_phone, duration_seconds,
                   call_disposition, appointment_details_json,
                   transcript_json, received_at_utc
            FROM call_records
            ORDER BY received_at_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    result = []
    for row in rows:
        item = dict(row)
        item["appointment_details"] = json.loads(item.pop("appointment_details_json"))
        item["transcript"] = json.loads(item.pop("transcript_json"))
        result.append(item)
    return {"count": len(result), "calls": result}
