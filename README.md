# DealerOS v0.1.0

Generic FastAPI integration for an authorized Call Box account. This branch is an independent deployment source and contains no customer data or credentials.

Configure CALLBOX_BASE_URL, CALLBOX_USERNAME, CALLBOX_PASSWORD, CALLBOX_SITE_ID and an independent random DEALEROS_API_KEY (at least 32 characters) as service environment variables. Use sealed secret variables and authorized private infrastructure. Never commit .env. The service authenticates, verifies site membership and automatically renews the in-memory token. It logs only sanitized startup verification results.

Endpoints: /health (process health only), /v1/connection, /v1/calls/summary?days=1&limit=100&offset=0. Both v1 endpoints require Authorization: Bearer <application key>. Summary counts one page and returns only allowlisted direction counts. Unknown vendor response formats fail explicitly. No persistent records, recordings or transcripts are stored or exposed.

Run one replica until a distributed rate limiter is added. The included Dockerfile runs the application on PORT (default 8080). This is an initial integration, not a full CRM or production data-governance solution. Use only within an approved vendor and organizational data-processing scope. Do not publish a public service domain without an authorized access-control plan.

Local tests: pip install -r requirements-dev.txt; python -m pytest -q.


## Coaching
The authenticated Coaching page and MCP commands support call ingestion, transcript paging, audio playback/probe, local CPU Whisper transcription, human-verified speaker labels/representative assignment, evidence-linked coaching drafts, review and historical reporting. No OpenAI API key is required: ChatGPT can analyze transcripts via MCP and submit drafts with coaching_save_scorecard. The local model is speech-to-text only; it does not diarize or autonomously evaluate representatives. Vendor phonecodes are not guaranteed to identify an individual, and userActions listeners are never treated as call participants.

The worker imports up to three recent pages every 15 minutes, attempts at most one local transcription per cycle, and saves daily and rolling-seven-day report snapshots. Use coaching_sync with pagination for historical backfill. Audio is downloaded from authorized vendor references only, not persisted as a signed URL. Set COACHING_AUDIO_HOSTS to exact verified HTTPS audio hostnames if the vendor uses another provider; never use an unrestricted wildcard. COACHING_LOCAL_TRANSCRIPTION=false disables local transcription. COACHING_WHISPER_MODEL defaults to tiny (multilingual); model weights download on first use. The initial model download and compute require network access and sufficient CPU/RAM. Audio is capped at 25 MB. Calls are stored in the dealership's existing PostgreSQL; no separate external AI service is invoked by the server. Existing API key and OAuth scopes continue to gate access. Reports count imported calls, not complete vendor totals. Review scores are coaching aids, not automated employment decisions.
