import json
import threading
import time
import zlib

import numpy as np
import pytest

import streaming
from streaming import SentenceSplitter, StreamCut, ThinkFilter, iter_stream_events
from router import Router


def _sse(obj):
    return "data: " + json.dumps(obj)


def _text(t):
    return _sse({"choices": [{"delta": {"content": t}}]})


def _bow_encoder(texts):
    out = []
    for t in texts:
        v = np.zeros(64, dtype=np.float32)
        for w in t.lower().replace("'", " ").split():
            rng = np.random.default_rng(zlib.crc32(w.encode()))
            v += rng.standard_normal(64).astype(np.float32)
        out.append(v)
    return np.stack(out)


def test_sse_text_only_stream():
    lines = [_text("Hello "), _text("there."), "data: [DONE]"]
    events = list(iter_stream_events(lines))
    assert "".join(v for k, v in events if k == "text") == "Hello there."


def test_sse_tool_call_split_across_chunks():
    lines = [
        _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "pause_", "arguments": ""}}]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "music", "arguments": "{\"a\":"}}]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": " 1}"}}]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "next_track", "arguments": "{}"}}]}}]}),
        "data: [DONE]",
    ]
    events = list(iter_stream_events(lines))
    calls = [v for k, v in events if k == "tool_calls"][0]
    assert [c["name"] for c in calls] == ["pause_music", "next_track"]
    assert json.loads(calls[0]["arguments"]) == {"a": 1}


def test_sse_mixed_reasoning_text_and_cut_off():
    lines = [
        _sse({"choices": [{"delta": {"reasoning_content": "hmm"}}]}),
        _text("Answer "),
        _text("<thi"),
        _text("nk>secret</think>visible."),
    ]
    events = list(iter_stream_events(lines))
    assert ("reasoning", "hmm") in events
    assert "".join(v for k, v in events if k == "text") == "Answer visible."


def test_sse_error_event_raises():
    with pytest.raises(StreamCut):
        list(iter_stream_events([_sse({"error": {"message": "rate limited"}})]))


def test_think_filter_across_chunks():
    f = ThinkFilter()
    out = f.feed("A <th") + f.feed("ink>x y") + f.feed("z</thi") + f.feed("nk> B")
    assert out == "A  B"


def test_sentence_splitter_handles_abbreviations_and_decimals():
    s = SentenceSplitter()
    got = s.feed("Use e.g. YOLO at 3.5 ms. Then export it! Done") + s.flush()
    assert got == ["Use e.g. YOLO at 3.5 ms.", "Then export it!", "Done"]


def test_sentence_splitter_waits_for_more_text():
    s = SentenceSplitter()
    assert s.feed("First one.") == []
    assert s.feed(" Second") == ["First one."]
    assert s.flush() == ["Second"]


def test_sentence_splitter_paragraph_break():
    s = SentenceSplitter()
    assert s.feed("Heading\n\nBody text") == ["Heading"]


def test_router_matches_paraphrase_and_runs_intent():
    calls = []
    r = Router(encode=_bow_encoder, threshold=0.6, runner=lambda n: calls.append(n) or f"ran {n}")
    assert r.route("kill the music") == "ran pause_music"
    assert calls == ["pause_music"]


def test_router_refuses_multi_clause_and_long_text():
    r = Router(encode=_bow_encoder, threshold=0.6, runner=lambda n: n)
    assert r.route("pause, what's the capital of France") is None
    assert r.route("pause the music and tell me about the history of rome please") is None
    assert r.route("explain gradient descent to me") is None


def test_router_select_tools_keeps_always_and_limits_count():
    tools = [{"type": "function", "function": {"name": f"tool_{i}", "description": f"does thing {i}"}} for i in range(12)]
    tools.append({"type": "function", "function": {"name": "web_dispatch", "description": "search the web"}})
    tools.append({"type": "function", "function": {"name": "pause_music", "description": "pause the music"}})
    r = Router(encode=_bow_encoder)
    picked = r.select_tools("pause the music now", tools, k=3, always=("web_dispatch",))
    names = [t["function"]["name"] for t in picked]
    assert "pause_music" in names and "web_dispatch" in names
    assert len(names) <= 4


@pytest.fixture
def stream_brain(temp_db, monkeypatch):
    import brain
    monkeypatch.setenv("ROUTER_ENABLED", "0")
    monkeypatch.setattr(brain, "_try_fast_action", lambda t: None)
    monkeypatch.setattr(brain, "_build_turn_context", lambda s, u: "CTX")
    monkeypatch.setattr(brain, "_extract_state_update", lambda *a: None)
    return brain


def _target(name="local"):
    return {"name": name, "url": "http://x", "headers": {}, "model": "m", "read_timeout": 1.0, "extra": {}, "tools": "core", "max_tokens": 10}


def test_converse_stream_yields_sentences_and_records_memory(stream_brain, monkeypatch):
    brain = stream_brain
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [_target()])
    monkeypatch.setattr(streaming, "chat_stream", lambda *a, **k: iter([("text", "Hi Fas. "), ("text", "All good here.")]))
    out = list(brain.converse_stream("s1", "how are you"))
    assert out == ["Hi Fas.", "All good here."]
    from memory.store import recent_turns
    texts = [t["text"] for t in recent_turns("s1", n=4)]
    assert "how are you" in texts and "Hi Fas. All good here." in texts


def test_converse_stream_runs_all_tool_calls(stream_brain, monkeypatch):
    brain = stream_brain
    ran = []
    monkeypatch.setitem(brain.TOOL_MAP, "pause_music", lambda: ran.append("p") or "Paused.")
    monkeypatch.setitem(brain.TOOL_MAP, "next_track", lambda: ran.append("n") or "Skipped.")
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [_target()])
    calls = [{"id": "a", "name": "pause_music", "arguments": "{}"}, {"id": "b", "name": "next_track", "arguments": "{}"}]
    monkeypatch.setattr(streaming, "chat_stream", lambda *a, **k: iter([("tool_calls", calls)]))
    out = list(brain.converse_stream("s2", "pause then skip"))
    assert ran == ["p", "n"]
    assert out == ["Paused.", "Skipped."]


def test_converse_stream_falls_through_to_next_target(stream_brain, monkeypatch):
    brain = stream_brain
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [_target("local"), _target("groq:x")])
    seen = []

    def fake(url, payload, headers, timeout):
        seen.append(len(seen))
        if len(seen) == 1:
            raise StreamCut("HTTP 429: limit")
        return iter([("text", "From the cloud.")])

    monkeypatch.setattr(streaming, "chat_stream", fake)
    assert list(brain.converse_stream("s3", "hard question")) == ["From the cloud."]
    assert brain._COOLDOWN.get("local", 0) > time.time()
    brain._COOLDOWN.clear()


def test_converse_stream_says_so_and_records_nothing_when_all_fail(stream_brain, monkeypatch):
    brain = stream_brain
    monkeypatch.setattr(brain, "_stream_targets", lambda gear: [])
    monkeypatch.setattr(brain, "converse", lambda s, t: pytest.fail("legacy path must not run"))
    assert list(brain.converse_stream("s4", "anything")) == [brain._DOWN_LINE]
    from memory.store import recent_turns
    assert recent_turns("s4") == []


def test_wants_deep_triggers():
    import brain
    assert brain._wants_deep("Mike, think hard about this")
    assert brain._wants_deep(" ".join(["word"] * 30), typed=True)
    assert not brain._wants_deep(" ".join(["word"] * 30), typed=False)
    assert not brain._wants_deep("what time is it")


def test_speech_stream_first_alone_then_batched(monkeypatch):
    import audio.tts as tts
    spoken = []
    gate = threading.Event()

    def fake_speak(text, emotion="focused"):
        spoken.append(text)
        gate.wait(1.0)

    monkeypatch.setattr(tts, "_cloud_voice", lambda: True)
    monkeypatch.setattr(tts, "speak", fake_speak)
    s = tts.SpeechStream()
    s.put("One.")
    time.sleep(0.05)
    s.put("Two.")
    s.put("Three.")
    s.close()
    gate.set()
    s.wait(2.0)
    assert spoken == ["One.", "Two. Three."]
    assert not tts.is_speaking()


def test_speech_stream_stop_cancels(monkeypatch):
    import audio.tts as tts
    spoken = []
    monkeypatch.setattr(tts, "speak", lambda text, emotion="focused": spoken.append(text) or time.sleep(0.1))
    s = tts.SpeechStream()
    s.put("One.")
    time.sleep(0.02)
    tts.stop_speaking()
    s.put("Two.")
    s.close()
    s.wait(2.0)
    assert spoken == ["One."]


def test_respond_and_speak_plays_filler_when_slow(monkeypatch):
    import audio.voice_turn as vt
    import brain
    spoken = []

    class FakeStream:
        def __init__(self, *a, **k):
            pass

        def put(self, t):
            spoken.append(t)

        def close(self):
            pass

    def slow(session_id, text, typed=False):
        time.sleep(0.3)
        yield "Real answer."

    monkeypatch.setattr(vt, "SpeechStream", FakeStream)
    monkeypatch.setattr(brain, "converse_stream", slow)
    monkeypatch.setenv("FILLER_AFTER_SEC", "0.05")
    reply = vt.respond_and_speak("question", "s5")
    assert spoken == ["Let me think.", "Real answer."]
    assert reply == "Real answer."


def test_respond_and_speak_no_filler_when_fast(monkeypatch):
    import audio.voice_turn as vt
    import brain
    spoken = []

    class FakeStream:
        def __init__(self, *a, **k):
            pass

        def put(self, t):
            spoken.append(t)

        def close(self):
            pass

    monkeypatch.setattr(vt, "SpeechStream", FakeStream)
    monkeypatch.setattr(brain, "converse_stream", lambda s, t, typed=False: iter(["Paused."]))
    monkeypatch.setenv("FILLER_AFTER_SEC", "0.5")
    assert vt.respond_and_speak("pause", "s6") == "Paused."
    assert spoken == ["Paused."]


def test_stream_prompt_keeps_system_static_and_context_in_user(stream_brain, monkeypatch):
    brain = stream_brain
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [_target()])
    seen = []

    def fake(url, payload, headers, timeout):
        seen.append(payload)
        return iter([("text", "Ok.")])

    monkeypatch.setattr(streaming, "chat_stream", fake)
    list(brain.converse_stream("s7", "question one"))
    list(brain.converse_stream("s7", "question two"))
    assert seen[0]["messages"][0] == seen[1]["messages"][0]
    assert seen[0]["tools"] == seen[1]["tools"]
    assert seen[1]["messages"][-1]["content"].startswith("[turn context]\nCTX")
    assert seen[1]["messages"][-1]["content"].endswith("question two")


def test_bench_sandbox_replaces_every_tool(monkeypatch):
    import importlib
    import brain
    bench = importlib.import_module("scripts.bench_brain")
    original = dict(brain.TOOL_MAP)
    try:
        bench.sandbox_tools()
        assert all("benchmark stand-in" in brain.TOOL_MAP[n](x=1) for n in original)
    finally:
        brain.TOOL_MAP.clear()
        brain.TOOL_MAP.update(original)


def test_bench_pick_rule_prefers_fast_model_at_baseline_quality():
    import importlib
    bench = importlib.import_module("scripts.bench_brain")
    rows = [
        {"status": "ok", "model_name": "base.gguf", "score": 0.6, "median_first_s": 20, "peak_rss_mb": 2000},
        {"status": "ok", "model_name": "fast_bad.gguf", "score": 0.3, "median_first_s": 5, "peak_rss_mb": 900},
        {"status": "ok", "model_name": "fast_good.gguf", "score": 0.65, "median_first_s": 8, "peak_rss_mb": 1000},
        {"status": "skipped", "model_name": "missing.gguf"},
    ]
    assert bench.pick(rows, "base.gguf")["model_name"] == "fast_good.gguf"


def test_think_filter_drops_text_before_orphan_close_tag():
    f = ThinkFilter()
    assert f.feed("leaked reasoning </think> Real answer.") == " Real answer."
