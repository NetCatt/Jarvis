import json
import os
import time

import pytest


def test_job_claimed_exactly_once(temp_db):
    from memory.store import claim_job, enqueue_job
    jid = enqueue_job("dispatch", {"task": "x"})
    first = claim_job(["dispatch"])
    second = claim_job(["dispatch"])
    assert first["id"] == jid and first["payload"] == {"task": "x"}
    assert second is None


def test_future_job_not_claimed(temp_db):
    from memory.store import claim_job, enqueue_job
    enqueue_job("repo_monitor", {}, run_after=time.time() + 60)
    assert claim_job(["repo_monitor"]) is None


def test_runner_retries_then_fails_and_notifies(temp_db, monkeypatch):
    import workers.runner as runner
    from memory.store import _connect, claim_job, enqueue_job, pop_inbox
    monkeypatch.setitem(runner.HANDLERS, "boom", lambda p: (_ for _ in ()).throw(RuntimeError("bad")))
    jid = enqueue_job("boom", {})
    monkeypatch.setenv("WORKER_MAX_TRIES", "1")
    runner.run_one(claim_job(["boom"]))
    row = _connect().execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row[0] == "failed"
    assert "boom job failed" in pop_inbox(min_priority=2)[0]["summary"]


def test_runner_dispatch_posts_inbox(temp_db, monkeypatch):
    import workers.runner as runner
    import tools.dispatch as dispatch
    from memory.store import pop_inbox
    monkeypatch.setattr(dispatch, "dispatch_coding_agent", lambda task, repo_path="": "All tests pass.")
    runner.run_dispatch({"task": "t", "repo": ".", "goal": "the shop"})
    msg = pop_inbox(min_priority=3)[0]["summary"]
    assert msg.startswith("Claude Code finished the shop")


def test_runner_respects_pause(temp_db, monkeypatch):
    import workers.runner as runner
    from memory.store import enqueue_job, set_control
    set_control("pause", "1")
    ran = []
    monkeypatch.setitem(runner.HANDLERS, "noop", lambda p: ran.append(1))
    enqueue_job("noop", {})
    from memory.store import get_control
    assert get_control("pause") == "1"
    calls = {"n": 0}

    def fake_sleep(s):
        calls["n"] += 1
        if calls["n"] > 3:
            set_control("pause", "0")

    monkeypatch.setattr(runner.time, "sleep", fake_sleep)
    monkeypatch.setattr(runner, "_lower_priority", lambda: None)
    monkeypatch.setattr(runner, "has_job", lambda kind, states=("queued", "running"): True)
    runner.main(max_jobs=1)
    assert ran == [1] and calls["n"] > 3


class FakeProc:
    def __init__(self):
        self.pid = 999999
        self.dead = False

    def poll(self):
        return 1 if self.dead else None

    def kill(self):
        self.dead = True


def test_supervisor_restarts_on_stale_heartbeat(temp_db, monkeypatch):
    from workers.supervisor import Supervisor
    procs = []
    sup = Supervisor(spawn=lambda: procs.append(FakeProc()) or procs[-1], ram_floor_mb=0, stale_sec=0.01)
    assert sup.check() == "started"
    time.sleep(0.05)
    assert sup.check() == "restarted_stale"
    assert sup.next_start > time.time()


def test_supervisor_kills_on_low_ram(temp_db, monkeypatch):
    from workers.supervisor import Supervisor
    sup = Supervisor(spawn=FakeProc, ram_floor_mb=0, stale_sec=999)
    sup.check()
    sup.ram_floor_mb = 10 ** 9
    assert sup.check() == "killed_ram"
    assert sup.proc is None


def test_supervisor_sets_pause_while_speaking(temp_db):
    from memory.store import get_control
    from workers.supervisor import Supervisor
    state = {"speaking": True}
    sup = Supervisor(is_speaking_fn=lambda: state["speaking"], spawn=FakeProc, ram_floor_mb=0)
    sup.set_pause()
    assert get_control("pause") == "1"
    state["speaking"] = False
    sup.set_pause()
    assert get_control("pause") == "0"


def test_supervisor_quarantines_after_many_crashes(temp_db):
    from memory.store import pop_inbox
    from workers.supervisor import Supervisor
    sup = Supervisor(spawn=FakeProc, ram_floor_mb=0)
    for _ in range(7):
        sup._record_crash("exited")
    assert sup.quarantined and sup.check() == "quarantined"
    assert "keeps crashing" in pop_inbox(min_priority=2)[0]["summary"]


def test_plan_and_dispatch_writes_spec_and_waits_for_go(temp_db, tmp_path, monkeypatch):
    import brain
    from tools import architect
    from memory.store import claim_job
    spec = "## Summary\nA small shop.\nNext.js and Stripe.\nCart first.\nTested end to end.\n\n## Goal\nSell lamps."
    monkeypatch.setattr(brain, "think", lambda *a, **k: spec)
    out = architect.plan_and_dispatch("an online lamp store with Stripe", str(tmp_path))
    files = list((tmp_path / "docs" / "specs").glob("*.md"))
    assert len(files) == 1 and "Sell lamps." in files[0].read_text(encoding="utf-8")
    assert "go build it" in out and "A small shop." in out
    assert claim_job(["dispatch"]) is None
    assert architect.handle_build_approval("go to sleep") is None
    reply = architect.handle_build_approval("go build it")
    assert reply.startswith("Sent to Claude Code")
    job = claim_job(["dispatch"])
    assert job and str(files[0]) in job["payload"]["task"]
    assert architect.handle_build_approval("go build it") is None


def test_build_can_be_cancelled(temp_db, tmp_path, monkeypatch):
    import brain
    from tools import architect
    from memory.store import claim_job
    monkeypatch.setattr(brain, "think", lambda *a, **k: "## Summary\nX\n## Goal\nY")
    architect.plan_and_dispatch("a yolo people counter", str(tmp_path))
    assert "scrapped" in architect.handle_build_approval("cancel the build")
    assert claim_job(["dispatch"]) is None


def test_template_choice():
    from tools.architect import pick_template
    assert pick_template("build a shopify-like store with checkout") == "ecommerce"
    assert pick_template("a YOLO people counter for my shop camera") in ("ecommerce", "cv")
    assert pick_template("detect defects on a conveyor") == "cv"
    assert pick_template("a todo app") == "generic"


def test_direct_dispatch_always_asks_first(temp_db, monkeypatch):
    import brain
    import streaming
    ran = []
    monkeypatch.setenv("ROUTER_ENABLED", "0")
    monkeypatch.setattr(brain, "_try_fast_action", lambda t: None)
    monkeypatch.setattr(brain, "_build_turn_context", lambda s, u: "")
    monkeypatch.setattr(brain, "_extract_state_update", lambda *a: None)
    monkeypatch.setitem(brain.TOOL_MAP, "dispatch_coding_agent", lambda task, **k: ran.append(task) or "ok")
    target = {"name": "local", "url": "u", "headers": {}, "model": "m", "read_timeout": 1.0, "extra": {}, "tools": "core", "max_tokens": 10}
    monkeypatch.setattr(brain, "_stream_targets", lambda deep: [target])
    calls = [{"id": "a", "name": "dispatch_coding_agent", "arguments": json.dumps({"task": "fix readme"})}]
    monkeypatch.setattr(streaming, "chat_stream", lambda *a, **k: iter([("tool_calls", calls)]))
    out = list(brain.converse_stream("d1", "have claude fix the readme"))
    assert ran == [] and "Claude Code" in out[0]


def test_autonomy_speaks_inbox_without_llm(temp_db, monkeypatch):
    import brain
    from autonomy.engine import AutonomyEngine
    from memory.store import push_inbox
    monkeypatch.setattr(brain, "think", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no llm")))
    push_inbox("build", "Claude Code finished the lamp store.", priority=3)
    push_inbox("repo", "2 files changed.", priority=1)
    spoken = []
    eng = AutonomyEngine(lambda: True, lambda: False, lambda: False, spoken.append)
    assert eng.tick_once() == "Claude Code finished the lamp store."
    assert spoken == ["Claude Code finished the lamp store."]


def test_autonomy_waits_while_brain_busy(temp_db, monkeypatch):
    import brain
    from autonomy.engine import AutonomyEngine
    from memory.store import push_inbox
    push_inbox("build", "done", priority=3)
    monkeypatch.setattr(brain, "is_busy", lambda: True)
    eng = AutonomyEngine(lambda: True, lambda: False, lambda: False, lambda t: None)
    assert eng.tick_once() is None
