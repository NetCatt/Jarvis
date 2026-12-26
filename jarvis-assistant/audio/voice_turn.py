import os
import threading

from audio.tts import SpeechStream, speak_async


def _legacy(text: str, session_id: str) -> str:
    from brain import process_turn
    return process_turn(text, session_id=session_id)


def respond_and_speak(text: str, session_id: str, fallback=None, on_sentence=None, typed: bool = False) -> str:
    fallback = fallback or _legacy
    if os.getenv("STREAM_REPLIES", "1") != "1":
        reply = fallback(text, session_id=session_id)
        speak_async(reply)
        return reply
    from brain import converse_stream
    stream = SpeechStream()
    lock = threading.Lock()
    state = {"first": False}
    filler = os.getenv("FILLER_LINE", "Let me think.").strip()

    def _fill():
        with lock:
            if not state["first"] and filler:
                stream.put(filler)

    timer = threading.Timer(float(os.getenv("FILLER_AFTER_SEC", "1.2")), _fill)
    timer.daemon = True
    timer.start()
    parts = []
    try:
        for sentence in converse_stream(session_id, text, typed=typed):
            with lock:
                state["first"] = True
            timer.cancel()
            parts.append(sentence)
            stream.put(sentence)
            if on_sentence:
                on_sentence(sentence)
    except Exception:
        if not parts:
            reply = fallback(text, session_id=session_id)
            parts.append(reply)
            stream.put(reply)
    finally:
        timer.cancel()
        stream.close()
    return " ".join(parts).strip() or "Done."


def warm_up() -> None:
    try:
        from brain import warm_brain
        warm_brain()
    except Exception:
        pass
    try:
        from workers.supervisor import start_supervisor
        start_supervisor()
    except Exception:
        pass
    if os.getenv("CHAT_UI", "1") == "1":
        try:
            from ui.chat_server import start_chat_server
            url = start_chat_server()
            if url:
                print(f"[Mike] Chat page: {url}")
        except Exception:
            pass
