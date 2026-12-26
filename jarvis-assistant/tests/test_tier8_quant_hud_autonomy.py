import os
from pathlib import Path


def test_adaface_q4_quantization_and_arcface_deleted():
    base_dir = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert not (base_dir / "models" / "face" / "arcface_mnet.onnx").exists()
    q4 = base_dir / "models" / "face" / "adaface_ir_18_q4.onnx"
    fp = base_dir / "models" / "face" / "adaface_ir_18.onnx"
    assert fp.exists() and q4.exists()
    assert q4.stat().st_size < fp.stat().st_size * 0.5

    from scripts.quantize_models import _verify_cosine_ort
    assert _verify_cosine_ort(fp, q4) >= 0.90


def test_retro_hud_ansi_and_braille_rendering():
    from ui.hud import RetroHud

    hud = RetroHud(enabled=False)
    assert not hud.enabled
    hud.set_state("THINKING")
    hud.push_rms(1800.0)
    frame = hud.render_hud_frame()
    assert "MIKE-01" in frame and "THINKING:思考" in frame and "\033[" in frame


def test_autonomy_engine_uses_local_llm_and_safety_gates(temp_db, monkeypatch):
    from autonomy.engine import AutonomyEngine, set_autonomy_mode

    spoken = []
    groq_called = {"n": 0}
    import brain
    monkeypatch.setattr(brain, "_call_groq_chat", lambda *a, **k: groq_called.__setitem__("n", groq_called["n"] + 1))

    eng = AutonomyEngine(lambda: True, lambda: False, lambda: False, lambda t: spoken.append(t))
    eng._last_run = 0.0
    monkeypatch.setattr(eng, "_collect_sensors", lambda: ("RAM: 40%", False))
    seen = {}

    def fake_think(prompt, **kw):
        seen.update(kw)
        return "Quick check-in: tests look clean, Fas."

    monkeypatch.setattr(brain, "think", fake_think)

    out = eng.tick_once()
    assert out and "tests look clean" in out and spoken == [out]
    assert groq_called["n"] == 0
    assert seen.get("local_only") is True

    assert "paused" in set_autonomy_mode("pause").lower()
    assert eng.tick_once() is None
    assert "engaged" in set_autonomy_mode("active").lower()
