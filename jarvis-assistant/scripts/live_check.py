import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
QUESTIONS = [
    ("chat", "Why would my YOLO model score high on training data but low on validation?"),
    ("chat", "Which of those would you check first?"),
    ("tools", "Search for a good brass desk lamp."),
    ("chat", "I'm exhausted, today was awful."),
]


class SilentSpeaker:
    writes = []

    def __init__(self, samplerate, **_):
        self.rate = samplerate

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def write(self, block):
        SilentSpeaker.writes.append((time.time(), len(block) / self.rate))
        time.sleep(len(block) / self.rate)

    def abort(self):
        pass


def _silence(started: float) -> tuple[float, float]:
    first = SilentSpeaker.writes[0][0] - started
    gap = sum(max(0.0, b[0] - a[0] - a[1]) for a, b in zip(SilentSpeaker.writes, SilentSpeaker.writes[1:]))
    return first, gap


def main() -> int:
    import psutil

    import net
    net.online = lambda: False
    import audio.tts as tts
    import brain
    import local_brain
    from local_chat import CHAT
    from scripts.bench_brain import sandbox_tools

    os.environ["MEMORY_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="mike_live_"), "memory.db")

    sys.stdout.reconfigure(encoding="utf-8")
    tts.online = net.online
    tts.sd.OutputStream = SilentSpeaker
    tts._speak_sapi = lambda text, emotion="": print("  ROBOT VOICE USED:", text)
    sandbox_tools()
    free = psutil.virtual_memory().available >> 20
    t = time.time()
    CHAT.open("live")
    target = brain._local_target("none")
    if not target:
        print("FAIL the local brain did not start")
        return 1
    CHAT.preread(target["base"])
    tts.local_voice.take("Ready.")
    model = next((a for a in local_brain._SERVER_PROC.args if a.endswith(".gguf")), "") if local_brain._SERVER_PROC else "already running"
    print(f"{os.path.basename(model)} ready in {time.time() - t:.1f}s, free memory {free} MB before, {psutil.virtual_memory().available >> 20} MB after", flush=True)
    limit = float(os.getenv("LIVE_FIRST_SOUND_SEC", "10"))
    failures = 0
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    for gear, q in [x for x in QUESTIONS if only in ("", x[0])][:int(os.getenv("LIVE_COUNT", "4"))]:
        tools, out = [], []
        SilentSpeaker.writes = []
        t = time.time()
        speech = tts.SpeechStream()
        for s in brain.converse_stream("live", q, on_event=lambda k, d: tools.append(d["name"]) if k == "tool" else None):
            out.append(s)
            speech.put(s)
        wrote = time.time() - t
        import sqlite3
        with sqlite3.connect(os.environ["MEMORY_DB_PATH"]) as db:
            errors = [r[0] for r in db.execute("SELECT payload FROM events WHERE kind = 'provider_error'")]
        speech.close()
        speech.wait(60)
        first, gap = _silence(t) if SilentSpeaker.writes else (99.0, 0.0)
        ok = not errors and bool(out) and first < limit and bool(tools) == (gear == "tools")
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'} first sound {first:.1f}s, pauses {gap:.1f}s, text done {wrote:.1f}s, tools {tools}\n  {q}\n  {' '.join(out)}" + (f"\n  ERRORS {errors}" if errors else ""), flush=True)
    local_brain.stop_local_server()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
