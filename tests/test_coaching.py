import pytest
from coaching import normalize, vendor_transcript, validate_audio_url, audio_type, overall_score, Dimension, RUBRIC
from crm import CommandError

def test_documented_coaching_fields():
    record=normalize({"callid":11,"call_datetime":"2026-12-15 09:00:00","callDirection":"Inbound","phonecode_id":7,
       "phonecode_name":"Synthetic Rep","audiofile":"https://audio.callbox.net/a.mp3","customer_number":"PRIVATE",
       "userActions":[{"agent_name":"Manager Who Listened"}],"transcription":[{"speaker":"Agent","text":"Hello"}]})
    assert record["direction"]=="inbound"
    assert record["rep_id"]=="7" and record["rep_name"]=="Synthetic Rep"
    assert record["recording"] and record["transcript_source"]=="vendor"
    assert "customer_number" not in record and "audiofile" not in record
    assert record["transcript"][0]["speaker"]=="Agent"
def test_no_false_rep_attribution():
    r=normalize({"callid":1,"phonecode_id":0,"phonecode_name":"Unknown","userActions":[{"agent_name":"Viewer"}]})
    assert r["attribution"]=="unassigned" and r["rep_name"] is None
def test_invalid_call_id():
    assert normalize({"callid":"not-a-call"}) is None
def test_audio_host_gate(monkeypatch):
    monkeypatch.delenv("COACHING_AUDIO_HOSTS",raising=False)
    assert validate_audio_url("https://audio.callbox.net/a.mp3")=="audio.callbox.net"
    for u in ("http://audio.callbox.net/a.mp3","https://callbox.net.evil.com/a","https://169.254.169.254/a","https://user:secret@callbox.net/a"):
        with pytest.raises(CommandError): validate_audio_url(u)
def test_audio_signature():
    assert audio_type(b"ID3"+b"\0"*30)=="audio/mpeg"
    assert not audio_type(b"<html>Login</html>")
def test_vendor_unknown_speaker():
    assert vendor_transcript({"transcription":[{"speaker":"Unrecognized","text":"Hello"}]})==[{"speaker":"Unknown","text":"Hello"}]
def test_scores_need_agent_evidence():
    scores={k:Dimension(score=80,evidence=[0]) for k in RUBRIC}
    with pytest.raises(CommandError): overall_score(scores,[{"speaker":"Unknown","text":"hello"}])
    assert overall_score(scores,[{"speaker":"Agent","text":"hello"}])==80
def test_missing_evidence_remains_unscored():
    scores={k:Dimension() for k in RUBRIC}
    assert overall_score(scores,[]) is None
    with pytest.raises(CommandError): overall_score({"opening":Dimension()},[])
