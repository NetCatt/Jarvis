import os
import re
import threading

import numpy as np

_INTENTS = {
    "pause_music": [
        "pause the music", "stop the song", "kill the music", "shut the music off", "hold the music",
        "pause it", "stop playing", "pause spotify", "music off",
    ],
    "next_track": [
        "next song", "skip this one", "skip it", "play the next track", "change the song",
        "next one please", "skip this track", "move to the next song",
    ],
    "prev_track": [
        "previous song", "go back a song", "play the last song again", "back one track",
        "previous track please", "replay the previous song",
    ],
    "volume_up": [
        "turn it up", "louder please", "volume up", "raise the volume", "make it louder", "crank it up",
    ],
    "volume_down": [
        "turn it down", "quieter please", "volume down", "lower the volume", "make it quieter", "too loud",
    ],
    "get_volume": ["what's the volume at", "how loud is it", "current volume level", "check the volume level"],
    "now_playing": [
        "what song is this", "what's playing right now", "who sings this", "name of this song",
        "what am i listening to", "which track is on",
    ],
    "agenda_today": [
        "what's on my plate today", "what do i have today", "my tasks for today", "today's to do list",
        "what's on my agenda", "read me my tasks",
    ],
    "list_timers": ["how long is left on my timer", "any timers running", "show my timers", "time left on the timer"],
    "cancel_timer": ["cancel the timer", "stop my timer", "kill the timer", "turn off the timer"],
}
_MAX_WORDS = 8
_MULTI_CLAUSE = re.compile(r"\b(and|then|also|but|after that)\b|[,;?].+\w")


def _run_intent(name: str) -> str:
    if name == "pause_music":
        from tools.media import pause_music
        return pause_music()
    if name == "next_track":
        from tools.media import next_track
        return next_track()
    if name == "prev_track":
        from tools.media import prev_track
        return prev_track()
    if name == "volume_up":
        from tools.media import change_volume
        return change_volume(10)
    if name == "volume_down":
        from tools.media import change_volume
        return change_volume(-10)
    if name == "get_volume":
        from tools.media import get_volume
        return get_volume()
    if name == "now_playing":
        from tools.os_context import os_context
        return os_context("now_playing")
    if name == "agenda_today":
        from tools.tasks import list_agenda
        return list_agenda(when="today")
    if name == "list_timers":
        from tools.daily import list_timers
        return list_timers()
    if name == "cancel_timer":
        from tools.daily import cancel_timer
        return cancel_timer()
    return ""


class Router:
    def __init__(self, encode=None, threshold: float = None, margin: float = 0.05, runner=None):
        self._encode = encode
        self._threshold = float(os.getenv("ROUTER_THRESHOLD", "0.82")) if threshold is None else threshold
        self._margin = margin
        self._runner = runner or _run_intent
        self._lock = threading.Lock()
        self._intent_names = None
        self._intent_vecs = None
        self._tool_cache = {}
        self.last_match = None

    def _encoder(self):
        if self._encode is None:
            from model2vec import StaticModel
            model = StaticModel.from_pretrained(os.getenv("EMBEDDING_MODEL", "minishlab/potion-base-8M"))
            self._encode = lambda texts: np.asarray(model.encode(list(texts)), dtype=np.float32)
        return self._encode

    def _unit(self, texts) -> np.ndarray:
        vecs = np.asarray(self._encoder()(list(texts)), dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-8
        return vecs / norms

    def _ensure_intents(self):
        with self._lock:
            if self._intent_vecs is not None:
                return
            names, phrases = [], []
            for name, examples in _INTENTS.items():
                for ex in examples:
                    names.append(name)
                    phrases.append(ex)
            self._intent_names = names
            self._intent_vecs = self._unit(phrases)

    def match(self, text: str) -> tuple[str | None, float]:
        clean = re.sub(r"\s+", " ", (text or "").lower()).strip(" .!")
        if not clean or len(clean.split()) > _MAX_WORDS or _MULTI_CLAUSE.search(clean):
            return None, 0.0
        self._ensure_intents()
        q = self._unit([clean])[0]
        sims = self._intent_vecs @ q
        best = {}
        for name, s in zip(self._intent_names, sims):
            best[name] = max(best.get(name, -1.0), float(s))
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        top_name, top_score = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else -1.0
        if top_score >= self._threshold and top_score - second >= self._margin:
            return top_name, top_score
        return None, top_score

    def route(self, text: str) -> str | None:
        name, score = self.match(text)
        self.last_match = (name, score)
        if not name:
            return None
        return self._runner(name)

    def select_tools(self, text: str, tools: list[dict], k: int = 8, always: tuple = ()) -> list[dict]:
        if len(tools) <= k:
            return tools
        key = tuple(t["function"]["name"] for t in tools)
        if key not in self._tool_cache:
            descs = [f"{t['function']['name'].replace('_', ' ')}: {t['function'].get('description', '')}" for t in tools]
            self._tool_cache[key] = self._unit(descs)
        q = self._unit([text or ""])[0]
        sims = self._tool_cache[key] @ q
        order = list(np.argsort(-sims))
        chosen = [i for i in order[:k]]
        for i, t in enumerate(tools):
            if t["function"]["name"] in always and i not in chosen:
                chosen.append(i)
        return [tools[i] for i in sorted(chosen)]


_ROUTER = None


def get_router() -> Router | None:
    global _ROUTER
    if os.getenv("ROUTER_ENABLED", "1") != "1":
        return None
    if _ROUTER is None:
        _ROUTER = Router()
    return _ROUTER


def safe_route(text: str) -> str | None:
    router = get_router()
    if router is None:
        return None
    try:
        return router.route(text)
    except Exception:
        return None


def safe_select_tools(text: str, tools: list[dict], k: int = 8, always: tuple = ()) -> list[dict]:
    router = get_router()
    if router is None:
        return tools
    try:
        return router.select_tools(text, tools, k=k, always=always)
    except Exception:
        return tools
