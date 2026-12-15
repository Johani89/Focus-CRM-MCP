"""DealerOS Call Box integration. Never log upstream bodies, credentials or tokens."""
from collections import Counter, deque
from contextlib import asynccontextmanager
import asyncio
import hmac
import logging
import os
import time
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

load_dotenv()
log = logging.getLogger('dealeros')
logging.basicConfig(level=logging.INFO)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

class IntegrationError(Exception):
    def __init__(self, code: str, status: int = 502):
        self.code, self.status = code, status
        super().__init__(code)

class CallBox:
    def __init__(self, base: str, username: str, password: str, site_id: int,
                 transport: httpx.AsyncBaseTransport | None = None):
        if base.rstrip('/') != 'https://extclientapi.callbox.net':
            raise IntegrationError('invalid_base_url', 503)
        if not username or not password or site_id <= 0:
            raise IntegrationError('missing_configuration', 503)
        self.username, self.password, self.site_id = username, password, site_id
        self.client = httpx.AsyncClient(base_url=base.rstrip('/'), timeout=35,
                                        follow_redirects=False, transport=transport)
        self.token = ''
        self.expires_at = 0.0
        self.verified_token = ''
        self.lock = asyncio.Lock()
        self.budget_lock = asyncio.Lock()
        self.request_times = deque()

    async def close(self):
        await self.client.aclose()

    async def request(self, method, path, **kwargs):
        async with self.budget_lock:
            now = time.monotonic()
            while self.request_times and now - self.request_times[0] >= 3600:
                self.request_times.popleft()
            if len(self.request_times) >= 60:
                raise IntegrationError('local_rate_limit', 429)
            self.request_times.append(now)
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise IntegrationError('upstream_unreachable') from None
        if response.status_code == 429:
            raise IntegrationError('upstream_rate_limit', 429)
        return response

    @staticmethod
    def json(response):
        if not response.is_success:
            if response.status_code in (401, 403):
                raise IntegrationError('upstream_access_denied', 503)
            raise IntegrationError('upstream_request_failed')
        try:
            return response.json()
        except ValueError:
            raise IntegrationError('invalid_upstream_response') from None

    async def authenticate(self, rejected_token: str | None = None):
        async with self.lock:
            if (self.token and time.monotonic() < self.expires_at and
                    (rejected_token is None or self.token != rejected_token)):
                return self.token
            response = await self.request('POST', '/user/login', json={
                'username': self.username, 'password': self.password})
            payload = self.json(response)
            try:
                token = payload['token']['access_token']
                expires = float(payload['token']['expires_in'])
                kind = payload['token']['token_type']
                if not isinstance(token, str) or not token or kind.lower() != 'bearer' or not 0 < expires <= 7*86400:
                    raise ValueError()
            except (KeyError, TypeError, AttributeError, ValueError):
                raise IntegrationError('invalid_login_response') from None
            self.token, self.expires_at = token, time.monotonic() + max(0, expires - min(300, expires/4))
            self.verified_token = ''
            return token

    async def get(self, path: str, params=None, empty_call_log=False):
        token = await self.authenticate()
        response = await self.request('GET', path, params=params, headers={'Authorization': f'Bearer {token}'})
        if response.status_code == 401:
            token = await self.authenticate(rejected_token=token)
            if path != '/myUser':
                await self.verify()
                token = await self.authenticate()
            response = await self.request('GET', path, params=params, headers={'Authorization': f'Bearer {token}'})
        if empty_call_log and response.status_code == 404:
            # Documented no-data response, only for the authorized call-log route.
            return {"callData": []}
        return self.json(response)

    async def verify(self):
        payload = await self.get('/myUser')
        try:
            ids = {int(x) for x in payload['siteIds']}
            active = payload.get('IsActive', payload.get('isActive'))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise IntegrationError('invalid_account_response') from None
        if self.site_id not in ids or active is not True:
            raise IntegrationError('configured_site_not_authorized', 403)
        self.verified_token = self.token
        return {'connected': True, 'site_id': self.site_id}

    async def calls(self, days: int, limit: int, offset: int = 0):
        if not 1 <= days <= 44 or not 1 <= limit <= 1000 or offset < 0:
            raise IntegrationError('invalid_call_query', 400)
        await self.authenticate()
        if self.verified_token != self.token:
            await self.verify()
        payload = await self.get(f'/call-log/siteId/{self.site_id}', {
            'daysBack': days, 'limit': limit, 'offset': offset}, empty_call_log=True)
        rows = extract_records(payload)
        # Fail closed if the vendor returns records belonging to a different site.
        for row in rows:
            try:
                if row.get("site_id") is not None and int(row["site_id"]) != self.site_id:
                    raise IntegrationError("unexpected_call_site", 403)
            except (TypeError, ValueError):
                raise IntegrationError("invalid_call_site") from None
        return rows

def extract_records(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        if "callData" in payload:
            rows = payload["callData"]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise IntegrationError("unrecognized_call_response")
            return rows
        rows = next((payload[k] for k in ('data', 'calls', 'callLog', 'callLogs', 'call-log', 'records', 'results', 'items')
                     if isinstance(payload.get(k), list)), None)
        if rows is None and isinstance(payload.get('data'), dict):
            return extract_records(payload['data'])
    else:
        rows = None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise IntegrationError('unrecognized_call_response')
    return rows

def summarize(rows: list[dict]) -> dict:
    directions = Counter()
    for row in rows:
        value = str(row.get('callDirection', row.get('direction', ''))).strip().lower()
        directions[value if value in {'inbound', 'outbound', 'incoming', 'outgoing'} else 'unknown'] += 1
    return {'records_returned': len(rows), 'directions': dict(directions)}

def make_app(client: CallBox | None = None, api_key: str | None = None,
             startup_check: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.client = client
        if app.state.client is None:
            try:
                app.state.client = CallBox(os.environ.get('CALLBOX_BASE_URL', ''),
                    os.environ.get('CALLBOX_USERNAME', ''), os.environ.get('CALLBOX_PASSWORD', ''),
                    int(os.environ.get('CALLBOX_SITE_ID', '0')))
            except (ValueError, IntegrationError):
                log.warning('Call Box configuration invalid or incomplete')
        if startup_check and app.state.client is not None:
            try:
                await app.state.client.verify()
                log.info('Call Box account and configured site verified')
            except IntegrationError as exc:
                log.warning('Call Box startup check: %s', exc.code)
        try:
            yield
        finally:
            if app.state.client is not None:
                await app.state.client.close()

    app = FastAPI(title='DealerOS', version='0.1.0', lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    async def require_key(authorization: str | None = Header(default=None)):
        expected = api_key if api_key is not None else os.environ.get('DEALEROS_API_KEY', '')
        if len(expected) < 32:
            raise HTTPException(503, 'Application access key not configured')
        if not hmac.compare_digest((authorization or '').encode(), ('Bearer ' + expected).encode()):
            raise HTTPException(401, 'Unauthorized')

    def get_client() -> CallBox:
        if app.state.client is None:
            raise HTTPException(503, 'Call Box configuration missing')
        return app.state.client

    @app.exception_handler(IntegrationError)
    async def handle_error(request, exc):
        return JSONResponse(status_code=exc.status, content={'error': exc.code})

    @app.get('/health')
    async def health():
        return {'status': 'ok'}

    @app.get('/v1/connection', dependencies=[Depends(require_key)])
    async def connection(cb: CallBox = Depends(get_client)):
        return await cb.verify()

    @app.get('/v1/calls/summary', dependencies=[Depends(require_key)])
    async def call_summary(days: int = Query(1, ge=1, le=44),
                           limit: int = Query(100, ge=1, le=1000),
                           offset: int = Query(0, ge=0), cb: CallBox = Depends(get_client)):
        rows = await cb.calls(days, limit, offset)
        return {**summarize(rows), 'days_back': days, 'limit': limit, 'offset': offset,
                'page_full': len(rows) >= limit}

    return app

app = make_app()
