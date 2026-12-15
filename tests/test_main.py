import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
from main import CallBox, IntegrationError, extract_records, make_app, summarize

KEY = 'test-only-key-not-for-production-123456789'
SITE = 12345

def fake(site=SITE, reject_first=False, active=True, calls=None):
    counts = {'login': 0, 'user': 0, 'calls': 0}
    def handle(req):
        if req.url.path == '/user/login':
            counts['login'] += 1
            return httpx.Response(200, json={'token': {'access_token': 'token'+str(counts['login']), 'expires_in': 86400, 'token_type': 'Bearer'}})
        assert req.headers['Authorization'].startswith('Bearer token')
        if req.url.path == '/myUser':
            counts['user'] += 1
            return httpx.Response(200, json={'IsActive': active, 'siteIds': [site]})
        if req.url.path == f'/call-log/siteId/{SITE}':
            counts['calls'] += 1
            if reject_first and counts['calls'] == 1:
                return httpx.Response(401, json={'Message': 'Unauthorized'})
            assert req.url.params['daysBack'] == '1'
            return httpx.Response(200, json={'callData': calls if calls is not None else [{'callid':1,'site_id':SITE,'callDirection': 'Inbound', 'customer_number': 'PRIVATE'}, {'callid':2,'site_id':SITE,'callDirection': 'Outbound', 'transcription': [{'speaker':'Customer','text':'PRIVATE'}]}]})
        return httpx.Response(404)
    return CallBox('https://extclientapi.callbox.net','test','not-real',SITE,httpx.MockTransport(handle)), counts

def test_health_and_auth():
    cb, counts = fake()
    with TestClient(make_app(cb, KEY)) as client:
        assert client.get('/health').json() == {'status': 'ok'}
        assert client.get('/v1/connection').status_code == 401
        assert client.get('/v1/connection', headers={'Authorization': 'Bearer '+KEY}).json() == {'connected': True, 'site_id':SITE}
        assert counts['login'] == 1

def test_summary_no_personal_data():
    cb, counts = fake()
    with TestClient(make_app(cb, KEY)) as client:
        r = client.get('/v1/calls/summary', headers={'Authorization': 'Bearer '+KEY})
        assert r.status_code == 200 and r.json()['records_returned'] == 2
        assert r.json()['directions'] == {'inbound': 1, 'outbound': 1}
        assert 'PRIVATE' not in r.text
        assert counts['login'] == 1

def test_refresh_on_401():
    cb, counts = fake(reject_first=True)
    with TestClient(make_app(cb, KEY)) as client:
        r = client.get('/v1/calls/summary', headers={'Authorization': 'Bearer '+KEY})
        assert r.status_code == 200
        assert counts['login'] == 2 and counts['calls'] == 2

def test_wrong_site_denied():
    cb, counts = fake(site=99999)
    with TestClient(make_app(cb, KEY)) as client:
        assert client.get('/v1/calls/summary', headers={'Authorization': 'Bearer '+KEY}).status_code == 403
        assert counts['calls'] == 0

def test_inactive_denied():
    cb, counts = fake(active=False)
    with TestClient(make_app(cb, KEY)) as client:
        assert client.get('/v1/connection', headers={'Authorization': 'Bearer '+KEY}).status_code == 403

def test_key_not_configured():
    cb, _ = fake()
    with TestClient(make_app(cb, '')) as client:
        assert client.get('/v1/connection').status_code == 503

def test_invalid_limit():
    cb, counts = fake()
    with TestClient(make_app(cb, KEY)) as client:
        assert client.get('/v1/calls/summary?limit=1001', headers={'Authorization': 'Bearer '+KEY}).status_code == 422
        assert counts['calls'] == 0

def test_unexpected_payload_fails_closed():
    with pytest.raises(IntegrationError):
        extract_records({'error': 'unexpected'})

def test_direction_allowlist():
    assert summarize([{'direction': 'customer secret'}]) == {'records_returned':1, 'directions':{'unknown':1}}

def test_reject_other_origin():
    with pytest.raises(IntegrationError):
        CallBox('https://example.com','test','not-real',SITE)

def test_expired_token_renewed():
    async def run():
        cb, counts = fake()
        try:
            assert await cb.authenticate() == 'token1'
            cb.expires_at = 0
            assert await cb.authenticate() == 'token2'
            assert counts['login'] == 2
        finally:
            await cb.close()
    asyncio.run(run())


def test_documented_call_data_envelope():
    assert extract_records({"payload":{"siteId":SITE},"callDataRecordCount":1,"callData":[{"callid":1}]}) == [{"callid":1}]
    assert extract_records({"callDataRecordCount":0,"callData":[]}) == []
    with pytest.raises(IntegrationError):
        extract_records({"callData":None,"data":[]})

def test_wrong_call_site_denied():
    cb,_ = fake(calls=[{"callid":1,"site_id":SITE+1}])
    with TestClient(make_app(cb,KEY)) as client:
        assert client.get("/v1/calls/summary",headers={"Authorization":"Bearer "+KEY}).status_code == 403
