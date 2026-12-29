import contextlib
import datetime
import inspect
import json
import os
import re
import threading
import time
import types
import urllib.error
import urllib.request
from dotenv import load_dotenv

from lead.prompts import LOCAL_TOOL_PROMPT, build_lead_prompt, build_static_prompt, build_turn_context, detect_emotion_cue
from memory.embeddings import embed
from memory.retrieval import recall
from memory.store import (
    append_turn,
    decay_facts,
    get_active_personality_directives,
    get_active_state,
    recent_turns,
    top_facts,
    update_active_state,
    upsert_fact,
)
from tools import TOOL_FUNCTIONS, TOOL_MAP
from tools.tasks import get_open_tasks_context

env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(env_path)
load_dotenv()

_CLIENT = None
DEFAULT_SESSION = "default"
_LAST_DECAY_DATE = None
_CHAINABLE_TOOLS = {
    "dispatch_coding_agent", "list_agenda", "list_task_lists", "sync_coding_progress",
    "os_context", "run_terminal", "see_camera", "see_screen", "recognize_faces",
    "web_search", "read_url", "github_search", "arxiv_search", "youtube_transcript",
    "knowledge_search", "recommend", "my_taste",
}


def _invoke_tool_safely(fn, call_args: dict) -> tuple[bool, str]:
    try:
        return True, str(fn(**call_args))
    except Exception as exc:
        return False, f"Tool execution error: {exc}"


def _get_client():
    global _CLIENT
    return _CLIENT


def _models() -> list[str]:
    return [
        os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest"),
        os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview"),
        "gemini-3.1-flash-lite",
    ]


def _build_tool_declarations(tool_functions: list) -> list[dict]:
    declarations = []
    descriptions = {
        "sync_coding_progress": "Synchronize and report coding progress from git and tasks.",
        "list_agenda": "List open agenda tasks, blockers, and due items.",
        "add_task": "Add a task to the agenda or named list.",
        "update_task_progress": "Append a progress or blocker note to a task.",
        "complete_task": "Mark a task as completed.",
        "create_task_list": "Create a new task list.",
        "list_task_lists": "List all task lists.",
        "write_agent_plan": "Write implementation plan for agent steps.",
        "dispatch_coding_agent": "Dispatch an external coding agent to implement code.",
        "open_app": "Launch a desktop app or OS URI (e.g. vscode, spotify, windows camera, settings, calc).",
        "open_folder": "Open a folder or directory in Windows Explorer (e.g. models, downloads, desktop, code, or path).",
        "search_files": "Search for files by name or keyword across workspace or directories.",
        "open_browser": "Open a URL in the browser.",
        "search_google": "Search Google in the browser.",
        "play_music": "Play song verbatim (keep words like 'Again' in track titles, e.g. 'Goodbye To A Lover Again').",
        "play_youtube": "Play track/video on YouTube verbatim (keep words like 'Again' in title).",
        "play_spotify": "Play track verbatim on Spotify (keep words like 'Again' in title).",
        "pause_music": "Pause, resume, mute media, or stop music playback when asked directly or figuratively.",
        "next_track": "Skip to the next music or media track.",
        "prev_track": "Skip to the previous music or media track.",
        "run_terminal": "Execute Windows PowerShell terminal command with safety bounds.",
        "get_volume": "Get current master audio volume percentage.",
        "set_volume": "Set master audio volume level percentage (0 to 100).",
        "change_volume": "Adjust system volume by delta (+15 louder / -15 quieter, e.g. 'too quiet', 'too loud').",
        "os_input": "Send hardware media keys, window hotkeys, or type unicode text into the active window.",
        "os_launch": "Launch application, URI protocol, or system target.",
        "web_dispatch": "Dispatch search query or URL to browser across search engines.",
        "os_context": "Inspect system context including active window title, clipboard content, or RAM stats.",
        "set_timer": "Set a countdown timer in seconds or natural duration like '5 minutes' with an optional label.",
        "list_timers": "List currently running countdown timers and remaining seconds.",
        "cancel_timer": "Cancel an active timer by label or cancel all timers.",
        "quick_answer": "Get an immediate spoken answer for math calculations, current time/date, live weather, or factual web lookups.",
        "open_camera": "Turn on Mike's live webcam feed ('open your eyes', 'turn on camera').",
        "close_camera": "Turn off Mike's live webcam feed and preview window ('close your eyes', 'turn off camera').",
        "see_camera": "Look through Mike's live webcam feed right now to describe or inspect what is visible.",
        "see_screen": "Look at Fas's active computer screen to describe content or help with errors.",
        "enroll_face": "Remember a person's face from the live camera under a name (e.g. 'Fas').",
        "recognize_faces": "Check who is currently in front of the live camera.",
        "ask_clarification": "Ask Fas one brief clarifying question when a command is ambiguous or missing details.",
        "set_autonomy_mode": "Switch Mike's autonomous loop ('active', 'pause', 'status').",
        "web_search": "Search the web and read results back to answer questions about current or factual things.",
        "read_url": "Read the text of a web page by URL so you can answer from it.",
        "github_search": "Search GitHub repositories (kind='repos') or code (kind='code') for a topic.",
        "arxiv_search": "Search arXiv research papers on a topic, newest relevant first.",
        "youtube_transcript": "Get the transcript of a YouTube video or Short by link to summarize it.",
        "knowledge_search": "Look up Fas's stored CV and web-dev docs (Ultralytics, OpenCV, ONNX, OpenVINO, Next.js, Stripe, his repos).",
        "refresh_knowledge": "Re-download and re-index the knowledge pack docs in the background.",
        "recommend": "Recommend things (fashion, furniture, lamps, web design, anything) matched to Fas's Pinterest taste.",
        "my_taste": "Describe Fas's taste profile learned from his Pinterest boards.",
        "pinterest_refresh": "Re-read Fas's Pinterest boards in the background to update his taste profile.",
        "plan_and_dispatch": "Plan a software build (web app, store, CV system): research, write a spec into the repo, read Fas a summary and wait for his 'go' before Claude Code builds it.",
    }
    for fn in tool_functions:
        sig = inspect.signature(fn)
        properties = {}
        required = []
        for name, param in sig.parameters.items():
            properties[name] = {"type": "STRING"}
            if param.default == inspect.Parameter.empty:
                required.append(name)
        decl = {
            "name": fn.__name__,
            "description": descriptions.get(fn.__name__, f"Execute {fn.__name__}"),
            "parameters": {
                "type": "OBJECT",
                "properties": properties,
            },
        }
        if required:
            decl["parameters"]["required"] = required
        declarations.append(decl)
    return declarations


def _call_gemini_rest(contents: list, system_instruction: str = None, tools: list = None, model: str = None) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"error": "Missing GEMINI_API_KEY"}
    active_model = model or os.getenv("GEMINI_MODEL", "gemini-3-flash-preview")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}:generateContent?key={api_key}"
    payload = {"contents": contents, "generationConfig": {"temperature": 0.2}}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if tools:
        payload["tools"] = [{"functionDeclarations": _build_tool_declarations(tools)}]
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    timeout_sec = float(os.getenv("GEMINI_TIMEOUT_SEC", "3.5"))
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


_ORIG_CALL_GEMINI_REST = _call_gemini_rest


def _build_openai_tools(tool_functions: list) -> list[dict]:
    decls = _build_tool_declarations(tool_functions)
    out = []
    for d in decls:
        params = dict(d.get("parameters") or {})
        props = {k: {"type": v.get("type", "STRING").lower()} for k, v in (params.get("properties") or {}).items()}
        schema = {"type": "object", "properties": props}
        if params.get("required"):
            schema["required"] = params["required"]
        out.append({
            "type": "function",
            "function": {"name": d["name"], "description": d["description"][:96], "parameters": schema},
        })
    return out


def _call_groq_chat(messages: list, tools: list = None, model: str = None, max_tokens: int = 1024) -> dict | None:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    active_model = model or os.getenv("GROQ_BRAIN_MODEL", "qwen/qwen3.8-27b")
    payload = {
        "model": active_model,
        "messages": messages,
        "temperature": 0.25,
        "max_tokens": max_tokens,
    }
    effort = os.getenv("GROQ_REASONING_EFFORT", "high").strip().lower()
    if effort and ("qwen3" in active_model or "gpt-oss" in active_model):
        payload["reasoning_effort"] = effort
    if tools:
        payload["tools"] = _build_openai_tools(tools)
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Jarvis/1.0",
        },
    )
    timeout_sec = float(os.getenv("GROQ_BRAIN_TIMEOUT_SEC", "6.0"))
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


_ORIG_CALL_GROQ_CHAT = _call_groq_chat


def _groq_converse_loop(system_prompt: str, history: list, user_text: str, max_steps: int) -> tuple[str | None, int, bool]:
    msgs = [{"role": "system", "content": system_prompt}]
    for h in history:
        msgs.append({"role": ("user" if h["role"] == "user" else "assistant"), "content": h["text"]})
    msgs.append({"role": "user", "content": user_text})
    models = [
        os.getenv("GROQ_BRAIN_MODEL", "qwen/qwen3.8-27b"),
        os.getenv("GROQ_BRAIN_FALLBACK", "openai/gpt-oss-20b"),
    ]
    steps_taken = 0
    chained = False
    last_reply = None
    for _ in range(max_steps):
        resp = None
        for m in models:
            try:
                resp = _call_groq_chat(msgs, tools=TOOL_FUNCTIONS, model=m)
                if resp and resp.get("choices"):
                    break
            except Exception:
                continue
        if not resp or not resp.get("choices"):
            return None, steps_taken, chained
        msg = resp["choices"][0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        if tool_calls:
            tc = tool_calls[0]
            fn_info = tc.get("function") or {}
            call_name = fn_info.get("name", "")
            raw_args = fn_info.get("arguments") or "{}"
            try:
                call_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                call_args = {}
            fn = TOOL_MAP.get(call_name)
            ok_call = True
            if fn:
                ok_call, result = _invoke_tool_safely(fn, call_args)
            else:
                ok_call, result = False, f"Unknown tool: {call_name}"
            last_reply = result
            steps_taken += 1
            if call_name in _CHAINABLE_TOOLS:
                chained = True
                msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": [tc]})
                msgs.append({"role": "tool", "tool_call_id": tc.get("id", "call_0"), "content": result})
                continue
            return result, steps_taken, chained
        raw_content = re.sub(r"<think>.*?(?:</think>|$)", "", msg.get("content") or "", flags=re.DOTALL)
        if raw_content.strip():
            return _sanitize_spoken_reply(raw_content), steps_taken, chained
        return last_reply, steps_taken, chained
    return last_reply, steps_taken, chained


_TASK_WORDS = (
    "task", "todo", "to do", "agenda", "project", "deadline", "today", "tomorrow", "plan", "working on",
    "progress", "blocker", "ship", "deploy", "repo", "build", "sprint", "schedule", "remind",
)
_TASKS_CACHE = {"ts": 0.0, "text": ""}


def _tasks_context_cached() -> str:
    now = time.time()
    if now - _TASKS_CACHE["ts"] > float(os.getenv("TASKS_CONTEXT_TTL_SEC", "300")):
        try:
            _TASKS_CACHE["text"] = get_open_tasks_context() or ""
        except Exception:
            _TASKS_CACHE["text"] = ""
        _TASKS_CACHE["ts"] = now
    return _TASKS_CACHE["text"]


def _build_turn_context(session_id: str, user_text: str) -> str:
    low = (user_text or "").lower()
    state = get_active_state(session_id)
    from growth import stage
    directives = [stage()[1], *get_active_personality_directives()[:3]]
    facts = top_facts("Fas", limit=int(os.getenv("TURN_FACTS", "4")))
    snippets = recall(user_text, session_id=session_id, k=int(os.getenv("TURN_RECALL_K", "2")), max_chars=int(os.getenv("TURN_RECALL_CHARS", "320")))
    tasks_context = _tasks_context_cached()[: int(os.getenv("TURN_TASKS_CHARS", "500"))] if any(w in low for w in _TASK_WORDS) else ""
    emotion = detect_emotion_cue(user_text, " ".join(snippets))
    context = build_turn_context(state, directives, facts, snippets, tasks_context, current_emotion=emotion)
    try:
        from tools.pinterest import taste_summary, wants_taste
        if wants_taste(user_text):
            taste = taste_summary()
            if taste:
                context += f"\nFas's taste (from his Pinterest): {taste}"
    except Exception:
        pass
    return context


def _with_context(context: str, user_text: str) -> str:
    return f"[turn context]\n{context}\n[/turn context]\n{user_text}" if context else user_text


def _build_system_prompt(session_id: str, user_text: str) -> str:
    state = get_active_state(session_id)
    directives = get_active_personality_directives()
    facts = top_facts("Fas", limit=6)
    snippets = recall(user_text, session_id=session_id, k=4)
    tasks_context = get_open_tasks_context()
    emotion = detect_emotion_cue(user_text, " ".join(snippets))
    return build_lead_prompt(state, directives, facts, snippets, tasks_context, current_emotion=emotion)


def _extract_state_update(session_id: str, user_text: str, reply: str, local: bool = False) -> None:
    prompt = (
        "From this exchange, extract durable state. Respond ONLY as JSON with keys: "
        '"current_project" (string or null, only if clearly stated/changed), '
        '"last_topic" (short string or null), '
        '"new_fact" (object with subject, predicate, value — ONLY if Fas explicitly stated a lasting '
        "personal preference, opinion, or fact about himself. If nothing qualifies, use null).\n"
        f"User: {user_text}\nMike: {reply}"
    )
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    text = ""
    try:
        if local:
            text = think(prompt, local_only=True) or "{}"
        elif _call_gemini_rest == _ORIG_CALL_GEMINI_REST and os.getenv("GROQ_API_KEY", "").strip():
            raw_g = _call_groq_chat([{"role": "user", "content": prompt}], max_tokens=160)
            text = (raw_g or {}).get("choices", [{}])[0].get("message", {}).get("content", "") or ""
        if not text:
            raw = _call_gemini_rest(contents)
            text = raw.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
        clean_json = text.strip()
        if clean_json.startswith("```"):
            clean_json = clean_json.split("\n", 1)[-1].rsplit("\n", 1)[0].strip()
        data = json.loads(clean_json or "{}")
    except Exception:
        return
    updates = {}
    if data.get("current_project"):
        updates["current_project"] = data["current_project"]
    if data.get("last_topic"):
        updates["last_topic"] = data["last_topic"]
    if updates:
        update_active_state(session_id, **updates)
    fact = data.get("new_fact")
    if isinstance(fact, dict) and fact.get("subject") and fact.get("predicate") and fact.get("value"):
        upsert_fact(fact["subject"], fact["predicate"], fact["value"])


_ADD_TASK = re.compile(
    r"^(?:hey |ok |okay )?(?:mike,? )?(?:please |can you |could you )*(?:add|create|make)(?: me)?(?: an?| the)?(?: new)? (?:task|todo|to-do)(?: to| for| called|:)?\s+(.+)$"
    r"|^(?:hey |ok |okay )?(?:mike,? )?(?:please |can you |could you )*remind me to\s+(.+)$", re.IGNORECASE)


def _quick_task(text: str) -> tuple[str, str] | None:
    found = _ADD_TASK.match(text.strip())
    if not found:
        return None
    title, due = (found.group(1) or found.group(2)).strip(" ?.!"), ""
    day = re.search(r"\s+(?:for |by |on )?(today|tonight|tomorrow)$", title, re.IGNORECASE)
    if day:
        due = (datetime.date.today() + datetime.timedelta(days=day.group(1).lower() == "tomorrow")).isoformat()
        title = title[:day.start()]
    elif re.search(r"\b(?:today|tomorrow|tonight|next|monday|tuesday|wednesday|thursday|friday|saturday|sunday|list|at \d|in \d|on the \d|\d(?:am|pm|st|nd|rd|th))\b", title, re.IGNORECASE):
        return None
    return (title[:1].upper() + title[1:], due) if title else None


def _try_fast_action(user_text: str) -> str | None:
    from tools.movies import handle_request
    watch = handle_request(user_text)
    if watch:
        return watch
    low = user_text.lower().strip()
    task = _quick_task(user_text)
    if task:
        from tools.tasks import add_task
        return add_task(task[0], due_date=task[1])
    timer_m = re.search(r"(?:set|start)\s+(?:a\s+)?(?:timer|alarm)\s+(?:for\s+)?(.+?)(?:\s+(?:called|named|for)\s+([a-zA-Z0-9 ]+))?$", low)
    if timer_m and re.search(r"\d+\s*(?:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)", timer_m.group(1)):
        from tools.daily import set_timer
        return set_timer(timer_m.group(1).strip(" .!?"), label=(timer_m.group(2) or "").strip(" .!?"))
    if any(k in low for k in ("cancel timer", "stop timer", "clear timers", "cancel all timers")):
        from tools.daily import cancel_timer
        return cancel_timer()
    if any(k in low for k in ("list timers", "active timers", "how much time left")):
        from tools.daily import list_timers
        return list_timers()
    vol_match = re.search(r"(?:turn\s+(?:up\s+|down\s+)?|set\s+|put\s+)?(?:the\s+)?volume\s+(?:to\s+|up\s+to\s+|at\s+)?(\d{1,3})\s*(?:%|percent)?", low)
    if vol_match and any(k in low for k in ("volume", "vol")):
        from tools.media import set_volume
        lvl = int(vol_match.group(1))
        return set_volume(lvl)
    if any(k in low for k in ("volume up", "turn up the volume", "turn up volume", "crank up the volume", "increase volume", "louder")):
        from tools.media import change_volume
        return change_volume(10)
    if any(k in low for k in ("volume down", "turn down the volume", "turn down volume", "decrease volume", "lower the volume", "softer", "quieter")):
        from tools.media import change_volume
        return change_volume(-10)
    if any(k in low for k in ("what is the volume", "what's the volume", "current volume", "check volume", "check the volume")):
        from tools.media import get_volume
        return get_volume()
    if low.startswith("open folder ") or low.startswith("open directory ") or low.startswith("open the folder "):
        from tools.apps import open_folder
        target = re.sub(r"^(open folder|open directory|open the folder)\s*", "", low).strip("?.! ")
        return open_folder(target)
    if low.startswith("search files for ") or low.startswith("find files with ") or low.startswith("search files "):
        from tools.apps import search_files
        query = re.sub(r"^(search files for|find files with|search files)\s*", "", low).strip("?.! ")
        return search_files(query)
    if any(k in low for k in ("open youtube", "turn on youtube", "launch youtube", "can you turn on youtube", "can you open youtube")) and len(low.split()) <= 5:
        from tools.media import open_browser
        open_browser("https://www.youtube.com")
        return "Opening YouTube for you now, Fas."
    if any(k in low for k in (
        "which song", "what song", "what's playing", "what is playing",
        "what am i listening", "what was i playing", "song is playing",
        "song i was playing", "song is going on", "look at my spotify",
        "check spotify", "now playing"
    )):
        from tools.os_context import os_context
        return os_context("now_playing")
    if any(k in low for k in (
        "didn't start playing", "didnt start playing",
        "pause music", "pause the music", "stop the music", "stop music",
        "resume music", "resume the music", "toggle music", "pause playback",
        "pause my music", "stop playback"
    )) or low.rstrip(".!? ") in ("not playing", "start playing"):
        from tools.media import pause_music
        return pause_music()
    if "open a song" in low or "play a song" in low or "play music" in low or low.startswith(("play ", "can you play ", "could you play ", "please play ", "start playing ")):
        from tools.media import play_music
        cleaned = re.sub(r"^(?:can you\s+|could you\s+|please\s+)?(?:open\s+a\s+song(?:\s+for\s+me)?(?:\s+on\s+(?:spotify|youtube))?|play\s+a\s+song(?:\s+for\s+me)?|play\s+music|start\s+playing|play)\s*", "", low).strip("?.! ")
        if "youtube" in low and "youtube" not in cleaned:
            return play_music(cleaned or "lofi beats", platform="youtube")
        if "spotify" in low and "spotify" not in cleaned:
            return play_music(cleaned or "lofi beats", platform="spotify")
        return play_music(cleaned or "lofi beats")
    if any(k in low for k in ("next track", "next song", "skip song", "skip track", "skip this song")):
        from tools.media import next_track
        return next_track()
    if any(k in low for k in ("previous track", "previous song", "prev track", "last track")):
        from tools.media import prev_track
        return prev_track()
    if any(k in low for k in ("what is on my agenda", "what's on my agenda", "my agenda", "today's agenda", "list tasks", "what do i have today")):
        from tools.tasks import list_agenda
        return list_agenda(when="today")
    if any(k in low for k in ("what did we complete", "tasks completed", "which tasks that we complete", "which tasks did we complete", "completed tasks")):
        from tools.tasks import list_agenda
        return list_agenda(when="completed")
    if low.startswith("add task ") or low.startswith("create task "):
        from tools.tasks import add_task
        title = re.sub(r"^(add task|create task)\s*", "", low).strip("?.! ")
        if title:
            return add_task(title)
    if low.startswith("search google for ") or low.startswith("google "):
        from tools.media import search_google
        query = re.sub(r"^(search google for |google )", "", low).strip("?.! ")
        if query:
            return search_google(query)
    if low.startswith("open browser") or low == "open the browser":
        from tools.media import open_browser
        open_browser("https://www.google.com")
        return "Opening the browser for you now, Fas."
    if low.startswith("open app ") or low.startswith("launch app "):
        from tools.apps import open_app
        app_name = re.sub(r"^(open app |launch app )", "", low).strip("?.! ")
        if app_name:
            return open_app(app_name)
    return None


def _is_system_intent(text: str) -> bool:
    low = text.lower()
    system_keywords = (
        "volume", "sound", "louder", "quieter", "softer", "mute",
        "open folder", "directory", "folder",
        "search file", "find file", "look for file", "search for file",
        "open app", "launch app", "open application",
        "browser", "youtube", "spotify", "play music", "play song",
        "pause", "resume", "stop music", "next track", "prev track", "skip track", "skip song",
        "terminal", "powershell", "run command", "command", "process", "disk space", "kill",
        "open vscode", "open terminal", "open chrome",
        "close tab", "close window", "active window", "clipboard", "system stats", "keys", "hotkey",
        "eye", "eyes", "camera", "webcam", "screen", "look at", "timer", "weather", "quiet", "loud", "shut"
    )
    return any(k in low for k in system_keywords)


def _sanitize_spoken_reply(raw_text: str) -> str:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        return "Done."
    filtered = []
    stage_regex = re.compile(
        r"^(?:mike\s+(?:is|calls|says|thinks|refers|notes|replies|agrees|laughs)|"
        r"mike's\s+tone|the\s+system\s+is|fas\s+(?:is|requests|asks|mentions)).*",
        re.IGNORECASE
    )
    for line in lines:
        cleaned = re.sub(r"\(.*?\)", "", line).strip()
        if not cleaned:
            continue
        low = cleaned.lower()
        if stage_regex.match(low):
            continue
        if any(low.startswith(p) for p in (
            "mike refers to",
            "the user and mike",
            "accountability is",
            "known about",
            "relevant past context",
            "current working state",
            "evolving personality",
            "open project tasks",
            "notes:",
            "[project lead directive]",
            "spoken output directive",
        )):
            continue
        filtered.append(cleaned)
    text = " ".join(filtered).strip().replace("*", "")
    return text or "Done."


def _answer_private(session_id: str, user_text: str) -> str | None:
    from tools.about_me import handle_private_request
    found = handle_private_request(user_text)
    if not found:
        return None
    reply, record = found
    if record:
        append_turn(session_id, "user", user_text, None, private=True)
        append_turn(session_id, "mike", reply, None, private=True)
    return reply


def converse(session_id: str, user_text: str) -> str:
    from tools.safety_gate import handle_pending_confirmation
    handled, pending_reply = handle_pending_confirmation(user_text)
    if handled and pending_reply:
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", pending_reply, None)
        return pending_reply

    private_reply = _answer_private(session_id, user_text)
    if private_reply:
        return private_reply

    fast_reply = _try_fast_action(user_text)
    if fast_reply:
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", fast_reply, None)
        _maybe_run_memory_upkeep(session_id)
        return fast_reply

    system_prompt = _build_system_prompt(session_id, user_text)
    history = recent_turns(session_id, n=int(os.getenv("SHORT_TERM_TURN_WINDOW", "6")))

    client = _get_client()
    if client is not None:
        mock_contents = [
            types.SimpleNamespace(role=("user" if h["role"] == "user" else "model"), parts=[types.SimpleNamespace(text=h["text"])])
            for h in history
        ]
        mock_contents.append(types.SimpleNamespace(role="user", parts=[types.SimpleNamespace(text=user_text)]))
        cfg = types.SimpleNamespace(system_instruction=system_prompt, tools=TOOL_FUNCTIONS)
        resp = client.models.generate_content(model=_models()[0], contents=mock_contents, config=cfg)
        reply = (getattr(resp, "text", "") or "Done.").strip().replace("*", "")
        reply = _sanitize_spoken_reply(reply)
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", reply, None)
        return reply

    mode = os.getenv("ROUTING_MODE", os.getenv("LOCAL_BRAIN_FIRST", "groq_hybrid")).lower()
    if mode in ("groq", "groq_hybrid", "hybrid", "auto") and os.getenv("GROQ_API_KEY", "").strip() and (_call_gemini_rest == _ORIG_CALL_GEMINI_REST or _call_groq_chat != _ORIG_CALL_GROQ_CHAT):
        groq_reply, groq_steps, groq_chained = _groq_converse_loop(
            system_prompt, history, user_text, int(os.getenv("MAX_AGENTIC_STEPS", "4"))
        )
        if groq_reply:
            if groq_steps >= 1 and not groq_chained:
                append_turn(session_id, "user", user_text, None)
                append_turn(session_id, "mike", groq_reply, None)
            else:
                append_turn(session_id, "user", user_text, embed(user_text))
                append_turn(session_id, "mike", groq_reply, embed(groq_reply))
                threading.Thread(target=_extract_state_update, args=(session_id, user_text, groq_reply), daemon=True).start()
            _maybe_run_memory_upkeep(session_id)
            return groq_reply

    local_target = (mode in ("true", "1", "local")) or (mode in ("hybrid", "auto") and _is_system_intent(user_text))
    if local_target and _call_gemini_rest == _ORIG_CALL_GEMINI_REST:
        try:
            from local_brain import execute_local_turn
            local_reply = execute_local_turn(user_text, history)
            if local_reply:
                reply = _sanitize_spoken_reply(local_reply)
                append_turn(session_id, "user", user_text, embed(user_text))
                append_turn(session_id, "mike", reply, embed(reply))
                threading.Thread(target=_extract_state_update, args=(session_id, user_text, reply), daemon=True).start()
                _maybe_run_memory_upkeep(session_id)
                return reply
        except Exception:
            pass

    rest_contents = []
    for h in history:
        rest_contents.append({"role": ("user" if h["role"] == "user" else "model"), "parts": [{"text": h["text"]}]})
    rest_contents.append({"role": "user", "parts": [{"text": user_text}]})

    reply = "Command processing failed."
    steps_taken = 0
    chained = False
    max_steps = int(os.getenv("MAX_AGENTIC_STEPS", "4"))

    for _ in range(max_steps):
        resp_dict = None
        for model in _models():
            for attempt in range(2):
                try:
                    resp_dict = _call_gemini_rest(rest_contents, system_instruction=system_prompt, tools=TOOL_FUNCTIONS, model=model)
                    if resp_dict and "candidates" in resp_dict:
                        break
                except urllib.error.HTTPError as exc:
                    reply = f"Brain router error: {exc}"
                    if exc.code in (503, 429) and attempt == 0:
                        time.sleep(0.5)
                        continue
                    break
                except Exception as exc:
                    reply = f"Brain router error: {exc}"
                    break
            if resp_dict and "candidates" in resp_dict:
                break
        if not resp_dict or not resp_dict.get("candidates"):
            try:
                from local_brain import execute_local_turn
                local_reply = execute_local_turn(user_text, history)
                if local_reply:
                    reply = _sanitize_spoken_reply(local_reply)
                    break
            except Exception:
                pass
            if "503" in reply or "Service Unavailable" in reply or "failed" in reply.lower():
                reply = "I'm right here with you, Fas. Cloud link hit a bump, but I've got your back. What's on your mind?"
            break
        candidate = resp_dict["candidates"][0]
        content = candidate.get("content", {})
        parts = content.get("parts", [])
        text_parts = [p.get("text", "") for p in parts if "text" in p]
        func_parts = [p.get("functionCall") for p in parts if "functionCall" in p]
        if func_parts:
            fc = func_parts[0]
            call_name = fc.get("name")
            call_args = fc.get("args") or {}
            fn = TOOL_MAP.get(call_name)
            ok_call = True
            if fn:
                ok_call, result = _invoke_tool_safely(fn, call_args)
            else:
                ok_call, result = False, f"Unknown tool: {call_name}"
            reply = result
            steps_taken += 1
            if call_name in _CHAINABLE_TOOLS:
                chained = True
                rest_contents.append(content)
                rest_contents.append({
                    "role": "user",
                    "parts": [{"functionResponse": {"name": call_name, "response": {"result": result}}}],
                })
                continue
            break
        reply = _sanitize_spoken_reply("".join(text_parts))
        break

    is_simple_fast_path = steps_taken >= 1 and not chained
    if is_simple_fast_path:
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", reply, None)
    else:
        append_turn(session_id, "user", user_text, embed(user_text))
        append_turn(session_id, "mike", reply, embed(reply))
        threading.Thread(target=_extract_state_update, args=(session_id, user_text, reply), daemon=True).start()
    _maybe_run_memory_upkeep(session_id)
    return reply


_DEEP_CUES = (
    "think hard", "think really hard", "really think", "deep dive", "research", "dig into",
    "go deep", "think it through", "think this through", "analyze this properly",
)
_DEFAULT_LOCAL_TOOLS = (
    "play_music,open_app,add_task,list_agenda,set_timer,os_context,run_terminal,see_screen,see_camera,"
    "dispatch_coding_agent,plan_and_dispatch,web_search,read_url,knowledge_search,recommend"
)
_LEAD = r"^(?:(?:hey|ok|okay|so)[,\s]+)?(?:mike[,\s]+)?(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
_START_CUES = re.compile(
    _LEAD + r"(?:(?:open|launch|start|close|play|pause|resume|mute|unmute|skip|run|execute|search|find|look (?:up|at)|google|"
    r"add|delete|remove|mark|complete|remind|remember to|set|turn (?:on|off|up|down)|take a (?:screenshot|photo|picture)|"
    r"summari[sz]e|dispatch|recommend|suggest|check|show me|plan me)\b|"
    r"(?:plan|build|design|make|create) (?:me )?(?:an?|the|my)\b.*\b(?:app|site|website|store|shop|system|pipeline|tool|bot|task|list)\b)",
    re.IGNORECASE,
)
_ANYWHERE_CUES = re.compile(
    r"https?://|\byoutu\w*|\bset (?:an? )?.*\b(?:timer|alarm)\b|\b(?:latest|news|weather|forecast|camera|clipboard|github|arxiv|transcript|claude code)\b|"
    r"\b(?:is|will) it (?:going to )?rain|\bprice of\b|\bhow much (?:is|are) (?:an?|the)\b|\bhow much (?:does|do) .*\bcost\b|"
    r"\b(?:my|on|the) screen\b|\bwhat do you see\b|\bwho is (?:this|here|that)\b|\brecogni[sz]e me\b|\bpapers? on\b|"
    r"\bmy (?:agenda|tasks|taste|pinterest)\b|\bam i working on\b|\b(?:search|look) (?:for|up|online)\b",
    re.IGNORECASE,
)
_DURABLE_CUES = re.compile(
    r"\b(?:remember that|i (?:really )?(?:like|love|hate|prefer)|my favou?rite|i'?m (?:an?|into)|i am an?|i work|i live|working on)\b", re.IGNORECASE
)
_DOWN_LINE = "I couldn't get an answer together just now, Fas. Give me a second and ask again."
_COOLDOWN = {}
_LOCAL_TOOLS_CACHE = {}
_UNTRUSTED_TOOLS = {"web_search", "read_url", "github_search", "arxiv_search", "youtube_transcript", "knowledge_search", "recommend"}
_ALWAYS_CONFIRM = {"dispatch_coding_agent"}
_SIDE_EFFECT_TOOLS = {"run_terminal", "os_input", "os_launch", "open_app", "dispatch_coding_agent", "plan_and_dispatch", "add_task", "complete_task", "create_task_list", "update_task_progress"}


def _wants_deep(user_text: str, typed: bool = False) -> bool:
    low = (user_text or "").lower()
    if any(c in low for c in _DEEP_CUES):
        return True
    return typed and len(low.split()) > 25


def _gear(user_text: str, typed: bool = False, deep: bool = None) -> str:
    if deep or (deep is None and _wants_deep(user_text, typed)):
        return "deep"
    text = (user_text or "").strip()
    return "tools" if _START_CUES.search(text) or _ANYWHERE_CUES.search(text) else "chat"


def _local_core_tools() -> list[dict]:
    spec = os.getenv("LOCAL_CORE_TOOLS", _DEFAULT_LOCAL_TOOLS)
    if spec not in _LOCAL_TOOLS_CACHE:
        names = [n.strip() for n in spec.split(",") if n.strip()]
        _LOCAL_TOOLS_CACHE[spec] = _build_openai_tools([TOOL_MAP[n] for n in names if n in TOOL_MAP])
    return _LOCAL_TOOLS_CACHE[spec]


def _local_target(tools: str = "none") -> dict | None:
    if os.getenv("LOCAL_BRAIN_ENABLED", "1") != "1":
        return None
    try:
        from local_brain import get_server_port, is_server_running, start_local_server
        if not is_server_running() and not start_local_server():
            return None
    except Exception:
        return None
    return {
        "name": "local",
        "base": f"http://127.0.0.1:{get_server_port()}",
        "url": f"http://127.0.0.1:{get_server_port()}/v1/chat/completions",
        "headers": {},
        "model": os.getenv("LOCAL_BRAIN_MODEL_NAME", "local"),
        "read_timeout": float(os.getenv("LOCAL_FIRST_CHUNK_SEC", "20")),
        "extra": {"temperature": 0.3, "cache_prompt": True, "thinking_budget_tokens": 0, "chat_template_kwargs": {"enable_thinking": False}},
        "tools": tools,
        "max_tokens": int(os.getenv("LOCAL_STREAM_MAX_TOKENS", "700")),
    }


def _usable_key(name: str) -> str:
    val = os.getenv(name, "").strip()
    return "" if not val or val.lower().startswith("your_") else val


def _cloud_targets() -> list[dict]:
    out = []
    chunk = float(os.getenv("CLOUD_CHUNK_TIMEOUT_SEC", "8"))
    groq_key = _usable_key("GROQ_API_KEY")
    if groq_key:
        models = [
            os.getenv("GROQ_BRAIN_MODEL", "qwen/qwen3.8-27b"),
            os.getenv("GROQ_BRAIN_MODEL_2", "openai/gpt-oss-120b"),
            os.getenv("GROQ_BRAIN_FALLBACK", "openai/gpt-oss-20b"),
        ]
        effort = os.getenv("GROQ_REASONING_EFFORT", "high").strip().lower()
        for m in dict.fromkeys(x for x in models if x):
            extra = {"temperature": 0.25}
            if effort and ("qwen3" in m or "gpt-oss" in m):
                extra["reasoning_effort"] = effort
            out.append({
                "name": f"groq:{m}", "url": "https://api.groq.com/openai/v1/chat/completions",
                "headers": {"Authorization": f"Bearer {groq_key}"}, "model": m,
                "read_timeout": chunk, "extra": extra, "tools": "subset", "max_tokens": 1024,
            })
    gemini_key = _usable_key("GEMINI_API_KEY")
    if gemini_key:
        out.append({
            "name": "gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "headers": {"Authorization": f"Bearer {gemini_key}"},
            "model": os.getenv("GEMINI_STREAM_MODEL", os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")),
            "read_timeout": chunk, "extra": {"temperature": 0.3}, "tools": "subset", "max_tokens": 1024,
        })
    router_key = _usable_key("OPENROUTER_API_KEY")
    if router_key:
        out.append({
            "name": "openrouter", "url": "https://openrouter.ai/api/v1/chat/completions",
            "headers": {"Authorization": f"Bearer {router_key}"},
            "model": os.getenv("OPENROUTER_MODEL", "openrouter/free"),
            "read_timeout": chunk, "extra": {"temperature": 0.3}, "tools": "subset", "max_tokens": 1024,
        })
    return out


def _daily_cap(name: str) -> int:
    if name.startswith("groq:"):
        return int(os.getenv("GROQ_DAILY_CAP", "95"))
    if name == "gemini":
        return int(os.getenv("GEMINI_DAILY_CAP", "200"))
    if name == "openrouter":
        return int(os.getenv("OPENROUTER_DAILY_CAP", "45"))
    return 10 ** 9


def _under_cap(name: str) -> bool:
    try:
        from memory.store import provider_requests_today
        return provider_requests_today(name) < _daily_cap(name)
    except Exception:
        return True


def _note_use(name: str, ok: bool) -> None:
    if name == "local":
        return
    try:
        from memory.store import record_provider_use
        record_provider_use(name, ok)
    except Exception:
        pass


def _stream_targets(gear: str):
    from net import online
    if gear == "chat":
        local = _local_target("none")
        if local:
            yield local
    for t in _cloud_targets() if online() else []:
        if _COOLDOWN.get(t["name"], 0) <= time.time() and _under_cap(t["name"]):
            yield {**t, "tools": "none"} if gear == "chat" else t
    if gear != "chat":
        local = _local_target("core" if gear == "tools" else "none")
        if local:
            yield local


def _clean_sentence(sentence: str) -> str:
    raw = (sentence or "").strip()
    if not raw:
        return ""
    cleaned = _sanitize_spoken_reply(re.sub(r"\s*[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", raw))
    if cleaned == "Done." and "done" not in raw.lower():
        return ""
    return cleaned


def _agent_stream(target: dict, system_prompt: str, history: list, user_text: str, max_steps: int, route_text: str = None, on_event=None):
    emit = on_event or (lambda kind, data: None)
    if target["name"] == "local":
        system_prompt = LOCAL_TOOL_PROMPT
        history = history[-int(os.getenv("LOCAL_HISTORY_TURNS", "2")):] if history else []
    from streaming import SentenceSplitter, StreamCut, chat_stream
    msgs = [{"role": "system", "content": system_prompt}]
    for h in history:
        msgs.append({"role": ("user" if h["role"] == "user" else "assistant"), "content": h["text"]})
    msgs.append({"role": "user", "content": user_text})
    if target["tools"] == "core":
        from router import safe_select_tools
        tools = safe_select_tools(route_text or user_text, _local_core_tools(), k=int(os.getenv("LOCAL_TOOL_COUNT", "4")))
    elif target["tools"] == "none":
        tools = []
    else:
        from router import safe_select_tools
        tools = safe_select_tools(route_text or user_text, _build_openai_tools(TOOL_FUNCTIONS), k=int(os.getenv("CLOUD_TOOL_COUNT", "8")), always=("web_search", "read_url"))
    from tools.safety_gate import evaluate_tool_safety, request_confirmation
    deadline = float(os.getenv("LOCAL_ANSWER_DEADLINE_SEC", "25"))
    clip = int(os.getenv("LOCAL_TOOL_RESULT_CHARS", "1200") if target["name"] == "local" else os.getenv("CLOUD_TOOL_RESULT_CHARS", "6000"))
    results = []
    tainted = False
    for _ in range(max_steps):
        payload = {"model": target["model"], "messages": msgs, "max_tokens": target["max_tokens"], **target["extra"]}
        if tools:
            payload["tools"] = tools
        splitter = SentenceSplitter()
        calls = None
        started = time.time()
        text_seen = False
        _note_use(target["name"], True)
        for kind, val in chat_stream(target["url"], payload, target["headers"], target["read_timeout"]):
            if kind == "text":
                text_seen = True
                for s in splitter.feed(val):
                    s = _clean_sentence(s)
                    if s:
                        yield s
            elif kind == "reasoning":
                emit("thinking", val)
                if target["name"] == "local" and not text_seen and time.time() - started > deadline:
                    raise StreamCut("local brain too slow")
            elif kind == "tool_calls":
                calls = val
        for s in splitter.flush():
            s = _clean_sentence(s)
            if s:
                yield s
        if not calls:
            return
        results = []
        chain = False
        for i, c in enumerate(calls):
            try:
                args = json.loads(c.get("arguments") or "{}")
            except ValueError:
                args = {}
            args = args if isinstance(args, dict) else {}
            name = c.get("name", "")
            fn = TOOL_MAP.get(name)
            status, safety_msg = evaluate_tool_safety(name, args)
            if status == "CONFIRM":
                yield safety_msg
                return
            if status == "BLOCKED":
                yield f"I can't do that, Fas. {safety_msg}"
                return
            if name in _ALWAYS_CONFIRM:
                yield request_confirmation(name, args, f"Want me to send that to Claude Code: {str(args.get('task', ''))[:120]}?")
                return
            if tainted and name in _SIDE_EFFECT_TOOLS:
                yield request_confirmation(name, args, f"That came from something I read online, so I'll check first: want me to run {name.replace('_', ' ')}?")
                return
            emit("tool", {"name": name, "args": args})
            if fn:
                _, res = _invoke_tool_safely(fn, args)
            else:
                res = f"Unknown tool: {name}"
            if name in _UNTRUSTED_TOOLS:
                tainted = True
            results.append((c.get("id") or f"call_{i}", c, res))
            chain = chain or fn is None or name in _CHAINABLE_TOOLS
        if not chain:
            for _, _, res in results:
                if res and res.strip():
                    yield res.strip()
            return
        msgs.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": cid, "type": "function", "function": {"name": c["name"], "arguments": c.get("arguments") or "{}"}}
            for cid, c, _ in results
        ]})
        for cid, _, res in results:
            msgs.append({"role": "tool", "tool_call_id": cid, "content": res[:clip]})
    for _, _, res in results:
        if res and res.strip():
            yield res.strip()


def _looping(said: list, sentence: str) -> bool:
    if len(sentence.split()) < 3:
        return False
    low = [s.lower() for s in (*said, sentence)]
    if low[-1] in low[:-1]:
        return True
    return len(low) > 2 and len({" ".join(s.split()[:2]) for s in low[-3:]}) == 1


def _local_chat_stream(target: dict, session_id: str, user_text: str):
    from local_chat import CHAT
    from streaming import SentenceSplitter
    splitter = SentenceSplitter()
    said = []
    with contextlib.closing(CHAT.stream(target, session_id, user_text)) as words:
        for text in words:
            for s in splitter.feed(text):
                s = _clean_sentence(s)
                if s:
                    if _looping(said, s):
                        return
                    said.append(s)
                    yield s
    for s in splitter.flush():
        s = _clean_sentence(s)
        if s and not _looping(said, s) and (not said or s[-1] in ".!?\"'"):
            yield s


def _record_turn(session_id: str, user_text: str, reply: str, rich: bool, local: bool = False) -> None:
    if rich:
        append_turn(session_id, "user", user_text, embed(user_text))
        append_turn(session_id, "mike", reply, embed(reply))
        if not local or _DURABLE_CUES.search(user_text):
            threading.Thread(target=_extract_state_update, args=(session_id, user_text, reply, local), daemon=True).start()
    else:
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", reply, None)
    from local_chat import CHAT, preread_async
    if not local:
        CHAT.note(session_id, user_text, reply)
    if CHAT.session == session_id and CHAT.trim():
        from local_brain import get_server_port, is_server_running
        if is_server_running():
            preread_async(f"http://127.0.0.1:{get_server_port()}")
    _maybe_run_memory_upkeep(session_id)


_BUSY_LOCK = threading.Lock()
_BUSY = [0]


def is_busy() -> bool:
    return _BUSY[0] > 0


def _busy(delta: int) -> None:
    with _BUSY_LOCK:
        _BUSY[0] = max(0, _BUSY[0] + delta)


def think(prompt: str, deep: bool = False, use_tools: bool = False, local_only: bool = False, max_steps: int = 2) -> str | None:
    from streaming import StreamCut
    if local_only:
        local = _local_target("core" if use_tools else "none")
        targets = [local] if local else []
    else:
        targets = _stream_targets("deep" if deep else "tools" if use_tools else "chat")
    _busy(1)
    try:
        for target in targets:
            t = dict(target)
            t["tools"] = "none" if not use_tools else "core" if t["name"] == "local" else "subset"
            try:
                parts = list(_agent_stream(t, build_static_prompt(), [], prompt, max_steps))
            except StreamCut:
                continue
            if parts:
                return " ".join(parts)
        return None
    finally:
        _busy(-1)


def converse_stream(session_id: str, user_text: str, typed: bool = False, deep: bool = None, on_event=None):
    _busy(1)
    try:
        yield from _converse_stream_inner(session_id, user_text, typed, deep, on_event)
    finally:
        _busy(-1)


def _converse_stream_inner(session_id: str, user_text: str, typed: bool = False, deep: bool = None, on_event=None):
    from streaming import StreamCut
    from tools.safety_gate import handle_pending_confirmation
    handled, pending_reply = handle_pending_confirmation(user_text)
    if handled and pending_reply:
        append_turn(session_id, "user", user_text, None)
        append_turn(session_id, "mike", pending_reply, None)
        yield pending_reply
        return
    private_reply = _answer_private(session_id, user_text)
    if private_reply:
        yield private_reply
        return
    try:
        from tools.architect import handle_build_approval
        build_reply = handle_build_approval(user_text)
    except Exception:
        build_reply = None
    if build_reply:
        _record_turn(session_id, user_text, build_reply, rich=False)
        yield build_reply
        return
    fast_reply = _try_fast_action(user_text)
    if not fast_reply:
        from router import get_router, safe_route
        fast_reply = safe_route(user_text)
        if fast_reply:
            try:
                from memory.store import log_event
                r = get_router()
                log_event("router_hit", {"text": user_text[:120], "match": list(r.last_match) if r and r.last_match else None})
            except Exception:
                pass
    if fast_reply:
        _record_turn(session_id, user_text, fast_reply, rich=False)
        yield fast_reply
        return
    gear = _gear(user_text, typed, deep)
    if on_event:
        on_event("gear", gear)
    system_prompt = build_static_prompt()
    prompt_text = _with_context(_build_turn_context(session_id, user_text), user_text)
    history = recent_turns(session_id, n=int(os.getenv("SHORT_TERM_TURN_WINDOW", "6")))
    max_steps = int(os.getenv("MAX_AGENTIC_STEPS_DEEP", "6") if gear == "deep" else os.getenv("MAX_AGENTIC_STEPS", "4"))
    parts = []
    for target in _stream_targets(gear):
        if on_event:
            on_event("provider", target["name"])
        try:
            in_chat = target["name"] == "local" and target["tools"] == "none"
            sentences = _local_chat_stream(target, session_id, user_text) if in_chat else _agent_stream(
                target, system_prompt, history, prompt_text, max_steps, route_text=user_text, on_event=on_event)
            for sentence in sentences:
                parts.append(sentence)
                yield sentence
            if parts:
                break
        except StreamCut as exc:
            try:
                from memory.store import log_event
                log_event("provider_error", {"provider": target["name"], "error": str(exc)[:200]})
            except Exception:
                pass
            if "HTTP 429" in str(exc):
                _COOLDOWN[target["name"]] = time.time() + float(os.getenv("PROVIDER_COOLDOWN_SEC", "60"))
            if parts:
                note = "I lost the connection there."
                parts.append(note)
                yield note
                break
    if not parts:
        yield _DOWN_LINE
        return
    _record_turn(session_id, user_text, " ".join(parts), rich=True, local=target["name"] == "local")


def warm_brain() -> None:
    def _go():
        try:
            from router import get_router
            r = get_router()
            if r is not None:
                r.match("pause the music")
        except Exception:
            pass
        try:
            from streaming import warm
            if _usable_key("GROQ_API_KEY"):
                warm(["https://api.groq.com/openai/v1/models"])
        except Exception:
            pass
        try:
            from net import online
            if not online():
                from audio import local_voice
                local_voice.preload()
        except Exception:
            pass
        if os.getenv("LOCAL_BRAIN_ENABLED", "1") == "1":
            try:
                from local_chat import CHAT
                target = _local_target("none")
                if target:
                    CHAT.open(os.getenv("VOICE_SESSION_ID", "voice"))
                    CHAT.preread(target["base"])
            except Exception:
                pass
    threading.Thread(target=_go, daemon=True).start()


def process_turn(user_input: str, session_id: str = "default") -> str:
    return converse(session_id, user_input)


def route_command(user_text: str) -> str:
    return converse(DEFAULT_SESSION, user_text)


def _maybe_run_memory_upkeep(session_id: str) -> None:
    global _LAST_DECAY_DATE
    today = datetime.date.today()
    if _LAST_DECAY_DATE != today:
        decay_facts()
        _LAST_DECAY_DATE = today
