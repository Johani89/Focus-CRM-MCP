import asyncio, json
import httpx, pytest
from fastapi.testclient import TestClient
from app import tools
from app.client import FocusClient, FocusAuthenticationError, FocusRequestError
from app.config import Settings, get_settings
from app.server import app, mcp

TOKEN = 'x' * 40
LOGIN = '<form><input type="password"></form>'


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('FOCUS_MCP_TOKEN', TOKEN); get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def focus(handler):
    """Real client, fake FOCUS website that only accepts calls carrying the login cookie."""
    c = FocusClient(Settings(_env_file=None, focus_base_url='https://crm.test', focus_username='u', focus_password='p',
                             focus_session_cookie='sid'))
    for http in (c.http, c.auth_http): http._transport, http._mounts = httpx.MockTransport(handler), {}
    return c


def crm(request):
    if request.url.path == '/Account/LogOn': return httpx.Response(200, headers={'set-cookie': 'sid=1; Path=/'}, json={})
    if 'sid=1' not in request.headers.get('cookie', ''): return httpx.Response(200, html=LOGIN)
    return httpx.Response(200, json={'path': request.url.raw_path.decode(), 'method': request.method, 'body': json.loads(request.content or b'null')})


def test_login_session_reaches_crm_calls():
    assert asyncio.run(focus(crm).get_customer('5'))['path'] == '/customers/5'


def test_every_tool_reaches_focus(monkeypatch):
    c = focus(crm); monkeypatch.setattr(tools, '_client', c)
    args = dict(task_id='1', customer_id='5', note='n', message='m', subject='s', body='b', outcome='Left voicemail', start='2026-12-28T10:00')
    need = {'focus.health': (), 'focus.workplan.list': (), 'focus.workplan.complete': ('task_id',), 'focus.customer.get': ('customer_id',),
            'focus.customer.notes': ('customer_id',), 'focus.note.add': ('customer_id', 'note'), 'focus.sms.send': ('customer_id', 'message'),
            'focus.email.send': ('customer_id', 'subject', 'body'), 'focus.followup.set': ('customer_id',),
            'focus.appointment.create': ('customer_id', 'start'), 'focus.call.log': ('customer_id', 'outcome')}
    assert set(need) == {t['name'] for t in tools.TOOLS}
    async def run():
        return {n: await tools.dispatch(n, {k: args[k] for k in keys}) for n, keys in need.items()}
    out = asyncio.run(run())
    assert out['focus.sms.send']['method'] == 'POST' and out['focus.sms.send']['body'] == {'message': 'm'}
    assert out['focus.workplan.complete']['body'] == {'do_not_send': True}


def test_rejected_login_is_not_reported_as_success():
    with pytest.raises(FocusAuthenticationError):
        asyncio.run(focus(lambda r: httpx.Response(200, headers={'set-cookie': 'sid=1'}, html=LOGIN)).send_sms('5', 'hi'))


def test_expired_session_never_claims_a_text_was_sent():
    def h(r): return httpx.Response(200, headers={'set-cookie': 'sid=1; Path=/'}, json={}) if 'LogOn' in r.url.path else httpx.Response(200, html=LOGIN)
    with pytest.raises(FocusRequestError): asyncio.run(focus(h).send_sms('5', 'hi'))


def test_web_page_answer_to_a_write_is_unconfirmed():
    def h(r): return httpx.Response(200, headers={'set-cookie': 'sid=1; Path=/'}, json={}) if 'LogOn' in r.url.path else httpx.Response(200, html='<p>Dashboard</p>')
    assert asyncio.run(focus(h).send_sms('5', 'hi'))['confirmed'] is False


def test_ids_cannot_change_the_route():
    assert asyncio.run(focus(crm).get_customer('../admin?x=1'))['path'] == '/customers/..%2Fadmin%3Fx%3D1'


def test_no_token_configured_blocks_everything(monkeypatch):
    monkeypatch.delenv('FOCUS_MCP_TOKEN', raising=False); get_settings.cache_clear()
    c = TestClient(app)
    assert c.post('/call_tool/', json={'name': 'focus.health'}).status_code == 503
    assert c.get('/health').status_code == 200


def test_access_and_mcp(env):
    head = {'Authorization': 'Bearer ' + TOKEN}
    with TestClient(app) as c:
        assert c.post('/call_tool/', json={'name': 'focus.health'}).status_code == 401
        assert c.post('/mcp', json={}).status_code == 401
        assert c.post('/call_tool/', json={'name': 'focus.health'}, headers=head).status_code == 200
        assert c.post('/call_tool/', json={'name': 'nope'}, headers=head).status_code == 404
        assert c.post('/call_tool/', json={'name': 'focus.sms.send'}, headers=head).status_code == 400
        rpc = lambda method, params: c.post('/mcp', headers={**head, 'Accept': 'application/json, text/event-stream'},
                                            json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).json()['result']
        listed = {t['name']: t for t in rpc('tools/list', {})['tools']}
        assert len(listed) == 11 and listed['focus_sms_send']['inputSchema']['required'] == ['customer_id', 'message']
        assert not listed['focus_sms_send']['annotations']['readOnlyHint']
        result = rpc('tools/call', {'name': 'focus_health', 'arguments': {}})
        assert not result.get('isError') and 'configured' in result['content'][0]['text']
