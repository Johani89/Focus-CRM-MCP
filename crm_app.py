"""DealerOS web application, shared commands and MCP transport."""
import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
import hmac
import logging
import os
from typing import Any
import asyncpg
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import ValidationError
from main import make_app, IntegrationError, summarize
from mcp_oauth import METADATA_PATH, oauth_config, scope_for
from crm import COMMANDS, SCHEMA, CommandError, startup_test, db_command, Empty, LeadList, LeadId, LeadCreate, LeadUpdate, TaskList, TaskId, TaskCreate, TaskUpdate, TaskSetStatus, AuditQuery, CallQuery

from coaching import Coach, COMMANDS as COACHING_COMMANDS, SCHEMA as COACHING_SCHEMA, startup_test as coaching_startup_test, audio_type
COMMANDS.update(COACHING_COMMANDS)
log=logging.getLogger("dealeros")
app=make_app()
old_lifespan=app.router.lifespan_context
hosts=["localhost:*","127.0.0.1:*","localhost","127.0.0.1","testserver"]
origins=["http://localhost:*","http://127.0.0.1:*"]
for name in ("RAILWAY_PUBLIC_DOMAIN","RAILWAY_PRIVATE_DOMAIN"):
    host=os.getenv(name)
    if host:
        hosts.extend([host,host+":*"])
        origins.extend(["https://"+host,"http://"+host])
# Strict bearer gate below applies to every MCP request; browser origins are not trusted by default.
mcp=FastMCP("DealerOS",stateless_http=True,json_response=True,host="0.0.0.0",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,allowed_origins=origins))
pool=None

async def execute(name: str, args: dict):
    if name not in COMMANDS: raise CommandError("unknown_command",404)
    cls,write,_=COMMANDS[name]
    try: model=cls.model_validate(args)
    except ValidationError: raise CommandError("invalid_command_arguments",422) from None
    if name in COACHING_COMMANDS:
        coach=getattr(app.state,"coach",None)
        if coach is None: raise CommandError("coaching_unavailable",503)
        return await coach.execute(name,model)
    if name in ("check_callbox","call_summary"):
        cb=app.state.client
        if cb is None: raise CommandError("callbox_not_configured",503)
        if name=="check_callbox": return await cb.verify()
        rows=await cb.calls(model.days,model.limit,model.offset)
        return {**summarize(rows),"days_back":model.days,"offset":model.offset,"limit":model.limit,"page_full":len(rows)>=model.limit}
    if pool is None: raise CommandError("database_unavailable",503)
    try:
        async with pool.acquire(timeout=10) as conn:
            async with conn.transaction():
                return await db_command(conn,name,model)
    except CommandError: raise
    except (asyncpg.PostgresError,TimeoutError,OSError):
        log.warning("CRM command database failure: %s",name)
        raise CommandError("database_operation_failed",503) from None

# Every MCP function calls exactly the same dispatcher used by the dashboard.
def register(name, model, write, description):
    scope = scope_for(write)

    async def tool(input: model, ctx: Context):
        request = ctx.request_context.request
        if not getattr(request.state, "dealeros_api_key", False):
            oauth = oauth_config()
            scopes = getattr(request.state, "dealeros_scopes", None)
            if oauth is None or scopes is None or scope not in scopes:
                challenge = {}
                if oauth is not None:
                    value = f'{oauth.challenge}, scope="{scope}"'
                    if scopes is not None:
                        value += ', error="insufficient_scope"'
                    challenge["mcp/www_authenticate"] = [value]
                return CallToolResult(
                    isError=True,
                    content=[TextContent(type="text", text="DealerOS authorization required.")],
                    _meta=challenge,
                )
        try:
            return await execute(name,input.model_dump(exclude_unset=True,mode="json"))
        except (CommandError,IntegrationError) as exc:
            raise ValueError(exc.code) from None
    tool.__name__=name
    oauth = oauth_config()
    metadata = {"securitySchemes": [{"type": "oauth2", "scopes": [scope]}]} if oauth else None
    mcp.add_tool(tool,name=name,description=description,meta=metadata,
        annotations=ToolAnnotations(readOnlyHint=not write,destructiveHint=False,
            idempotentHint=not write,openWorldHint=name in ("check_callbox","call_summary","coaching_sync","coaching_audio_probe","coaching_transcribe")))

for name,(model,write,description) in COMMANDS.items():
    register(name,model,write,description)
mcp_http=mcp.streamable_http_app()

@asynccontextmanager
async def lifespan(host_app):
    global pool
    async with old_lifespan(host_app):
        dsn=os.getenv("DATABASE_URL","")
        if not dsn: raise RuntimeError("DATABASE_URL missing")
        pool=await asyncpg.create_pool(dsn,min_size=1,max_size=5,timeout=15,command_timeout=15)
        try:
            async with pool.acquire() as conn:
                await conn.execute(SCHEMA)
                await conn.execute(COACHING_SCHEMA)
            await startup_test(pool)
            await coaching_startup_test(pool)
            log.info("Coaching schema and rollback-only startup checks passed")
            app.state.coach=Coach(pool,app.state.client)
            log.info("DealerOS database schema and 13 rollback-only CRM command checks passed")
            listed=await mcp.list_tools()
            if {t.name for t in listed} != set(COMMANDS): raise RuntimeError("MCP tool registry mismatch")
            log.info("DealerOS MCP registry verified: %d tools",len(listed))
            if app.state.client is not None:
                try:
                    rows=await app.state.client.calls(7,25)
                    log.info("DealerOS Call Box call-log sample verified: records=%d recording_references=%d transcripts=%d attributed=%d",
                        len(rows), sum(bool(r.get("audiofile") or r.get("audiofileembed")) for r in rows),
                        sum(isinstance(r.get("transcription"),list) and any(isinstance(t,dict) and bool(t.get("text")) for t in r["transcription"]) for r in rows),
                        sum(bool(r.get("phonecode_id") or r.get("phonecode_name")) for r in rows))
                except IntegrationError as exc:
                    log.warning("DealerOS call-log sample check: %s",exc.code)
            key=os.getenv("DEALEROS_API_KEY","")
            log.info("DealerOS application key %s","configured" if len(key)>=32 else "missing")
            async with mcp.session_manager.run():
                worker=asyncio.create_task(app.state.coach.run()) if app.state.client is not None else None
                try:
                    yield
                finally:
                    if worker:
                        worker.cancel()
                        with suppress(asyncio.CancelledError): await worker
                    app.state.coach=None
        finally:
            await pool.close()
            pool=None
app.router.lifespan_context=lifespan

@app.middleware("http")
async def auth_and_headers(request: Request, call_next):
    path=request.url.path
    is_mcp = path == "/mcp" or path.startswith("/mcp/")
    if path.startswith("/v1/") or is_mcp:
        key = os.getenv("DEALEROS_API_KEY", "")
        authorization = request.headers.get("authorization", "")
        has_key = len(key) >= 32 and hmac.compare_digest(
            authorization.encode(), ("Bearer " + key).encode()
        )
        if has_key:
            request.state.dealeros_api_key = True
        else:
            oauth = oauth_config() if is_mcp else None
            if oauth is None and len(key) < 32:
                return JSONResponse({"error": "application_key_not_configured"}, status_code=503,
                                    headers={"Cache-Control": "no-store"})
            scopes = None
            if oauth is not None:
                scheme, _, token = authorization.partition(" ")
                scopes = await oauth.authenticate(token) if scheme.lower() == "bearer" and token else None
                request.state.dealeros_scopes = scopes
            # Allow unauthenticated discovery only through the standard JSON transport.
            # Other unauthenticated requests receive the OAuth challenge before parsing.
            content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            discovery_transport = request.method == "POST" and content_type == "application/json" and not authorization
            if oauth is None or (scopes is None and not discovery_transport):
                challenge = oauth.challenge if oauth else "Bearer"
                if oauth is not None and authorization:
                    challenge += ', error="invalid_token"'
                return JSONResponse({"error": "unauthorized"}, status_code=401,
                                    headers={"WWW-Authenticate": challenge, "Cache-Control": "no-store"})
    response=await call_next(request)
    response.headers["Cache-Control"]="no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="no-referrer"
    return response

@app.get(METADATA_PATH)
@app.get(METADATA_PATH + "/mcp")
async def oauth_resource_metadata():
    oauth = oauth_config()
    if oauth is None:
        raise HTTPException(status_code=404)
    return oauth.metadata


@app.exception_handler(CommandError)
async def command_error(request,exc):
    return JSONResponse({"error":exc.code},status_code=exc.status)

@app.get("/v1/commands")
async def command_list():
    return {"commands":[{"name":n,"write":w,"description":d,"schema":m.model_json_schema()} for n,(m,w,d) in COMMANDS.items()]}

@app.post("/v1/commands/{name}")
async def command(name: str,args: dict[str,Any]):
    return await execute(name,args)

@app.get("/v1/coaching/audio/{call_id}")
async def coaching_audio(call_id: str):
    coach=getattr(app.state,"coach",None)
    if coach is None: raise CommandError("coaching_unavailable",503)
    raw=await coach.audio(call_id)
    return Response(raw,media_type=audio_type(raw) or "application/octet-stream",headers={"Cache-Control":"no-store"})

@app.get("/")
async def dashboard():
    return FileResponse(Path(__file__).with_name("dashboard.html"),media_type="text/html",
        headers={"Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; media-src blob:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"})

app.mount("/",mcp_http)
