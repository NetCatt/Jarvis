import os
import sys
from pathlib import Path


def _verify_cosine_ort(fp32_path: Path, quant_path: Path) -> float:
    import numpy as np
    import onnxruntime as ort
    rng = np.random.default_rng(42)
    x = ((rng.random((1, 3, 112, 112), dtype=np.float32) * 255.0) - 127.5) / 127.5
    s1 = ort.InferenceSession(str(fp32_path), providers=["CPUExecutionProvider"])
    s2 = ort.InferenceSession(str(quant_path), providers=["CPUExecutionProvider"])
    in1 = s1.get_inputs()[0].name
    in2 = s2.get_inputs()[0].name
    v1 = s1.run(None, {in1: x})[0].flatten().astype(np.float32)
    v2 = s2.run(None, {in2: x})[0].flatten().astype(np.float32)
    denom = float(np.linalg.norm(v1) * np.linalg.norm(v2))
    return float(np.dot(v1, v2) / denom) if denom > 1e-8 else 0.0


def quantize_adaface(base_dir: Path) -> tuple[bool, str]:
    src = base_dir / "models" / "face" / "adaface_ir_18.onnx"
    dst = base_dir / "models" / "face" / "adaface_ir_18_q4.onnx"
    if not src.exists():
        return False, f"Missing {src}"
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic
        try:
            import onnxruntime.quantization.matmul_4bits_quantizer as matmul_4bits_quantizer
            from onnxruntime.quantization import quant_utils
            cfg = matmul_4bits_quantizer.DefaultWeightOnlyQuantConfig(
                block_size=128,
                is_symmetric=True,
                quant_format=quant_utils.QuantFormat.QOperator,
                op_types_to_quantize=("MatMul",),
            )
            model = quant_utils.load_model_with_shape_infer(src)
            q = matmul_4bits_quantizer.MatMul4BitsQuantizer(model, algo_config=cfg)
            q.process()
            q.model.save_model_to_file(str(dst))
        except Exception:
            quantize_dynamic(model_input=str(src), model_output=str(dst), weight_type=QuantType.QInt8)
        sim = _verify_cosine_ort(src, dst)
        if sim < 0.90:
            quantize_dynamic(model_input=str(src), model_output=str(dst), weight_type=QuantType.QInt8)
            sim = _verify_cosine_ort(src, dst)
        mb_src = src.stat().st_size / 1e6
        mb_dst = dst.stat().st_size / 1e6
        return True, f"{src.name} ({mb_src:.2f} MB) -> {dst.name} ({mb_dst:.2f} MB) | cos={sim:.4f}"
    except Exception as exc:
        return False, f"Quantization error: {exc}"


def audit_models(base_dir: Path) -> list[str]:
    lines = []
    for p in sorted((base_dir / "models").rglob("*")):
        if p.is_file() and p.suffix in (".gguf", ".onnx", ".bin"):
            lines.append(f"{p.relative_to(base_dir).as_posix()}: {p.stat().st_size / 1e6:.2f} MB")
    return lines


def main() -> None:
    base_dir = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ok, msg = quantize_adaface(base_dir)
    print(msg)
    for line in audit_models(base_dir):
        print(" ", line)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
