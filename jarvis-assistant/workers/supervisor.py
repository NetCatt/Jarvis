import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(ROOT, "workers", "runner.py")


class Supervisor:
    def __init__(self, is_speaking_fn=None, is_busy_fn=None, spawn=None, ram_floor_mb: float = None, stale_sec: float = None):
        self.is_speaking_fn = is_speaking_fn or (lambda: False)
        self.is_busy_fn = is_busy_fn or (lambda: False)
        self._spawn = spawn or self._spawn_runner
        self.ram_floor_mb = float(os.getenv("WORKER_RAM_FLOOR_MB", "500")) if ram_floor_mb is None else ram_floor_mb
        self.stale_sec = float(os.getenv("WORKER_STALE_SEC", "60")) if stale_sec is None else stale_sec
        self.proc = None
        self.started_at = 0.0
        self.crashes = []
        self.next_start = 0.0
        self.quarantined = False
        self._paused = None
        self._stop = threading.Event()
        self._thread = None

    def _spawn_runner(self):
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        return subprocess.Popen([sys.executable, RUNNER], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)

    def _kill_tree(self) -> None:
        if not self.proc:
            return
        try:
            import psutil
            parent = psutil.Process(self.proc.pid)
            for child in parent.children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
            parent.kill()
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None

    def _free_mb(self) -> float:
        try:
            import psutil
            return psutil.virtual_memory().available / 1048576
        except Exception:
            return 10 ** 9

    def _record_crash(self, reason: str) -> None:
        now = time.time()
        self.crashes = [t for t in self.crashes if now - t < 3600] + [now]
        backoff = min(600.0, 2.0 ** len(self.crashes))
        self.next_start = now + backoff
        try:
            from memory.store import log_event, push_inbox
            log_event("worker_restart", {"reason": reason, "crashes_last_hour": len(self.crashes), "backoff_sec": backoff})
            if len(self.crashes) > int(os.getenv("WORKER_MAX_CRASHES", "5")) and not self.quarantined:
                self.quarantined = True
                push_inbox("worker", "My background worker keeps crashing, so I've paused it. Check data/memory.db events when you can.", priority=2)
        except Exception:
            pass

    def set_pause(self) -> bool:
        pause = bool(self.is_speaking_fn() or self.is_busy_fn())
        if pause != self._paused:
            self._paused = pause
            try:
                from memory.store import set_control
                set_control("pause", "1" if pause else "0")
            except Exception:
                pass
        return pause

    def check(self) -> str:
        now = time.time()
        self.set_pause()
        if self.quarantined:
            return "quarantined"
        if self.proc is not None and self._free_mb() < self.ram_floor_mb:
            self._kill_tree()
            self.next_start = now + 120.0
            try:
                from memory.store import log_event
                log_event("worker_killed_ram", {"free_mb": round(self._free_mb())})
            except Exception:
                pass
            return "killed_ram"
        if self.proc is None:
            if now < self.next_start or self._free_mb() < self.ram_floor_mb:
                return "waiting"
            self.proc = self._spawn()
            self.started_at = now
            return "started"
        if self.proc.poll() is not None:
            self.proc = None
            self._record_crash("exited")
            return "exited"
        if now - self.started_at > self.stale_sec:
            try:
                from memory.store import last_beat
                b = last_beat("runner")
            except Exception:
                b = None
            if not b or now - float(b["ts"]) > self.stale_sec:
                self._kill_tree()
                self._record_crash("stale_heartbeat")
                return "restarted_stale"
        return "ok"

    def _loop(self) -> None:
        last_full = 0.0
        while not self._stop.is_set():
            try:
                if time.time() - last_full >= 5.0:
                    self.check()
                    last_full = time.time()
                else:
                    self.set_pause()
            except Exception:
                pass
            self._stop.wait(0.5)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._kill_tree()


_SUPERVISOR = None


def start_supervisor() -> Supervisor | None:
    global _SUPERVISOR
    if os.getenv("WORKERS_ENABLED", "1") != "1":
        return None
    if _SUPERVISOR is None:
        from audio.tts import is_speaking
        from brain import is_busy
        _SUPERVISOR = Supervisor(is_speaking_fn=is_speaking, is_busy_fn=is_busy)
        import atexit
        atexit.register(_SUPERVISOR.stop)
    _SUPERVISOR.start()
    return _SUPERVISOR
