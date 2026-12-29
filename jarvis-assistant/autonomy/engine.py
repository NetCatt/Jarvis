import os
import subprocess
import threading
import time

_ENGINE_REF = None


class AutonomyEngine:
    def __init__(self, is_active_fn, is_speaking_fn, is_listening_fn, speak_fn, hud=None):
        global _ENGINE_REF
        self.is_active_fn = is_active_fn
        self.is_speaking_fn = is_speaking_fn
        self.is_listening_fn = is_listening_fn
        self.speak_fn = speak_fn
        self.hud = hud
        self.mode = "active" if os.getenv("AUTONOMY_ENABLED", "1") == "1" else "paused"
        self.interval_sec = float(os.getenv("AUTONOMY_INTERVAL_SEC", "90"))
        self._stop = threading.Event()
        self._thread = None
        self._last_run = 0.0
        self._last_git_sig = ""
        self._last_note = "Idle monitoring ready."
        _ENGINE_REF = self

    def start(self) -> None:
        if self.mode == "off":
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)

    def _collect_sensors(self) -> tuple[str, bool]:
        repo = os.getenv("DEFAULT_REPO_PATH", ".")
        git_sig = ""
        try:
            proc = subprocess.run(
                ["git", "status", "-s"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=2.0,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            git_sig = (proc.stdout or "").strip()[:300]
        except Exception:
            pass
        changed = bool(git_sig and git_sig != self._last_git_sig)
        if git_sig:
            self._last_git_sig = git_sig
        from tools.os_context import os_context
        stats = os_context("system_stats")
        from tools.tasks import get_open_tasks_context
        tasks = get_open_tasks_context()
        cam_note = ""
        try:
            import tools.vision as vis
            if vis._CAM_PROC is not None and vis._CAM_PROC.poll() is None:
                cam_note = vis.recognize_faces()
        except Exception:
            pass
        snapshot = f"RAM: {stats}\nGit changes: {git_sig or 'clean'}\nTasks:\n{tasks[:400]}"
        if cam_note:
            snapshot += f"\nCamera: {cam_note}"
        return snapshot, changed

    def tick_once(self) -> str | None:
        if self.mode != "active" or not self.is_active_fn():
            return None
        if self.is_speaking_fn() or self.is_listening_fn():
            return None
        try:
            from brain import is_busy
            if is_busy():
                return None
        except Exception:
            pass
        note = self._speak_inbox()
        if note:
            return note
        if self._reflect():
            return None
        now = time.time()
        snapshot, changed = self._collect_sensors()
        min_gap = 30.0 if changed else self.interval_sec
        if (now - self._last_run) < min_gap:
            return None
        self._last_run = now
        if self.hud:
            self.hud.set_state("AUTONOMY")
        prompt = (
            "AUTONOMOUS HEARTBEAT (Full Proactive Companion Mode).\n"
            f"Live sensors:\n{snapshot}\n"
            "If nothing needs attention, reply ONLY '[NOOP]'. "
            "If a note is worth logging but not saying aloud, prefix it with '[SILENT]'. "
            "Otherwise, speak a brief helpful check-in or observation directly to Fas."
        )
        try:
            from brain import think
            res = think(prompt, local_only=True)
        except Exception:
            res = None
        if self.hud:
            self.hud.set_state("LISTENING")
        if not res:
            return None
        clean = res.strip()
        if "[NOOP]" in clean.upper():
            self._last_note = "Quiet tick (NOOP)."
            return None
        if clean.upper().startswith("[SILENT]"):
            msg = clean[8:].strip()
            self._last_note = msg or "Silent background upkeep."
            if self.hud and msg:
                self.hud.log_line("AUTO // 自律", msg)
            return msg
        self._last_note = clean
        if self.hud:
            self.hud.log_line("Mike // 自律", clean)
        self.speak_fn(clean)
        return clean

    def _reflect(self) -> bool:
        try:
            from brain import is_busy
            from growth import reflect_if_due
            day = reflect_if_due(lambda: is_busy() or self.is_speaking_fn() or self.is_listening_fn())
        except Exception:
            return False
        if day:
            self._last_note = f"Thought over {day}."
        return bool(day)

    def _speak_inbox(self) -> str | None:
        try:
            from memory.store import pop_inbox
            items = pop_inbox(min_priority=int(os.getenv("INBOX_SPEAK_PRIORITY", "2")), limit=1)
        except Exception:
            return None
        if not items:
            return None
        msg = items[0]["summary"]
        if self.hud:
            self.hud.log_line("Mike // inbox", msg)
        self.speak_fn(msg)
        return msg

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(10.0)
            if self._stop.is_set():
                break
            try:
                self.tick_once()
            except Exception:
                pass


def set_autonomy_mode(mode: str = "status", **_kwargs) -> str:
    eng = _ENGINE_REF
    m = (mode or "status").lower().strip()
    if eng is None:
        return "Autonomy engine is offline in this mode, Fas."
    if m in ("active", "on", "resume", "start"):
        eng.mode = "active"
        if eng.hud:
            eng.hud.set_nodes(auto="自律:ON")
        return "Autonomous mode engaged, Fas."
    if m in ("pause", "quiet", "off", "stop"):
        eng.mode = "paused"
        if eng.hud:
            eng.hud.set_nodes(auto="自律:PAUSE")
        return "Autonomy paused, Fas."
    return f"Autonomy is {eng.mode}. Last check: {eng._last_note}"
