# Focus-CRM-MCP

Standalone MCP-style service for an authorized Reynolds FOCUS CRM integration.

## Capabilities
- Daily Work Plan listing and completion
- Complete tasks with `do_not_send=true` by default
- Customer records and notes
- SMS and email actions
- One-day follow-up scheduling by default
- Appointment creation
- Call outcome logging
- Automatic one-time reauthentication on 401/403

## Railway
Deploy from this repository. The Dockerfile starts FastAPI on Railway's `$PORT`; `/health` is the health check.

Set the FOCUS variables shown in `.env.example` in Railway. Do not commit credentials.

## Important integration note
The endpoint paths in `.env.example` are configurable adapter paths, not a claim that Reynolds exposes those exact public routes. Set `FOCUS_BASE_URL`, login method/fields, and endpoint paths to the authorized interface actually provided by Reynolds/RCI or observed in your authorized FOCUS environment. Do not bypass authentication or security controls.

## Access
Set `FOCUS_MCP_TOKEN` to 32 or more random characters. Every route except `/health` requires `Authorization: Bearer <token>`; without the variable the connector answers 503 and performs nothing.

## Endpoints
- `POST /mcp` (MCP streamable HTTP, tool names such as `focus_sms_send`)
- `POST /call_tool/` (plain JSON, tool names such as `focus.sms.send`)
- `GET /health` (public)

A write that FOCUS answers with a web page instead of data is returned with `confirmed: false`: check FOCUS before relying on it.

Tests: `python -m pytest -q`
