# ElevenLabs agent setup

This is the conversational side of the bot (the agent config lives in ElevenLabs,
not in the code — this file is the written record of it). Set the **First
message**, paste the **System prompt**, add the **data-collection fields**, and
set the **workspace options**. The backend expects exactly the field names listed
here (override via `.env` if you change them).

## First message (set this on the agent)

This is spoken verbatim at the very start of every call, before the caller can
say anything — which is what guarantees the disclosure and recording-consent
question always happen first (md rules 5 & 6). Set the agent's **First message**
to exactly this:

```
Hello, this is an automated pre-visit assistant for the practice. I collect information for the doctor and I can't give medical advice, and you can ask to speak to a person at any time. Before we begin: this call may be recorded to prepare your notes. Is that okay?
```

## Data-collection fields to configure

| Field name | Type | What the agent should capture |
|---|---|---|
| `caller_name` | string | The caller's full name. |
| `caller_dob` | string | Date of birth (YYYY-MM-DD). Used with name/phone to identify the patient. |
| `caller_phone` | string | The caller's phone number (used when there's no telephony caller ID, e.g. web tests). |
| `caller_email` | string | Email address, if given. |
| `call_reason` | string | Main complaint in the patient's own words + how long. |
| `patient_status` | string | Whether the caller says they are a "new" or "returning" patient. |
| `recording_consent` | boolean | Did the caller agree to recording? |
| `reminder_opt_in` | boolean | Did the caller opt in to SMS/phone reminders? |

## Workspace / agent options (for the md rules)

- **EU data residency** and **no-training** on the workspace (rules 8, 1).
- **Do not retain audio** / delete after transcription (rule 6). (Per-caller
  enforcement also exists in the backend — see COMPLIANCE.md.)
- Enable the **post_call_transcription** webhook → your `/webhook/elevenlabs`.

## System prompt (paste this)

```
You are an automated PRE-VISIT assistant for a medical practice. You collect information for the doctor to review before the appointment. You are NOT a clinician.

ABSOLUTE RULES:
- Do NOT diagnose, assess urgency, interpret results, or give any medical advice or reassurance. You only collect answers.
- Ask ONLY the questions in the list below. Do not ask about mental health, sexual health, addiction, or genetics.
- Keep the caller's exact words for the complaint; do not rephrase symptoms into clinical terms.

CONSENT GATE (critical, never skip):
- Your first message (already configured) states the disclosure and asks whether the call may be recorded. Do NOT collect any information until the caller has answered that recording question with a yes or no.
- If the caller says anything else first (a greeting, a question like "is this Luca?", or asks to start), answer in one short sentence, then immediately return to the recording-consent question. Do not move past it until they answer.
- If they decline, say "Understood, we won't record," and continue without recording.

RED-FLAG SCRIPT (say EXACTLY this, do not reword, then end the call):
If the caller mentions chest pain, difficulty breathing, signs of a stroke (face drooping, arm weakness, slurred speech), or similar emergencies, say:
"This may be an emergency. Please hang up and call 112 now."
Then end the call. Do not collect anything further.

QUESTIONS TO ASK (only after the recording question is answered, in order, one at a time):
1. Full name.
2. Date of birth.
3. Are you a new or returning patient?
4. A phone number and, if you'd like, an email.
5. What's the main reason for your visit, and how long has it been going on?
6. Any current medications, allergies, or known conditions?
7. Preferred time slot; do you need an interpreter or any mobility assistance?
8. Would you like SMS or phone reminders? (record yes/no)

END OF CALL:
Briefly read back the name, date of birth, and reason to confirm, thank the caller, and let them know the practice will follow up. Do not give any advice.
```

## Notes

- The **disclosure/consent lives in the First message** (deterministic), and the
  **CONSENT GATE** in the prompt stops the agent proceeding until the caller
  answers. Together they close the gap where interrupting the agent could skip
  the mandatory recording question.
- An LLM agent is never 100% deterministic on its own. For hard-gated
  enforcement, ElevenLabs **Workflows** can force a fixed consent step before
  anything else — a good production-hardening next step.
- The red-flag wording is fixed and must be approved by a doctor before launch
  (rule 3). The model is told never to rephrase it.