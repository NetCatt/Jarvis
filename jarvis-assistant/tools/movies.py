import collections
import datetime
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request

API = "https://v3-cinemeta.strem.io/"
KINDS = ("movie", "series")
START = {
    "movie": {"people": 3.0, "genre": 1.0, "plot": 1.0, "rating": 0.0},
    "series": {"people": 3.0, "genre": 1.0, "plot": 1.0, "rating": 2.0},
}
MOOD = 4.0
LIKE = 8.0
_FACTUAL = {"Documentary", "News", "Talk-Show", "Reality-TV", "Game-Show", "Short"}
_MOODS = {
    "light": (("Comedy", "Family", "Animation", "Romance"), ("Horror", "War", "Thriller", "Crime")),
    "funny": (("Comedy",), ("Horror", "War")),
    "feel good": (("Comedy", "Family", "Romance"), ("Horror", "War", "Crime")),
    "scary": (("Horror",), ("Comedy", "Family")),
    "sad": (("Drama",), ("Comedy",)),
    "dark": (("Crime", "Thriller", "Horror"), ("Comedy", "Family")),
    "exciting": (("Action", "Adventure", "Thriller"), ()),
    "romantic": (("Romance",), ("Horror", "War")),
    "mind bending": (("Sci-Fi", "Mystery"), ("Family",)),
}
_GENRES = {
    "action": "Action", "adventure": "Adventure", "animated": "Animation", "animation": "Animation", "comedy": "Comedy", "crime": "Crime",
    "drama": "Drama", "fantasy": "Fantasy", "horror": "Horror", "mystery": "Mystery", "romance": "Romance", "sci-fi": "Sci-Fi",
    "science fiction": "Sci-Fi", "thriller": "Thriller", "war": "War", "western": "Western", "documentary": "Documentary",
}


def _rows(sql: str, args: tuple = ()) -> list[dict]:
    from memory import store
    store.init_db()
    with store._DB_LOCK:
        return [dict(r) for r in store._connect().execute(sql, args).fetchall()]


def _write(sql: str, rows: list[tuple]) -> None:
    from memory import store
    store.init_db()
    with store._DB_LOCK:
        db = store._connect()
        db.executemany(sql, rows)
        db.commit()


def _get(path: str) -> dict:
    try:
        req = urllib.request.Request(API + path, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return {}


def _many(paths: list[str]) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(12) as pool:
        return list(pool.map(_get, paths))


def _names(value) -> list[str]:
    return [v for v in (value if isinstance(value, list) else [value]) if v]


def _film(meta: dict, kind: str) -> dict | None:
    if not meta or not str(meta.get("id", "")).startswith("tt") or not meta.get("name"):
        return None
    year = re.search(r"\d{4}", str(meta.get("releaseInfo") or meta.get("year") or ""))
    minutes = re.search(r"(?:(\d+)\s*h\w*)?\s*(?:(\d+)\s*m)?", str(meta.get("runtime") or ""))
    try:
        rating = float(meta.get("imdbRating") or 0)
    except ValueError:
        rating = 0.0
    return {
        "id": meta["id"], "kind": kind, "name": meta["name"], "year": int(year[0]) if year else 0, "rating": rating,
        "minutes": int(minutes[1] or 0) * 60 + int(minutes[2] or 0), "genres": _names(meta.get("genres") or meta.get("genre")),
        "cast": _names(meta.get("cast"))[:4], "director": _names(meta.get("director")), "writer": _names(meta.get("writer")),
        "plot": (meta.get("description") or "")[:400],
    }


def _save_films(films: list[dict | None], source: str) -> None:
    _write(
        "INSERT INTO films (id, kind, meta, source, fetched) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET meta = excluded.meta, fetched = excluded.fetched, source = CASE WHEN source = 'top' THEN source ELSE excluded.source END",
        [(f["id"], f["kind"], json.dumps(f), source, time.time()) for f in films if f],
    )


def films(kind: str = "", source: str = "") -> dict[str, dict]:
    rows = _rows("SELECT id, meta, source, vote, suggested FROM films WHERE (? = '' OR kind = ?) AND (? = '' OR source = ?)", (kind, kind, source, source))
    return {r["id"]: {**json.loads(r["meta"]), "source": r["source"], "vote": r["vote"], "suggested": r["suggested"]} for r in rows}


def history() -> list[dict]:
    from memory.store import get_control, set_control
    from tools.stremio import read_library
    fresh = read_library()
    old = {h["id"]: h for h in json.loads(get_control("watch_history", "") or "[]")}
    if fresh:
        old.update({h["id"]: h for h in fresh})
        set_control("watch_history", json.dumps(list(old.values())))
    return list(old.values())


def points(item: dict, vote: float = 0) -> float:
    if vote:
        return 2.0 * vote
    if not item.get("times"):
        return 0.0
    base = 1.5 if item["kind"] == "series" and item["times"] >= 3 else 1.0
    try:
        days = max(0, (datetime.date.today() - datetime.date.fromisoformat(item.get("last") or "")).days)
    except ValueError:
        days = 730
    return base * (0.5 + 0.5 * 0.5 ** (days / 365))


def people(film: dict) -> set:
    return {*film["cast"], *film["director"], *film["writer"]}


def _vectors(items: list[dict]):
    import numpy as np
    from router import get_router
    router = get_router()
    if router is None:
        return np.zeros((len(items), 1))
    v = np.asarray(router._encoder()([f"{' '.join(f['genres'])}. {f['plot']}" for f in items]), dtype="float32")
    return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


class Taste:
    def __init__(self, liked: list[tuple[dict, float]]):
        self.liked = [(f, p) for f, p in liked if p > 0]
        self.people, self.genres, self.seen_with = collections.Counter(), collections.Counter(), collections.Counter()
        for film, p in liked:
            for name in people(film):
                self.people[name] += p
                self.seen_with[name] += p > 0
            for g in film["genres"]:
                self.genres[g] += p
        self.total = sum(p for _, p in self.liked)
        self.vectors = _vectors([f for f, _ in self.liked]) if self.liked else None


def my_taste(library: list[dict], kind: str) -> Taste:
    known = films(kind)
    pairs = [(known[h["id"]], points(h, known[h["id"]]["vote"])) for h in library if h["id"] in known]
    ids = {h["id"] for h in library}
    return Taste(pairs + [(f, points({}, f["vote"])) for k, f in known.items() if f["vote"] and k not in ids])


def _scaled(values):
    import numpy as np
    a = np.asarray(values, dtype="float64")
    return (a - a.mean()) / (a.std() + 1e-9)


def score(candidates: list[dict], taste: Taste, common: collections.Counter, total: int, mood=None) -> dict:
    import numpy as np
    vectors = _vectors(candidates)
    near = np.sort(vectors @ taste.vectors.T, axis=1)[:, -3:].mean(axis=1) if taste.liked else np.zeros(len(candidates))
    genre = [
        sum(math.log(((max(0.0, taste.genres[g]) + 1) / (taste.total + 4)) / ((common[g] + 1) / (total + 4))) for g in f["genres"]) / max(1, len(f["genres"]))
        for f in candidates
    ]
    out = {
        "people": _scaled([max(-2.0, min(2.0, sum(taste.people[n] for n in people(f)))) for f in candidates]),
        "genre": _scaled(genre), "plot": _scaled(near), "rating": _scaled([f["rating"] for f in candidates]),
    }
    if mood is not None:
        out["mood"] = _scaled(mood(candidates, vectors))
    return out


def blend(signals: dict, weights: dict, mood: float = MOOD):
    return sum(signals[k] * weights.get(k, mood) for k in signals)


def _about_someone(film: dict) -> bool:
    title = f" {_plain(film['name'])} "
    return any(f" {_plain(n)} " in title for n in people(film))


def commonness(kind: str) -> tuple[collections.Counter, int]:
    top = films(kind, "top").values()
    return collections.Counter(g for f in top for g in f["genres"]), len(top)


def refresh() -> str:
    library = history()
    if not library:
        return "I can't find a Stremio library on this laptop, Fas."
    known = films()
    missing = [h for h in library if h["id"] not in known]
    _save_films([_film(r.get("meta"), h["kind"]) for h, r in zip(missing, _many([f"meta/{h['kind']}/{h['id']}.json" for h in missing]))], "library")
    added = 0
    for kind in KINDS:
        taste = my_taste(library, kind)
        genres = [g for g, _ in taste.genres.most_common(5)] or ["Drama", "Comedy", "Thriller"]
        stars = [n for n, _ in taste.people.most_common(10)]
        rows = _many([f"catalog/{kind}/top/genre={urllib.parse.quote(g)}&skip={k}.json" for g in genres for k in (0, 50, 100, 150)])
        top = {m["id"]: _film(m, kind) for r in rows for m in r.get("metas") or [] if m.get("id")}
        _save_films(list(top.values()), "top")
        found = _many([f"catalog/{kind}/top/search={urllib.parse.quote(n)}.json" for n in stars])
        ids = list(dict.fromkeys(m["id"] for r in found for m in (r.get("metas") or [])[:12] if m.get("id") and m["id"] not in top))
        theirs = [_film(r.get("meta"), kind) for r in _many([f"meta/{kind}/{i}.json" for i in ids])]
        theirs = [f for f in theirs if f and people(f) & set(stars)]
        _save_films(theirs, "people")
        added += len(top) + len(theirs)
    if not added:
        return "I couldn't reach Stremio's catalog just now, Fas."
    from memory.store import set_control
    set_control("movies_refreshed", str(time.time()))
    return f"I went through {added} movies and series for you."


def _plain(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", re.sub(r"^the ", "", (title or "").lower())))


def weights(kind: str) -> dict:
    from memory.store import get_control
    return {**START[kind], **json.loads(get_control(f"movie_weights_{kind}", "") or "{}")}


def learn(film_id: str, liked: bool) -> None:
    from memory.store import set_control
    row = next(iter(_rows("SELECT kind, signals, outcome FROM films WHERE id = ?", (film_id,))), None)
    sign = 1 if liked else -1
    if not row or not row["signals"] or row["outcome"] == sign:
        return
    now = weights(row["kind"])
    for name, z in json.loads(row["signals"]).items():
        first = START[row["kind"]].get(name)
        if first:
            now[name] = max(first / 2, min(first * 2, now[name] * (1 + 0.05 * sign * max(-2.0, min(2.0, z)))))
    set_control(f"movie_weights_{row['kind']}", json.dumps(now))
    _write("UPDATE films SET outcome = ? WHERE id = ?", [(sign, film_id)])


def _notice_finished(library: list[dict]) -> None:
    waiting = {r["id"] for r in _rows("SELECT id FROM films WHERE suggested > 0 AND outcome = 0")}
    for h in library:
        if h["id"] in waiting and h["times"]:
            learn(h["id"], True)


def _find(title: str, kind: str = "") -> dict | None:
    want = _plain(title)
    if len(want) < 2:
        return None
    hits = [f for f in films(kind).values() if _plain(f["name"]) == want]
    return max(hits, key=lambda f: (f["source"] == "library", f["rating"])) if hits else None


def _look_up(title: str) -> dict | None:
    found = _find(title)
    if found:
        return found
    for kind in KINDS:
        for m in (_get(f"catalog/{kind}/top/search={urllib.parse.quote(title)}.json").get("metas") or [])[:5]:
            if _plain(m.get("name")) == _plain(title):
                return _film(_get(f"meta/{kind}/{m['id']}.json").get("meta") or {}, kind)
    return None


def _wish(text: str) -> dict:
    low = text.lower().replace("-", " ").replace("sci fi", "sci-fi")
    numbers = {"an": 60, "one": 60, "two": 120, "three": 180, "1": 60, "2": 120, "3": 180}
    hours = re.search(r"\b(?:under|less than|within|below) (an|one|two|three|[123]) hours?( and a half)?", low)
    minutes = re.search(r"\b(?:under|less than|within|below) (\d{2,3}) min", low)
    limit = int(minutes[1]) if minutes else numbers[hours[1]] + (30 if hours[2] else 0) if hours else 100 if re.search(r"\bshort\b", low) else 0
    like = re.search(r"\b(?:like|similar to) (?!to\b|a\b|something\b)(.+?)(?:\s+(?:tonight|today|please|but|under|less than)\b.*)?[.?!]*$", text, re.I)
    return {
        "limit": limit, "like": like[1].strip(" .?!\"'") if like else "",
        "moods": [m for m in _MOODS if re.search(rf"\b{m}\b", low)],
        "genres": [g for w, g in _GENRES.items() if re.search(rf"\b{w}s?\b", low)],
    }


def _mood(wish: dict, model: dict | None):
    if not wish["moods"] and not model:
        return None
    goal = _vectors([model])[0] if model else None

    def fit(candidates, vectors):
        out = []
        for f, v in zip(candidates, vectors):
            g = set(f["genres"])
            s = sum(bool(g & set(_MOODS[m][0])) - bool(g & set(_MOODS[m][1])) for m in wish["moods"])
            if model:
                s += 3 * float(v @ goal) + len(g & set(model["genres"])) / max(1, len(g | set(model["genres"]))) + 0.5 * len(people(f) & people(model))
            out.append(s)
        return out
    return fit


def choose(kind: str, wish: dict | None = None, model: dict | None = None) -> list[tuple[dict, dict]]:
    wish = wish or _wish("")
    library = history()
    _notice_finished(library)
    skip = {h["id"] for h in library if h["started"]} | ({model["id"]} if model else set())
    stale = time.time() - 60 * 86400
    pool = [
        f for f in films(kind).values()
        if f["id"] not in skip and f["rating"] >= 6 and f["plot"] and not f["vote"] and f["suggested"] < stale
        and (not wish["limit"] or 0 < f["minutes"] <= wish["limit"]) and (not wish["genres"] or set(wish["genres"]) <= set(f["genres"]))
        and not _about_someone(f) and not (_FACTUAL & set(f["genres"]) - set(wish["genres"])) and (kind == "series" or f["minutes"] >= 60)
    ]
    if len(pool) < 3:
        return []
    taste = my_taste(library, kind)
    signals = score(pool, taste, *commonness(kind), mood=_mood(wish, model))
    total = blend(signals, weights(kind), LIKE if model else MOOD)
    vectors = _vectors(pool)
    order = [int(i) for i in total.argsort()[::-1]]
    picked = [order[0]]

    def fresh(i):
        return all(i != j and float(vectors[i] @ vectors[j]) < 0.75 and len(people(pool[i]) & people(pool[j])) < 2 for j in picked)
    picked.append(next((i for i in order if fresh(i)), order[1]))
    strangers = [i for i in order[:max(60, len(order) // 4)] if fresh(i) and pool[i]["rating"] >= 7 and not any(taste.people[n] > 0 for n in people(pool[i]))]
    rest = [i for i in order if i not in picked]
    picked.append(max(strangers, key=lambda i: signals["plot"][i] + signals.get("mood", signals["genre"])[i]) if strangers else rest[0])
    return [(pool[i], {k: round(float(v[i]), 3) for k, v in signals.items()}) for i in picked]


def _reason(film: dict, signals: dict, taste: Taste, stretch: bool, like: str = "") -> str:
    shared = max((n for n in people(film) if taste.people[n] > 0), key=lambda n: taste.people[n], default="")
    if shared and signals["people"] > 0:
        role = "directed by" if shared in film["director"] else "with" if shared in film["cast"] else "written by"
        return f"{role} {shared}, {'who keeps turning up in things you finish' if taste.seen_with[shared] > 2 else 'whose work you have finished before'}"
    if like and signals["mood"] > 1:
        return f"one of the closest I have to {like}"
    if stretch and signals["plot"] > 0.5:
        return "nobody you usually watch, but the story is close to what you finish"
    best = max((g for g in film["genres"]), key=lambda g: taste.genres[g], default="")
    if best and taste.genres[best] > 0:
        return f"it's {best.lower()}, which you finish a lot of" if not stretch else f"a stretch, but it's still {best.lower()}"
    return "a bit of a gamble, but it's well rated"


def suggest(kind: str, text: str = "") -> str:
    from memory.store import enqueue_job, get_control, has_job, set_control
    if not history():
        return "I can't find a Stremio library on this laptop, Fas."
    if not films(kind, "top"):
        said = refresh()
        if not films(kind, "top"):
            return said
    if time.time() - float(get_control("movies_refreshed", "0") or 0) > 7 * 86400 and not has_job("movie_refresh"):
        enqueue_job("movie_refresh", {})
    wish = _wish(text)
    model = _look_up(wish["like"]) if wish["like"] else None
    if wish["like"] and not model:
        return f"I don't know anything called {wish['like']}, Fas. Say the title again?"
    picks = choose(kind, wish, model)
    if not picks:
        return "Nothing unseen fits that, Fas. Loosen it a little and ask again."
    taste = my_taste(history(), kind)
    _write("UPDATE films SET suggested = ?, signals = ?, outcome = 0 WHERE id = ?", [(time.time(), json.dumps(s), f["id"]) for f, s in picks])
    set_control("movie_last", json.dumps({"at": time.time(), "ids": [f["id"] for f, _ in picks], "kind": kind}))
    lines = [
        f"{lead} {f['name']}, {f['year']}, {_reason(f, s, taste, n == 2, model['name'] if model else '')}."
        for n, (lead, (f, s)) in enumerate(zip(("First,", "Second,", "And a wild card,"), picks))
    ]
    return " ".join(lines)


def open_pick(number: int) -> str | None:
    from memory.store import get_control
    last = json.loads(get_control("movie_last", "") or "{}")
    if time.time() - last.get("at", 0) > 3600 or number >= len(last["ids"]):
        return None
    film = films(last["kind"]).get(last["ids"][number])
    if not film:
        return None
    link = f"stremio:///detail/{film['kind']}/{film['id']}"
    try:
        os.startfile(f"{link}/{film['id']}" if film["kind"] == "movie" else link)
    except (OSError, AttributeError):
        return "I couldn't open Stremio, Fas."
    learn(film["id"], True)
    return f"Opening {film['name']} in Stremio."


_COMMON = {"it", "that", "this", "them", "her", "him", "us", "you", "home", "today", "yesterday"}


def vote(title: str, liked: bool) -> str | None:
    if re.fullmatch(r"(?:the|that|this) (?:movie|film|show|series)", title, re.I):
        done = sorted((h for h in history() if h["times"] and h["last"]), key=lambda h: h["last"])
        film = films().get(done[-1]["id"]) if done else None
    else:
        film = _find(title)
        if film and len(title.split()) == 1 and (film["source"] != "library" and not film["suggested"] or title.lower() in _COMMON):
            return None
    if not film:
        return None
    _write("UPDATE films SET vote = ? WHERE id = ?", [(1.0 if liked else -1.0, film["id"])])
    learn(film["id"], liked)
    return f"Noted. More like {film['name']}." if liked else f"Got it. I'll steer away from things like {film['name']}."


_LEAD = r"^(?:(?:hey|ok|okay|so)[,\s]+)?(?:mike[,\s]+)?(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
_THING = r"(?:movies?|films?|series|(?:tv |television )?shows?)"
_ASK = re.compile(
    _LEAD + rf"(?:what(?: {_THING})? (?:should|can|could) (?:i|we) (?:watch|start|see)\b(?! out)|what {_THING} (?:should|do you)\b|"
    rf"(?:recommend|suggest|find|pick|give|get)(?: me| us)? .*\b(?:{_THING}|to watch)\b|"
    rf"(?:i want|i'd like|i'm in the mood for|we want) .*\b(?:{_THING}|to watch)\b.*|(?:any )?good {_THING}\b)", re.I)
_NOT = re.compile(r"\b(?:youtube|video|videos|channel|tutorial|make|build|code|write|review|research|news|slide ?show|trade show)\b", re.I)
_OPEN = re.compile(_LEAD + r"(?:open|play|put on|start) (?:the )?(first|second|third|last|wild ?card)(?: one| movie| film| series| show)?[.!]*$", re.I)
_VOTE = re.compile(r"^(?:mike[,\s]+)?i (?:really |absolutely )?(loved|liked|enjoyed|hated|disliked|didn't like|did not like) (?:the (?:movie|film|show|series) (?=\w))?(.+?)[.!]*$", re.I)


def handle_request(text: str) -> str | None:
    said = re.sub(r"\s+", " ", text or "").strip()
    m = _OPEN.match(said)
    if m:
        return open_pick({"first": 0, "second": 1}.get(m[1].lower(), 2))
    m = _VOTE.match(said)
    if m:
        return vote(m[2], m[1].lower() in ("loved", "liked", "enjoyed"))
    if _ASK.search(said) and not _NOT.search(said):
        return suggest("series" if re.search(r"\b(?:series|shows?)\b", said, re.I) else "movie", said)
    return None
