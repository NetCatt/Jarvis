import collections
import ctypes
import os
import shutil
import sys
import threading
import time

C_RESET = "\033[0m"
C_AMBER = "\033[38;5;208m"
C_GOLD = "\033[38;5;220m"
C_CYAN = "\033[38;5;51m"
C_RED = "\033[38;5;196m"
C_DIM = "\033[38;5;240m"
C_WHITE = "\033[97m"

_BRAILLE_BARS = ["⣀", "⣤", "⣶", "⣿", "⣾", "⣽", "⣻", "⢿"]
_SPINNERS = ["⣾", "⣽", "⣻", "⢿", "⡿", "⣟", "⣯", "⣷"]
_JP_STATES = {
    "STANDBY": ("待機", C_DIM),
    "LISTENING": ("聴取", C_CYAN),
    "THINKING": ("思考", C_GOLD),
    "SPEAKING": ("発話", C_AMBER),
    "AUTONOMY": ("自律", C_RED),
}


def enable_vt100() -> bool:
    if os.name != "nt":
        return True
    try:
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        return bool(k32.SetConsoleMode(h, mode.value | 0x0004))
    except Exception:
        return False


class RetroHud:
    def __init__(self, enabled: bool = None):
        if enabled is None:
            mode = os.getenv("UI_MODE", "hud").lower()
            enabled = mode == "hud" and sys.stdout.isatty() and "PYTEST_CURRENT_TEST" not in os.environ
        self.enabled = enabled
        self.state = "LISTENING"
        self.stt_node = os.getenv("STT_ENGINE", "groq").upper()
        self.brain_node = "QWEN3.8"
        self.eyes_node = "閉"
        self.auto_node = "自律:ON" if os.getenv("AUTONOMY_ENABLED", "1") == "1" else "自律:OFF"
        self.wave = collections.deque([0] * 18, maxlen=18)
        self._tick = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def set_state(self, state: str) -> None:
        with self._lock:
            self.state = state.upper()

    def set_nodes(self, stt: str = None, brain: str = None, eyes: str = None, auto: str = None) -> None:
        with self._lock:
            if stt is not None:
                self.stt_node = stt
            if brain is not None:
                self.brain_node = brain
            if eyes is not None:
                self.eyes_node = eyes
            if auto is not None:
                self.auto_node = auto

    def push_rms(self, rms: float) -> None:
        lvl = min(7, max(0, int(rms / 350.0)))
        with self._lock:
            self.wave.append(lvl)

    def render_hud_frame(self) -> str:
        with self._lock:
            st = self.state
            wave_str = "".join(_BRAILLE_BARS[v] for v in self.wave)
            spin = _SPINNERS[self._tick % len(_SPINNERS)]
            self._tick += 1
            stt, br, ey, au = self.stt_node, self.brain_node, self.eyes_node, self.auto_node
        jp, col = _JP_STATES.get(st, ("稼働", C_AMBER))
        cols = shutil.get_terminal_size((84, 24)).columns
        w = max(68, min(cols - 1, 86))
        inner = w - 2
        l1_txt = f" MIKE-01 // 自律知性  [{st}:{jp}]  [STT:{stt}]  [BRAIN:{br}]"
        l2_txt = f" MIC:{wave_str}  EYES:{ey}  {au}  PULSE:{spin} "
        bar = "═" * inner
        return (
            f"{C_AMBER}╔{bar}╗{C_RESET}\n"
            f"{C_AMBER}║{col}{l1_txt[:inner]:<{inner}}{C_AMBER}║{C_RESET}\n"
            f"{C_AMBER}║{C_CYAN}{l2_txt[:inner]:<{inner}}{C_AMBER}║{C_RESET}\n"
            f"{C_AMBER}╚{bar}╝{C_RESET}"
        )

    def boot_animation(self) -> None:
        if not self.enabled:
            return
        enable_vt100()
        sys.stdout.write("\033[2J\033[H")
        banner = (
            f"{C_AMBER}╔════════════════════════════════════════════════════════════════════════╗\n"
            f"║ {C_RED}███╗   ███╗██╗██╗  ██╗███████╗{C_AMBER}   {C_CYAN}マイク・ロス // 自律知性システム 起動{C_AMBER} ║\n"
            f"║ {C_RED}████╗ ████║██║██║ ██╔╝██╔════╝{C_AMBER}   {C_GOLD}[SYS: MAGI-09 // VOICE+VISION+CORE]{C_AMBER}  ║\n"
            f"╚════════════════════════════════════════════════════════════════════════╝{C_RESET}\n"
        )
        sys.stdout.write(banner)
        sys.stdout.flush()
        time.sleep(0.35)
        rows = shutil.get_terminal_size((84, 28)).lines
        sys.stdout.write(f"\033[2J\033[5;{rows}r\033[5;1H")
        sys.stdout.flush()

    def start(self) -> None:
        if not self.enabled:
            return
        self.boot_animation()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            frame = self.render_hud_frame()
            sys.stdout.write(f"\0337\033[1;1H{frame}\0338")
            sys.stdout.flush()
            time.sleep(0.1)

    def log_line(self, tag: str, text: str, color: str = C_CYAN) -> None:
        if self.enabled:
            sys.stdout.write(f"\r\033[K{color}[{tag}]{C_RESET} {text}\n")
        else:
            sys.stdout.write(f"\n[{tag}]: {text}\n")
        sys.stdout.flush()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        if self.enabled:
            sys.stdout.write(f"\033[r\033[?25h{C_RESET}\n")
            sys.stdout.flush()
