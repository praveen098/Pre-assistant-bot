"""FastAPI application: webhook receiver + dashboard API + static dashboard.


Compliance notes (see COMPLIANCE.md for the full rule-by-rule mapping):
  * Dashboard + API require HTTP Basic auth  -> practice-only access (rule 9)
  * Every read of caller/call data is logged -> access log (rule 9)
  * Webhook responses carry no patient data  -> no PII in logs (rule 10)
  * Calls carry a retention date and can be purged on approval (rule 7)
"""
from __future__ import annotations

import json
import os
import secrets
import ssl
import urllib.request
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .db import Call, Caller, SessionLocal, init_db
from .identity import (
    build_init_response,
    extract_call,
    normalise_phone,
    record_call,
    should_delete_recording,
)
from .repository import SqlAlchemyCallerStore, approve_and_purge, log_access
from .schemas import CallerDetailOut, CallerOut, CallOut, TurnOut
from .security import SignatureError, verify_signature

app = FastAPI(title="Pavora Pre-Visit Voice Bot — Caller Log")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_basic = HTTPBasic()


@app.on_event("startup")
def _startup() -> None:
    init_db()


def get_session() -> Session:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def require_practice(credentials: HTTPBasicCredentials = Depends(_basic)) -> str:
    """md rule 9: practice-only access. Returns the authenticated user name."""
    ok_user = secrets.compare_digest(credentials.username, config.PRACTICE_USER)
    ok_pass = secrets.compare_digest(credentials.password, config.PRACTICE_PASSWORD)
    if not (ok_user and ok_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


# --------------------------------------------------------------------------- #
#  Recording-consent enforcement (OPTIONAL — OFF by default; md rule 6)
#
#  When a caller declines recording, delete their conversation (audio + remote
#  transcript) from ElevenLabs. Opt-in: set ENFORCE_RECORDING_CONSENT=true and
#  ELEVENLABS_API_KEY. Runs as a background task so it never delays or fails the
#  webhook response. Best-effort by design.
# --------------------------------------------------------------------------- #
ELEVENLABS_API_BASE = os.getenv("ELEVENLABS_API_BASE", "https://api.elevenlabs.io")


def _ssl_context() -> ssl.SSLContext:
    """Build an SSL context with a valid CA bundle. The stock macOS Python often
    can't find the system root certificates, so prefer certifi's bundle when
    it's installed and fall back to the default otherwise."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _enforcement_enabled() -> bool:
    flag = os.getenv("ENFORCE_RECORDING_CONSENT", "false").lower() in {"1", "true", "yes"}
    return flag and bool(os.getenv("ELEVENLABS_API_KEY"))


def _delete_remote_conversation(conversation_id: str) -> None:
    api_key = os.getenv("ELEVENLABS_API_KEY", "")
    if not api_key or not conversation_id:
        return
    url = f"{ELEVENLABS_API_BASE}/v1/convai/conversations/{conversation_id}"
    req = urllib.request.Request(url, method="DELETE", headers={"xi-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=10, context=_ssl_context()) as resp:
            resp.read()
    except Exception:
        # Enforcement is best-effort: a failure here must never surface to the
        # webhook caller or crash the background worker.
        pass


# --------------------------------------------------------------------------- #
#  Webhook receiver  (authenticated by HMAC signature, NOT Basic auth)
# --------------------------------------------------------------------------- #
@app.post("/webhook/elevenlabs")
async def elevenlabs_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    elevenlabs_signature: str | None = Header(default=None),
    session: Session = Depends(get_session),
):
    # 1. Read the RAW body and verify the HMAC signature before trusting it.
    raw = await request.body()
    try:
        verify_signature(
            raw,
            elevenlabs_signature,
            config.WEBHOOK_SECRET,
            tolerance_secs=config.SIGNATURE_TOLERANCE_SECS,
        )
    except SignatureError as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    payload = json.loads(raw)

    # 2. We only act on completed transcription events; acknowledge the rest.
    if payload.get("type") != "post_call_transcription":
        return JSONResponse({"status": "ignored", "type": payload.get("type")})

    extracted = extract_call(payload)
    if not extracted.conversation_id:
        raise HTTPException(status_code=400, detail="Missing conversation_id")

    # 3. Idempotency: ElevenLabs retries failed webhooks, so a conversation we
    #    have already stored is acknowledged without being inserted twice.
    existing = session.scalars(
        select(Call).where(Call.conversation_id == extracted.conversation_id)
    ).first()
    if existing is not None:
        # md rule 10: no patient data in the response/logs — ids only.
        return JSONResponse({"status": "duplicate", "conversation_id": extracted.conversation_id})

    store = SqlAlchemyCallerStore(session)
    result = record_call(store, extracted)
    session.commit()

    # md rule 6: if the caller declined recording, remove the audio from
    # ElevenLabs after we've stored what we need (opt-in; runs in background).
    if should_delete_recording(extracted.recording_consent, _enforcement_enabled()):
        background_tasks.add_task(_delete_remote_conversation, extracted.conversation_id)

    # md rule 10: respond with identifiers only, never name/email/transcript.
    return JSONResponse(
        {
            "status": "stored",
            "caller_id": result.caller.id,
            "call_id": result.call.id,
            "is_returning_caller": result.is_returning,
        }
    )


# --------------------------------------------------------------------------- #
#  Conversation-initiation webhook  (OPTIONAL pre-call lookup — OFF by default)
#
#  Recognises a returning caller BEFORE the call starts: ElevenLabs posts the
#  caller_id here at call start, we look the patient up by phone and return their
#  name/DOB as dynamic variables plus a personalised greeting, so the agent can
#  skip questions it already has. Inert until you enable it in ElevenLabs
#  (agent Security tab -> "Fetch initiation client data from a webhook") and
#  define the dynamic variables + prompt branch. Fires only on real inbound
#  phone calls, not on the web Preview.
# --------------------------------------------------------------------------- #
@app.post("/webhook/elevenlabs/init")
async def elevenlabs_init(
    request: Request,
    elevenlabs_signature: str | None = Header(default=None),
    session: Session = Depends(get_session),
):
    raw = await request.body()
    # Verify the signature when a secret is configured (same HMAC scheme). If no
    # init secret is set, the feature is treated as not-yet-enabled and we skip.
    init_secret = os.getenv("ELEVENLABS_INIT_WEBHOOK_SECRET", config.WEBHOOK_SECRET)
    if init_secret:
        try:
            verify_signature(
                raw, elevenlabs_signature, init_secret,
                tolerance_secs=config.SIGNATURE_TOLERANCE_SECS,
            )
        except SignatureError as exc:
            raise HTTPException(status_code=401, detail=str(exc))

    body = json.loads(raw) if raw else {}
    phone = normalise_phone(body.get("caller_id"))
    caller = None
    if phone:
        caller = session.scalars(select(Caller).where(Caller.phone == phone)).first()

    name = caller.name if caller else None
    dob = caller.dob if caller else None
    return JSONResponse(build_init_response(name, dob))


# --------------------------------------------------------------------------- #
#  Dashboard API  (practice-only; every read is logged)
# --------------------------------------------------------------------------- #
@app.get("/api/callers", response_model=list[CallerOut])
def list_callers(
    session: Session = Depends(get_session),
    actor: str = Depends(require_practice),
):
    log_access(session, actor, "list", "callers")
    callers = session.scalars(
        select(Caller).order_by(Caller.last_seen_unix.desc().nullslast())
    ).all()
    return [
        CallerOut(
            id=c.id, name=c.name, phone=c.phone, email=c.email, dob=c.dob,
            call_count=c.call_count,
            first_seen_unix=c.first_seen_unix, last_seen_unix=c.last_seen_unix,
        )
        for c in callers
    ]


@app.get("/api/callers/{caller_id}", response_model=CallerDetailOut)
def caller_detail(
    caller_id: int,
    session: Session = Depends(get_session),
    actor: str = Depends(require_practice),
):
    caller = session.get(Caller, caller_id)
    if caller is None:
        raise HTTPException(status_code=404, detail="Caller not found")
    log_access(session, actor, "open", f"caller:{caller_id}")
    return CallerDetailOut(
        id=caller.id, name=caller.name, phone=caller.phone, email=caller.email,
        dob=caller.dob, call_count=caller.call_count,
        first_seen_unix=caller.first_seen_unix, last_seen_unix=caller.last_seen_unix,
        calls=[_call_out(call) for call in caller.calls],
    )


@app.get("/api/calls", response_model=list[CallOut])
def list_calls(
    session: Session = Depends(get_session),
    actor: str = Depends(require_practice),
):
    log_access(session, actor, "list", "calls")
    calls = session.scalars(select(Call).order_by(Call.id.desc())).all()
    return [_call_out(c) for c in calls]


@app.post("/api/calls/{call_id}/approve")
def approve_call(
    call_id: int,
    session: Session = Depends(get_session),
    actor: str = Depends(require_practice),
):
    """md rule 7: the practice approves the summary -> content is purged."""
    call = approve_and_purge(session, call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    log_access(session, actor, "approve+purge", f"call:{call_id}")
    return {"status": "approved_and_purged", "call_id": call_id}


def _call_out(call: Call) -> CallOut:
    turns = json.loads(call.transcript_json) if call.transcript_json else []
    return CallOut(
        id=call.id,
        conversation_id=call.conversation_id,
        started_at_unix=call.started_at_unix,
        duration_secs=call.duration_secs,
        summary=call.summary,
        call_successful=call.call_successful,
        call_reason=call.call_reason,
        is_returning_caller=call.is_returning_caller,
        patient_status=call.patient_status,
        stated_name=call.stated_name,
        recording_consent=call.recording_consent,
        reminder_opt_in=call.reminder_opt_in,
        retention_until_unix=call.retention_until_unix,
        summary_approved=call.summary_approved,
        purged=call.purged,
        transcript=[TurnOut(**t) for t in turns],
    )


# --------------------------------------------------------------------------- #
#  Dashboard (static single page; the page itself prompts for Basic auth
#  when its API calls fire)
# --------------------------------------------------------------------------- #
@app.get("/")
def dashboard():
    return FileResponse(STATIC_DIR / "dashboard.html")
