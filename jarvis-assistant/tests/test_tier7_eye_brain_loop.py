import json
import math
import os
import sys


def test_invoke_tool_safely_strips_unknown_kwargs():
    import brain
    from tools.vision import ask_clarification, see_camera
    assert see_camera.__name__ == "see_camera"
    ok, res = brain._invoke_tool_safely(ask_clarification, {"question": "desk", "enhance": True, "unused": 123})
    assert ok and res == "desk"


def test_eye_to_brain_closed_loop_and_action_chain(monkeypatch, temp_db):
    import brain
    for tname in ("see_camera", "see_screen", "recognize_faces"):
        assert tname in brain._CHAINABLE_TOOLS

    monkeypatch.setenv("ROUTING_MODE", "groq_hybrid")
    monkeypatch.setenv("GROQ_API_KEY", "test_key")

    calls = {"n": 0}
    def fake_groq(messages, tools=None, model=None, max_tokens=1024):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"choices": [{"message": {"tool_calls": [{
                "id": "e1",
                "function": {"name": "see_camera", "arguments": "{\"question\": \"check\", \"enhance\": true}"},
            }]}}]}
        if calls["n"] == 2:
            assert any("Faces detected: 1 | Recognized: Fas" in str(m.get("content", "")) for m in messages if m.get("role") == "tool")
            return {"choices": [{"message": {"tool_calls": [{
                "id": "e2",
                "function": {"name": "set_timer", "arguments": "{\"duration\": \"3 minutes\", \"label\": \"coffee\"}"},
            }]}}]}
        return {"choices": [{"message": {"content": "I see you with a mug, Fas."}}]}

    monkeypatch.setattr(brain, "_call_groq_chat", fake_groq)
    monkeypatch.setattr(brain, "_extract_state_update", lambda *a, **k: None)
    monkeypatch.setitem(brain.TOOL_MAP, "see_camera", lambda question="", **kw: "[Faces detected: 1 | Recognized: Fas] Holding a coffee mug.")
    monkeypatch.setitem(brain.TOOL_MAP, "set_timer", lambda duration="", label="", **kw: f"Timer set for {duration}, Fas.")

    out = brain.converse("eye_loop_sess", "If you see me holding coffee, set a 3 min timer")
    assert "timer set" in out.lower() and calls["n"] == 2


def test_face_enrollment_and_recognition_logic(monkeypatch, tmp_path):
    import tools.vision as vision

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert os.path.isfile(os.path.join(base_dir, "models", "face", "face_detection_yunet_2023mar.onnx"))
    assert os.path.isfile(os.path.join(base_dir, "models", "face", "adaface_ir_18.onnx"))
    assert not os.path.exists(os.path.join(base_dir, "models", "face", "arcface_mnet.onnx"))

    db_file = tmp_path / "faces.json"
    monkeypatch.setenv("FACE_EMBEDDINGS_PATH", str(db_file))
    emb_fas = [1.0] + [0.0] * 511
    emb_stranger = [0.0, 1.0] + [0.0] * 510

    vision._CAM_PROC = type("P", (), {"poll": lambda self: None})()
    monkeypatch.setattr(vision, "_worker_cmd", lambda cmd, prefix, timeout_sec=3.0: json.dumps([{"area": 100, "embedding": emb_fas}]))
    assert "remembered fas" in vision.enroll_face("Fas").lower()
    assert "cv2" not in sys.modules

    assert "Recognized: Fas" in vision.recognize_faces()

    monkeypatch.setattr(vision, "_worker_cmd", lambda cmd, prefix, timeout_sec=3.0: json.dumps([{"area": 100, "embedding": emb_stranger}]))
    assert "Unrecognized: 1" in vision.recognize_faces()


def test_offline_eye_to_local_brain_chain(monkeypatch, temp_db):
    import local_brain
    import tools

    calls = {"n": 0}
    def fake_local(prompt, user_text, history=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return 'TOOL_CALL: see_camera({"question": "check desk", "enhance": true})'
        assert "coffee cup" in user_text
        return "You've got a coffee cup right next to your laptop, Fas."

    monkeypatch.setattr(local_brain, "query_local_brain", fake_local)
    monkeypatch.setitem(tools.TOOL_MAP, "see_camera", lambda question="": "A coffee cup next to a laptop.")
    res = local_brain.execute_local_turn("what is on my desk?")
    assert "coffee cup" in res.lower() and calls["n"] == 2
