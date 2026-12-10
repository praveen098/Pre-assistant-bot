"""The brain of the service: turn a raw ElevenLabs webhook payload into a
clean call record, and decide whether the caller is new or returning.

Deliberately free of FastAPI / SQLAlchemy imports so the logic can be unit
tested in isolation (see tests/test_core.py) and reused anywhere.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from . import config

# Name of the (optional) data-collection field holding the number the caller
# speaks. Used as a fallback when there's no telephony caller ID (e.g. a web
# Preview test). Defaults to "caller_phone"; override via config if you wish.
_FIELD_CALLER_PHONE = getattr(config, "FIELD_CALLER_PHONE", "caller_phone")

# The caller's SELF-DECLARED patient status ("new" / "returning" to the
# practice). This is different from the system's caller-history badge, which is
# derived from whether we've logged a call from this person before.
_FIELD_PATIENT_STATUS = getattr(config, "FIELD_PATIENT_STATUS", "patient_status")


# --------------------------------------------------------------------------- #
#  Value objects
# --------------------------------------------------------------------------- #
@dataclass
class TranscriptTurn:
    role: str
    message: str
    time_in_call_secs: Optional[float] = None


@dataclass
class ExtractedCall:
    """Everything we care about from one post_call_transcription webhook."""
    conversation_id: str
    agent_id: Optional[str]
    started_at_unix: Optional[int]
    duration_secs: Optional[int]
    summary: Optional[str]
    call_successful: Optional[str]
    caller_name: Optional[str]
    caller_email: Optional[str]
    caller_dob: Optional[str]
    call_reason: Optional[str]
    phone: Optional[str]
    # What the caller SAYS they are: "new" / "returning" patient (self-declared).
    patient_status: Optional[str]
    # Consents (md rules 5 & 6). recording_consent gates whether audio may be
    # kept; reminder_opt_in is a separate opt-in for SMS/phone reminders.
    recording_consent: Optional[bool]
    reminder_opt_in: Optional[bool]
    transcript: list[TranscriptTurn] = field(default_factory=list)
    data_collection_raw: dict[str, Any] = field(default_factory=dict)

    def anchors(self) -> list[str]:
        """Identity keys in priority order. The phone number is the strongest
        anchor on a telephone call; email and a normalised name are fallbacks
        (e.g. a web-widget test with no caller ID)."""
        out: list[str] = []
        if self.phone:
            out.append(f"phone:{self.phone}")
        if self.caller_email:
            out.append(f"email:{self.caller_email.strip().lower()}")
        if self.caller_name:
            out.append(f"name:{_normalise_name(self.caller_name)}")
        return out


# --------------------------------------------------------------------------- #
#  Parsing helpers
# --------------------------------------------------------------------------- #
def normalise_phone(raw: Any) -> Optional[str]:
    """Normalise a phone number to '+<digits>' so the same caller matches
    regardless of spaces/brackets/dashes. Returns None if nothing usable."""
    if not raw or not isinstance(raw, (str, int)):
        return None
    s = str(raw).strip()
    if not s:
        return None
    had_plus = s.startswith("+")
    digits = re.sub(r"\D", "", s)
    if not digits:
        return None
    return ("+" if had_plus else "") + digits


def _normalise_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def _collection_by_name(collection: Any) -> dict[str, Any]:
    """Flatten ElevenLabs' data_collection_results into {field_name: value}.

    ElevenLabs keys each result by a generated id and stores the real field
    name inside the entry:
        {"aitem_123": {"name": "caller_name", "value": "Jane"}}
    Older/simpler payloads key directly by the field name:
        {"caller_name": {"value": "Jane"}}  or  {"caller_name": "Jane"}
    This handles all three shapes.
    """
    out: dict[str, Any] = {}
    if not isinstance(collection, dict):
        return out
    for key, entry in collection.items():
        if isinstance(entry, dict) and "name" in entry:
            out[entry.get("name")] = entry.get("value")
        elif isinstance(entry, dict):
            out[key] = entry.get("value")
        else:
            out[key] = entry
    return out


def _value_str(by_name: dict[str, Any], key: str) -> Optional[str]:
    val = by_name.get(key)
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _normalise_patient_status(raw: Optional[str]) -> Optional[str]:
    """Map a free-text answer to 'new' / 'returning' / None."""
    if not raw:
        return None
    s = raw.strip().lower()
    if "return" in s or "existing" in s or "old" in s:
        return "returning"
    if "new" in s or "first" in s:
        return "new"
    return None


def _value_bool(by_name: dict[str, Any], key: str) -> Optional[bool]:
    val = by_name.get(key)
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "yes", "y", "1", "ja", "consent", "agreed"}


def _extract_phone(data: dict[str, Any]) -> Optional[str]:
    """Find the caller's number wherever ElevenLabs happens to put it.

    Checked in order:
      1. conversation_initiation_client_data.dynamic_variables.system__caller_id
         (the reliable source for native Twilio inbound calls)
      2. metadata.phone_call.external_number
      3. metadata.body.From  (raw Twilio status-callback style)
    """
    init = data.get("conversation_initiation_client_data") or {}
    dyn = init.get("dynamic_variables") or {}
    if dyn.get("system__caller_id"):
        return normalise_phone(dyn["system__caller_id"])

    metadata = data.get("metadata") or {}
    phone_call = metadata.get("phone_call") or {}
    for key in ("external_number", "from_number", "caller_id"):
        if phone_call.get(key):
            return normalise_phone(phone_call[key])

    body = metadata.get("body") or {}
    for key in ("From", "Caller", "from_number"):
        if body.get(key):
            return normalise_phone(body[key])
    return None


def extract_call(payload: dict[str, Any]) -> ExtractedCall:
    """Convert a full webhook payload (already json-parsed) into ExtractedCall.

    Accepts either the whole envelope ({"type":..., "data": {...}}) or just the
    inner ``data`` object, so it is forgiving about how it is called.
    """
    data = payload.get("data", payload)
    metadata = data.get("metadata") or {}
    analysis = data.get("analysis") or {}
    collection = analysis.get("data_collection_results") or {}
    by_name = _collection_by_name(collection)

    turns: list[TranscriptTurn] = []
    for turn in data.get("transcript") or []:
        if not isinstance(turn, dict):
            continue
        msg = turn.get("message")
        if msg is None:
            continue  # skip empty/tool turns for a clean readable transcript
        turns.append(
            TranscriptTurn(
                role=turn.get("role", "unknown"),
                message=msg,
                time_in_call_secs=turn.get("time_in_call_secs"),
            )
        )

    return ExtractedCall(
        conversation_id=data.get("conversation_id") or "",
        agent_id=data.get("agent_id"),
        started_at_unix=metadata.get("start_time_unix_secs"),
        duration_secs=metadata.get("call_duration_secs"),
        summary=analysis.get("transcript_summary"),
        call_successful=analysis.get("call_successful"),
        caller_name=_value_str(by_name, config.FIELD_CALLER_NAME),
        caller_email=_value_str(by_name, config.FIELD_CALLER_EMAIL),
        caller_dob=_value_str(by_name, config.FIELD_CALLER_DOB),
        call_reason=_value_str(by_name, config.FIELD_CALL_REASON),
        patient_status=_normalise_patient_status(_value_str(by_name, _FIELD_PATIENT_STATUS)),
        # Prefer the telephony caller ID; fall back to the number the caller
        # spoke (captured via the caller_phone data-collection field).
        phone=_extract_phone(data) or normalise_phone(by_name.get(_FIELD_CALLER_PHONE)),
        recording_consent=_value_bool(by_name, config.FIELD_RECORDING_CONSENT),
        reminder_opt_in=_value_bool(by_name, config.FIELD_REMINDER_OPT_IN),
        transcript=turns,
        data_collection_raw=collection,
    )


# --------------------------------------------------------------------------- #
#  New-vs-returning orchestration (storage-agnostic)
# --------------------------------------------------------------------------- #
class CallerStore(Protocol):
    """Minimal storage interface. Implemented against SQLAlchemy in
    repository.py and against an in-memory dict in the tests — identical logic
    runs in both."""

    def find_caller(self, anchors: list[str]) -> Optional[Any]: ...
    def create_caller(self, extracted: ExtractedCall) -> Any: ...
    def touch_caller(self, caller: Any, extracted: ExtractedCall) -> None: ...
    def add_call(self, caller: Any, extracted: ExtractedCall, is_returning: bool) -> Any: ...


def build_init_response(name: Optional[str], dob: Optional[str]) -> dict[str, Any]:
    """Build the conversation-initiation response for the OPTIONAL pre-call
    lookup. Given a matched caller's name/dob (or None for an unknown caller),
    returns ElevenLabs' conversation_initiation_client_data shape:

      * dynamic_variables — ALL custom variables the agent defines (ElevenLabs
        requires every one to be present), telling the agent whether this is a
        known caller and their details.
      * conversation_config_override.agent.first_message — a personalised
        greeting for a returning caller, or the standard disclosure otherwise.

    Pure function (no DB/framework), so it is unit-tested directly.
    """
    if name:
        first_message = (
            f"Hello {name}, welcome back to the practice. This is the automated "
            f"pre-visit assistant. I have some of your details on file — I'll just "
            f"confirm them and then ask about today's visit. This call may be "
            f"recorded to prepare your notes. Is that okay?"
        )
        dynamic_variables = {
            "known_caller": "true",
            "caller_name": name,
            "caller_dob": dob or "",
        }
    else:
        first_message = (
            "Hello, this is an automated pre-visit assistant for the practice. I "
            "collect information for the doctor and I can't give medical advice. "
            "The doctor and practice staff will see your answers, and you can ask "
            "to speak to a person at any time. This call may be recorded to prepare "
            "your notes. Is that okay?"
        )
        dynamic_variables = {
            "known_caller": "false",
            "caller_name": "",
            "caller_dob": "",
        }
    return {
        "dynamic_variables": dynamic_variables,
        "conversation_config_override": {"agent": {"first_message": first_message}},
    }


def should_delete_recording(recording_consent: Optional[bool], enforcement_enabled: bool) -> bool:
    """md rule 6 (recording needs consent): when enforcement is enabled AND the
    caller explicitly declined recording, their conversation's audio must be
    removed from ElevenLabs. Only an explicit False triggers deletion — an
    unknown/None consent does not."""
    return bool(enforcement_enabled) and recording_consent is False


@dataclass
class RecordResult:
    caller: Any
    call: Any
    is_returning: bool


def record_call(store: CallerStore, extracted: ExtractedCall) -> RecordResult:
    """Store one call, creating the caller on first contact or linking it to the
    existing caller on a repeat. Returns the caller, the call, and whether this
    was a returning caller."""
    existing = store.find_caller(extracted.anchors())
    if existing is None:
        caller = store.create_caller(extracted)
        is_returning = False
    else:
        caller = existing
        store.touch_caller(caller, extracted)
        is_returning = True
    call = store.add_call(caller, extracted, is_returning)
    return RecordResult(caller=caller, call=call, is_returning=is_returning)
