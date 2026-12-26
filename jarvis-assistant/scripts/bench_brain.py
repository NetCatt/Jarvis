import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["MEMORY_DB_PATH"] = os.path.join(ROOT, "data", "bench_memory.db")
QUESTIONS_PATH = os.path.join(ROOT, "scripts", "bench_questions.json")
OUT_PATH = os.path.join(ROOT, "data", "bench.json")
PORT = 8097


def _post(path: str, body: dict, timeout: float = 600.0) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _healthy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def start_server(exe: str, model: str, threads: int, batch_threads: int, spec: str, extra: list) -> subprocess.Popen | None:
    cmd = [
        exe, "-m", model, "-c", "4096", "-b", "512", "-ub", "512", "-t", str(threads), "-tb", str(batch_threads),
        "-fa", os.getenv("LOCAL_BRAIN_FA", "off"), "--cache-type-k", os.getenv("LOCAL_BRAIN_KV", "f16"),
        "--cache-type-v", os.getenv("LOCAL_BRAIN_KV", "f16"), "--parallel", "1",
        "--reasoning", "on", "--reasoning-format", "deepseek", "--reasoning-budget", "600",
        "--port", str(PORT), "--host", "127.0.0.1",
    ] + (["--spec-type", spec] if spec and spec != "none" else []) + extra
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    deadline = time.time() + 120
    while time.time() < deadline:
        if proc.poll() is not None:
            return None
        if _healthy():
            return proc
        time.sleep(0.5)
    proc.kill()
    return None


def raw_speed() -> dict:
    words = " ".join(random.Random(7).choice(["alpha", "model", "vision", "camera", "tensor", "export", "detect", "frame"]) for _ in range(700))
    body = {"messages": [{"role": "user", "content": words + " One word summary."}], "max_tokens": 64,
            "thinking_budget_tokens": 0, "cache_prompt": False, "temperature": 0.0}
    t = time.time()
    d = _post("/v1/chat/completions", body)
    tm = d.get("timings", {})
    return {"pp_tok_s": round(tm.get("prompt_per_second", 0.0), 1), "tg_tok_s": round(tm.get("predicted_per_second", 0.0), 1),
            "prompt_n": tm.get("prompt_n"), "wall_s": round(time.time() - t, 1)}


def sandbox_tools() -> None:
    import brain

    import functools

    def stub(name, original):
        @functools.wraps(original)
        def run(*args, **kwargs):
            return f"(benchmark stand-in: {name} was not really run; pretend it succeeded with {kwargs})"
        return run

    for name in list(brain.TOOL_MAP):
        brain.TOOL_MAP[name] = stub(name, brain.TOOL_MAP[name])
    brain._LOCAL_TOOLS_CACHE.clear()


def first_sentence(system: str, tools: list, question: str, budget: int) -> dict:
    import brain
    target = {
        "name": "local", "url": f"http://127.0.0.1:{PORT}/v1/chat/completions", "headers": {}, "model": "local",
        "read_timeout": 300.0, "extra": {"temperature": 0.3, "cache_prompt": True, "thinking_budget_tokens": budget},
        "tools": "core" if tools else "none", "max_tokens": 900 + budget,
    }
    events = {"thinking": 0, "tools": []}

    def on_event(kind, data):
        if kind == "thinking":
            events["thinking"] += len(data)
        elif kind == "tool":
            events["tools"].append(data.get("name"))

    t = time.time()
    first = None
    parts = []
    for sentence in brain._agent_stream(target, system, [], question, 4, on_event=on_event):
        if first is None:
            first = time.time() - t
        parts.append(sentence)
    total = time.time() - t
    return {"first_s": round(first if first is not None else total, 2), "total_s": round(total, 2),
            "thinking_chars": events["thinking"], "tools": events["tools"], "answer": " ".join(parts).strip()}


_LEAK = re.compile(r"</?think>|^(okay|ok|alright|hmm)[,.]? (let's|let me|so|the user)|\bthe user (wants|is asking|asked|said)\b|\blet me (check|think|tackle)\b", re.I | re.M)


def leaked(answer: str) -> bool:
    return bool(_LEAK.search(answer or ""))


def score(answer: str, points: list) -> float:
    if leaked(answer):
        return 0.0
    low = answer.lower()
    if not points:
        return 1.0
    return sum(1 for p in points if any(alt.lower() in low for alt in p.split("|"))) / len(points)


def pick(results: list, baseline_name: str) -> dict | None:
    ok = [r for r in results if r.get("status") == "ok"]
    if not ok:
        return None
    base = next((r for r in ok if r["model_name"] == baseline_name), None)
    floor = base["score"] if base else 0.0
    good = [r for r in ok if r["score"] >= floor - 1e-9 and r.get("peak_rss_mb", 0) <= 2500]
    pool = good or ok
    return min(pool, key=lambda r: r["median_first_s"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", action="append", default=[])
    ap.add_argument("--model", action="append", default=[])
    ap.add_argument("--threads", default="2,4")
    ap.add_argument("--spec", default="none")
    ap.add_argument("--questions", type=int, default=20)
    ap.add_argument("--out", default=OUT_PATH)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--budget", type=int, default=None)
    args = ap.parse_args()
    engines = args.engine or [os.path.join(ROOT, "tools", "bin", "llama-server.exe")]
    models = args.model or [os.path.join(ROOT, "models", "Qwen_Qwen3-1.7B-Q4_K_M.gguf")]
    with open(QUESTIONS_PATH, encoding="utf-8") as f:
        questions = json.load(f)[: args.questions]
    import brain
    from lead.prompts import build_static_prompt
    sandbox_tools()
    system = build_static_prompt()
    tools = brain._local_core_tools()
    results = []
    for exe in engines:
        for model in models:
            for threads in [int(x) for x in args.threads.split(",")]:
                for spec in args.spec.split(","):
                    row = {"engine": os.path.basename(os.path.dirname(exe)) + "/" + os.path.basename(exe),
                           "model_name": os.path.basename(model), "threads": threads, "spec": spec, "budget": args.budget}
                    if not (os.path.exists(exe) and os.path.exists(model)):
                        row["status"] = "skipped"
                        results.append(row)
                        print(json.dumps(row))
                        continue
                    proc = start_server(exe, model, threads, 4, spec, [])
                    if proc is None:
                        row["status"] = "failed_to_start"
                        results.append(row)
                        print(json.dumps(row))
                        continue
                    try:
                        import psutil
                        ps = psutil.Process(proc.pid)
                        row.update(raw_speed())
                        prefill = first_sentence(system, tools, "Hi.", 0)
                        row["cold_prefill_s"] = prefill["total_s"]
                        runs = []
                        qs = questions[:3] if args.quick else questions
                        for q in qs:
                            r = first_sentence(system, tools, q["q"], args.budget if args.budget is not None else q.get("budget", 80))
                            r["score"] = score(r["answer"], q.get("points", []))
                            r["leaked"] = leaked(r["answer"])
                            r["id"] = q["id"]
                            runs.append(r)
                        firsts = sorted(r["first_s"] for r in runs)
                        row["median_first_s"] = firsts[len(firsts) // 2]
                        row["score"] = round(sum(r["score"] for r in runs) / len(runs), 3)
                        row["leaks"] = sum(1 for r in runs if r["leaked"])
                        row["tool_turns"] = sum(1 for r in runs if r.get("tools"))
                        row["peak_rss_mb"] = int(ps.memory_info().rss / 1048576)
                        row["runs"] = runs
                        row["status"] = "ok"
                    except Exception as exc:
                        row["status"] = f"error: {exc}"
                    finally:
                        proc.kill()
                        proc.wait(timeout=10)
                    results.append(row)
                    print(json.dumps({k: v for k, v in row.items() if k != "runs"}))
    baseline = os.path.basename(os.path.join(ROOT, "models", "Qwen_Qwen3-1.7B-Q4_K_M.gguf"))
    winner = pick(results, baseline)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"ts": time.time(), "results": results, "winner": winner and {k: v for k, v in winner.items() if k != "runs"}}, f, indent=2)
    print("WINNER", json.dumps(winner and {k: v for k, v in winner.items() if k != "runs"}))


if __name__ == "__main__":
    main()
