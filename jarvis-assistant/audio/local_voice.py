import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCK = threading.Lock()
_ENGINE = None
_FIXED: dict[str, tuple] = {}
_READY: dict[str, Future] = {}
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mike-voice")
_SPEEDS = {"urgent": 1.12, "witty": 1.04, "collaborative": 0.97, "empathetic": 0.94}


def _paths() -> tuple[str, str]:
    model = os.getenv("LOCAL_VOICE_MODEL_PATH", "").strip() or os.path.join(_ROOT, "models", "voice", "kokoro-v1.0.onnx")
    voice = os.getenv("LOCAL_VOICE_PATH", "").strip() or os.path.join(_ROOT, "data", "ross.npy")
    return model, voice


def available() -> bool:
    return all(os.path.exists(p) for p in _paths())


def _load():
    global _ENGINE
    if _ENGINE is None:
        import numpy as np
        import onnxruntime as rt
        from kokoro_onnx import Kokoro
        model, voice = _paths()
        opts = rt.SessionOptions()
        opts.intra_op_num_threads = int(os.getenv("LOCAL_VOICE_THREADS", "2"))
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", os.getenv("LOCAL_VOICE_SPIN", "0"))
        session = rt.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
        import espeakng_loader
        from misaki import en, espeak
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
        speller = en.G2P(trf=False, british=False, fallback=espeak.EspeakFallback(british=False))
        speller.lexicon.golds.update({"Fas": "fˈæs"})
        _ENGINE = (Kokoro.from_session(session, voice), np.load(voice), speller)
    return _ENGINE


def _synth(text: str, emotion: str):
    engine, voice, speller = _load()
    sounds, _ = speller(text)
    return engine.create(sounds, voice=voice, speed=_SPEEDS.get(emotion, 1.0), is_phonemes=True)


def prepare(text: str, emotion: str = "focused") -> Future:
    with _LOCK:
        if text not in _READY:
            _READY[text] = _POOL.submit(_synth, text, emotion)
        return _READY[text]


def is_fixed(text: str) -> bool:
    return text in _FIXED


def take(text: str, emotion: str = "focused"):
    if text in _FIXED:
        return _FIXED[text]
    job = prepare(text, emotion)
    try:
        return job.result(timeout=60)
    finally:
        with _LOCK:
            _READY.pop(text, None)


def drop_pending() -> None:
    with _LOCK:
        for job in _READY.values():
            job.cancel()
        _READY.clear()


def preload() -> None:
    def _go():
        line = os.getenv("FILLER_LINE", "Let me think.").strip()
        if line and line not in _FIXED:
            _FIXED[line] = _synth(line, "focused")
    if available():
        _POOL.submit(_go)
