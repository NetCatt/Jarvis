import hashlib
import os
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER_URL = "https://github.com/ggerganov/llama.cpp/releases/download/b12547/llama-b12547-bin-win-cpu-x64.zip"
HF = "https://huggingface.co/unsloth"
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
FILES = {
    "brain": ("models/Qwen3.5-2B-Q4_0.gguf", f"{HF}/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_0.gguf", "cd70221bebaee0503e0f6717e174250cd7825aa88438b3aabec9ad55731d9bb1"),
    "voice": ("models/voice/kokoro-v1.0.onnx", KOKORO, "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"),
}


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _download(url: str, dest: str, sha256: str = "") -> None:
    if os.path.exists(dest):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    print(f"Downloading {os.path.basename(dest)}", flush=True)
    urllib.request.urlretrieve(url, part)
    if sha256 and _sha256(part) != sha256:
        os.remove(part)
        raise RuntimeError(f"{os.path.basename(dest)} did not match its checksum. Run this script again.")
    os.replace(part, dest)


def setup(names: list[str]) -> None:
    bin_dir = os.path.join(ROOT, "tools", "bin")
    if not os.path.exists(os.path.join(bin_dir, "llama-server.exe")):
        zip_path = os.path.join(bin_dir, "llama_win.zip")
        _download(RUNNER_URL, zip_path)
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.namelist():
                if member.endswith(("llama-server.exe", ".dll")):
                    zf.extract(member, bin_dir)
        os.remove(zip_path)
    for name in names:
        path, url, sha256 = FILES[name]
        _download(url, os.path.join(ROOT, path), sha256)


if __name__ == "__main__":
    setup(sys.argv[1:] or list(FILES))
