import base64
import collections
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_FILE = os.path.join(ROOT, "data", "pinterest_token.json")
API = "https://api.pinterest.com/v5"
_FOCUS = {
    "fashion": ("fashion", "outfit", "style", "clothes", "clothing", "wear", "streetwear", "fit"),
    "furniture": ("furniture", "interior", "room", "decor", "home", "bedroom", "living", "apartment"),
    "web design": ("web design", "webdesign", "ui", "ux", "website", "landing", "web", "interface"),
    "lamps": ("lamp", "lamps", "lighting", "light", "lights"),
}
_STOP = set("the a an and or of for to in on with my your this that is are be by at from it as new best how diy ideas idea".split())
_TASTE_WORDS = ("recommend", "suggest", "buy", "wear", "outfit", "style", "room", "decor", "furniture", "lamp", "design", "taste", "aesthetic", "gift", "look good")


class PinterestError(Exception):
    pass


class PinterestAccessDenied(PinterestError):
    pass


def _load_token() -> dict | None:
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _refresh(tok: dict) -> dict:
    app_id = os.getenv("PINTEREST_APP_ID", "").strip()
    secret = os.getenv("PINTEREST_APP_SECRET", "").strip()
    if not (app_id and secret and tok.get("refresh_token")):
        raise PinterestError("Pinterest login expired. Run scripts/pinterest_auth.py again.")
    basic = base64.b64encode(f"{app_id}:{secret}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}).encode()
    req = urllib.request.Request(f"{API}/oauth/token", data=body, headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        new = json.loads(resp.read().decode("utf-8"))
    tok.update(new)
    tok["expires_at"] = time.time() + float(new.get("expires_in", 0))
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump(tok, f)
    return tok


def _token() -> str:
    tok = _load_token()
    if not tok or not tok.get("access_token"):
        raise PinterestError("Pinterest isn't linked yet. Run scripts/pinterest_auth.py once.")
    if float(tok.get("expires_at", 0)) - 120 < time.time():
        tok = _refresh(tok)
    return tok["access_token"]


def _http_get(url: str, token: str) -> dict:
    if not url.startswith(API + "/"):
        raise PinterestError("refusing non-API request")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api_get(path: str, params: dict | None = None, getter=None) -> dict:
    getter = getter or _http_get
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        return getter(url, _token())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
        if exc.code == 403 and "PINNER_DATA_ACCESS_DENIED" in detail.upper():
            raise PinterestAccessDenied("Pinterest says this app can't read pins for a personal account. Switch the account to Business, then relink.") from exc
        if exc.code == 401:
            tok = _load_token() or {}
            _refresh(tok)
            return getter(url, _token())
        if exc.code == 429:
            raise PinterestError("Pinterest rate limit hit; I'll try again later.") from exc
        raise PinterestError(f"Pinterest API error {exc.code}: {detail[:120]}") from exc


def _paged(path: str, limit: int, getter=None) -> list[dict]:
    items, bookmark = [], None
    while len(items) < limit:
        params = {"page_size": min(250, limit - len(items))}
        if bookmark:
            params["bookmark"] = bookmark
        data = api_get(path, params, getter)
        items += data.get("items") or []
        bookmark = data.get("bookmark")
        if not bookmark:
            break
    return items[:limit]


def list_boards(getter=None) -> list[dict]:
    return _paged("/boards", 500, getter)


def board_pins(board_id: str, limit: int = 500, getter=None) -> list[dict]:
    return _paged(f"/boards/{board_id}/pins", limit, getter)


def focus_category(board_name: str) -> str | None:
    low = f" {(board_name or '').lower()} "
    for cat, words in _FOCUS.items():
        if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in words):
            return cat
    return None


def pin_text(pin: dict) -> dict:
    link = pin.get("link") or ""
    domain = urllib.parse.urlparse(link).netloc.replace("www.", "") if link else ""
    return {
        "title": (pin.get("title") or "").strip()[:140],
        "description": (pin.get("description") or "").strip()[:200],
        "alt_text": (pin.get("alt_text") or "").strip()[:200],
        "domain": domain,
        "color": pin.get("dominant_color") or "",
        "product": bool(pin.get("is_product")),
        "created_at": (pin.get("created_at") or "")[:10],
    }


def digest(board_name: str, pins: list[dict], sample: int = 30) -> str:
    texts = [pin_text(p) for p in pins]
    words = collections.Counter()
    for t in texts:
        for w in re.findall(r"[a-z][a-z\-]{2,}", f"{t['title']} {t['description']} {t['alt_text']}".lower()):
            if w not in _STOP:
                words[w] += 1
    domains = collections.Counter(t["domain"] for t in texts if t["domain"])
    colors = collections.Counter(t["color"] for t in texts if t["color"])
    recent = sorted(texts, key=lambda t: t["created_at"], reverse=True)[:sample]
    lines = [
        f"Board '{board_name}': {len(pins)} pins, {sum(t['product'] for t in texts)} products.",
        "Frequent words: " + ", ".join(w for w, _ in words.most_common(25)),
        "Top sites: " + ", ".join(d for d, _ in domains.most_common(8)),
        "Dominant colours: " + ", ".join(c for c, _ in colors.most_common(8)),
        "Recent pins:",
    ]
    for t in recent:
        bits = " | ".join(x for x in (t["title"], t["alt_text"] or t["description"]) if x)
        if bits:
            lines.append(f"- {bits[:220]}")
    return "\n".join(lines)


def _save(key: str, value: str) -> None:
    from memory.store import set_control, upsert_fact
    set_control(key, value)
    try:
        upsert_fact("Fas", key, value[:400], confidence=0.9)
    except TypeError:
        upsert_fact("Fas", key, value[:400])


def sync_taste(full: bool = False, getter=None, thinker=None) -> str:
    from memory.store import get_control
    sketch_thinker = thinker
    if thinker is None:
        from brain import think

        def thinker(prompt):
            return think(prompt, deep=True)

        def sketch_thinker(prompt):
            return think(prompt, local_only=True)
    try:
        boards = list_boards(getter)
    except PinterestError as exc:
        return str(exc)
    if not boards:
        return "Your Pinterest has no boards I can read."
    focus = [(b, focus_category(b.get("name", ""))) for b in boards]
    focus = [(b, c) for b, c in focus if c]
    sections = []
    for b, cat in focus:
        try:
            pins = board_pins(b["id"], int(os.getenv("PINTEREST_PINS_PER_BOARD", "400")), getter)
        except PinterestError as exc:
            return str(exc)
        sections.append(f"[{cat}]\n" + digest(b.get("name", ""), pins))
    if sections:
        prompt = (
            "From these Pinterest board digests (text only), write Fas's taste profile: one short paragraph per category "
            "(fashion, furniture, web design, lamps) naming concrete styles, materials, colours, brands or sites, and what he avoids if visible. "
            "End with a one-line overall aesthetic. Under 300 words. No preamble.\n\n" + "\n\n".join(sections)
        )
        profile = thinker(prompt)
        if profile:
            _save("taste_profile", profile.strip())
            summary = thinker("Compress this taste profile into 2 sentences, under 350 characters:\n\n" + profile)
            if summary:
                _save("taste_summary", summary.strip()[:350])
    if full or not get_control("personality_sketch", ""):
        overview = []
        for b in boards[:60]:
            try:
                pins = board_pins(b["id"], 20, getter)
            except PinterestError:
                pins = []
            titles = "; ".join(t["title"] or t["alt_text"] for t in map(pin_text, pins) if t["title"] or t["alt_text"])
            overview.append(f"- {b.get('name', '')} ({b.get('pin_count', len(pins))} pins): {titles[:400]}")
        sketch = sketch_thinker(
            "These are all of Fas's Pinterest boards with a sample of pin titles. In under 150 words, describe what they say "
            "about his interests, lifestyle and aesthetic, as a friend would. Only what the boards support.\n\n" + "\n".join(overview)[:6000]
        )
        if sketch:
            _save("personality_sketch", sketch.strip())
    names = ", ".join(sorted({c for _, c in focus})) or "no matching boards"
    return f"Pinterest read: {len(boards)} boards, focus on {names}. Taste profile updated."


_TASTE_PRIVATE = "Your taste profile is marked private, Fas, so I'm not sending it anywhere."


def _taste_private() -> bool:
    from memory.store import list_facts
    return any(f["private"] for f in list_facts() if f["predicate"] in ("taste_profile", "taste_summary"))


def taste_summary() -> str:
    from memory.store import get_control
    return "" if _taste_private() else get_control("taste_summary", "")


def wants_taste(user_text: str) -> bool:
    low = (user_text or "").lower()
    return any(w in low for w in _TASTE_WORDS)


def my_taste() -> str:
    from memory.store import get_control
    profile = get_control("taste_profile", "")
    if not profile:
        return "I haven't read your Pinterest yet. Link it with scripts/pinterest_auth.py, then say 'check my Pinterest'."
    return _TASTE_PRIVATE if _taste_private() else profile


def recommend(category: str, budget: str = "") -> str:
    from memory.store import get_control
    profile = get_control("taste_profile", "")
    if not profile or _taste_private():
        return my_taste()
    from brain import think
    prompt = (
        f"Fas wants recommendations for: {category}" + (f" (budget: {budget})" if budget else "") + ".\n"
        f"His taste profile from Pinterest:\n{profile}\n\n"
        "Search the web for current options that match this taste, then give the top 5. For each: name, one line on why it fits "
        "his taste specifically, rough price if known, and the link. Keep it tight."
    )
    return think(prompt, deep=True, use_tools=True, max_steps=5) or "I couldn't pull recommendations right now. Try again in a minute."


def pinterest_refresh() -> str:
    from memory.store import enqueue_job, has_job
    if not _load_token():
        return "Pinterest isn't linked yet. Run scripts/pinterest_auth.py once."
    if has_job("pinterest_sync"):
        return "I'm already reading your Pinterest."
    enqueue_job("pinterest_sync", {"notify": True, "full": False})
    return "Reading your Pinterest boards in the background. I'll tell you when your taste profile is ready."
