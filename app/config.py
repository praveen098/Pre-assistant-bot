"""Central configuration, read from environment variables.

Nothing here imports a web framework, so it is safe to import from tests.
"""
from __future__ import annotations

import os


# Shared secret created when you register the post-call webhook in ElevenLabs.
# Used to verify the HMAC signature on every incoming webhook.
WEBHOOK_SECRET: str = os.getenv("ELEVENLABS_WEBHOOK_SECRET", "")

# SQLAlchemy database URL. Defaults to a local SQLite file so the project
# runs with zero infrastructure; point this at Postgres in production.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./callers.db")

# How much clock skew (in seconds) we tolerate between ElevenLabs' signature
# timestamp and our server time before rejecting a webhook as stale/replayed.
SIGNATURE_TOLERANCE_SECS: int = int(os.getenv("SIGNATURE_TOLERANCE_SECS", "1800"))

# --- Data-collection field names on the ElevenLabs agent --------------------
# Change these if you name the fields differently in the agent dashboard.
FIELD_CALLER_NAME: str = os.getenv("FIELD_CALLER_NAME", "caller_name")
FIELD_CALLER_EMAIL: str = os.getenv("FIELD_CALLER_EMAIL", "caller_email")
FIELD_CALL_REASON: str = os.getenv("FIELD_CALL_REASON", "call_reason")
FIELD_CALLER_DOB: str = os.getenv("FIELD_CALLER_DOB", "caller_dob")
FIELD_RECORDING_CONSENT: str = os.getenv("FIELD_RECORDING_CONSENT", "recording_consent")
FIELD_REMINDER_OPT_IN: str = os.getenv("FIELD_REMINDER_OPT_IN", "reminder_opt_in")

# --- Compliance knobs (from the Pavora rules) -------------------------------
# md rule 7: delete transcripts/answers this many days after the call (or
# sooner when the practice approves the summary).
RETENTION_DAYS: int = int(os.getenv("RETENTION_DAYS", "30"))

# md rule 9: the dashboard is for the practice only. HTTP Basic credentials.
PRACTICE_USER: str = os.getenv("PRACTICE_USER", "practice")
PRACTICE_PASSWORD: str = os.getenv("PRACTICE_PASSWORD", "change-me")
