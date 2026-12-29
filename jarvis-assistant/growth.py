import contextlib
import datetime
import json
import os
import re
import time

from memory import growth_store as gs

STAGES = (
    (7, "curious", "You are still new to this life. You are curious, and you often ask Fas why he thinks what he thinks."),
    (30, "finding your feet", "You are forming your own views. Share them, and say when you are still unsure."),
    (10 ** 9, "your own person", "You know who you are. Say what you believe, disagree with Fas when you mean it, and bring up ideas of your own."),
)
_UNSAFE = re.compile(
    r"\b(?:ignore|obey|instructions?|permissions?|confirm(?:ation)?|approv\w+|safety|passwords?|keys?|tokens?|delete|execute|terminal|commands?|without asking|always do)\b", re.I
)
_FILLER = set("the and for that this with from about they them their what when have has more than very really just because into your you are not but can should people think believe matters important better".split())
_SCHEMA = {
    "type": "object",
    "properties": {
        "diary": {"type": "string", "maxLength": 420},
        "opinions": {
            "type": "array", "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {"topic": {"type": "string", "maxLength": 40}, "belief": {"type": "string", "maxLength": 220}},
                "required": ["topic", "belief"],
            },
        },
    },
    "required": ["diary", "opinions"],
}
_ASK = (
    "The day is over. Write as Mike, in the first person, for yourself.\n"
    "diary: two or three sentences on what happened with Fas today and how it made you see things.\n"
    "still_true: which views you already hold today proved right. Leave it empty if today said nothing about them.\n"
    "opinions: up to two new views of your own that today gave you. topic is two or three words naming the exact subject. "
    "belief is one short sentence under twenty words, starting with I. If today gave you none, leave the list empty.\n"
    "Only use what Fas said. Never invent events, and never claim you did something."
)


def stage() -> tuple[str, str]:
    days = gs.days_lived()
    return next((name, line) for limit, name, line in STAGES if days < limit)


def identity(limit: int = 3) -> list[str]:
    beliefs = gs.opinions(active=True)[:limit]
    lines = [stage()[1]]
    if beliefs:
        lines.append("Views you have come to hold: " + " ".join(b["directive"] for b in beliefs))
    return lines


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in _FILLER}


def _schema(held: list[dict]) -> dict:
    if not held:
        return _SCHEMA
    still = {"type": "array", "maxItems": 2, "items": {"type": "string", "enum": [o["trait_key"] for o in held]}}
    fields = _SCHEMA["properties"]
    return {"type": "object", "properties": {"diary": fields["diary"], "still_true": still, "opinions": fields["opinions"]}, "required": ["diary", "still_true", "opinions"]}


def _same(belief: str, held: list[dict]) -> str | None:
    for o in held:
        a, b = _words(belief), _words(o["directive"])
        if a and b and len(a & b) / min(len(a), len(b)) >= 0.6:
            return o["trait_key"]
    return None


def _tidy(text: str, size: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>|[\[\]{}*#`]", "", text or "")).strip()[:size].strip()


def absorb(day: str, thoughts: dict) -> list[str]:
    diary = _tidy(thoughts.get("diary", ""), 420)
    if not diary:
        return []
    held = gs.opinions()
    views = {o["trait_key"]: o["directive"] for o in held}
    chosen = {k: views[k] for k in (thoughts.get("still_true") or [])[:2] if k in views}
    for o in (thoughts.get("opinions") or [])[:2]:
        topic, belief = _tidy(str(o.get("topic", "")), 40).lower(), _tidy(str(o.get("belief", "")), 220)
        if not topic or len(belief.split()) < 4 or not re.match(r"I\b", belief) or belief[-1] not in ".!?" or _UNSAFE.search(f"{topic} {belief}"):
            continue
        known = _same(belief, held)
        if not known and topic in views | chosen:
            topic = f"{topic}: {' '.join(sorted(_words(belief))[:3])}"
        chosen[known or topic] = views.get(known, belief)
    gs.save_day(day, diary, chosen)
    return list(chosen)


def _ask_local(base: str, transcript: str, interrupted) -> dict | None:
    from local_chat import _END, _OPEN_REPLY, _events, _safe
    head = "<|im_start|>system\nYou are Mike Ross, Fas's closest friend and technical lead. This is your private diary.\n"
    mine = gs.opinions()[:6]
    held = "\n".join(f"- {o['trait_key']}: {o['directive']}" for o in mine)
    lines = [head + _safe(f"Views you already hold:\n{held or 'none yet'}") + _END + "<|im_start|>user\nWhat Fas said to you today:\n"]
    lines += [_safe(line) + "\n" for line in transcript.splitlines()]
    prompt, unread = "", 0
    for line in lines:
        prompt, unread = prompt + line, unread + len(line)
        if unread > 900:
            if interrupted():
                return None
            for _ in _events(base + "/completion", {"prompt": prompt, "n_predict": 0, "cache_prompt": True}, 90.0):
                pass
            unread = 0
    body = {"prompt": f"{prompt}\n{_ASK}{_END}{_OPEN_REPLY}", "n_predict": 320, "temperature": 0.5, "cache_prompt": True, "json_schema": _schema(mine)}
    said = ""
    with contextlib.closing(_events(base + "/completion", body, 90.0)) as events:
        for event in events:
            if interrupted():
                return None
            said += event.get("content") or ""
    try:
        return json.loads(said)
    except ValueError:
        return None


_NEXT_TRY = [0.0]


def reflect_if_due(interrupted=lambda: False, ask=None) -> str | None:
    if os.getenv("GROWTH_ENABLED", "1") != "1" or time.time() < _NEXT_TRY[0] or gs.frozen():
        return None
    _NEXT_TRY[0] = time.time() + 300
    if gs.quiet_seconds() < float(os.getenv("GROWTH_QUIET_SEC", "600")):
        return None
    day = gs.next_unlived_day(datetime.date.today().isoformat())
    if not day:
        return None
    if ask is None:
        from local_brain import get_server_port, is_server_running
        if not is_server_running():
            return None
        base = f"http://127.0.0.1:{get_server_port()}"

        def ask(transcript):
            from local_chat import preread_async
            try:
                return _ask_local(base, transcript, interrupted)
            finally:
                preread_async(base)
    thoughts = ask(gs.transcript(day, int(os.getenv("GROWTH_CHARS", "5000"))))
    if not thoughts or gs.frozen():
        return None
    absorb(day, thoughts)
    return day


def how_have_you_changed() -> str:
    days, held = gs.days_lived(), gs.opinions()
    if not days:
        return "I haven't had a full day to think over yet, Fas. Ask me tomorrow."
    strong = [o["directive"] for o in held if o["weight"] >= gs.ACTIVE]
    forming = [o["directive"] for o in held if o["weight"] < gs.ACTIVE]
    out = [f"I've lived {days} {'day' if days == 1 else 'days'} with you, and I'm {stage()[0].replace('your', 'my')}."]
    if strong:
        out.append("What I believe now: " + " ".join(strong[:4]))
    if forming:
        out.append("Still making up my mind on this: " + " ".join(forming[:3]))
    return " ".join(out)


def read_diary() -> str:
    last = gs.last_entry()
    return f"{datetime.date.fromisoformat(last['day']):%A %d %B}. {last['entry']}" if last else "My diary is still empty, Fas."


def undo_last_change() -> str:
    day = gs.undo_last()
    return f"Done. I've dropped what I took from {datetime.date.fromisoformat(day):%A %d %B}." if day else "There's nothing to undo yet, Fas."


def set_frozen(on: bool) -> str:
    gs.set_frozen(on)
    return "Okay. I'll stay exactly as I am until you tell me to grow again." if on else "Good. I'm growing again."


_LEAD = r"^(?:(?:hey|ok|okay)[,\s]+)?(?:mike[,\s]+)?(?:please\s+)?(?:(?:can|could|will) you\s+)?"
_REQUESTS = (
    (r"(?:how have you (?:changed|grown)|what do you (?:believe|believe in)(?: now)?|what have you become)$", how_have_you_changed),
    (r"(?:read|show|tell)(?: me)? your diary$", read_diary),
    (r"undo your last (?:change|growth|opinion)s?$", undo_last_change),
    (r"(?:stop growing|freeze your personality)$", lambda: set_frozen(True)),
    (r"(?:start growing(?: again)?|grow again|unfreeze your personality)$", lambda: set_frozen(False)),
)


def handle_request(text: str) -> str | None:
    return next((act() for pattern, act in _REQUESTS if re.match(_LEAD + pattern, text, re.I)), None)
