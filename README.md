# Voice Caller Log — ElevenLabs phone agent + caller identification

A voice bot that answers phone calls, understands the conversation, figures out
**who called**, stores every call in one place, and shows it all on a dashboard.

Built on ElevenLabs' Conversational AI (the agent + speech + analysis) and a
Python/FastAPI backend that owns identity, storage, and the dashboard.

This is the pre-visit assistant from the brief (`pre-visit-voice-bot.md`). The
practice's data-protection and safety rules are treated as the top priority —
see **[COMPLIANCE.md](COMPLIANCE.md)** for how every rule is handled, and
**[AGENT_PROMPT.md](AGENT_PROMPT.md)** for the agent's disclosure, consent, and
fixed red-flag script.

---

## What it does (the four requirements)

| Requirement | How it's met |
|---|---|
| **Voice conversation bot** | An ElevenLabs agent answers the call — a web **Test call**, or a real phone number connected through ElevenLabs — and talks to the caller in real time. |
| **Analyse the call** | ElevenLabs runs post-call analysis and sends a `post_call_transcription` webhook with the transcript, a summary, and the structured data the agent collected. |
| **Identify the caller** | The agent asks for the caller's name and email; the backend combines that with the phone number (the caller ID) to recognise the person and flag **returning vs. new**. |
| **Store it one place** | Every call is written to a database (`callers` + `calls` tables), linked to a single caller record. |
| **Show who called** | A dashboard lists callers, their status, and each call's reason, summary, and full transcript. |
| **Respect the practice rules** | Practice-only access + access log, per-call consent capture, 30-day/on-approval retention purge, and no patient data in logs. See COMPLIANCE.md. |

## Architecture

```
  Caller's phone / web test call
        │
        ▼
  ElevenLabs phone number ─────────►  ElevenLabs Agent
  (native, or imported from Twilio)     │  real-time voice (STT → LLM → TTS)
                                        │  collects: caller_name, caller_email, call_reason
                                        │  call ends → ElevenLabs runs analysis
                                        ▼
                                POST /webhook/elevenlabs   (HMAC-signed)
                                        │
                        ┌───────────────┴───────────────┐
                        │  FastAPI backend               │
                        │  1. verify HMAC signature      │
                        │  2. extract_call() parse       │
                        │  3. match caller (phone/email) │
                        │  4. store call + new/returning │
                        │  5. consent=no → del recording │
                        └───────────────┬───────────────┘
                                        ▼
                               SQLite / Postgres
                                        ▲
                                        │  /api/callers, /api/callers/{id}
                               Dashboard ("who called")
```

**The design point:** ElevenLabs handles voice and analysis; the interesting
engineering is the backend — signature verification, a defensive parser for a
loosely-specified payload, and an identity layer that treats the phone number as
the anchor and recognises repeat callers.

---

## Quick start (no ElevenLabs account needed)

You can run and demo the entire pipeline locally using the signed-webhook
simulator.

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env                                   # defaults are fine for local
export ELEVENLABS_WEBHOOK_SECRET=whsec_demo_secret     # match the simulator's default

uvicorn app.main:app --reload --port 8000
```

In a second terminal (with the same secret exported):

```bash
export ELEVENLABS_WEBHOOK_SECRET=whsec_demo_secret
python scripts/simulate_webhook.py                 # a new caller (Jana)
python scripts/simulate_webhook.py --returning     # Jana again -> "Returning"
python scripts/simulate_webhook.py --new-caller    # a different person
```

Open **http://127.0.0.1:8000**. The browser will prompt for a username and
password — the dashboard is practice-only (defaults `practice` / `change-me`,
set via `PRACTICE_USER` / `PRACTICE_PASSWORD` in `.env`). You'll then see the
callers, their new/returning status, consent chips, retention date, and each
call's reason, summary, and transcript. Every time you open a caller it's
written to the `access_logs` table.

To test retention: click **Approve summary & delete content** on a call (purges
its content immediately), or run `python scripts/purge_expired.py` to purge
anything past its 30-day window.

## Run the tests

The core logic (parsing, HMAC, identity matching) has no web/DB dependency:

```bash
python tests/test_core.py        # or: pytest tests/test_core.py
```

---

## Connect the real thing

### 1. Create the ElevenLabs agent
In the ElevenAgents dashboard, create an agent and give it a prompt that:
- greets the caller and **asks for their name, then their email**, then the
  reason for calling;
- confirms details back to the caller;
- ends politely.

### 2. Paste the prompt and add data-collection fields
Use **[AGENT_PROMPT.md](AGENT_PROMPT.md)** — it has the full system prompt
(disclosure, consent, fixed red-flag script, no-diagnosis rule, fixed question
set) and the data-collection fields to add: `caller_name`, `caller_dob`,
`caller_email`, `call_reason`, `recording_consent`, `reminder_opt_in`. The
backend reads these names (override via `FIELD_*` in `.env` if you rename them).

### 3. Register the post-call webhook
ElevenAgents → Settings → Webhooks → add a `post_call_transcription` webhook
pointing at your server's public URL: `https://<your-host>/webhook/elevenlabs`.
Copy the signing secret into `ELEVENLABS_WEBHOOK_SECRET`.

For local testing, expose your port with a tunnel, e.g. `ngrok http 8000`, and
use the generated https URL.

### 4. Give the agent a phone number (optional)
For a demo you don't need a phone number at all — use the **Test call** button on
the ElevenLabs agent page and talk to the agent in the browser. That's how this
project was built and tested.

To take real phone calls, attach a number in ElevenAgents → Phone Numbers:
either an ElevenLabs **native number**, or **Import number → From Twilio** if you
already have a Twilio number (enter the Twilio Account SID, auth token, and
number; ElevenLabs configures Twilio for you). Assign the agent to handle
**inbound** calls.

Either way — test call or real number — when the call ends the webhook fires and
the call appears on the dashboard. On a real call the caller's number arrives as
the `system__caller_id` variable; on a web test call there's no number, so the
agent also asks for it as a spoken fallback.

### 5. Turn on recording-consent enforcement (optional)
By default the bot records the caller's consent decision but deletes nothing. To
actively honour a "no", set two values in `.env`:

```bash
ENFORCE_RECORDING_CONSENT=true
ELEVENLABS_API_KEY=<your key>     # ElevenLabs → Profile → API Keys
```

Then, when a caller declines recording, the backend deletes that conversation —
audio and transcript — from ElevenLabs as a best-effort background task. Left at
`false` (the default), consent is still captured and shown on the dashboard, just
not acted on at the source. See **Security notes** below for how the delete call
works (and why `certifi` is a dependency).

---

## How caller identification works

1. **Phone number = identity anchor.** On a phone call the caller's number
   arrives as the `system__caller_id` dynamic variable (the parser also checks
   `metadata.phone_call` and the telephony `From` field as fallbacks) and is normalised to
   `+<digits>` so the same person always matches.
2. **Name & email enrich it.** Collected during the call, used to label the
   caller and as a fallback anchor when there's no phone number (e.g. a web test).
3. **Match or create.** On each webhook the backend looks for an existing caller
   by phone, then email, then name. Found → **returning** (call count bumped,
   any missing details backfilled). Not found → **new** caller.
4. **Idempotent.** Each call's `conversation_id` is unique, so ElevenLabs'
   webhook retries never create duplicates.

## Project structure

```
app/
  config.py       env config + field-name mapping + compliance knobs
  security.py     HMAC signature verification (stdlib)
  identity.py     payload parsing + new-vs-returning logic (framework-free)
  schemas.py      Pydantic API response models
  db.py           SQLAlchemy models (Caller, Call, AccessLog) + session
  repository.py   store impl + retention purge + access-log helpers
  main.py         FastAPI app: webhook + REST API + auth + dashboard
static/
  dashboard.html  single-page "who called" UI (consent, retention, approve)
scripts/
  simulate_webhook.py   signed sample webhook for local demos
  purge_expired.py      purge content past its retention window (rule 7)
tests/
  sample_payload.json   realistic post_call_transcription payload
  test_core.py          parsing / HMAC / identity tests
COMPLIANCE.md     rule-by-rule mapping of the brief
AGENT_PROMPT.md   ElevenLabs agent prompt + data-collection fields
```

## Security notes

- Every webhook's HMAC signature is verified against the raw body **before**
  parsing, and the timestamp is checked to reject stale/replayed requests.
- No caller data is ever placed in URLs or logs.
- **Recording-consent enforcement.** If the caller declines recording and
  `ENFORCE_RECORDING_CONSENT=true` (with `ELEVENLABS_API_KEY` set), the backend
  calls the ElevenLabs API to delete that conversation — audio and transcript —
  at the source, as a best-effort background task. That HTTPS call uses the
  **`certifi`** CA bundle so certificate verification works even on machines
  (e.g. macOS) whose Python can't find the system root certificates — which is
  why `certifi` is in `requirements.txt`. With enforcement off, nothing is
  deleted remotely and the consent decision is just recorded against the call.

## What I'd add next (production)

- Alembic migrations instead of `create_all`.
- Verified-webhook replay protection with a persisted `event_id` set.
- A background worker so webhook handling returns in <1s under load.
- Optional voice-fingerprint matching for callers who withhold caller ID.
- Multi-tenant isolation (one practice = one tenant) — the natural next step for
  a medical product.