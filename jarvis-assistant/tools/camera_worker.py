import base64
import json
import os
import sys
import threading
import time
import cv2
import numpy as np

_FRAME_LOCK = threading.Lock()
_LATEST_FRAME = None
_STOP_EVENT = threading.Event()
_DETECTOR = None
_RECOGNIZER = None
_REC_INPUT = None


def _load_face_models():
    global _DETECTOR, _RECOGNIZER, _REC_INPUT
    if _DETECTOR is not None and _RECOGNIZER is not None:
        return _DETECTOR, _RECOGNIZER
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    det_path = os.path.join(base_dir, "models", "face", "face_detection_yunet_2023mar.onnx")
    q4_path = os.path.join(base_dir, "models", "face", "adaface_ir_18_q4.onnx")
    fp_path = os.path.join(base_dir, "models", "face", "adaface_ir_18.onnx")
    rec_path = q4_path if os.path.isfile(q4_path) else fp_path
    if not (os.path.isfile(det_path) and os.path.isfile(rec_path)):
        return None, None
    _DETECTOR = cv2.FaceDetectorYN.create(det_path, "", (320, 240), 0.7, 0.3, 5000)
    try:
        import onnxruntime as ort
        sess = ort.InferenceSession(rec_path, providers=["CPUExecutionProvider"])
        _REC_INPUT = sess.get_inputs()[0].name
        _RECOGNIZER = sess
    except Exception:
        _RECOGNIZER = cv2.dnn.readNetFromONNX(fp_path)
        _REC_INPUT = None
    return _DETECTOR, _RECOGNIZER


def _extract_face_embeddings(frame) -> list[dict]:
    det, rec = _load_face_models()
    if det is None or rec is None or frame is None:
        return []
    h, w = frame.shape[:2]
    det.setInputSize((w, h))
    _, faces = det.detect(frame)
    if faces is None or len(faces) == 0:
        return []
    out = []
    for f in faces:
        x, y, bw, bh = max(0, int(f[0])), max(0, int(f[1])), max(1, int(f[2])), max(1, int(f[3]))
        crop = frame[y:min(h, y + bh), x:min(w, x + bw)]
        if crop.size == 0:
            continue
        blob = cv2.dnn.blobFromImage(crop, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=False)
        if _REC_INPUT:
            vec = rec.run(None, {_REC_INPUT: blob})[0].flatten().astype(np.float32)
        else:
            rec.setInput(blob)
            vec = rec.forward().flatten().astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-6:
            vec = vec / norm
        out.append({"area": bw * bh, "embedding": [round(float(v), 5) for v in vec.tolist()]})
    out.sort(key=lambda d: d["area"], reverse=True)
    return out


def _stdin_loop(cap, stop_evt: threading.Event) -> None:
    try:
        for line in sys.stdin:
            cmd = line.strip()
            if not cmd:
                continue
            if cmd == "CMD:STOP":
                stop_evt.set()
                break
            if cmd == "CMD:FACES":
                with _FRAME_LOCK:
                    frame = None if _LATEST_FRAME is None else _LATEST_FRAME.copy()
                embs = _extract_face_embeddings(frame)
                sys.stdout.write("FACES:" + json.dumps(embs) + "\n")
                sys.stdout.flush()
                continue
            if cmd == "CMD:FRAME":
                with _FRAME_LOCK:
                    frame = None if _LATEST_FRAME is None else _LATEST_FRAME.copy()
                if frame is None:
                    sys.stdout.write("ERROR:No live frame available yet\n")
                    sys.stdout.flush()
                    continue
                h, w = frame.shape[:2]
                if max(w, h) > 960:
                    scale = 960.0 / max(w, h)
                    frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
                ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if ok:
                    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
                    sys.stdout.write(f"FRAME:{b64}\n")
                else:
                    sys.stdout.write("ERROR:JPEG encode failed\n")
                sys.stdout.flush()
    finally:
        stop_evt.set()


def main() -> None:
    global _LATEST_FRAME
    cam_idx = int(os.getenv("CAMERA_INDEX", "0"))
    preview = os.getenv("CAMERA_PREVIEW", "1") != "0"
    backend = getattr(cv2, "CAP_DSHOW", 0) if os.name == "nt" else 0
    cap = cv2.VideoCapture(cam_idx, backend) if backend else cv2.VideoCapture(cam_idx)
    if not cap.isOpened():
        cap = cv2.VideoCapture(cam_idx)
    if not cap.isOpened():
        sys.stdout.write("ERROR:Unable to open webcam\n")
        sys.stdout.flush()
        sys.exit(1)

    for _ in range(4):
        ok, frame = cap.read()
        if ok and frame is not None:
            with _FRAME_LOCK:
                _LATEST_FRAME = frame
            break
        time.sleep(0.05)

    sys.stdout.write("READY\n")
    sys.stdout.flush()

    t = threading.Thread(target=_stdin_loop, args=(cap, _STOP_EVENT), daemon=True)
    t.start()

    win_name = "Mike's Eyes"
    try:
        while not _STOP_EVENT.is_set():
            ok, frame = cap.read()
            if ok and frame is not None:
                with _FRAME_LOCK:
                    _LATEST_FRAME = frame
                if preview:
                    cv2.imshow(win_name, frame)
                    key = cv2.waitKey(15) & 0xFF
                    if key in (27, ord("q")):
                        break
                    if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
                        break
                else:
                    time.sleep(0.02)
            else:
                time.sleep(0.03)
    finally:
        _STOP_EVENT.set()
        cap.release()
        if preview:
            try:
                cv2.destroyAllWindows()
            except Exception:
                pass


if __name__ == "__main__":
    main()
