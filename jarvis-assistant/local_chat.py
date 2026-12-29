import contextlib
import datetime
import json
import os
import re
import threading

_SPECIAL = re.compile(r"<\|[^>]*\|>|</?think>")
_RECALL_CUES = re.compile(r"\b(?:remember|last time|yesterday|earlier|before|we (?:talked|said|decided|did)|i told you|again)\b", re.IGNORECASE)
_END = "<|im_end|>\n"
_OPEN_REPLY = "<|im_start|>assistant\n<think>\n\n</think>\n\n"


def _safe(text: str) -> str:
    return _SPECIAL.sub("", text or "").strip()


def _user(text: str) -> str:
    return f"<|im_start|>user\n{_safe(text)}{_END}{_OPEN_REPLY}"


def _joined(parts: list) -> list | str:
    out = []
    for p in parts:
        if isinstance(p, str) and out and isinstance(out[-1], str):
            out[-1] += p
        else:
            out.append(p)
    return out[0] if len(out) == 1 and isinstance(out[0], str) else out


def _size(part) -> int:
    return 1 if isinstance(part, int) else len(part) // 3 + 1


class LocalChat:
    def __init__(self):
        self.lock = threading.RLock()
        self.session = None
        self.system = []
        self.turns = []

    def _system_text(self) -> str:
        from lead.prompts import LOCAL_CHAT_PROMPT
        from memory.store import top_facts
        lines = [LOCAL_CHAT_PROMPT, f"Today is {datetime.date.today():%A %d %B %Y}."]
        from growth import identity
        lines += [_safe(line)[:420] for line in identity()]
        facts = [f"{f['predicate']}: {f['value']}" for f in top_facts("Fas", limit=6)]
        if facts:
            lines.append("What you know about Fas: " + _safe("; ".join(facts))[:500] + ".")
        return "<|im_start|>system\n" + "\n".join(lines) + _END

    def open(self, session_id: str) -> None:
        with self.lock:
            if self.session == session_id:
                return
            from memory.store import recent_turns
            self.session = session_id
            self.system = [self._system_text()]
            self.turns = []
            asked = None
            for row in recent_turns(session_id, n=6):
                if row["role"] == "user":
                    asked = row["text"]
                elif asked:
                    self.turns.append([_user(asked), _safe(row["text"])[:600] + _END])
                    asked = None

    def note(self, session_id: str, user_text: str, reply: str) -> None:
        with self.lock:
            if self.session == session_id:
                self.turns.append([_user(user_text), _safe(reply)[:600] + _END])

    def tokens(self) -> int:
        return sum(_size(p) for t in [self.system, *self.turns] for p in t)

    def trim(self) -> bool:
        with self.lock:
            if self.tokens() <= int(os.getenv("LOCAL_CHAT_MAX_TOKENS", "2600")):
                return False
            self.system = [self._system_text()]
            floor = int(os.getenv("LOCAL_CHAT_KEEP_TOKENS", "900"))
            while len(self.turns) > 1 and self.tokens() > floor:
                self.turns.pop(0)
            return True

    def prompt(self) -> list:
        with self.lock:
            return [p for t in [self.system, *self.turns] for p in t]

    def _recall(self, user_text: str) -> str:
        if not _RECALL_CUES.search(user_text):
            return ""
        from memory.retrieval import recall
        found = recall(user_text, session_id=self.session, k=2, max_chars=300)
        return " ".join(_safe(s) for s in found if s)

    def stream(self, target: dict, session_id: str, user_text: str):
        self.open(session_id)
        memory = self._recall(user_text)
        asked = _user(f"{user_text}\n(From memory: {memory})" if memory else user_text)
        body = {
            "prompt": _joined(self.prompt() + [asked]),
            "n_predict": target["max_tokens"],
            "temperature": float(os.getenv("LOCAL_CHAT_TEMPERATURE", "0.4")),
            "top_p": 0.9,
            "min_p": 0.05,
            "cache_prompt": True,
            "return_tokens": True,
        }
        ids, said = [], []
        try:
            with contextlib.closing(_events(target["base"] + "/completion", body, target["read_timeout"])) as events:
                for event in events:
                    text = event.get("content") or ""
                    if _SPECIAL.search(text):
                        break
                    ids.extend(event.get("tokens") or [])
                    if text:
                        said.append(text)
                        yield text
        finally:
            if said:
                with self.lock:
                    if self.session == session_id:
                        self.turns.append([asked, *(ids or ["".join(said)]), _END])

    def preread(self, base: str) -> None:
        self.trim()
        body = {"prompt": _joined(self.prompt()), "n_predict": 0, "cache_prompt": True}
        for _ in _events(base + "/completion", body, 120.0):
            pass


def _events(url: str, body: dict, read_timeout: float):
    import httpx
    from streaming import StreamCut, _client, parse_sse_line
    timeout = httpx.Timeout(connect=5.0, read=read_timeout, write=10.0, pool=5.0)
    try:
        with _client().stream("POST", url, json={**body, "stream": True}, timeout=timeout) as resp:
            if resp.status_code >= 400:
                raise StreamCut(f"HTTP {resp.status_code}: {resp.read().decode('utf-8', 'replace')[:200]}")
            for line in resp.iter_lines():
                event = parse_sse_line(line)
                if not event:
                    continue
                if event.get("error"):
                    raise StreamCut(str(event["error"])[:200])
                yield event
                if event.get("stop"):
                    return
    except StreamCut:
        raise
    except httpx.HTTPError as exc:
        raise StreamCut(f"{type(exc).__name__}: {exc}") from exc


CHAT = LocalChat()


def preread_async(base: str) -> None:
    def _go():
        try:
            CHAT.preread(base)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True).start()
