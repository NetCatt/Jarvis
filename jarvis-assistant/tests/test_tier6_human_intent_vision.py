import base64
import io
import json
import os
import sys
import urllib.error


def test_live_camera_worker_zero_disk_and_offline_vlm_fallback(monkeypatch, tmp_path):
    from PIL import Image
    import local_brain
    import tools.vision as vision

    sample = Image.new("RGB", (64, 48), (12, 34, 56))
    jbuf = io.BytesIO()
    sample.save(jbuf, format="JPEG")
    fake_jpg = jbuf.getvalue()
    b64_jpg = base64.b64encode(fake_jpg).decode("ascii")

    sent_cmds = []

    class FakePipeIn:
        def __init__(self, q):
            self.q = q
        def write(self, data):
            txt = data.decode("utf-8")
            sent_cmds.append(txt)
            if txt.strip() == "CMD:FRAME":
                self.q.append(f"FRAME:{b64_jpg}\n".encode("ascii"))
            elif txt.strip() == "CMD:FACES":
                self.q.append(b"FACES:[]\n")
        def flush(self):
            pass

    class FakePipeOut:
        def __init__(self, q):
            self.q = q
        def readline(self):
            return self.q.pop(0) if self.q else b""

    class FakeProc:
        def __init__(self, *a, **k):
            q = [b"READY\n"]
            self.stdin = FakePipeIn(q)
            self.stdout = FakePipeOut(q)
            self.stderr = io.BytesIO()
            self._rc = None
        def poll(self):
            return self._rc
        def wait(self, timeout=None):
            self._rc = 0
            return 0
        def terminate(self):
            self._rc = 0
        def kill(self):
            self._rc = -9

    monkeypatch.setattr("subprocess.Popen", FakeProc)
    vision._CAM_PROC = None
    assert "open" in vision.open_camera().lower()
    assert "cv2" not in sys.modules

    monkeypatch.setenv("GEMINI_API_KEY", "test_gem")
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5.0: io.BytesIO(json.dumps({
        "candidates": [{"content": {"parts": [{"text": "I see your desk, Fas."}]}}]
    }).encode("utf-8")))
    assert "desk" in vision.see_camera("what do you see?").lower()

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5.0: (_ for _ in ()).throw(urllib.error.URLError("offline")))
    captured_vlm = {}
    monkeypatch.setattr(local_brain, "query_local_vlm", lambda jb, q: captured_vlm.setdefault("bytes", jb) and "Offline VLM sees Fas.")
    assert "Offline VLM" in vision.see_camera("who is there?")
    assert captured_vlm["bytes"] == fake_jpg
    assert list(tmp_path.iterdir()) == []

    assert "closed" in vision.close_camera().lower()
    assert "CMD:FRAME\n" in sent_cmds and "CMD:STOP\n" in sent_cmds

    vision._CAM_PROC = None
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5.0: io.BytesIO(json.dumps({
        "candidates": [{"content": {"parts": [{"text": "Quick glance done."}]}}]
    }).encode("utf-8")))
    assert "Quick glance" in vision.see_camera("quick look")
    assert vision._CAM_PROC is None


def test_windows_camera_app_mapping_and_screen_vision(monkeypatch):
    from PIL import Image
    import tools.apps as apps
    import tools.vision as vision

    launched = []
    monkeypatch.setattr("os.startfile", lambda target: launched.append(target))
    res = apps.open_app("windows camera")
    assert "Opened windows camera" in res
    assert launched == ["microsoft.windows.camera:"]

    monkeypatch.setenv("GEMINI_API_KEY", "test_gem")
    monkeypatch.setattr(Image, "frombytes", Image.frombytes)
    import PIL.ImageGrab as ig
    monkeypatch.setattr(ig, "grab", lambda: Image.new("RGB", (1920, 1080), (50, 50, 50)))
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=5.0: io.BytesIO(json.dumps({
        "candidates": [{"content": {"parts": [{"text": "Your VS Code editor is open."}]}}]
    }).encode("utf-8")))
    assert "VS Code" in vision.see_screen("what is on screen?")


def test_human_idiom_and_clarification_loop(monkeypatch, temp_db):
    import brain
    import tools.vision as vision

    assert "ask_clarification" in brain.TOOL_MAP
    assert "open_camera" in brain.TOOL_MAP
    assert "see_camera" in brain.TOOL_MAP
    assert brain._is_system_intent("open your eyes")
    assert brain._is_system_intent("way too quiet")

    monkeypatch.setenv("ROUTING_MODE", "groq_hybrid")
    monkeypatch.setenv("GROQ_API_KEY", "test_key")

    step = {"turn": 0}
    def fake_groq(messages, tools=None, model=None, max_tokens=1024):
        step["turn"] += 1
        user_msg = messages[-1]["content"].lower()
        if "open your eyes" in user_msg:
            return {"choices": [{"message": {"tool_calls": [{"id": "c1", "function": {"name": "open_camera", "arguments": "{}"}}]}}]}
        if user_msg == "set a timer":
            return {"choices": [{"message": {"tool_calls": [{"id": "c2", "function": {"name": "ask_clarification", "arguments": "{\"question\": \"For how long, Fas?\"}"}}]}}]}
        return {"choices": [{"message": {"content": "Timer set for 2 minutes, Fas."}}]}

    monkeypatch.setattr(brain, "_call_groq_chat", fake_groq)
    monkeypatch.setitem(brain.TOOL_MAP, "open_camera", lambda: "My eyes are open now, Fas.")

    r1 = brain.converse("clarify_sess", "Mike, open your eyes")
    assert "eyes are open" in r1.lower()

    r2 = brain.converse("clarify_sess", "set a timer")
    assert "for how long" in r2.lower()

    r3 = brain.converse("clarify_sess", "2 minutes")
    assert "2 minutes" in r3.lower()


def test_local_vlm_assets_and_query_payload(monkeypatch):
    import local_brain

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for key, (rel_m, rel_mm) in local_brain._VLM_MODELS.items():
        assert os.path.isfile(os.path.join(base_dir, rel_m)), f"Missing {key} model"
        assert os.path.isfile(os.path.join(base_dir, rel_mm)), f"Missing {key} mmproj"

    assert "open_camera" in local_brain.LOCAL_SYSTEM_PROMPT
    assert "ask_clarification" in local_brain.LOCAL_SYSTEM_PROMPT

    captured = {}
    monkeypatch.setattr(local_brain, "is_vlm_running", lambda: True)
    def fake_url(req, timeout=45.0):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": "<think>checking</think>I see a coffee mug."}}]}).encode("utf-8"))

    monkeypatch.setattr("urllib.request.urlopen", fake_url)
    ans = local_brain.query_local_vlm(b"\xff\xd8\xff\xd9", "what is this?")
    assert ans == "I see a coffee mug."
    parts = captured["body"]["messages"][0]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
