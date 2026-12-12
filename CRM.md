# DealerOS CRM v0.2

The dashboard, HTTP commands and Streamable HTTP MCP server share one command registry and database. Connect with Authorization: Bearer <DEALEROS_API_KEY>. The application fails closed without a separate random 32+ character key. Do not reuse a dealership or database password. Set it privately in Railway. The browser keeps the key only in memory. For remote MCP OAuth, set `AUTH0_ISSUER` to the tenant issuer (including its trailing slash), `AUTH0_AUDIENCE` to the exact HTTPS `/mcp` URL and `AUTH0_ALLOWED_SUBJECTS` to the space-separated, approved Auth0 user IDs. Configure `dealeros:read` and `dealeros:write` in Auth0 and grant only the required scopes to the approved OAuth client. Without any approved subjects, every OAuth token is rejected. HTTP commands continue to use the application key.

Dashboard: / ; command discovery: GET /v1/commands ; execute: POST /v1/commands/{name} with JSON arguments ; MCP: /mcp with structured tool inputs.

CRM writes include creating/editing/archiving/restoring leads, task creation/editing/completion/reopening/cancellation. Each write is audited in its own transaction. No external emails, calls, or VinSolutions updates are executed by these local task commands. Car Wars reads use the verified account. No unverified vendor mutation endpoint is invented.

Startup verifies the database schema and runs synthetic command checks in a rollback-only transaction; it also checks MCP registry and a bounded call-log sample. No test data is retained. Only sanitized verification messages are logged.

This is a single-operator pilot, not a multi-employee authorization system. Use synthetic data until the dealership approves storage, retention, hosting and access rules. Add individual authentication/authorization, backup and retention policies before wider deployment. Keep Postgres on private networking. Source files are generic and contain no customer information or credentials.
