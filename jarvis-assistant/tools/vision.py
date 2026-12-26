import atexit
import base64
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.request

_CAM_PROC = None
_CAM_LOCK = threading.Lock()


def _cleanup_camera() -> None:
    close_camera()


atexit.register(_cleanup_camera)


def _face_db_path() -> str:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.getenv("FACE_EMBEDDINGS_PATH", os.path.join(base_dir, "data", "face_embeddings.json"))


def _load_face_db() -> dict:
    path = _face_db_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_face_db(db: dict) -> None:
    path = _face_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f)


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return dot / (na * nb)


def _start_camera_worker() -> tuple[bool, str]:
    global _CAM_PROC
    with _CAM_LOCK:
        if _CAM_PROC is not None and _CAM_PROC.poll() is None:
            return True, ""
        worker_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "camera_worker.py")
        if not os.path.isfile(worker_script):
            return False, "Camera worker missing."
        env = os.environ.copy()
        try:
            proc = subprocess.Popen(
                [sys.executable, "-u", worker_script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
        except Exception as exc:
            return False, f"Failed to launch camera worker: {exc}"

        deadline = time.time() + 8.0
        err_msg = "Camera timed out opening."
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            line = proc.stdout.readline()
            if not line:
                time.sleep(0.02)
                continue
            txt = line.decode("utf-8", errors="replace").strip()
            if txt == "READY":
                _CAM_PROC = proc
                return True, ""
            if txt.startswith("ERROR:"):
                err_msg = txt[6:].strip()
                break
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return False, err_msg


def open_camera(**_kwargs) -> str:
    ok, err = _start_camera_worker()
    if ok:
        return "My eyes are open now, Fas."
    return f"I couldn't open the camera, Fas: {err}"


def close_camera(**_kwargs) -> str:
    global _CAM_PROC
    with _CAM_LOCK:
        proc = _CAM_PROC
        _CAM_PROC = None
    if proc is None:
        return "My eyes were already closed, Fas."
    try:
        if proc.poll() is None:
            if proc.stdin:
                proc.stdin.write(b"CMD:STOP\n")
                proc.stdin.flush()
            proc.wait(timeout=1.5)
    except Exception:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return "Closed my eyes, Fas."


def _worker_cmd(cmd: str, prefix: str, timeout_sec: float = 3.0) -> str | None:
    with _CAM_LOCK:
        proc = _CAM_PROC
    if proc is None or proc.poll() is not None:
        ok, _ = _start_camera_worker()
        if not ok:
            return None
        with _CAM_LOCK:
            proc = _CAM_PROC
    if proc is None or proc.poll() is not None or not proc.stdin or not proc.stdout:
        return None
    try:
        proc.stdin.write((cmd + "\n").encode("utf-8"))
        proc.stdin.flush()
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                time.sleep(0.01)
                continue
            txt = line.decode("utf-8", errors="replace").strip()
            if txt.startswith(prefix):
                return txt[len(prefix):]
            if txt.startswith("ERROR:"):
                return None
    except Exception:
        return None
    return None


def _read_live_frame_jpeg() -> bytes | None:
    raw = _worker_cmd("CMD:FRAME", "FRAME:")
    return base64.b64decode(raw) if raw else None


def _match_faces_summary() -> str:
    raw = _worker_cmd("CMD:FACES", "FACES:", timeout_sec=3.0)
    if not raw:
        return ""
    try:
        faces = json.loads(raw)
    except Exception:
        return ""
    if not faces:
        return "Faces detected: 0."
    db = _load_face_db()
    thresh = float(os.getenv("FACE_MATCH_THRESHOLD", "0.38"))
    recognized = []
    unknown = 0
    for f in faces:
        emb = f.get("embedding") or []
        best_name, best_sim = None, thresh
        for name, ref_emb in db.items():
            sim = _cosine_sim(emb, ref_emb)
            if sim > best_sim:
                best_sim = sim
                best_name = name
        if best_name:
            recognized.append(best_name)
        else:
            unknown += 1
    parts = [f"Faces detected: {len(faces)}"]
    if recognized:
        parts.append("Recognized: " + ", ".join(recognized))
    if unknown:
        parts.append(f"Unrecognized: {unknown}")
    return " | ".join(parts)


def enroll_face(name: str = "Fas", **_kwargs) -> str:
    clean_name = (name or "Fas").strip() or "Fas"
    with _CAM_LOCK:
        was_open = _CAM_PROC is not None and _CAM_PROC.poll() is None
    try:
        raw = _worker_cmd("CMD:FACES", "FACES:", timeout_sec=4.0)
        if not raw:
            return "I couldn't access the live camera to scan your face, Fas."
        faces = json.loads(raw)
        if not faces:
            return "I don't see any face clearly in the camera frame right now, Fas."
        db = _load_face_db()
        db[clean_name] = faces[0]["embedding"]
        _save_face_db(db)
        return f"Got it, Fas — I've remembered {clean_name}'s face from the live feed."
    finally:
        if not was_open:
            close_camera()


def recognize_faces(**_kwargs) -> str:
    with _CAM_LOCK:
        was_open = _CAM_PROC is not None and _CAM_PROC.poll() is None
    try:
        summary = _match_faces_summary()
        return summary or "No faces detected in front of the camera right now, Fas."
    finally:
        if not was_open:
            close_camera()


def _analyze_jpeg_with_vlm(jpeg_bytes: bytes, question: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        models = [
            os.getenv("GEMINI_VISION_MODEL", os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")),
            os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview"),
        ]
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        prompt = f"Describe concisely and completely in natural spoken English to answer: {question}"
        payload = json.dumps({
            "contents": [{
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                    {"text": prompt},
                ],
            }],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1024},
        }).encode("utf-8")
        v_timeout = float(os.getenv("GEMINI_VISION_TIMEOUT_SEC", "10.0"))
        for model in dict.fromkeys(models):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=v_timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    ans = data.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "").strip()
                    if ans:
                        return ans
            except Exception:
                continue

    try:
        from local_brain import query_local_vlm
        local_ans = query_local_vlm(jpeg_bytes, question)
        if local_ans:
            return local_ans
    except Exception:
        pass
    return "I can't analyze the image right now, Fas — neither cloud vision nor local VLM responded."


def see_camera(question: str = "Describe what you see concisely.", **_kwargs) -> str:
    with _CAM_LOCK:
        was_open = _CAM_PROC is not None and _CAM_PROC.poll() is None
    try:
        jpeg_bytes = _read_live_frame_jpeg()
        if not jpeg_bytes:
            return "I couldn't read a live frame from the webcam, Fas."
        face_info = _match_faces_summary()
        vlm_ans = _analyze_jpeg_with_vlm(jpeg_bytes, question)
        return f"[{face_info}] {vlm_ans}" if face_info else vlm_ans
    finally:
        if not was_open:
            close_camera()


def see_screen(question: str = "Describe what is on my screen right now and help with it.", **_kwargs) -> str:
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        if img.width > 1280:
            ratio = 1280.0 / img.width
            img = img.resize((1280, max(1, int(img.height * ratio))))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=80)
        jpeg_bytes = buf.getvalue()
    except Exception as exc:
        return f"I couldn't capture the screen cleanly, Fas: {exc}"
    return _analyze_jpeg_with_vlm(jpeg_bytes, question)


def ask_clarification(question: str, **_kwargs) -> str:
    clean = (question or "").strip()
    return clean or "Could you clarify what you want me to do, Fas?"
