# Compliance mapping — Pavora Pre-Visit Voice Bot

This document maps every rule in the brief (`pre-visit-voice-bot.md`) to how it
is handled in this implementation. Three statuses are used:

- **Built** — enforced in this codebase.
- **Config** — set on the ElevenLabs agent / hosting (see `AGENT_PROMPT.md`).
- **Organizational** — a legal/process control, out of scope for the software
  but noted so it isn't forgotten.

The design principle: the bot **collects answers only** — no diagnosis, no
urgency rating, no advice — which is what keeps it out of medical-device (MDR)
and high-risk (EU AI Act) territory.

## Roles & legal basis

| Item | Status | Where |
|---|---|---|
| Practice is controller, Pavora is processor; AVV per practice | Organizational | Contract; app assumes one practice per deployment/tenant |
| Legal basis Art. 9(2)(h) + § 22 BDSG; staff under § 203 StGB | Organizational | DPIA / records of processing |
| Pavora never uses data for its own purposes without consent | Config + Organizational | No-training setting on providers; contract |

## The ten rules

| # | Rule | Status | How it's handled |
|---|---|---|---|
| 1 | Collect only what's needed; fixed per-specialty question set | Config | The agent prompt defines a **fixed** question set; the backend stores only defined fields, never free-form scraping. One agent per specialty. |
| 2 | No diagnosis, urgency rating or advice | Config | Hard constraint in the agent prompt (see `AGENT_PROMPT.md`). Keeps it out of MDR / high-risk AI scope. |
| 3 | Fixed red-flag script → "call 112" and end | Config | Verbatim, human-authored line in the prompt; the model is instructed never to rephrase it. Approved by a doctor before launch. |
| 4 | No sensitive extras (mental health, sexual health, addiction, genetics) unless in that specialty | Config | Excluded from the question set; prompt forbids asking. |
| 5 | Disclose automated assistant at the start; who sees answers; how to reach a person | Config + **Built** | Prompt opens with the disclosure; the fact that disclosure happens is recorded with the call. |
| 6 | Recording needs consent (§ 201 StGB); delete audio once transcribed | Config + **Built** | Agent asks for consent and stores it as `recording_consent`; ElevenLabs set to not retain audio (delete-after-transcription). |
| 7 | Delete transcripts/answers 30 days after the call, or on practice approval | **Built** | Every call gets `retention_until_unix` (= start + `RETENTION_DAYS`). `scripts/purge_expired.py` purges expired content; the dashboard's **Approve summary & delete content** button purges on approval. Purge keeps only timestamps for audit. |
| 8 | EU-only hosting, STT and LLM; no provider retains or trains | Config | ElevenLabs workspace set to EU residency + no-training; deploy the backend/DB in the EU. |
| 9 | Encryption in transit & at rest; practice-only access; access log | **Built** (access + log) / Config (encryption) | Dashboard + API require HTTP Basic auth (practice-only); every data open is written to the `access_logs` table. TLS in transit and DB-level encryption at rest are deployment settings. |
| 10 | No patient data in application logs | **Built** | Webhook responses carry only ids (`caller_id`, `call_id`, status) — never name/email/transcript. No PII is placed in URLs or log lines. |

## Pre-launch checklist (organizational — not software)

These are tracked here so they aren't forgotten; they are completed outside the
codebase:

- [ ] DPIA signed off by the DPO
- [ ] Template AVV for practices
- [ ] Entries in the records of processing (Pavora and practice)
- [ ] Red-flag script approved by a doctor
- [ ] MDR and EU AI Act classification confirmed by a regulatory advisor

## Honest scope note

This is a 2-day proof of the pipeline that **respects** the rules, not a
production system. The code-level controls above are real; the config-level
ones require the ElevenLabs workspace and an EU deployment; the organizational
ones are deliberately left to legal/regulatory owners. The next production steps
(per-tenant isolation, Alembic migrations, async webhook processing, encrypted
fields) are listed in the README.
