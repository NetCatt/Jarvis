import datetime
import json

from memory import store

ACTIVE = 0.5
_START, _STEP, _FADE, _GONE = 0.3, 0.2, 0.96, 0.12
_MINE = "reflection"


def _db():
    store.init_db()
    return store._connect()


def _rows(sql: str, args: tuple = ()) -> list[dict]:
    with store._DB_LOCK:
        return [dict(r) for r in _db().execute(sql, args).fetchall()]


def opinions(active: bool = False) -> list[dict]:
    return _rows(
        "SELECT trait_key, directive, weight, updated_at FROM personality_traits WHERE origin = ? AND weight >= ? ORDER BY weight DESC, id",
        (_MINE, ACTIVE if active else 0.0),
    )


def days_lived() -> int:
    return _rows("SELECT COUNT(*) AS n FROM diary")[0]["n"]


def last_entry() -> dict | None:
    return next(iter(_rows("SELECT day, entry FROM diary ORDER BY day DESC LIMIT 1")), None)


def quiet_seconds() -> float:
    last = _rows("SELECT MAX(created_at) AS t FROM conversations")[0]["t"]
    return (datetime.datetime.now() - datetime.datetime.fromisoformat(last)).total_seconds() if last else 0.0


def next_unlived_day(today: str) -> str | None:
    found = _rows(
        "SELECT substr(created_at, 1, 10) AS day FROM conversations WHERE private = 0 AND role = 'user' AND substr(created_at, 1, 10) < ? "
        "AND substr(created_at, 1, 10) > COALESCE((SELECT value FROM control WHERE key = 'growth_day'), '') GROUP BY day HAVING COUNT(*) >= 3 ORDER BY day LIMIT 1",
        (today,),
    )
    return found[0]["day"] if found else None


def transcript(day: str, max_chars: int) -> str:
    out, used = [], 0
    for r in _rows("SELECT text FROM conversations WHERE private = 0 AND role = 'user' AND substr(created_at, 1, 10) = ? ORDER BY id DESC", (day,)):
        line = f"Fas: {' '.join(r['text'].split())[:400]}"
        if used + len(line) > max_chars:
            break
        out.append(line)
        used += len(line)
    return "\n".join(reversed(out))


def save_day(day: str, entry: str, chosen: dict[str, str]) -> None:
    with store._DB_LOCK:
        db = _db()
        before = opinions()
        for o in before:
            if o["trait_key"] not in chosen:
                db.execute("UPDATE personality_traits SET weight = weight * ? WHERE trait_key = ?", (_FADE, o["trait_key"]))
        for key, belief in chosen.items():
            db.execute(
                "INSERT INTO personality_traits (trait_key, directive, origin, weight, updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(trait_key) DO UPDATE SET directive = excluded.directive, weight = MIN(1.0, weight + ?), updated_at = excluded.updated_at WHERE origin = ?",
                (key, belief, _MINE, _START, store._now(), _STEP, _MINE),
            )
        db.execute("DELETE FROM personality_traits WHERE origin = ? AND weight < ?", (_MINE, _GONE))
        db.execute("INSERT OR REPLACE INTO diary (day, entry, before) VALUES (?, ?, ?)", (day, entry, json.dumps(before)))
        db.execute("INSERT OR REPLACE INTO control (key, value) VALUES ('growth_day', ?)", (day,))
        db.commit()


def undo_last() -> str | None:
    with store._DB_LOCK:
        db = _db()
        row = db.execute("SELECT day, before FROM diary ORDER BY day DESC LIMIT 1").fetchone()
        if not row:
            return None
        db.execute("DELETE FROM personality_traits WHERE origin = ?", (_MINE,))
        db.executemany(
            "INSERT OR IGNORE INTO personality_traits (trait_key, directive, origin, weight, updated_at) VALUES (?, ?, ?, ?, ?)",
            [(o["trait_key"], o["directive"], _MINE, o["weight"], o["updated_at"]) for o in json.loads(row["before"])],
        )
        db.execute("DELETE FROM diary WHERE day = ?", (row["day"],))
        db.commit()
        return row["day"]


def forget_words(words: list[str]) -> int:
    if not words:
        return 0
    with store._DB_LOCK:
        db = _db()
        keys = [o["trait_key"] for o in opinions() if store.has_words(f"{o['trait_key']} {o['directive']}", words)]
        db.executemany("DELETE FROM personality_traits WHERE origin = ? AND trait_key = ?", [(_MINE, k) for k in keys])
        gone = len(keys)
        for row in db.execute("SELECT day, entry, before FROM diary").fetchall():
            kept = [o for o in json.loads(row["before"]) if not store.has_words(f"{o['trait_key']} {o['directive']}", words)]
            hit = store.has_words(row["entry"], words)
            gone += hit
            db.execute("UPDATE diary SET entry = ?, before = ? WHERE day = ?", ("I let this one go." if hit else row["entry"], json.dumps(kept), row["day"]))
        db.commit()
        return gone


def frozen() -> bool:
    return store.get_control("growth_frozen", "0") == "1"


def set_frozen(on: bool) -> None:
    store.set_control("growth_frozen", "1" if on else "0")
