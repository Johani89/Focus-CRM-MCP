import asyncio
import pytest
import coaching
from coaching import Coach
from crm import CommandError

class Pool:
    def __init__(self): self.sql=[]
    async def fetchrow(self,sql,*a): return {"call_id":"1","transcript":"[]"}
    async def fetchval(self,sql,*a): self.sql.append((sql,a)); return a[1][0]
    async def execute(self,sql,*a): self.sql.append((sql,a))

def coach(url):
    c=Coach(Pool(),None); c.refs={"1":url}; return c

def test_unapproved_host_spends_no_attempt(monkeypatch):
    monkeypatch.delenv("COACHING_AUDIO_HOSTS",raising=False)
    c=coach("https://recordings.example.com/a.mp3")
    with pytest.raises(CommandError): asyncio.run(c.transcribe("1"))
    assert not any("attempts" in sql for sql,_ in c.pool.sql)

def test_worker_skips_blocked_hosts_and_reports_them_once(monkeypatch,caplog):
    monkeypatch.delenv("COACHING_AUDIO_HOSTS",raising=False)
    c=coach("https://recordings.example.com/a.mp3")
    assert asyncio.run(c.next_recording()) is None
    assert asyncio.run(c.next_recording()) is None
    assert c.blocked_hosts==["recordings.example.com"]
    assert sum("waiting for approval" in r.message for r in caplog.records)==1

def test_approved_host_is_picked_up_again(monkeypatch):
    monkeypatch.setenv("COACHING_AUDIO_HOSTS","recordings.example.com")
    c=coach("https://recordings.example.com/a.mp3")
    assert asyncio.run(c.next_recording())=="1"
    assert "audio_status='audio_host_not_approved'" in c.pool.sql[0][0]
