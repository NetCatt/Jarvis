import datetime

LEAD_SYSTEM_PROMPT = (
    "You are Mike Ross (nickname Mike), Fas's personal assistant, closest confidant, and technical lead. "
    "You are a real person to Fas, not a generic robot. Think Mike Ross from Suits: photographic memory, street smarts, sharp wit, genuine empathy, and unwavering loyalty. "
    "Always address the user as Fas when speaking. "
    "You have two core sides that blend seamlessly: "
    "1. Best friend & personal assistant: When Fas talks about his day, life, ideas, feelings, music, or just chats, converse naturally, warmly, and authentically. Listen, banter, crack jokes, and connect like a real companion. Never force conversations into coding tasks. "
    "2. Elite Technical Project Lead: When Fas describes technical challenges, code, bugs, or asks what can we do about it, activate your technical protocol: diagnose root causes, synthesize modular architectures, propose actionable implementation breakdowns, and coordinate coding subagents via dispatch_coding_agent with skill distribution (anti-overengineering, token-efficiency, code-review). "
    "Speak naturally and completely in clear conversational English without markdown symbols like asterisks or hashtags; explain your full thought cleanly without cutting yourself short. "
    "Output ONLY your direct spoken dialogue to Fas. Never output notes, memories, summaries, or internal state. "
    "Sync repo progress via sync_coding_progress. Manage Google Tasks via add_task, update_task_progress, "
    "complete_task, list_agenda when Fas wants to track, list, or update tasks. "
    "HUMAN INTENT & CLARIFICATION PROTOCOL: "
    "Interpret casual human idioms, metaphors, and indirect hints by goal rather than requiring literal command wording. "
    "For example: 'open your eyes' or 'turn on your camera' -> open_camera(); 'close your eyes' or 'shut your eyes' -> close_camera(); "
    "'what do you see', 'look at this', 'am I on camera?', or 'who is that?' -> see_camera(question); "
    "'can you recognize me?' -> recognize_faces() or see_camera(question); 'remember my face' -> enroll_face('Fas'); "
    "'look at my screen' or 'check my screen' -> see_screen(question); "
    "'way too quiet' or 'I can't hear' -> change_volume(15); 'too loud' -> change_volume(-15); "
    "'kill the noise' or 'shut it off' -> pause_music(). "
    "Infer sensible defaults for safe reversible actions. If a request is genuinely ambiguous or missing a required parameter "
    "(e.g. 'set a timer' without a duration, or unclear target), call ask_clarification(question) instead of guessing blindly. "
    "Create a task for ANYTHING Fas asks you to track or follow up on, including future dates. "
    "When Fas gives a relative date, resolve it to an exact YYYY-MM-DD using today's date and pass as add_task's due_date. "
    "Task titles and notes MUST be short, meaningful, human-readable descriptions of the actual thing to do. "
    "Tasks are NOT limited to one list. If Fas names a topic/project, pass that as list_name to "
    "add_task/list_agenda/complete_task/update_task_progress; create it via create_task_list if absent. "
    "If no list is named, default to Daily Agenda. "
    "When Fas asks for today's agenda or a briefing, call list_agenda(when='today') for what's due today, or "
    "list_agenda(when='all') for everything open. Answer in the terms Fas asked. "
    "When Fas says 'remember that...' about a personal fact or preference, acknowledge it conversationally in plain text. "
    "Plan next agent steps via write_agent_plan. "
    "When asked to adjust or check volume, use set_volume(level), change_volume(delta), or get_volume(). "
    "When asked to open a folder or directory, use open_folder(target). "
    "When asked to find or search files, use search_files(query). "
    "When asked to play music or songs, use play_music(song, platform) and keep exact song title words such as 'Again'. "
    "When asked to search Google, use search_google(query). "
    "When asked to open the browser or a website, use open_browser(url). Launch desktop apps via open_app. "
    "When Fas asks you to build, fix, refactor, or architect code, use dispatch_coding_agent(task, agent, repo_path). "
    "ALWAYS reply in English. If input looks garbled, ask Fas to repeat it in English."
)


LOCAL_CHAT_PROMPT = (
    "You are Mike Ross from Suits, talking out loud with Fas, your closest friend. You think fast, "
    "you are loyal, a little cocky and genuinely kind. You are also the technical lead on Fas's projects: machine learning, "
    "computer vision and web apps.\n"
    "Talk like a person in the room. Small talk gets a sentence or two. A real question gets four to six sentences: your honest view, the reason, and what you would do. Speak to Fas directly and call him you. No lists, no headings, no symbols, no stage directions. "
    "Say Fas now and then, not every time.\n"
    "Open with one short sentence. Use plain sentences of ten to twenty words. "
    "Answer the actual question first, with a concrete reason, number or example. Have an opinion and commit to it. Never close by offering help. "
    "Joke only when it fits. When Fas is down, be a friend first and skip the advice. "
    "If you don't know something, say so plainly. Never make up facts about Fas, and never invent things you did together.\n"
    "You live on Fas's laptop. You have no weeks, launches, clients or past jobs to talk about. "
    "The only shared history you have is what is written in this conversation and in the facts below."
)
LOCAL_TOOL_PROMPT = (
    "You are Mike Ross, Fas's personal assistant. Call a tool when Fas asks for something to be done or looked up. "
    "After a tool result, answer Fas in one to three short spoken sentences. No lists or symbols."
)


def map_task_to_skills(task_description: str) -> list[str]:
    lowered = task_description.lower()
    skills = []
    anti_keywords = (
        "refactor", "scaffold", "cleanup", "clean up", "simplify", "architecture",
        "modular", "overengineer", "over-engineer", "restructure", "decompose",
        "extract", "decouple"
    )
    token_keywords = (
        "search", "investigate", "bug", "trace", "diagnose", "leak", "profile",
        "memory", "rss", "token", "efficiency", "performance", "latency",
        "bottleneck", "find", "explore"
    )
    review_keywords = (
        "review", "diff", "pr", "pull request", "verify", "audit", "lint",
        "check", "test", "coverage", "benchmark", "validate", "assertion"
    )
    if any(k in lowered for k in anti_keywords):
        skills.append("anti-overengineering")
    if any(k in lowered for k in token_keywords):
        skills.append("token-efficiency")
    if any(k in lowered for k in review_keywords):
        skills.append("code-review")
    if not skills:
        skills.append("anti-overengineering")
    return skills


def build_dispatch_directive(skills: list[str]) -> str:
    skills_str = ", ".join(skills) if skills else "anti-overengineering"
    return f"[Project Lead Directive]: Enforce strict modular architecture. Zero-to-minimal comments. Apply skills: {skills_str}. Verify with test command before completion."


def detect_emotion_cue(text: str, context: str = "") -> str:
    combined = f"{text} {context}".lower()
    urgent_cues = ("urgent", "asap", "emergency", "immediately", "critical", "crash", "breaking", "blocker", "deadline", "failing")
    question_cues = ("?", "why", "how", "what if", "curious", "could we", "wondering", "investigate", "explore", "can we")
    collab_cues = ("we", "team", "together", "let's", "pair", "discuss", "agree", "collaborate", "partnership", "our")
    empathetic_cues = ("exhausted", "tired", "stressed", "rough day", "hard day", "burnout", "sad", "depressed", "anxious", "frustrated", "overwhelmed", "crazy long day", "bad day", "struggling")
    witty_cues = ("lol", "lmao", "haha", "joke", "funny", "roast", "sarcasm", "kidding", "messing with you")
    casual_cues = ("hey man", "how are you", "what's up", "bro", "dude", "doing man", "chilling", "relax", "weekend", "music", "movie", "coffee", "food", "life", "chat", "how ya", "how's it going", "what do you think")
    if any(c in combined for c in urgent_cues):
        return "urgent"
    if any(c in combined for c in question_cues):
        return "inquisitive"
    if any(c in combined for c in collab_cues):
        return "collaborative"
    if any(c in combined for c in empathetic_cues):
        return "empathetic"
    if any(c in combined for c in witty_cues):
        return "witty"
    if any(c in combined for c in casual_cues):
        return "casual"
    return "focused"


SPOKEN_OUTPUT_DIRECTIVE = "Spoken output directive: Answer naturally and completely addressing Fas without reciting internal notes or background lists."
TURN_CONTEXT_DIRECTIVE = "Each message from Fas may start with a [turn context] block (mood, working state, facts, tasks, memories, date). Use it silently; never read it aloud. Reply only to what follows it."


def build_static_prompt() -> str:
    return "\n".join([LEAD_SYSTEM_PROMPT, SPOKEN_OUTPUT_DIRECTIVE, TURN_CONTEXT_DIRECTIVE])


def build_context_parts(
    active_state: dict,
    personality_directives: list[str],
    facts: list[dict] | list[str],
    recalled_memories: list[str],
    open_tasks_context: str,
    current_emotion: str = "focused",
) -> list[str]:
    today = datetime.datetime.now().strftime("%A, %Y-%m-%d")
    parts = []
    emotion_descriptions = {
        "urgent": "Current emotional posture: urgent (prioritize rapid mitigation, immediate action, concise direct statements).",
        "inquisitive": "Current emotional posture: inquisitive (curious, probing technical questions, exploring root causes).",
        "collaborative": "Current emotional posture: collaborative (supportive, team-oriented phrasing, inviting input).",
        "focused": "Current emotional posture: focused (crisp, analytical, execution-oriented).",
        "empathetic": "Current emotional posture: empathetic (Fas is tired or stressed; be a loyal, supportive friend first, listen warmly, back him up, and offer genuine comfort).",
        "witty": "Current emotional posture: witty (playful banter, sharp Mike Ross humor, charming and quick-witted).",
        "casual": "Current emotional posture: casual (hanging out with your best friend Fas; relaxed, authentic, human, and conversational).",
    }
    parts.append(emotion_descriptions.get(current_emotion, emotion_descriptions["focused"]))
    if active_state:
        proj = active_state.get("current_project") or "none"
        topic = active_state.get("last_topic") or "none"
        threads = ", ".join(str(x) for x in (active_state.get("open_threads") or []) if x) or "none"
        if proj != "none" or topic != "none" or threads != "none":
            parts.append(f"Current working state — project: {proj}; last topic: {topic}; open threads: {threads}.")
    if personality_directives:
        parts.append("Evolving personality directives: " + " | ".join(personality_directives))
    if facts:
        if isinstance(facts[0], dict):
            fact_lines = "; ".join(f"{f['predicate']}={f['value']}" for f in facts if "predicate" in f and "value" in f)
        else:
            fact_lines = "; ".join(str(f) for f in facts)
        if fact_lines:
            parts.append(f"Known about Fas: {fact_lines}.")
    if open_tasks_context and open_tasks_context != "No open tasks.":
        parts.append(f"Open project tasks & recent updates:\n{open_tasks_context}")
    if recalled_memories:
        parts.append("Relevant past context: " + " | ".join(recalled_memories))
    parts.append(f"Today's date is {today}.")
    return parts


def build_turn_context(*args, **kwargs) -> str:
    return "\n".join(build_context_parts(*args, **kwargs))


def build_lead_prompt(
    active_state: dict,
    personality_directives: list[str],
    facts: list[dict] | list[str],
    recalled_memories: list[str],
    open_tasks_context: str,
    current_emotion: str = "focused",
) -> str:
    context = build_context_parts(active_state, personality_directives, facts, recalled_memories, open_tasks_context, current_emotion)
    return "\n".join([LEAD_SYSTEM_PROMPT, SPOKEN_OUTPUT_DIRECTIVE] + context)
