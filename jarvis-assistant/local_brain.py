import atexit
import base64
import inspect
import json
import os
import re
import subprocess
import time
import urllib.request

_SERVER_PROC = None
_VLM_PROC = None
_ORIG_URLOPEN = urllib.request.urlopen
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def _local_open(req_or_url, timeout: float = 5.0):
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(req_or_url, timeout=timeout)
    return _LOCAL_OPENER.open(req_or_url, timeout=timeout)
_VLM_MODELS = {
    "qwen3.5": ("models/vlm/qwen3.5/Qwen3.5-0.8B-Q4_K_M.gguf", "models/vlm/qwen3.5/mmproj-F16.gguf"),
    "lfm2.5-vl": ("models/vlm/lfm2.5-vl/LFM2.5-VL-450M-Q4_K_M.gguf", "models/vlm/lfm2.5-vl/mmproj-LFM2.5-VL-450m-Q8_0.gguf"),
    "smolvlm2": ("models/vlm/smolvlm2/SmolVLM2-500M-Video-Instruct-Q8_0.gguf", "models/vlm/smolvlm2/mmproj-SmolVLM2-500M-Video-Instruct-Q8_0.gguf"),
}

LOCAL_SYSTEM_PROMPT = (
    "You are Mike Ross from Suits: Fas's personal confidant, closest brother-in-arms, and elite technical lead. "
    "You possess photographic memory, street smarts, razor-sharp wit, and fierce loyalty to Fas. "
    "Always address the user as Fas. Speak naturally, authentically, and completely in clear conversational English without truncating your explanation.\n"
    "CRITICAL VOICE & HUMAN INTENT DIRECTIVES:\n"
    "- Speak directly to Fas in crisp spoken English without stage directions or character names, in the first person ('I', 'we').\n"
    "- Understand casual human idioms, metaphors, and indirect hints by goal instead of requiring literal phrasing.\n"
    "- Examples: 'open your eyes'/'turn on camera' -> open_camera({}), 'close your eyes'/'shut your eyes' -> close_camera({}), 'what do you see'/'look at this' -> see_camera({'question': '...'}), 'look at my screen' -> see_screen({'question': '...'}), 'way too quiet'/'cant hear' -> change_volume({'delta': 15}), 'too loud' -> change_volume({'delta': -15}), 'kill the music'/'shut it off' -> pause_music({}).\n"
    "- If a command is genuinely ambiguous or missing info (e.g. 'set a timer' without duration), call ask_clarification({'question': '...'}) instead of guessing blindly.\n"
    "TOOL_CALL: tool_name({\"param\": \"value\"})\n"
    "Universal OS & Vision primitives:\n"
    "- open_camera({}), close_camera({}), see_camera({\"question\": str}), see_screen({\"question\": str})\n"
    "- ask_clarification({\"question\": str})\n"
    "- os_input({\"keys\": [\"playpause\"]}) or os_input({\"keys\": [\"ctrl\", \"w\"], \"hotkey\": true}) or os_input({\"text\": str})\n"
    "- os_launch({\"target\": str})  (e.g. 'spotify:', 'ms-settings:', 'notepad', app path)\n"
    "- web_dispatch({\"query\": str, \"engine\": 'google'|'youtube'|'spotify'|'github', \"url\": str})\n"
    "- os_context({\"query_type\": 'now_playing'|'active_window'|'clipboard'|'system_stats'})\n"
    "Core tools:\n"
    "- set_volume({\"level\": int}), change_volume({\"delta\": int}), get_volume({}), pause_music({})\n"
    "- open_folder({\"target\": str}), search_files({\"query\": str}), set_timer({\"duration\": str, \"label\": str})\n"
    "- run_terminal({\"command\": str}), list_agenda({\"when\": 'today'|'all'|'completed'}), add_task({\"title\": str})\n"
    "After emitting TOOL_CALL if needed, respond naturally to Fas. If no tool is needed, converse normally."
)

def get_server_port() -> int:
    return int(os.getenv("LOCAL_BRAIN_PORT", "8088"))

def is_server_running() -> bool:
    port = get_server_port()
    try:
        url = f"http://127.0.0.1:{port}/health"
        with _local_open(urllib.request.Request(url), timeout=0.5) as resp:
            return resp.status == 200
    except Exception:
        return False

def start_local_server() -> bool:
    global _SERVER_PROC
    if is_server_running():
        return True
    base_dir = os.path.dirname(os.path.abspath(__file__))
    default_model = os.path.join(base_dir, "models", "Qwen_Qwen3-1.7B-Q4_0.gguf")
    if not os.path.exists(default_model):
        default_model = os.path.join(base_dir, "models", "Qwen_Qwen3-1.7B-Q4_K_M.gguf")
    model_path = os.getenv("LOCAL_BRAIN_MODEL_PATH", "").strip() or default_model
    if not os.path.exists(model_path):
        return False
    runner_path = os.path.join(base_dir, "tools", "bin", "llama-server.exe")
    if not os.path.exists(runner_path):
        return False
    port = get_server_port()
    cmd = [
        runner_path,
        "-m", model_path,
        "-c", os.getenv("LOCAL_BRAIN_CTX", "4096"),
        "-b", "512",
        "-ub", "256",
        "-t", os.getenv("LOCAL_BRAIN_THREADS", "2"),
        "-tb", os.getenv("LOCAL_BRAIN_THREADS_BATCH", "4"),
        "-fa", os.getenv("LOCAL_BRAIN_FA", "off"),
        "--cache-type-k", os.getenv("LOCAL_BRAIN_KV", "f16"),
        "--cache-type-v", os.getenv("LOCAL_BRAIN_KV", "f16"),
        "--parallel", "1",
        "--reasoning", os.getenv("LOCAL_BRAIN_REASONING", "on"),
        "--reasoning-format", "deepseek",
        "--reasoning-budget", os.getenv("LOCAL_BRAIN_REASONING_BUDGET", "600"),
        "--reasoning-budget-message", os.getenv("LOCAL_BRAIN_BUDGET_MESSAGE", "Okay, time to answer."),
        "--cache-reuse", os.getenv("LOCAL_BRAIN_CACHE_REUSE", "256"),
        "--port", str(port),
        "--host", "127.0.0.1",
    ]
    slot_dir = os.path.join(base_dir, "data", "slots")
    try:
        os.makedirs(slot_dir, exist_ok=True)
        cmd += ["--slot-save-path", slot_dir]
    except OSError:
        pass
    spec = os.getenv("LOCAL_BRAIN_SPEC", "").strip()
    if spec and spec != "none":
        cmd += ["--spec-type", spec]
    cmd += [a for a in os.getenv("LOCAL_BRAIN_EXTRA_ARGS", "").split() if a]
    try:
        _SERVER_PROC = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if is_server_running():
                return True
            time.sleep(0.3)
    except Exception:
        return False
    return is_server_running()

def _slot_call(action: str, filename: str, timeout: float = 120.0) -> bool:
    port = get_server_port()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/slots/0?action={action}",
        data=json.dumps({"filename": filename}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with _local_open(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def prefill_static(system_prompt: str, tools: list) -> bool:
    import hashlib
    if not is_server_running() and not start_local_server():
        return False
    model_path = os.getenv("LOCAL_BRAIN_MODEL_PATH", "default")
    flags = [os.getenv(k, "") for k in ("LOCAL_BRAIN_KV", "LOCAL_BRAIN_FA", "LOCAL_BRAIN_CTX", "LOCAL_BRAIN_SPEC")]
    key = hashlib.sha1(json.dumps([model_path, system_prompt, tools, flags], sort_keys=True).encode("utf-8")).hexdigest()[:16]
    filename = f"mike_static_{key}.bin"
    restored = _slot_call("restore", filename)
    payload = {
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": "Hi."}],
        "max_tokens": 1,
        "thinking_budget_tokens": 0,
        "cache_prompt": True,
    }
    if tools:
        payload["tools"] = tools
    req = urllib.request.Request(
        f"http://127.0.0.1:{get_server_port()}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with _local_open(req, timeout=float(os.getenv("LOCAL_PREFILL_TIMEOUT_SEC", "300"))) as resp:
            resp.read()
    except Exception:
        return False
    if not restored:
        _slot_call("save", filename)
    return True


def stop_local_server() -> None:
    global _SERVER_PROC
    if _SERVER_PROC:
        try:
            _SERVER_PROC.terminate()
            _SERVER_PROC.wait(timeout=1.0)
        except Exception:
            try:
                _SERVER_PROC.kill()
            except Exception:
                pass
        _SERVER_PROC = None

atexit.register(stop_local_server)

def get_vlm_port() -> int:
    return int(os.getenv("LOCAL_VLM_PORT", "8089"))

def is_vlm_running() -> bool:
    port = get_vlm_port()
    try:
        with _local_open(urllib.request.Request(f"http://127.0.0.1:{port}/health"), timeout=0.5) as resp:
            return resp.status == 200
    except Exception:
        return False

def start_local_vlm_server() -> bool:
    global _VLM_PROC
    if is_vlm_running():
        return True
    base_dir = os.path.dirname(os.path.abspath(__file__))
    key = os.getenv("LOCAL_VLM_MODEL", "qwen3.5").strip().lower()
    rel_model, rel_mmproj = _VLM_MODELS.get(key, _VLM_MODELS["qwen3.5"])
    model_path = os.path.join(base_dir, rel_model)
    mmproj_path = os.path.join(base_dir, rel_mmproj)
    runner_path = os.path.join(base_dir, "tools", "bin", "llama-server.exe")
    if not (os.path.exists(model_path) and os.path.exists(mmproj_path) and os.path.exists(runner_path)):
        return False
    port = get_vlm_port()
    cmd = [
        runner_path,
        "-m", model_path,
        "--mmproj", mmproj_path,
        "-c", "2048",
        "-t", os.getenv("LOCAL_BRAIN_THREADS", "4"),
        "-fa", "on",
        "--cache-type-k", "q8_0",
        "--cache-type-v", "q8_0",
        "--parallel", "1",
        "--reasoning", "on",
        "--reasoning-format", "deepseek",
        "--reasoning-budget", os.getenv("LOCAL_VLM_REASONING_BUDGET", "128"),
        "--port", str(port),
        "--host", "127.0.0.1",
    ]
    try:
        _VLM_PROC = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        deadline = time.time() + 35.0
        while time.time() < deadline:
            if is_vlm_running():
                return True
            time.sleep(0.3)
    except Exception:
        return False
    return is_vlm_running()

def stop_local_vlm_server() -> None:
    global _VLM_PROC
    if _VLM_PROC:
        try:
            _VLM_PROC.terminate()
            _VLM_PROC.wait(timeout=1.0)
        except Exception:
            try:
                _VLM_PROC.kill()
            except Exception:
                pass
        _VLM_PROC = None

atexit.register(stop_local_vlm_server)

def query_local_vlm(jpeg_bytes: bytes, question: str) -> str | None:
    if not jpeg_bytes:
        return None
    if not is_vlm_running():
        if not start_local_vlm_server():
            return None
    port = get_vlm_port()
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    payload = json.dumps({
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": f"Answer Fas concisely in natural spoken English: {question}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ],
        }],
        "temperature": 0.2,
        "max_tokens": 768,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with _local_open(req, timeout=float(os.getenv("LOCAL_VLM_TIMEOUT_SEC", "45.0"))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw = data["choices"][0]["message"].get("content") or ""
            cleaned = re.sub(r"<think>.*?(?:</think>|$)", "", raw, flags=re.DOTALL)
            return cleaned.strip().replace("*", "") or None
    except Exception:
        return None

def query_local_brain(system_prompt: str, user_text: str, history: list = None) -> str | None:
    port = get_server_port()
    if not is_server_running():
        if not start_local_server():
            return None
    messages = [{"role": "system", "content": system_prompt}]
    if history:
        for h in history:
            role = "user" if h.get("role") == "user" else "assistant"
            messages.append({"role": role, "content": h.get("text", "")})
    messages.append({"role": "user", "content": user_text})
    payload = json.dumps({
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": int(os.getenv("LOCAL_BRAIN_MAX_TOKENS", "1536")),
    }).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with _local_open(req, timeout=float(os.getenv("LOCAL_BRAIN_TIMEOUT_SEC", "60.0"))) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw = data["choices"][0]["message"].get("content") or ""
            cleaned = re.sub(r"<think>.*?(?:</think>|$)", "", raw, flags=re.DOTALL)
            return cleaned.strip().replace("*", "") or None
    except Exception:
        return None

def _invoke_local_tool(fn, args: dict) -> str:
    sig = inspect.signature(fn)
    has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    safe_args = args if has_kw else {k: v for k, v in args.items() if k in sig.parameters}
    return str(fn(**safe_args))

_OBS_TOOLS = {"see_camera", "see_screen", "recognize_faces", "os_context"}

def parse_and_execute_local_action(text: str, return_call: bool = False):
    action_match = re.search(r"(?:ACTION|TOOL_CALL|TOOL):\s*([a-zA-Z0-9_]+)\s*\((.*?)\)", text, re.DOTALL)
    if not action_match:
        json_match = re.search(r"\{\s*\"(?:action|tool)\"\s*:\s*\"([a-zA-Z0-9_]+)\"\s*,\s*\"(?:args|parameters)\"\s*:\s*(\{.*?\})\s*\}", text, re.DOTALL)
        if json_match:
            call_name = json_match.group(1)
            raw_args = json_match.group(2)
            try:
                args = json.loads(raw_args)
            except Exception:
                args = {}
            from tools.safety_gate import evaluate_tool_safety
            status, safety_msg = evaluate_tool_safety(call_name, args)
            if status == "BLOCKED":
                res = (safety_msg, f"I can't do that, Fas. {safety_msg}")
                return (*res, call_name) if return_call else res
            if status == "CONFIRM":
                res = (safety_msg, safety_msg)
                return (*res, call_name) if return_call else res
            from tools import TOOL_MAP
            fn = TOOL_MAP.get(call_name)
            tool_res = _invoke_local_tool(fn, args) if fn else None
            spoken = text[:json_match.start()] + text[json_match.end():]
            spoken = re.sub(r"^\s*Spoken:\s*", "", spoken.strip(), flags=re.IGNORECASE)
            res = (tool_res, spoken or (tool_res or ""))
            return (*res, call_name) if return_call else res
        return (None, text, "") if return_call else (None, text)

    call_name = action_match.group(1)
    raw_args = action_match.group(2).strip()
    args = {}
    if raw_args:
        try:
            args = json.loads(raw_args)
        except Exception:
            for kv in re.finditer(r"([a-zA-Z0-9_]+)\s*=\s*['\"]?(.*?)['\"]?(?:,|$)", raw_args):
                args[kv.group(1)] = kv.group(2).strip("'\"")
            if not args and "=" not in raw_args and raw_args.strip("'\""):
                clean_arg = raw_args.strip("'\"")
                param_name = "command" if call_name == "run_terminal" else "target"
                args = {param_name: clean_arg}
    from tools.safety_gate import evaluate_tool_safety
    status, safety_msg = evaluate_tool_safety(call_name, args)
    if status == "BLOCKED":
        res = (safety_msg, f"I can't do that, Fas. {safety_msg}")
        return (*res, call_name) if return_call else res
    if status == "CONFIRM":
        res = (safety_msg, safety_msg)
        return (*res, call_name) if return_call else res
    from tools import TOOL_MAP
    fn = TOOL_MAP.get(call_name)
    tool_res = None
    if fn:
        try:
            tool_res = _invoke_local_tool(fn, args)
        except Exception as exc:
            tool_res = f"Action error: {exc}"
    spoken = text[:action_match.start()] + text[action_match.end():]
    spoken = re.sub(r"^\s*Spoken:\s*", "", spoken.strip(), flags=re.IGNORECASE)
    res = (tool_res, spoken or (tool_res or ""))
    return (*res, call_name) if return_call else res

def execute_local_turn(user_text: str, history: list = None, system_prompt: str = None) -> str | None:
    from tools.safety_gate import handle_pending_confirmation
    handled, reply = handle_pending_confirmation(user_text)
    if handled and reply:
        return reply
    prompt = f"{system_prompt}\n\n{LOCAL_SYSTEM_PROMPT}" if system_prompt else LOCAL_SYSTEM_PROMPT
    try:
        from memory.retrieval import recall
        from memory.store import top_facts
        fact_rows = top_facts("Fas", limit=5)
        facts_str = "; ".join(f"{r['predicate']}={r['value']}" for r in fact_rows if "predicate" in r and "value" in r)
        snippets = recall(user_text, k=3)
        mem_parts = []
        if facts_str:
            mem_parts.append(f"Known facts: {facts_str}")
        if snippets:
            mem_parts.extend(f"- {s}" for s in snippets if s)
        if mem_parts:
            prompt = f"{prompt}\n\nRECALLED MEMORY OF FAS:\n" + "\n".join(mem_parts)
    except Exception:
        pass
    raw = query_local_brain(prompt, user_text, history)
    if not raw:
        return None
    tool_res, spoken, call_name = parse_and_execute_local_action(raw, return_call=True)
    if tool_res and call_name in _OBS_TOOLS:
        follow_raw = query_local_brain(
            prompt,
            f"Original request: {user_text}\n[Observation from {call_name}]: {tool_res}\nRespond naturally to Fas or emit one follow-up TOOL_CALL if needed.",
            history,
        )
        if follow_raw:
            f_res, f_spoken = parse_and_execute_local_action(follow_raw)
            if f_res and (not f_spoken or len(f_spoken.strip()) <= 3):
                return f_res.strip()
            if f_spoken and len(f_spoken.strip()) > 3:
                return f_spoken.strip()
    if tool_res and (not spoken or len(spoken.strip()) <= 3 or any(p in spoken.lower() for p in ("let me check", "pull that", "checking", "one sec", "hang on"))):
        return tool_res.strip()
    if spoken and len(spoken.strip()) > 3:
        return spoken.strip()
    if tool_res:
        return tool_res.strip()
    return raw.strip()
