import json
import time

import pytest

import brain
import local_chat
import streaming

CHAT = [
    "Why would my YOLO model score high on training data but low on validation?",
    "what's a good way to make a detector run faster",
    "should I learn Rust or Go",
    "explain binary search",
    "is open source worth it",
    "how close am I to being senior",
    "how should I start learning Rust",
    "I find it hard to focus",
    "how much does batch size matter",
    "why do LSTMs forget",
    "what role does luck play",
    "how do I design a system that scales",
]
TOOLS = [
    "open spotify",
    "hey Mike can you open spotify",
    "search for cheap lamps",
    "plan me a lamp store",
    "build me a website for lamps",
    "summarize this youtube video",
    "set a 5 minute timer",
    "turn off the lights",
    "pause",
    "mute it",
    "delete the task about lamps",
    "mark the report as done",
    "take a screenshot",
    "look at this",
    "can you recognize me",
    "what am I working on today",
    "is it going to rain",
    "how much is a macbook",
    "what's the latest news on YOLO",
]


@pytest.mark.parametrize("text", CHAT)
def test_plain_questions_are_chat(text):
    assert brain._gear(text) == "chat"


@pytest.mark.parametrize("text", TOOLS)
def test_actions_and_lookups_use_tools(text):
    assert brain._gear(text) == "tools"


def test_deep_gear_follows_cue_or_flag():
    assert brain._gear("think hard about my architecture") == "deep"
    assert brain._gear("hello", deep=True) == "deep"
    assert brain._gear("think hard about this", deep=False) == "chat"


def _target(name, tools="none"):
    return {"name": name, "base": "b", "url": "u", "headers": {}, "model": "m", "read_timeout": 1.0, "extra": {}, "tools": tools, "max_tokens": 10}


@pytest.fixture
def routed(temp_db, monkeypatch):
    started = []
    monkeypatch.setenv("ROUTER_ENABLED", "0")
    monkeypatch.setattr(brain, "_COOLDOWN", {})
    monkeypatch.setattr(brain, "_try_fast_action", lambda t: None)
    monkeypatch.setattr(brain, "_tasks_context_cached", lambda: "")
    monkeypatch.setattr(brain, "_cloud_targets", lambda: [_target("groq:x", "subset")])
    monkeypatch.setattr(brain, "_local_target", lambda tools="none": started.append(tools) or _target("local", tools))
    return started


def _record(monkeypatch, events=(("text", "Ok then."),)):
    seen = []

    def fake(url, payload, headers, timeout):
        seen.append(json.loads(json.dumps(payload)))
        return iter(events)

    def fake_local(url, body, timeout):
        seen.append({"prompt": body["prompt"]})
        return (e for e in [{"content": "Ok then.", "tokens": [1, 2]}])

    monkeypatch.setattr(streaming, "chat_stream", fake)
    monkeypatch.setattr(local_chat, "_events", fake_local)
    return seen


def test_chat_sends_no_tools_to_any_target(routed, monkeypatch):
    seen = _record(monkeypatch)

    def local_down(url, body, timeout):
        seen.append(body)
        raise streaming.StreamCut("local down")

    monkeypatch.setattr(local_chat, "_events", local_down)
    assert list(brain.converse_stream("g1", "explain binary search")) == ["Ok then."]
    assert len(seen) == 2 and all("tools" not in p for p in seen)


def test_cloud_answers_tools_gear_without_starting_local(routed, monkeypatch):
    seen = _record(monkeypatch)
    list(brain.converse_stream("g2", "search for cheap lamps"))
    assert routed == [] and seen[0]["tools"]


def test_target_order_per_gear(routed):
    def order(gear):
        return [(t["name"], t["tools"]) for t in brain._stream_targets(gear)]
    assert order("chat") == [("local", "none"), ("groq:x", "none")]
    assert order("tools") == [("groq:x", "subset"), ("local", "core")]
    assert order("deep") == [("groq:x", "subset"), ("local", "none")]


def test_local_model_never_gets_a_thinking_budget(monkeypatch):
    import local_brain
    monkeypatch.setenv("LOCAL_BRAIN_ENABLED", "1")
    monkeypatch.setattr(local_brain, "is_server_running", lambda: True)
    assert brain._local_target("core")["extra"]["thinking_budget_tokens"] == 0


def test_tool_results_are_clipped_for_local(monkeypatch):
    monkeypatch.setitem(brain.TOOL_MAP, "web_search", lambda query: "x" * 9000)
    seen = []
    rounds = [[("tool_calls", [{"id": "a", "name": "web_search", "arguments": '{"query": "q"}'}])], [("text", "Done here.")]]

    def fake(url, payload, headers, timeout):
        seen.append(json.loads(json.dumps(payload)))
        return iter(rounds[len(seen) - 1])

    monkeypatch.setattr(streaming, "chat_stream", fake)
    list(brain._agent_stream(_target("local", "core"), "sys", [], "q", 3))
    assert len(seen[1]["messages"][-1]["content"]) == 1200


def test_private_functions_are_out_of_reach_of_models(monkeypatch):
    names = {"youtube_interests", "what_you_know", "keep_private", "forget"}
    assert not names & set(brain.TOOL_MAP)
    calls = [{"id": "a", "name": "forget", "arguments": '{"topic": "lamps"}'}]
    seen = []

    def fake(url, payload, headers, timeout):
        seen.append(payload)
        return iter([("tool_calls", calls)] if len(seen) == 1 else [("text", "I can't.")])

    monkeypatch.setattr(streaming, "chat_stream", fake)
    list(brain._agent_stream(_target("groq:x"), "sys", [], "q", 3))
    assert seen[1]["messages"][-1]["content"] == "Unknown tool: forget"


def test_private_data_never_reaches_a_payload(routed, monkeypatch):
    from memory.store import set_control, upsert_fact
    upsert_fact("Fas", "salary", "zebra-secret", private=True)
    upsert_fact("Fas", "youtube_interests", "zebra-videos")
    set_control("personality_sketch", "zebra-sketch")
    seen = _record(monkeypatch)
    first = list(brain.converse_stream("g3", "what do you know about me?"))
    assert "zebra-secret" in first[0] and isinstance(first[0], streaming.LocalSpeech)
    assert seen == []
    for q in ("explain the zebra pattern", "search for zebra lamps", "think hard about zebra"):
        list(brain.converse_stream("g3", q))
    monkeypatch.setattr(brain, "_call_groq_chat", lambda msgs, **k: seen.append(msgs) or {"choices": [{"message": {"content": "Sure."}}]})
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("ROUTING_MODE", "groq")
    monkeypatch.setattr(brain, "get_open_tasks_context", lambda: "")
    brain.converse("g3", "explain the zebra pattern again")
    assert len(seen) >= 4
    assert not any(s in json.dumps(seen) for s in ("zebra-secret", "zebra-videos", "zebra-sketch"))


def test_local_answers_are_not_sent_to_the_cloud_for_extraction(temp_db, monkeypatch):
    monkeypatch.setattr(brain, "_call_groq_chat", lambda *a, **k: pytest.fail("cloud call"))
    monkeypatch.setattr(brain, "_call_gemini_rest", lambda *a, **k: pytest.fail("cloud call"))
    fact = {"new_fact": {"subject": "Fas", "predicate": "likes", "value": "lamps"}}
    monkeypatch.setattr(brain, "think", lambda p, local_only=False: json.dumps(fact) if local_only else pytest.fail("not local"))
    brain._extract_state_update("g4", "I like lamps", "Nice.", True)
    from memory.store import top_facts
    assert top_facts("Fas")[0]["value"] == "lamps"


def test_local_chat_skips_extraction_without_a_lasting_statement(temp_db, monkeypatch):
    ran = []
    monkeypatch.setattr(brain, "_extract_state_update", lambda *a: ran.append(a))
    brain._record_turn("g5", "explain binary search", "Halve it.", rich=True, local=True)
    brain._record_turn("g5", "I love brass lamps", "Good taste.", rich=True, local=True)
    time.sleep(0.2)
    assert [a[1] for a in ran] == ["I love brass lamps"]


def test_think_only_offers_tools_when_asked(routed, monkeypatch):
    seen = _record(monkeypatch)
    brain.think("x", local_only=True)
    brain.think("x", local_only=True, use_tools=True)
    brain.think("x", deep=True)
    assert ["tools" in p for p in seen] == [False, True, False]


def test_autonomy_tick_runs_without_tools(monkeypatch):
    from autonomy.engine import AutonomyEngine
    calls = []
    eng = AutonomyEngine(lambda: True, lambda: False, lambda: False, lambda t: None)
    monkeypatch.setattr(eng, "_speak_inbox", lambda: None)
    monkeypatch.setattr(eng, "_collect_sensors", lambda: ("ok", True))
    monkeypatch.setattr(brain, "think", lambda p, **k: calls.append((p, k)) or "[NOOP]")
    eng.tick_once()
    assert calls[0][1] == {"local_only": True} and "TOOL_CALL" not in calls[0][0]


def test_private_speech_uses_the_offline_voice(monkeypatch):
    import audio.tts as tts
    spoken = []
    monkeypatch.setattr(tts, "_speak_fish_stream", lambda t, emotion="": spoken.append(("cloud", t)) or True)
    monkeypatch.setattr(tts, "_speak_sapi", lambda t, emotion="": spoken.append(("offline", t)))
    monkeypatch.setattr(tts, "_cloud_voice", lambda: True)
    monkeypatch.setattr(tts.local_voice, "available", lambda: False)
    s = tts.SpeechStream()
    s.put("Let me think.")
    s.put(streaming.LocalSpeech("Your salary is secret."))
    s.close()
    s.wait(3)
    assert spoken == [("cloud", "Let me think."), ("offline", "Your salary is secret.")]
