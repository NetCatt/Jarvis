import json
import re
import threading

_ABBREVIATIONS = {
    "e.g", "i.e", "vs", "mr", "mrs", "dr", "prof", "sr", "jr",
    "fig", "approx", "dept", "inc", "ltd", "u.s", "a.m", "p.m",
}
_BOUNDARY = re.compile(r"([.!?]+)([\"')\]]*)(\s+)")
_CLIENT_LOCK = threading.Lock()
_CLIENT = None


class LocalSpeech(str):
    pass


class StreamCut(Exception):
    pass


class SentenceSplitter:
    def __init__(self):
        self._buf = ""

    def feed(self, text: str) -> list[str]:
        if not text:
            return []
        self._buf += text
        out = []
        while True:
            cut = self._find_cut()
            if cut is None:
                break
            sentence = self._buf[:cut].strip()
            self._buf = self._buf[cut:]
            if sentence:
                out.append(sentence)
        return out

    def flush(self) -> list[str]:
        rest = self._buf.strip()
        self._buf = ""
        return [rest] if rest else []

    def _find_cut(self):
        para = self._buf.find("\n\n")
        for m in _BOUNDARY.finditer(self._buf):
            if para != -1 and para < m.start():
                return para + 2
            if m.end() >= len(self._buf):
                return None
            word = re.findall(r"[A-Za-z.]+$", self._buf[: m.start()])
            tail = word[0].lower().rstrip(".") if word else ""
            if m.group(1) == "." and (tail in _ABBREVIATIONS or len(tail) == 1):
                continue
            return m.end()
        if para != -1:
            return para + 2
        return None


class ThinkFilter:
    def __init__(self):
        self._inside = False
        self._carry = ""

    def feed(self, text: str) -> str:
        data = self._carry + (text or "")
        self._carry = ""
        out = []
        while data:
            if self._inside:
                end = data.find("</think>")
                if end == -1:
                    self._carry = data[-8:]
                    return "".join(out)
                data = data[end + 8:]
                self._inside = False
            else:
                orphan = data.find("</think>")
                start = data.find("<think>")
                if orphan != -1 and (start == -1 or orphan < start):
                    out = []
                    data = data[orphan + 8:]
                    continue
                if start == -1:
                    keep = _partial_tag_len(data)
                    out.append(data[: len(data) - keep])
                    self._carry = data[len(data) - keep:]
                    return "".join(out)
                out.append(data[:start])
                data = data[start + 7:]
                self._inside = True
        return "".join(out)


def _partial_tag_len(data: str) -> int:
    for n in range(min(len(data), 6), 0, -1):
        if "<think>".startswith(data[-n:]):
            return n
    return 0


def parse_sse_line(line) -> dict | None:
    if isinstance(line, bytes):
        line = line.decode("utf-8", "replace")
    line = (line or "").strip()
    if not line.startswith("data:"):
        return None
    body = line[5:].strip()
    if not body or body == "[DONE]":
        return {"done": True} if body == "[DONE]" else None
    try:
        return json.loads(body)
    except ValueError:
        return None


def iter_stream_events(lines):
    think = ThinkFilter()
    calls = {}
    for line in lines:
        event = parse_sse_line(line)
        if event is None:
            continue
        if event.get("done"):
            break
        if event.get("error"):
            raise StreamCut(str(event.get("error"))[:200])
        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                yield ("reasoning", reasoning)
            content = delta.get("content")
            if content:
                visible = think.feed(content)
                if visible:
                    yield ("text", visible)
            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index", len(calls))
                slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    args = fn["arguments"]
                    slot["arguments"] += args if isinstance(args, str) else json.dumps(args)
    if calls:
        yield ("tool_calls", [calls[k] for k in sorted(calls)])


def _client():
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            import httpx
            try:
                _CLIENT = httpx.Client(http2=True)
            except Exception:
                _CLIENT = httpx.Client()
        return _CLIENT


def warm(urls: list[str]) -> None:
    def _go():
        for u in urls:
            try:
                _client().head(u, timeout=3.0)
            except Exception:
                pass
    threading.Thread(target=_go, daemon=True).start()


def chat_stream(url: str, payload: dict, headers: dict = None, read_timeout: float = 15.0):
    import httpx
    body = dict(payload)
    body["stream"] = True
    hdrs = {"Content-Type": "application/json", "User-Agent": "Jarvis/1.0"}
    hdrs.update(headers or {})
    timeout = httpx.Timeout(connect=5.0, read=read_timeout, write=10.0, pool=5.0)
    try:
        with _client().stream("POST", url, json=body, headers=hdrs, timeout=timeout) as resp:
            if resp.status_code >= 400:
                detail = resp.read().decode("utf-8", "replace")[:300]
                raise StreamCut(f"HTTP {resp.status_code}: {detail}")
            yield from iter_stream_events(resp.iter_lines())
    except StreamCut:
        raise
    except Exception as exc:
        raise StreamCut(f"{type(exc).__name__}: {exc}") from exc
