import sqlite3

import pytest

import memory.store as store
import tools.safety_gate as gate
from memory.retrieval import recall
from streaming import LocalSpeech
from tools.about_me import forget, handle_private_request, keep_private, what_you_know


def test_migration_keeps_rows_and_marks_private_predicates(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL, predicate TEXT NOT NULL, value TEXT NOT NULL, "
              "confidence REAL DEFAULT 0.6, evidence_count INTEGER DEFAULT 1, last_reinforced TEXT, UNIQUE(subject, predicate, value))")
    c.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL)")
    c.execute("INSERT INTO facts (subject, predicate, value) VALUES ('Fas', 'likes', 'lamps'), ('Fas', 'youtube_interests', 'robots')")
    c.execute("INSERT INTO conversations (session_id, role, text, created_at) VALUES ('s', 'user', 'my cat is Pixel', '2026-01-01')")
    c.commit()
    c.close()
    monkeypatch.setenv("MEMORY_DB_PATH", path)
    monkeypatch.setattr(store, "_CONN", None)
    try:
        store.init_db()
        assert {f["predicate"]: f["private"] for f in store.list_facts()} == {"likes": 0, "youtube_interests": 1}
        assert [f["predicate"] for f in store.top_facts("Fas")] == ["likes"]
        assert store.recent_turns("s")[0]["text"] == "my cat is Pixel"
        assert recall("Pixel")
        assert store.delete_turns_matching(["pixel"]) == 1
        assert recall("Pixel") == []
    finally:
        store._CONN.close()


def test_private_flag_survives_and_is_inherited(temp_db):
    store.upsert_fact("Fas", "salary", "forty thousand a year", private=True)
    store.upsert_fact("Fas", "salary", "forty thousand a year")
    store.upsert_fact("Fas", "salary", "XYZ")
    assert [f["private"] for f in store.list_facts()] == [1, 1]
    assert store.top_facts("Fas") == []
    assert len(store.top_facts("Fas", include_private=True)) == 2


def test_private_turns_are_hidden_by_default(temp_db):
    store.append_turn("s", "user", "secret walrus plan", private=True)
    store.append_turn("s", "user", "public walrus plan")
    assert [t["text"] for t in store.recent_turns("s")] == ["public walrus plan"]
    assert len(store.recent_turns("s", include_private=True)) == 2
    assert len(recall("walrus")) == len(recall("walrus", session_id="s")) == 1
    assert len(recall("walrus", include_private=True)) == 2


def test_compact_never_summarises_private_turns(temp_db, monkeypatch):
    import tools.llm
    sent = []
    monkeypatch.setattr(tools.llm, "generate_text", lambda p, **k: sent.append(p) or "summary")
    store.append_turn("s", "user", "secret walrus", private=True)
    store.append_turn("s", "user", "public otter")
    store.append_turn("s", "user", "latest")
    store.compact("s", keep_last=1)
    assert "otter" in sent[0] and "walrus" not in sent[0]
    store.append_turn("p", "user", "secret walrus", private=True)
    store.append_turn("p", "user", "latest")
    store.compact("p", keep_last=1)
    assert len(sent) == 1 and recall("walrus", include_private=True) == []


def test_forget_removes_facts_turns_events_and_state(temp_db):
    store.upsert_fact("Fas", "drives", "a red car")
    store.upsert_fact("Fas", "values", "care for people")
    store.append_turn("s", "user", "my car broke down")
    store.append_turn("s", "user", "take care")
    store.log_event("router_hit", {"text": "where is my car"})
    store.update_active_state("s", last_topic="car repair", open_threads=["fix car", "buy lamp"])
    reply = forget("my car")
    assert "car" not in reply.lower().split() and reply.startswith("I removed 1 facts, 1 messages")
    assert [f["predicate"] for f in store.list_facts()] == ["values"]
    assert recall("car") == [] and recall("care")
    state = store.get_active_state("s")
    assert state["last_topic"] == "" and state["open_threads"] == ["buy lamp"]
    assert store._connect().execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


@pytest.mark.parametrize("topic", ["", "everything", "it", "all of that", "  ?"])
def test_vague_forget_deletes_nothing(temp_db, topic):
    store.upsert_fact("Fas", "likes", "it all")
    store.append_turn("s", "user", "it is everything")
    forget(topic)
    assert len(store.list_facts()) == 1 and len(store.recent_turns("s")) == 1


def test_forget_clears_named_profile(temp_db):
    store.set_control("youtube_profile", "robots")
    store.set_control("taste_profile", "brass")
    store.upsert_fact("Fas", "youtube_interests", "robots")
    forget("the youtube video about cats")
    assert store.get_control("youtube_profile") == "robots" and store.list_facts()
    forget("my youtube history")
    assert store.get_control("youtube_profile") == "" and store.get_control("taste_profile") == "brass"
    assert store.list_facts() == []


def test_keep_private_hides_a_fact(temp_db):
    store.upsert_fact("Fas", "salary", "forty")
    assert "1 fact" in keep_private("my salary")
    assert store.top_facts("Fas") == [] and "(private)" in what_you_know()


def test_private_taste_is_not_shared(temp_db):
    from tools.pinterest import my_taste, recommend, taste_summary
    store.set_control("taste_profile", "brass")
    store.set_control("taste_summary", "brass")
    store.upsert_fact("Fas", "taste_profile", "brass")
    assert taste_summary() == "brass"
    keep_private("my pinterest")
    assert taste_summary() == "" and "private" in my_taste() and "private" in recommend("lamps")


def test_forget_by_voice_needs_a_yes(temp_db):
    store.upsert_fact("Fas", "drives", "a red car")
    reply, record = handle_private_request("Hey Mike, forget about my car")
    assert record is False and "Go ahead" in reply and store.list_facts()
    handled, done = gate.handle_pending_confirmation("yes")
    assert handled and "removed 1 facts" in done and store.list_facts() == []


def test_request_phrases(temp_db):
    for text in ("what do you know about me?", "Mike, tell me what you know about me", "what do I watch on YouTube", "keep my salary private"):
        reply, record = handle_private_request(text)
        assert record is True and isinstance(reply, LocalSpeech)
    for text in ("forget it", "don't forget to call mum", "why do LSTMs forget", "make my repo private", "summarize this youtube video", "what do you know about lamps"):
        assert handle_private_request(text) is None, text
