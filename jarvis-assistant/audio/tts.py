import json
import os
import queue
import re
import subprocess
import threading
import urllib.request
import sounddevice as sd

from audio import local_voice
from net import online
from streaming import LocalSpeech

_SPEAKING_LOCK = threading.Lock()
_IS_SPEAKING = False
_STOP_SPEAKING = threading.Event()
_SPEAK_THREAD = None
_SPEAK_GEN = 0

_STREAM_CANCEL = 0
_STREAMS_ACTIVE = 0
_STREAM_LOCK = threading.Lock()

def is_speaking() -> bool:
    global _IS_SPEAKING
    return _IS_SPEAKING or _STREAMS_ACTIVE > 0

class SpeechStream:
    def __init__(self, emotion: str = "focused", chunk_chars: int = None):
        global _STREAMS_ACTIVE
        stop_speaking()
        self._emotion = emotion
        self._limit = chunk_chars or int(os.getenv("SPEECH_CHUNK_CHARS", "300"))
        self._q = queue.Queue()
        self._cancel_at = _STREAM_CANCEL
        self._first = True
        self._started = False
        self._waiting = []
        self._lock = threading.Lock()
        with _STREAM_LOCK:
            _STREAMS_ACTIVE += 1
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, text: str) -> None:
        if text and text.strip():
            item = LocalSpeech(text.strip()) if isinstance(text, LocalSpeech) or not _cloud_voice() else text.strip()
            if not isinstance(item, LocalSpeech):
                self._q.put(item)
                return
            if local_voice.is_fixed(item):
                self._q.put(item)
                return
            pieces = _breaths(str(item), 160 if self._started else 80)
            if not self._started and local_voice.available():
                local_voice.prepare(pieces[0], self._emotion)
            self._started = True
            with self._lock:
                self._waiting.extend(pieces)
            for piece in pieces:
                self._q.put(LocalSpeech(piece))

    def close(self) -> None:
        if local_voice.available() and not self.cancelled():
            with self._lock:
                for piece in self._waiting:
                    local_voice.prepare(piece, self._emotion)
        self._q.put(None)

    def wait(self, timeout: float = None) -> None:
        self._thread.join(timeout)

    def cancelled(self) -> bool:
        return self._cancel_at != _STREAM_CANCEL

    def _run(self) -> None:
        global _STREAMS_ACTIVE
        try:
            done = False
            while not done:
                item = self._q.get()
                if item is None or self.cancelled():
                    break
                if isinstance(item, LocalSpeech):
                    self._first = False
                    with self._lock:
                        if item in self._waiting:
                            self._waiting.remove(item)
                    speak(item, emotion=self._emotion)
                    continue
                chunk = [item]
                held = None
                if not self._first:
                    size = len(item)
                    while size < self._limit:
                        try:
                            nxt = self._q.get_nowait()
                        except queue.Empty:
                            break
                        if nxt is None:
                            done = True
                            break
                        if isinstance(nxt, LocalSpeech):
                            held = nxt
                            break
                        chunk.append(nxt)
                        size += len(nxt) + 1
                self._first = False
                speak(" ".join(chunk), emotion=self._emotion)
                if held and not self.cancelled():
                    speak(held, emotion=self._emotion)
                if self.cancelled():
                    break
        finally:
            with _STREAM_LOCK:
                _STREAMS_ACTIVE -= 1

def stop_speaking() -> None:
    global _IS_SPEAKING, _SPEAK_GEN, _STREAM_CANCEL
    with _SPEAKING_LOCK:
        _SPEAK_GEN += 1
        _IS_SPEAKING = False
        _STREAM_CANCEL += 1
    _STOP_SPEAKING.set()
    local_voice.drop_pending()

def _chunk_speech_text(text: str, limit: int = 320) -> list[str]:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if len(clean) <= limit:
        return [clean] if clean else []
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    chunks, cur = [], ""
    for s in sentences:
        if cur and len(cur) + 1 + len(s) > limit:
            chunks.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip() if cur else s
    if cur:
        chunks.append(cur)
    return chunks

def _breaths(text: str, limit: int) -> list[str]:
    out = []
    while len(text) > limit:
        cut = re.search(r"^.{30,}?[,;:]\s(?=.{30})", text)
        if not cut:
            break
        out.append(text[:cut.end()].strip())
        text = text[cut.end():].strip()
    return out + [text]


def _cloud_voice() -> bool:
    return bool(os.getenv("FISH_AUDIO_KEY") and os.getenv("FISH_AUDIO_MODEL_ID")) and online()


def _speak_local(text: str, emotion: str = "focused") -> bool:
    if not local_voice.available():
        return False
    parts = [text.strip()]
    for part in parts:
        local_voice.prepare(part, emotion)
    with sd.OutputStream(samplerate=24000, channels=1, dtype="float32") as stream:
        for part in parts:
            if _STOP_SPEAKING.is_set():
                break
            audio, _ = local_voice.take(part, emotion)
            for i in range(0, len(audio), 2400):
                if _STOP_SPEAKING.is_set():
                    stream.abort()
                    return True
                stream.write(audio[i:i + 2400].reshape(-1, 1))
    return True


def _open_fish(req):
    wait = float(os.getenv("FISH_TIMEOUT_SEC", "10"))
    try:
        return urllib.request.urlopen(req, timeout=wait)
    except OSError:
        if _STOP_SPEAKING.is_set():
            raise
        return urllib.request.urlopen(req, timeout=wait)


def _speak_fish_stream(text: str, emotion: str = "focused") -> bool:
    key = os.getenv("FISH_AUDIO_KEY")
    mid = os.getenv("FISH_AUDIO_MODEL_ID")
    if not key or not mid:
        return False
    sample_rate = 24000
    speed = 1.15 if emotion == "urgent" else 0.95 if emotion in ("collaborative", "empathetic") else 1.05 if emotion == "witty" else 1.0
    parts = _chunk_speech_text(text)
    if not parts:
        return False
    with sd.RawOutputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
        carry = b""
        for part in parts:
            if _STOP_SPEAKING.is_set():
                break
            payload = json.dumps({
                "text": part,
                "reference_id": mid,
                "format": "pcm",
                "sample_rate": sample_rate,
                "latency": "balanced",
                "prosody": {"speed": speed, "volume": 0},
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.fish.audio/v1/tts",
                data=payload,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "model": "s2.1-pro-free",
                },
            )
            with _open_fish(req) as resp:
                while not _STOP_SPEAKING.is_set():
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    data = carry + chunk
                    rem = len(data) % 2
                    if rem:
                        carry = data[-rem:]
                        data = data[:-rem]
                    else:
                        carry = b""
                    if data and not _STOP_SPEAKING.is_set():
                        stream.write(data)
        if _STOP_SPEAKING.is_set():
            try:
                stream.abort()
            except Exception:
                pass
        else:
            stream.stop()
    return True

def _speak_sapi(text: str, emotion: str = "focused") -> None:
    rate = 2 if emotion == "urgent" else -1 if emotion == "collaborative" else 1 if emotion == "inquisitive" else 0
    clean = text.replace("'", " ").replace('"', " ")
    cmd = f"Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate = {rate}; $s.Speak('{clean}')"
    subprocess.run(["powershell", "-Command", cmd], capture_output=True)

def speak(text: str, emotion: str = "focused") -> None:
    global _IS_SPEAKING, _SPEAK_GEN
    if not text or not text.strip():
        return
    _STOP_SPEAKING.clear()
    with _SPEAKING_LOCK:
        _SPEAK_GEN += 1
        my_gen = _SPEAK_GEN
        _IS_SPEAKING = True
    try:
        try:
            if not isinstance(text, LocalSpeech) and _cloud_voice() and _speak_fish_stream(text, emotion=emotion):
                return
        except Exception:
            pass
        if _STOP_SPEAKING.is_set():
            return
        try:
            if _speak_local(text, emotion=emotion):
                return
        except Exception:
            pass
        if _STOP_SPEAKING.is_set():
            return
        try:
            _speak_sapi(text, emotion=emotion)
        except Exception:
            pass
    finally:
        with _SPEAKING_LOCK:
            if my_gen == _SPEAK_GEN:
                _IS_SPEAKING = False

def speak_async(text: str, emotion: str = "focused") -> threading.Thread | None:
    global _SPEAK_THREAD
    if not text or not text.strip():
        return None
    stop_speaking()
    if _SPEAK_THREAD and _SPEAK_THREAD.is_alive():
        _SPEAK_THREAD.join(timeout=0.35)
    t = threading.Thread(target=speak, args=(text, emotion), daemon=True)
    _SPEAK_THREAD = t
    t.start()
    return t

def check_barge_in(audio_q, preroll, barge_buf, barge_hits: int, noise_floor: float, barge_min_rms: float, rms_fn) -> tuple[bool, int]:
    if os.getenv("ENABLE_BARGE_IN", "0") != "1":
        audio_q.clear()
        return False, 0
    thresh = max(barge_min_rms, noise_floor * 3.5)
    while audio_q and is_speaking():
        f = audio_q.popleft()
        barge_buf.append(f)
        barge_hits = barge_hits + 1 if rms_fn(f) >= thresh else 0
        if barge_hits >= 4:
            stop_speaking()
            preroll.extend(barge_buf)
            barge_buf.clear()
            return True, 0
    return False, barge_hits
