import collections
import csv
import datetime
import html
import io
import json
import os
import re
import zipfile

_STOP = set(
    "the a an and or of for to in on with my your this that is are be by at from it as new how why what you i we "
    "vs official video full part ep episode live shorts short 2024 2025 2026 feat ft".split()
)
_HTML_ENTRY = re.compile(
    r'Watched\s*<a href="(?P<url>[^"]+)">(?P<title>.*?)</a><br>\s*(?:<a href="[^"]*">(?P<channel>.*?)</a><br>)?\s*(?P<time>[^<]+)<br>',
    re.S,
)


class TakeoutReader:
    def __init__(self, path: str):
        self.path = path
        self._zip = zipfile.ZipFile(path) if path.lower().endswith(".zip") else None

    def names(self) -> list[str]:
        if self._zip:
            return self._zip.namelist()
        out = []
        for root, _, files in os.walk(self.path):
            for f in files:
                out.append(os.path.relpath(os.path.join(root, f), self.path).replace("\\", "/"))
        return out

    def read(self, name: str) -> str:
        if self._zip:
            return self._zip.read(name).decode("utf-8", "replace")
        with open(os.path.join(self.path, name), encoding="utf-8", errors="replace") as f:
            return f.read()

    def find(self, pattern: str) -> list[str]:
        rx = re.compile(pattern, re.I)
        return [n for n in self.names() if rx.search(n)]


def _parse_time(value: str) -> datetime.datetime | None:
    v = (value or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.datetime.strptime(v, fmt)
        except ValueError:
            pass
    m = re.match(r"([A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2}:\d{2}\s*[AP]M)", v.replace("\u202f", " "))
    if m:
        try:
            return datetime.datetime.strptime(m.group(1), "%b %d, %Y, %I:%M:%S %p")
        except ValueError:
            return None
    return None


def parse_watch_history(text: str, is_json: bool) -> list[dict]:
    rows = []
    if is_json:
        for item in json.loads(text or "[]"):
            details = " ".join(d.get("name", "") for d in item.get("details") or [])
            if "Google Ads" in details:
                continue
            title = re.sub(r"^Watched\s+", "", item.get("title") or "").strip()
            subs = item.get("subtitles") or [{}]
            rows.append({
                "title": title, "url": item.get("titleUrl") or "", "channel": (subs[0] or {}).get("name", ""),
                "time": _parse_time(item.get("time", "")),
            })
    else:
        for m in _HTML_ENTRY.finditer(text or ""):
            rows.append({
                "title": html.unescape(m.group("title")).strip(), "url": html.unescape(m.group("url")),
                "channel": html.unescape(m.group("channel") or "").strip(), "time": _parse_time(m.group("time")),
            })
    return [r for r in rows if r["title"] and not r["title"].startswith("https://")]


def parse_csv_rows(text: str) -> list[dict]:
    text = (text or "").lstrip("\ufeff")
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]


def build_profile(history: list[dict], subscriptions: list[str], playlists: list[str], now: datetime.datetime | None = None) -> dict:
    now = now or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    year_ago = now - datetime.timedelta(days=365)
    recent_cut = now - datetime.timedelta(days=90)
    timed = [h for h in history if h["time"]]
    last_year = [h for h in timed if h["time"] >= year_ago] or history
    channels = collections.Counter(h["channel"] for h in last_year if h["channel"])
    recent_channels = collections.Counter(h["channel"] for h in timed if h["time"] >= recent_cut and h["channel"])
    words = collections.Counter()
    for h in last_year:
        for w in re.findall(r"[a-z][a-z0-9+\-]{2,}", h["title"].lower()):
            if w not in _STOP:
                words[w] += 1
    hours = collections.Counter(h["time"].hour for h in last_year if h["time"])
    shorts = sum(1 for h in last_year if "/shorts/" in h["url"])
    rising = [c for c, n in recent_channels.most_common(15) if channels.get(c, 0) <= n * 1.6][:8]
    return {
        "videos_last_year": len(last_year),
        "shorts_share": round(shorts / max(1, len(last_year)), 2),
        "top_channels": [c for c, _ in channels.most_common(25)],
        "rising_channels": rising,
        "top_words": [w for w, _ in words.most_common(40)],
        "busiest_hours": [h for h, _ in hours.most_common(4)],
        "subscriptions": subscriptions[:60],
        "playlists": playlists[:30],
        "sample_recent_titles": [h["title"] for h in sorted(timed, key=lambda x: x["time"], reverse=True)[:40]],
    }


def load_takeout(path: str) -> dict:
    reader = TakeoutReader(path)
    history = []
    for name in reader.find(r"history/watch-history\.json$"):
        history += parse_watch_history(reader.read(name), True)
    if not history:
        for name in reader.find(r"history/watch-history\.html$"):
            history += parse_watch_history(reader.read(name), False)
    subscriptions = []
    for name in reader.find(r"subscriptions/subscriptions\.csv$"):
        for row in parse_csv_rows(reader.read(name)):
            title = row.get("Channel Title") or row.get("Channel title") or ""
            if title:
                subscriptions.append(title.strip())
    playlists = []
    for name in reader.find(r"playlists/playlists\.csv$"):
        for row in parse_csv_rows(reader.read(name)):
            title = row.get("Playlist Title (Original)") or row.get("Playlist title (original)") or row.get("Title") or ""
            if title:
                playlists.append(title.strip())
    if not playlists:
        playlists = sorted({re.sub(r"(-videos)?\.csv$", "", os.path.basename(n)) for n in reader.find(r"playlists/.+\.csv$")} - {"playlists"})
    return {"history": history, "subscriptions": subscriptions, "playlists": playlists}


def summarize(profile: dict, thinker=None) -> str | None:
    if thinker is None:
        from brain import think

        def thinker(prompt):
            return think(prompt, local_only=os.getenv("YOUTUBE_PROFILE_CLOUD", "0") != "1", max_steps=1)
    prompt = (
        "Here is an aggregate of Fas's YouTube watching (no individual timestamps). In under 180 words, describe his main "
        "interests, what he is learning lately, the creators he trusts, and when he watches. Plain friendly prose, only "
        "what the data supports.\n\n" + json.dumps(profile, ensure_ascii=False)[:6000]
    )
    return thinker(prompt)


def import_youtube_takeout(path: str, thinker=None) -> str:
    if not path or not os.path.exists(path):
        return "Point me at your Google Takeout folder or .zip (YouTube and YouTube Music)."
    data = load_takeout(path)
    if not data["history"] and not data["subscriptions"] and not data["playlists"]:
        return "I couldn't find YouTube history, subscriptions or playlists in that Takeout export."
    profile = build_profile(data["history"], data["subscriptions"], data["playlists"])
    from memory.store import set_control, upsert_fact
    set_control("youtube_profile_raw", json.dumps(profile, ensure_ascii=False))
    text = summarize(profile, thinker) or ""
    if text:
        set_control("youtube_profile", text.strip())
        upsert_fact("Fas", "youtube_interests", text.strip()[:400], confidence=0.8)
    return (
        f"YouTube imported: {profile['videos_last_year']} videos from the last year, {len(data['subscriptions'])} subscriptions, "
        f"{len(data['playlists'])} playlists. " + ("Profile saved." if text else "Stats saved; the summary step failed, run it again later.")
    )


def youtube_interests() -> str:
    from memory.store import get_control
    text = get_control("youtube_profile", "")
    if text:
        return text
    raw = get_control("youtube_profile_raw", "")
    if raw:
        p = json.loads(raw)
        return "Top channels: " + ", ".join(p.get("top_channels", [])[:10]) + ". Frequent topics: " + ", ".join(p.get("top_words", [])[:15]) + "."
    return "I haven't imported your YouTube history yet. Export it with Google Takeout, then run scripts/import_youtube.py."
