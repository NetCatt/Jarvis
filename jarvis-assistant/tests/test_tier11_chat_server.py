import http.client
import json
import threading

import pytest

import ui.chat_server as cs


@pytest.fixture
def server(monkeypatch):
    def fake_stream(session_id, text, typed=False, deep=None, on_event=None):
        if on_event:
            on_event("provider", "local")
            on_event("tool", {"name": "web_search", "args": {"query": text}})
        yield "First sentence."
        yield f"You said {text}."

    monkeypatch.setattr(cs, "_converse_stream", fake_stream)
    srv = cs.make_server(port=0, token="tok123", session_id="chat-test")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()


def _req(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = {"Host": f"127.0.0.1:{port}"}
    hdrs.update(headers or {})
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read().decode("utf-8")
    conn.close()
    return resp.status, data


def test_page_needs_token(server):
    assert _req(server, "GET", "/")[0] == 403
    status, page = _req(server, "GET", "/?t=tok123")
    assert status == 200 and "tok123" in page and "{{TOKEN}}" not in page


def test_wrong_host_refused(server):
    assert _req(server, "GET", "/?t=tok123", headers={"Host": "evil.example:80"})[0] == 403


def test_chat_requires_token_and_same_origin(server):
    assert _req(server, "POST", "/api/chat", {"text": "hi"})[0] == 403
    status, _ = _req(server, "POST", "/api/chat", {"text": "hi"}, {"X-Mike-Token": "tok123", "Origin": "https://evil.example", "Content-Type": "application/json"})
    assert status == 403


def test_chat_streams_sentences_and_trace(server):
    status, data = _req(server, "POST", "/api/chat", {"text": "hello"}, {"X-Mike-Token": "tok123", "Content-Type": "application/json"})
    assert status == 200
    events = [json.loads(line[5:]) for line in data.split("\n\n") if line.startswith("data:")]
    kinds = [e["type"] for e in events]
    assert kinds == ["provider", "tool", "sentence", "sentence", "done"]
    assert events[3]["text"] == "You said hello."


def test_empty_message_rejected(server):
    assert _req(server, "POST", "/api/chat", {"text": "  "}, {"X-Mike-Token": "tok123"})[0] == 400


def test_typed_turn_shares_voice_memory(temp_db, monkeypatch):
    import brain
    import streaming
    monkeypatch.setenv("ROUTER_ENABLED", "0")
    monkeypatch.setattr(brain, "_try_fast_action", lambda t: None)
    monkeypatch.setattr(brain, "_build_turn_context", lambda s, u: "")
    monkeypatch.setattr(brain, "_extract_state_update", lambda *a: None)
    target = {"name": "groq:x", "url": "u", "headers": {}, "model": "m", "read_timeout": 1.0, "extra": {}, "tools": "none", "max_tokens": 10}
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [target])
    monkeypatch.setattr(streaming, "chat_stream", lambda *a, **k: iter([("text", "Noted.")]))
    srv = cs.make_server(port=0, token="t", session_id="voice")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        _req(srv.server_address[1], "POST", "/api/chat", {"text": "remember the blue lamp"}, {"X-Mike-Token": "t"})
    finally:
        srv.shutdown()
    from memory.store import recent_turns
    assert "remember the blue lamp" in [t["text"] for t in recent_turns("voice", n=4)]
