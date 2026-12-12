# DealerOS v0.1.0

Generic FastAPI integration for an authorized Call Box account. This branch is an independent deployment source and contains no customer data or credentials.

Configure CALLBOX_BASE_URL, CALLBOX_USERNAME, CALLBOX_PASSWORD, CALLBOX_SITE_ID and an independent random DEALEROS_API_KEY (at least 32 characters) as service environment variables. Use sealed secret variables and authorized private infrastructure. Never commit .env. The service authenticates, verifies site membership and automatically renews the in-memory token. It logs only sanitized startup verification results.

Endpoints: /health (process health only), /v1/connection, /v1/calls/summary?days=1&limit=100&offset=0. Both v1 endpoints require Authorization: Bearer <application key>. Summary counts one page and returns only allowlisted direction counts. Unknown vendor response formats fail explicitly. No persistent records, recordings or transcripts are stored or exposed.

Run one replica until a distributed rate limiter is added. The included Dockerfile runs the application on PORT (default 8080). This is an initial integration, not a full CRM or production data-governance solution. Use only within an approved vendor and organizational data-processing scope. Do not publish a public service domain without an authorized access-control plan.

Local tests: pip install -r requirements-dev.txt; python -m pytest -q.
