import re

from streaming import LocalSpeech

_PROFILES = {
    "taste_profile": ("taste", "pinterest"),
    "taste_summary": ("taste", "pinterest"),
    "personality_sketch": ("personality", "sketch"),
    "youtube_profile": ("youtube",),
    "youtube_profile_raw": ("youtube",),
}
_PROFILE_NOUNS = {"history", "profile", "interests", "data", "habits", "boards", "style"}
_STOP = set(
    "the and for that this those these with from about all any every everything anything something nothing stuff things thing "
    "what who when where why how you your yours mine our his her its was were are has have had did does said told know knew "
    "tell please just now ever again conversation conversations memory".split()
)
_LEAD = r"^(?:(?:hey|ok|okay)[,\s]+)?(?:mike[,\s]+)?(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
_KNOW = re.compile(_LEAD + r"(?:tell me\s+)?what (?:(?:do )?you know|have you learned|do you remember) about me\b", re.I)
_WATCH = re.compile(_LEAD + r"(?:what do i (?:usually |mostly )?watch\b|(?:what|show|tell|describe)\b.*\bmy youtube (?:interests|history|profile|habits)\b)", re.I)
_KEEP = re.compile(_LEAD + r"(keep|make|mark) (.+?) (?:as )?private$", re.I)
_FORGET = re.compile(_LEAD + r"forget (?:about |everything about |what i (?:said|told you) about |that |the fact that )?(.+)$", re.I)


def _topic_words(topic: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_]+", (topic or "").lower()) if len(w) > 2 and w not in _STOP]


def _profile_keys(words: list[str]) -> list[str]:
    return [k for k, names in _PROFILES.items() if set(words) & set(names) and set(words) <= set(names) | _PROFILE_NOUNS]


def _match(words: list[str]) -> list[int]:
    from memory.store import has_words, list_facts
    if not words:
        return []
    keys = _profile_keys(words)
    return [
        f["id"] for f in list_facts()
        if has_words(f"{f['predicate'].replace('_', ' ')} {f['value']}", words)
        or f["predicate"] in keys
        or (f["predicate"] == "youtube_interests" and "youtube_profile" in keys)
    ]


def what_you_know() -> str:
    from memory.store import get_control, list_facts
    facts = [f for f in list_facts() if f["predicate"] not in _PROFILES][:12]
    lines = [f"{f['predicate'].replace('_', ' ')}: {f['value']}{' (private)' if f['private'] else ''}." for f in facts]
    names = {"taste_profile": "a Pinterest taste profile", "personality_sketch": "a personality sketch", "youtube_profile": "a YouTube profile"}
    have = [label for key, label in names.items() if get_control(key, "")]
    if have:
        lines.append("I also keep " + ", ".join(have) + ".")
    return " ".join(lines) or "Nothing stored about you yet, Fas."


def keep_private(topic: str) -> str:
    from memory.store import set_fact_private
    words = _topic_words(topic)
    n = set_fact_private(_match(words))
    if not n:
        return "I couldn't find a stored fact matching that, Fas."
    return f"Done. {n} {'fact stays' if n == 1 else 'facts stay'} on this laptop."


def forget(topic: str) -> str:
    from memory.store import delete_facts, delete_turns_matching, get_control, set_control
    words = _topic_words(topic)
    if not words:
        return "Tell me what to forget, Fas. I won't wipe everything on a vague ask."
    facts = delete_facts(_match(words))
    profiles = [k for k in _profile_keys(words) if get_control(k, "")]
    for key in profiles:
        set_control(key, "")
    turns = delete_turns_matching(words)
    from memory.growth_store import forget_words
    thoughts = forget_words(words)
    if not (facts or turns or profiles or thoughts):
        return "I had nothing stored on that."
    return f"I removed {facts} facts, {turns} messages and {len(profiles)} profile entries." + (f" I let go of {thoughts} of my own thoughts on it too." if thoughts else "")


def handle_private_request(user_text: str) -> tuple[str, bool] | None:
    text = re.sub(r"\s+", " ", user_text or "").strip(" .!?")
    from growth import handle_request
    grown = handle_request(text)
    if grown:
        return LocalSpeech(grown), True
    if _KNOW.search(text):
        return LocalSpeech(what_you_know()), True
    if _WATCH.search(text):
        from tools.youtube_profile import youtube_interests
        return LocalSpeech(youtube_interests()), True
    m = _KEEP.match(text)
    if m and (m.group(1).lower() == "keep" or _match(_topic_words(m.group(2)))):
        return LocalSpeech(keep_private(m.group(2))), True
    m = _FORGET.match(text)
    if m:
        words = _topic_words(m.group(1))
        if words:
            from tools.safety_gate import request_confirmation
            return request_confirmation("forget", {"topic": m.group(1)}, "That deletes it from my memory for good, Fas. Go ahead?"), False
        if re.search(r"\beverything\b", text, re.I):
            return forget(""), False
    return None
