# MedScribe — Live Medical Transcription & AI Clinical Summaries

MedScribe listens to a doctor–patient consultation in the browser, transcribes it live with
**OpenAI Whisper large-v3** (hosted on Groq), proofreads the medical terms with a fast LLM, and
turns the transcript into a structured **medical report** with **gpt-oss-120b**.
Each clinician has their own account, and their patients are visible only to them.

![MedScribe UI (sample session)](docs/screenshot.png)

> ⚠️ The summary is an AI draft and must be reviewed by a clinician. MedScribe is not a medical
> device. See [Before you sell it](#before-you-sell-it) for the legal and compliance work that code
> alone cannot do.

## Features

**Transcription accuracy**
- **Whisper large-v3-turbo** (Groq): about 0.3 s per segment, no GPU needed on your server
- **Context-aware decoding:** every segment is decoded with a clinical-vocabulary prompt plus the
  tail of the conversation so far, so drug names, numbers and half-finished sentences resolve correctly
- **Medical proofreading (Wispr Flow-style polish):** `gpt-oss-20b` fixes mis-heard drug names
  ("met forming" → metformin, "pencil in" → penicillin), clinical number formats ("one forty over
  ninety" → 140/90) and punctuation. It is guarded: if the polish drops spoken words, changes any
  digit, adds or removes a negation ("no", "not", "denies", "nahi", "नहीं"), invents a unit, or
  introduces a word that doesn't trace back to the audio (which blocks drug swaps such as
  "Misartan" → Losartan), it is discarded.
  The raw Whisper text is always stored, and hovering a polished segment shows it
- **Exact spelling of names and drugs:** each clinician has a personal vocabulary (their own name is
  always included). It goes into Whisper's prompt, and then every near-miss is replaced with the exact
  spelling by a deterministic matcher: "Mohasin … Siddhpurwala" becomes "Mohsin Ismail Sidhpurwala",
  and "tell Misartan" becomes telmisartan. About 250 common generic drugs are built in. Digits are
  never touched, and ordinary words are protected
- **Click-to-correct transcript:** click any line to fix it. The words you type (names, brands) can be
  remembered in your vocabulary, so the same mistake doesn't come back. Corrections are audited, the
  original Whisper text is kept, and the proofreader never overwrites a manual edit
- **English + Hindi/Hinglish:** the language is detected per segment from the configured list. A
  misdetection (Hindi heard as Urdu, a short English phrase heard as Welsh) is re-decoded in an allowed
  language. Notes are always written in English
- **Phrase-level segmentation:** WebRTC VAD cuts at natural pauses, but holds very short utterances
  ("Yes.") until there is a full phrase, so Whisper always has context
- **Clean audio path:** the browser resamples to 16 kHz itself (or the AudioWorklet applies a 63-tap
  anti-aliasing filter), and browser noise suppression, which damages speech, is turned off
- **Hallucination filters:** silence-only segments, repetition loops, prompt echoes and the
  classic "Thank you." / "Thanks for watching!" are dropped

**Patient interview with a 3D assistant**
- **A rigged 360° 3D clinician:** Microsoft Rocketbox’s Medical Female 02 is bundled as a GLB
  with a poseable head and facial shapes for speech and blinking. Drag to rotate the clinician.
  She turns back to the patient after release or when speaking. If WebGL is unavailable, the
  interview displays a still render of the same character. [Asset source and conversion](https://shapeweld.com/free-vrm-models/rocketbox-medical-female-02) · [MIT license](static/clinician/LICENSE.md)
- The assistant greets the patient by name, asks
  **"What is happening to you?"**, then asks up to nine focused follow-ups tied to the patient’s
  complaint and missing report history. The last answer still gets checked before the interview closes. It blinks, breathes, tilts its head while
  listening and moves its lips as it speaks
- The assistant is a **woman** throughout: a female 3D doctor, a female voice, and feminine Hindi grammar
  for herself ("मैं पूछूँगी"). When a Sarvam key is configured, the clinic voice is selected by default. Otherwise, the app uses a matching browser voice or captions. For the **browser voice**, the best
  installed female voice is picked per language (Edge "Swara/Neerja – Natural", Chrome "Google हिन्दी",
  Mac "Lekha"), speech goes sentence by sentence with natural pauses at a warmer pace for Hindi, numbers,
  units and the brand name are rewritten to be spoken correctly, and her lips move on each spoken word.
  Each clinic computer can choose the voice, speed and pitch (with a test button) in the interview form.
  Configure `SARVAM_API_KEY` for the clinic voice, with a daily character limit and audio cache.
- **Your exact words:** interview answers are transcribed **whole** (not cut at every pause) by Whisper
  large-v3, locked to the interview language, and shown exactly as spoken, with no AI rewording. In Hindi
  the English-letters line is a strict word-for-word transliteration, checked word for word, with a
  rule-based fallback; only the English meaning underneath is a translation
- English or Hindi. **In Hindi** the assistant speaks Hindi (Devanagari for the Hindi voice), and every
  line on screen, both its questions and the patient's answers, shows the Hindi **in English letters with
  the English meaning underneath** ("Aapko bukhar kab se hai?" / *Since when have you had the fever?*)
- Hindi accuracy: answers go to the full **Whisper large-v3** (more accurate on Hindi than turbo), locked
  to Hindi, with a Devanagari clinic-vocabulary prompt. `gpt-oss-120b` then writes the words in
  everyday Hinglish spelling and translates them, fixing obvious mis-hearings of medical words from
  context while keeping every number, duration and negation
- English questions are spoken with Groq's natural voice when enabled, or with the browser's voice
  otherwise, and are always shown as captions
- The patient's details are typed first and consent to recording is required. The microphone is muted
  while the assistant speaks, and an answer ends after a 2-second pause or a button press
- **Safety:** the assistant never diagnoses or advises. If the patient describes an emergency (chest pain,
  stroke signs, severe breathlessness, self-harm …) it stops, tells them to get help now (112), and
  flags the report as urgent
- The pre-consultation note is generated automatically: assessment and plan stay *pending clinician
  assessment*

**Clinic report PDF** (one A4 page for a typical visit, saved as `Patient_Name_YYYY-MM-DD.pdf`)
- Format based on India's NMC rules (doctor's name, qualifications and **registration number**;
  generic medicine names in CAPITALS), the PRSB/NHS outpatient letter headings (demographics,
  attendance, **allergies**, history, diagnoses, plan, safety alerts, person completing the record)
  and the Academy of Medical Royal Colleges' 2026 guidance (reason for visit, medicines, actions,
  clinic contacts, and a clear statement that AI helped and a clinician checked it)
- Clinic letterhead set once under *Account*. Visit times are in the clinic's timezone, and the status is
  shown as *AI draft* or *reviewed*. Includes a signature and stamp block and red-flag and allergy boxes

**AI-suggested medicines (with "consult a doctor" disclaimer)**
- Reports can include up to 4 common over-the-counter medicines for the symptoms described, for example
  paracetamol, cetirizine, ORS, antacid or loperamide. The AI only chooses from a vetted list of 14
  generics, and **every dose, daily maximum and "avoid if" warning comes from MedScribe's table, never from
  the AI**. Anything else the model names is dropped
- Rule-based safety checks remove anything the patient is allergic to, already takes, or that clashes with
  their conditions or medicines (ibuprofen with ulcers, kidney disease or blood thinners; paracetamol with
  liver disease; dextromethorphan with antidepressants …)
- Nothing is suggested for patients under 18, in pregnancy or breastfeeding, or when warning signs were
  reported; the report says why instead. Conditions that need a diagnosis (such as urinary infection)
  get "please consult a doctor"
- An "AI suggestion, not a prescription" section in the PDF carries the full disclaimer. The clinician can
  edit or remove suggestions before sharing, or switch the feature off under *Account*

**Clinical workflow**
- Live transcript, then an eight-section medical report covering the purpose, patient history, clinical
  findings, investigations, assessment, treatment, follow-up and clinician declaration. Vitals and
  investigations have structured fields in the editor and tables in the PDF and Markdown exports.
  Drafts are generated in JSON mode and validated with Pydantic, with one automatic retry.
- Anti-hallucination prompt: the model only uses facts stated in the transcript ("Not mentioned" otherwise)
- Clinician review: edit any field, then save it as *reviewed* or approve it unchanged. Drafts and
  reviewed notes are labelled everywhere, including the export
- Download an existing PDF directly, or use **Generate & download PDF** to draft and export a recorded session
  in one step. After a patient interview, clinicians can optionally dictate findings and a plan into the
  same session. MedScribe uses that dictation to update the report without retyping the details.
- Open a saved interview in the Transcript panel to follow up on the same concern or interview the
  patient about a new concern. Each visit saves its own transcript and report.
- Session history with titles, search, delete, copy to clipboard and Markdown export

**Accounts, privacy and security**
- Email and password accounts (scrypt hashes). Sign-in uses a random 256-bit token in an HttpOnly,
  SameSite=Strict cookie, and only its hash is stored server-side, so sign-out takes effect immediately
- **Per-clinician data isolation:** every query is scoped to the signed-in user, so another user's
  session simply returns 404
- **Audit log** of sign-ins, failed sign-ins, recordings, views, exports, note edits, reviews and
  deletions, shown to each user under *Account*. It is retained even after an account is deleted
- Change password (signs out other devices), delete account with all data (right to erasure)
- Open or closed sign-up
- Throttled logins (per IP and per email) with constant-time responses for unknown emails, CSRF and
  cross-site WebSocket protection, strict CSP, HSTS over HTTPS, `no-store` on patient data, and
  request size limits
- Cost and abuse limits per account: one live recording at a time, daily recording minutes,
  summaries per hour, maximum session length

**Operations**
- 165 pytest tests (no network, GPU or API key needed), Ruff, GitHub Actions CI with a Docker smoke test
- Docker image, a production Compose file with **Caddy for automatic HTTPS**, and online SQLite backups
  (`python -m app.backup`)
- Structured logs, schema migrations (v1 databases upgrade in place), SQLite WAL mode

## Architecture

```
Browser (AudioWorklet)                    FastAPI server                            Groq
┌──────────────────────┐   WebSocket   ┌──────────────────────────────────────┐
│ mic → 16 kHz (AA     │ ─────────────▶│ SpeechSegmenter (WebRTC VAD)         │
│ filter) int16 PCM    │   PCM bytes   │   phrase closed on pause             │
│                      │               │        ▼                             │   ┌──────────────────────┐
│ live transcript   ◀──┼── segment ────┤ Whisper + prompt + context ──────────┼──▶│ whisper-large-v3-turbo│
│ (raw, then polished) ◀─ seg_update ──┤ proofread (guarded) ─────────────────┼──▶│ gpt-oss-20b           │
│ "Generate report" ──┼──── POST ────▶│ SQLite (per-user) ──▶ report ────────┼──▶│ gpt-oss-120b (JSON)   │
└──────────────────────┘               └──────────────────────────────────────┘   └──────────────────────┘
```

| File | Responsibility |
|---|---|
| `app/vad.py` | Streaming VAD segmenter: frames, look-back padding, pause detection, phrase merging, max-length split |
| `app/transcriber.py` | Groq and local Whisper: prompt and context, language guard, hallucination filters |
| `app/cleanup.py` | Medical proofreading of each segment, and the guard that rejects unsafe edits |
| `app/summarizer.py` | Clinical prompt, Groq JSON mode, parsing and validation, retry |
| `app/security.py` | Password hashing, sign-in tokens, origin checks, rate limiting |
| `app/storage.py` | SQLite: users, sign-ins, sessions, segments, notes and audit log, plus migrations and backup |
| `app/main.py` | FastAPI app: accounts, WebSocket protocol, REST API, static frontend |
| `static/` | Vanilla JS UI and the AudioWorklet resampler |

## Quick start

**Requirements:** Python 3.10+ and a [Groq API key](https://console.groq.com/keys).

```bash
git clone https://github.com/Mohsin5253/medscribe.git
cd medscribe
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then paste your GROQ_API_KEY into .env
uvicorn app.main:create_app --factory --reload --port 8310
```

Open http://localhost:8310 and select **Open MedScribe** to reach the workspace at `/app`. Create an account, allow the microphone, click **Start recording**,
speak, then **Stop** and **Generate report**. The first account adopts any sessions recorded
by an older, single-user version of MedScribe.

### With Docker

```bash
cp .env.example .env             # add GROQ_API_KEY
docker compose up --build        # http://localhost:8310
```

## Deploying to production

1. Get a small Linux server (1 vCPU / 1 GB is enough: the models run on Groq) and a domain. Point
   the domain's DNS at the server and open ports 80 and 443.
2. `cp .env.example .env` and set `GROQ_API_KEY`, `DOMAIN=scribe.yourclinic.com`, in the file.
   To close registration, set `ALLOW_SIGNUP=false` and create accounts yourself with
   `python -m app.admin create-user doctor@clinic.com` (also `reset-password` and `list-users`).
3. `docker compose -f deploy/docker-compose.prod.yml up -d --build`. Caddy obtains the HTTPS
   certificate automatically, proxies the WebSocket and forwards client IPs. `COOKIE_SECURE` and HSTS
   are switched on.
4. Install the backup cron from `deploy/backup-cron.example`, and copy `data/backups/` off the server
   to encrypted storage.
5. Use full-disk or volume encryption on the server, because `data/medscribe.db` holds every transcript and note.

The free Render blueprint is for demos. Render clears its local SQLite files on restart, spin-down,
or redeploy. For an existing paid Render service, mount a persistent disk at `/app/data` and keep
`DATABASE_PATH=/app/data/medscribe.db`. Use a backup to restore any existing data onto a new disk.
For local development or self-hosting, the Docker Compose setup already uses a persistent data volume.

Run one app container. Live recordings are tracked in the process, and SQLite comfortably serves
hundreds of clinicians on one server. See the roadmap for scaling beyond that.

**Running cost (Groq, check current pricing):** speech-to-text was about $0.04 per audio hour, billed with a 10 s minimum per
segment, so expect about $0.10 per consultation hour. Polish and notes cost a fraction of a cent per
consultation. Per-account limits (`DAILY_RECORDING_MINUTES`, `SUMMARIES_PER_HOUR`) cap the bill.

## Configuration

All settings come from environment variables (see `.env.example`).

| Variable | Default | Notes |
|---|---|---|
| `GROQ_API_KEY` | — | Required (speech-to-text, polish and notes) |
| `STT_PROVIDER` | `groq` | `local` runs faster-whisper on this machine (`pip install -r requirements-local.txt`; needs a GPU for large models) |
| `GROQ_STT_MODEL` | `whisper-large-v3-turbo` | `whisper-large-v3` is a little slower and slightly better on Hindi |
| `STT_LANGUAGES` | `en,hi` | One code pins the language. Several means auto-detect among them |
| `TRANSCRIPT_CLEANUP` | `true` | Medical proofreading of each segment |
| `CLEANUP_MODEL` | `openai/gpt-oss-20b` | |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Note generation (JSON mode) |
| `VAD_SILENCE_MS` | `700` | Pause that ends a segment |
| `VAD_MIN_SEGMENT_S` | `3.0` | Shorter phrases wait (up to `VAD_LONG_SILENCE_MS`, 1500) for more speech |
| `VAD_AGGRESSIVENESS` | `2` | 0–3; raise it in noisy rooms |
| `ALLOW_SIGNUP` | `true` | `false` closes registration |
| `SESSION_HOURS` | `12` | Standard sign-in lifetime in hours |
| `REMEMBERED_SESSION_HOURS` | `720` | Lifetime in hours when Keep me signed in is selected |
| `COOKIE_SECURE` | `false` | `true` over HTTPS (set automatically by the production Compose file) |
| `ALLOWED_ORIGINS` | — | Extra origins allowed to call the API (e.g. a proxy on another host) |
| `MAX_SESSION_MINUTES` | `120` | A recording stops after this long |
| `DAILY_RECORDING_MINUTES` | `600` | Per account |
| `SUMMARIES_PER_HOUR` | `60` | Per account |
| `CLINIC_TIMEZONE` | `Asia/Kolkata` | Visit times on PDF reports |
| `SARVAM_API_KEY` | — | Natural Hindi + Indian-English female voice for the interview assistant (Sarvam AI) |
| `SARVAM_VOICE_HI` / `SARVAM_VOICE_EN` | `ritu_hi_medical` / `ritu_en_medical` | Sarvam Bulbul v4 voices |
| `TTS_MODEL` / `TTS_VOICE` | `canopylabs/orpheus-v1-english` / `tara` | Natural voice for the interview assistant. Accept the model's terms once in the Groq console; until then the browser voice is used |
| `DOMAIN` | — | Used by `deploy/Caddyfile` |
| `LOG_LEVEL` | `INFO` | |

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/signup` · `/api/login` · `/api/logout` | Create an account / sign in / sign out (cookie) |
| `GET` | `/api/auth` · `/api/me` | Sign-in state and sign-up policy / the current user |
| `POST` | `/api/account/password` | Change password (signs out other devices) |
| `DELETE` | `/api/account` | Delete the account and all its data |
| `GET` | `/api/audit` | The user's own activity log |
| `GET` · `PUT` | `/api/account/vocabulary` | The clinician's names and terms to spell exactly |
| `PATCH` | `/api/sessions/{id}/segments/{segment_id}` | Correct one transcript line (`remember` adds new words to the vocabulary) |
| `WS` | `/ws/transcribe` | Stream audio in; receive `session` / `segment` / `segment_update` / `error` / `done`. `?mode=interview` labels speech as the patient's; `{"type":"flush"}` → `flushed` once an answer is transcribed |
| `GET` | `/api/sessions` | List your sessions |
| `GET` | `/api/sessions/{id}` | Transcript segments (polished and raw), summary and review status |
| `PATCH` | `/api/sessions/{id}` | Set the session title |
| `POST` | `/api/sessions/{id}/summary` | Generate (or regenerate) the clinical note as an AI draft |
| `PUT` | `/api/sessions/{id}/summary` | Save the clinician's edited note and mark it reviewed |
| `GET` | `/api/sessions/{id}/export.md` | Download the note and transcript as Markdown |
| `GET` | `/api/sessions/{id}/report.pdf` | Clinic report PDF, named after the patient |
| `POST` | `/api/sessions/{id}/interview` | The interview assistant's next line (opening, follow-up or closing; `urgent` flag) |
| `GET` · `PUT` | `/api/account/profile` | Clinic letterhead for reports |
| `POST` | `/api/tts` | The assistant's natural voice (English; 503 means "use the browser voice") |
| `DELETE` | `/api/sessions/{id}` | Delete a session |
| `GET` | `/health` | Model and configuration status (public) |

Interactive docs are at `/docs` once you are signed in.

## Tests

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -q
```

The tests cover VAD segmentation, the Groq and local transcribers (prompting, language guard and
hallucination filters, against a fake client), the proofreading guard (including adversarial edits
that drop negations or change doses), accounts, per-user isolation, throttling, CSRF, quotas,
storage migrations and backups, and the full WebSocket → storage → summary → export flow.

## Design decisions

- **Why hosted Whisper large-v3?** It is far more accurate than the small models a CPU can run in
  real time, especially on accents, drug names and Hindi. On Groq it returns a segment in about 0.3 s, so a
  $5/month server is enough. `STT_PROVIDER=local` keeps audio on-premises for clinics that need it.
- **Why VAD before Whisper, and why merge short phrases?** Whisper invents text over silence, so it only
  receives speech. But one-word fragments lose context, so segments under 3 s wait for the next phrase.
- **Why a guarded LLM polish?** Proofreading is what makes dictation read like typed text, but an LLM
  can also drop or invent clinical facts. The guard compares the polished text with the raw text
  word by word, plus digits and negations, and keeps the raw text whenever the edit is more than
  cosmetic. Both versions are stored.
- **Why server-side sign-in tokens rather than JWTs?** Sign-out and password changes revoke access instantly,
  which matters when the data is patient records.

## Before you sell it

The code gives you a secure, multi-tenant base, but selling a clinical documentation product also needs:

- **Data protection law.** In India that is the DPDP Act 2023 (consent notice, purpose limitation,
  breach reporting, a grievance officer). In the US it is HIPAA, in the EU and UK it is GDPR. Write a
  privacy policy and terms of service, and get patient consent to record.
- **Processor agreements.** Audio and transcripts are sent to Groq. Check Groq's data-retention terms
  and sign a DPA (or a BAA for HIPAA) before handling real patient data, or run `STT_PROVIDER=local`
  together with a self-hosted LLM.
- **Medicine suggestions.** In India only a registered medical practitioner may prescribe. Keep the
  suggestions to OTC medicines with the disclaimer, and have a pharmacologist review `app/suggest.py`
  before launch.
- **Medical device rules.** A scribe that only drafts notes for clinician review is usually outside
  device regulation, but marketing claims such as "diagnoses" or "detects red flags" can change that.
  Get regulatory advice for each market.
- **A security review or penetration test**, and an incident-response plan.

## Roadmap

- Speaker diarization (doctor and patient labels)
- Postgres and multiple app servers, with Redis for the live-recording lock and rate limits
- Organisation accounts (clinics with admins and shared patients), SSO, and two-factor authentication
- Field-level encryption of transcripts at rest, and a configurable retention period
- EHR export (FHIR), PDF export, and note templates per specialty

## License

MIT. Bundled third-party files: three.js (`static/vendor`, MIT) and Noto Sans (`app/fonts`, SIL Open
Font License). Both licences are included next to the files and allow commercial use. The 360° model was
made with Microsoft TRELLIS (MIT). Make sure you hold the rights to the doctor photo it is based on.
