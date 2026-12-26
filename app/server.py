"""Authenticated MCP server for the FOCUS connector."""
import hmac
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import tools
from .client import FocusError
from .config import get_settings

PUBLIC = {'/health'}
mcp = FastMCP('FOCUS CRM', host='0.0.0.0', stateless_http=True, json_response=True)


def tool(name, write=False):
    """Expose a dispatch() command as a typed MCP tool (dots are not valid in client tool names)."""
    def register(fn):
        async def failure_safe(**kwargs):
            return await tools.dispatch(name, {k: v for k, v in kwargs.items() if v is not None})
        failure_safe.__signature__ = __import__('inspect').signature(fn)
        failure_safe.__annotations__ = fn.__annotations__
        failure_safe.__name__ = fn.__name__
        mcp.add_tool(failure_safe, name=name.replace('.', '_'), description=fn.__doc__,
                     annotations=ToolAnnotations(readOnlyHint=not write, destructiveHint=False, openWorldHint=True))
        return fn
    return register


@tool('focus.health')
async def health_tool() -> dict: """Check FOCUS connector configuration."""
@tool('focus.workplan.list')
async def workplan_list(date: str | None = None, page: int | None = None) -> dict: """List Daily Work Plan tasks."""
@tool('focus.workplan.complete', write=True)
async def workplan_complete(task_id: str, do_not_send: bool = True) -> dict: """Complete a Work Plan task. Sends nothing to the customer unless do_not_send is false."""
@tool('focus.customer.get')
async def customer_get(customer_id: str) -> dict: """Read a customer record."""
@tool('focus.customer.notes')
async def customer_notes(customer_id: str) -> dict: """Read customer notes."""
@tool('focus.note.add', write=True)
async def note_add(customer_id: str, note: str) -> dict: """Add a customer note."""
@tool('focus.sms.send', write=True)
async def sms_send(customer_id: str, message: str) -> dict: """Send an SMS to a customer through FOCUS."""
@tool('focus.email.send', write=True)
async def email_send(customer_id: str, subject: str, body: str) -> dict: """Send an email to a customer through FOCUS."""
@tool('focus.followup.set', write=True)
async def followup_set(customer_id: str, days: int = 1, note: str | None = None) -> dict: """Set a customer follow-up; defaults to one day."""
@tool('focus.appointment.create', write=True)
async def appointment_create(customer_id: str, start: str, note: str | None = None) -> dict: """Create a customer appointment. start is an ISO 8601 date and time."""
@tool('focus.call.log', write=True)
async def call_log(customer_id: str, outcome: str, note: str = '') -> dict: """Log a customer call outcome."""


mcp_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():
        yield
    await tools.close()


s = get_settings()
app = FastAPI(title=s.app_name, version=s.app_version, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def require_token(request: Request, call_next):
    """Every route that can touch customer records needs FOCUS_MCP_TOKEN."""
    if request.url.path not in PUBLIC:
        token = get_settings().focus_mcp_token
        if len(token) < 32:
            return JSONResponse({'error': 'Set FOCUS_MCP_TOKEN (32 or more random characters) to enable this connector.'}, status_code=503)
        if not hmac.compare_digest(request.headers.get('authorization', '').encode(), ('Bearer ' + token).encode()):
            return JSONResponse({'error': 'unauthorized'}, status_code=401, headers={'WWW-Authenticate': 'Bearer'})
    return await call_next(request)


@app.get('/health')
async def health():
    s = get_settings()
    return {'status': 'ok', 'service': s.app_name, 'version': s.app_version, 'focus_configured': s.configured,
            'access_token_configured': len(s.focus_mcp_token) >= 32, 'tools': len(tools.TOOLS)}


@app.get('/')
async def root():
    return {'service': s.app_name, 'version': s.app_version, 'mcp': '/mcp', 'tools': [t['name'] for t in tools.TOOLS]}


@app.post('/call_tool/')
async def call_tool(request: Request):
    """Plain JSON calls, kept for existing scripts."""
    try:
        body = await request.json()
        if not isinstance(body, dict): raise ValueError('Expected a JSON object')
        name = body.get('name') or body.get('tool')
        if not name: raise ValueError('Missing tool name')
        result = await tools.dispatch(name, body.get('arguments') or body.get('args') or {})
        return {'content': [{'type': 'text', 'text': json.dumps(result, default=str)}]}
    except tools.UnknownTool as e: return JSONResponse({'error': f'Unknown tool: {e}'}, status_code=404)
    except ValueError as e: return JSONResponse({'error': str(e)}, status_code=400)
    except FocusError as e: return JSONResponse({'error': str(e)}, status_code=502)


app.mount('/', mcp_app)
