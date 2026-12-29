import datetime
import difflib
import json
import os
import re
import sqlite3
import threading
import time

_CONN = None
_INITIALIZED = False
_DB_LOCK = threading.RLock()
_PRIVATE_PREDICATES = ("youtube_interests", "personality_sketch")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS active_state (
    session_id TEXT PRIMARY KEY,
    current_project TEXT DEFAULT '',
    open_threads TEXT DEFAULT '[]',
    last_topic TEXT DEFAULT '',
    pending_followups TEXT DEFAULT '[]',
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    value TEXT NOT NULL,
    confidence REAL DEFAULT 0.6,
    evidence_count INTEGER DEFAULT 1,
    last_reinforced TEXT,
    UNIQUE(subject, predicate, value)
);

CREATE TABLE IF NOT EXISTS personality_traits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trait_key TEXT NOT NULL UNIQUE,
    directive TEXT NOT NULL,
    origin TEXT DEFAULT 'default',
    weight REAL DEFAULT 1.0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    pattern TEXT NOT NULL,
    usage_count INTEGER DEFAULT 1,
    effectiveness REAL DEFAULT 1.0,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
    skill_id UNINDEXED,
    name,
    category,
    description,
    pattern,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
    turn_id UNINDEXED,
    session_id UNINDEXED,
    role UNINDEXED,
    content,
    created_at UNINDEXED,
    tokenize = 'porter unicode61'
);

CREATE INDEX IF NOT EXISTS idx_conv_session ON conversations(session_id, id);

CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_path TEXT,
    task TEXT,
    agent_used TEXT,
    status TEXT,
    result_summary TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS provider_usage (
    day TEXT NOT NULL,
    provider TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    payload TEXT,
    state TEXT NOT NULL DEFAULT 'queued',
    run_after REAL NOT NULL DEFAULT 0,
    tries INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS heartbeats (
    worker TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    state TEXT,
    rss_mb REAL,
    current_job INTEGER
);

CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    summary TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1,
    source TEXT,
    created_at TEXT,
    consumed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    payload TEXT,
    state TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS films (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    meta TEXT NOT NULL,
    source TEXT NOT NULL,
    fetched REAL NOT NULL DEFAULT 0,
    vote REAL NOT NULL DEFAULT 0,
    suggested REAL NOT NULL DEFAULT 0,
    signals TEXT NOT NULL DEFAULT '',
    outcome INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS diary (
    day TEXT PRIMARY KEY,
    entry TEXT NOT NULL,
    before TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS control (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
    source,
    title,
    content
);
"""


def _db_path() -> str:
    p = os.getenv("MEMORY_DB_PATH", "data/memory.db")
    if not os.path.isabs(p):
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _connect() -> sqlite3.Connection:
    global _CONN, _INITIALIZED
    if _CONN is None:
        _CONN = sqlite3.connect(_db_path(), timeout=30.0, check_same_thread=False)
        _CONN.execute("PRAGMA journal_mode=WAL;")
        _CONN.execute("PRAGMA busy_timeout = 30000;")
        _CONN.execute("PRAGMA cache_size = -64;")
        _CONN.execute("PRAGMA mmap_size = 0;")
        _CONN.execute("PRAGMA temp_store = FILE;")
        _CONN.execute("PRAGMA wal_autocheckpoint = 100;")
        _CONN.row_factory = sqlite3.Row
        _INITIALIZED = False
    return _CONN


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _add_private_column(conn, table: str) -> bool:
    if "private" in [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]:
        return False
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN private INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise
    return True


def init_db(force: bool = False) -> None:
    global _INITIALIZED
    with _DB_LOCK:
        if _INITIALIZED and not force and _CONN is not None:
            return
        conn = _connect()
        conn.executescript(_SCHEMA)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(conversations)").fetchall()]
        if "embedding" in cols:
            try:
                conn.execute("ALTER TABLE conversations DROP COLUMN embedding")
            except Exception:
                pass

        _add_private_column(conn, "conversations")
        if _add_private_column(conn, "facts"):
            conn.executemany("UPDATE facts SET private = 1 WHERE predicate = ?", [(p,) for p in _PRIVATE_PREDICATES])

        conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM conversations_fts").fetchone()[0]
        if conv_count > 0 and fts_count == 0:
            conn.execute(
                "INSERT INTO conversations_fts (turn_id, session_id, role, content, created_at) SELECT id, session_id, role, text, created_at FROM conversations"
            )

        skills_count = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
        skills_fts_count = conn.execute("SELECT COUNT(*) FROM skills_fts").fetchone()[0]
        if skills_count > 0 and skills_fts_count == 0:
            conn.execute(
                "INSERT INTO skills_fts (skill_id, name, category, description, pattern) SELECT id, name, category, description, pattern FROM skills"
            )
        conn.commit()
        _INITIALIZED = True


def get_active_state(session_id: str) -> dict:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        row = conn.execute("SELECT * FROM active_state WHERE session_id = ?", (session_id,)).fetchone()
        if not row:
            return {
                "session_id": session_id,
                "current_project": "",
                "open_threads": [],
                "last_topic": "",
                "pending_followups": [],
            }
        return {
            "session_id": row["session_id"],
            "current_project": row["current_project"] or "",
            "open_threads": json.loads(row["open_threads"] or "[]"),
            "last_topic": row["last_topic"] or "",
            "pending_followups": json.loads(row["pending_followups"] or "[]"),
        }


def set_active_state(
    session_id: str,
    current_project: str | None = None,
    open_threads: list | None = None,
    last_topic: str | None = None,
    pending_followups: list | None = None,
) -> None:
    init_db()
    with _DB_LOCK:
        current = get_active_state(session_id)
        if current_project is not None:
            current["current_project"] = current_project
        if open_threads is not None:
            current["open_threads"] = open_threads[-8:]
        if last_topic is not None:
            current["last_topic"] = last_topic
        if pending_followups is not None:
            current["pending_followups"] = pending_followups[-8:]
        conn = _connect()
        conn.execute(
            """INSERT INTO active_state (session_id, current_project, open_threads, last_topic, pending_followups, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET
                 current_project=excluded.current_project, open_threads=excluded.open_threads,
                 last_topic=excluded.last_topic, pending_followups=excluded.pending_followups, updated_at=excluded.updated_at""",
            (
                session_id,
                current["current_project"],
                json.dumps(current["open_threads"]),
                current["last_topic"],
                json.dumps(current["pending_followups"]),
                _now(),
            ),
        )
        conn.commit()


def update_active_state(session_id: str, **fields) -> None:
    set_active_state(
        session_id,
        current_project=fields.get("current_project"),
        open_threads=fields.get("open_threads"),
        last_topic=fields.get("last_topic"),
        pending_followups=fields.get("pending_followups"),
    )


def get_active_personality_directives() -> list[str]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        rows = conn.execute(
            "SELECT directive FROM personality_traits WHERE weight >= 0.5 ORDER BY weight DESC, id DESC LIMIT 6"
        ).fetchall()
        return [row["directive"] for row in rows]


def update_personality_trait(
    trait_key: str, directive: str, delta_weight: float = 0.1, origin: str = "user_feedback"
) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        row = conn.execute(
            "SELECT id, weight FROM personality_traits WHERE trait_key = ?", (trait_key,)
        ).fetchone()
        if row:
            new_weight = max(0.0, min(1.0, float(row["weight"]) + delta_weight))
            conn.execute(
                "UPDATE personality_traits SET directive = ?, weight = ?, origin = ?, updated_at = ? WHERE id = ?",
                (directive, new_weight, origin, _now(), row["id"]),
            )
        else:
            initial_weight = max(0.0, min(1.0, 1.0 + delta_weight if delta_weight < 0 else 1.0))
            conn.execute(
                "INSERT INTO personality_traits (trait_key, directive, origin, weight, updated_at) VALUES (?, ?, ?, ?, ?)",
                (trait_key, directive, origin, initial_weight, _now()),
            )
        conn.commit()


def upsert_fact(
    subject: str,
    predicate: str,
    value: str,
    confidence: float = 0.6,
    similarity_threshold: float = 0.6,
    private: bool = False,
) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        subject, predicate, value = subject.strip(), predicate.strip(), value.strip()
        existing = conn.execute(
            "SELECT id, value, private FROM facts WHERE subject = ? AND predicate = ?", (subject, predicate)
        ).fetchall()
        flag = int(private or predicate in _PRIVATE_PREDICATES or any(row["private"] for row in existing))
        match_id = None
        for row in existing:
            if (
                row["value"] == value
                or difflib.SequenceMatcher(None, row["value"].lower(), value.lower()).ratio()
                >= similarity_threshold
            ):
                match_id = row["id"]
                break
        if match_id is not None:
            conn.execute(
                "UPDATE facts SET confidence = MIN(0.99, confidence + 0.15), evidence_count = evidence_count + 1, last_reinforced = ?, private = MAX(private, ?) WHERE id = ?",
                (_now(), flag, match_id),
            )
        else:
            conn.execute(
                "INSERT INTO facts (subject, predicate, value, confidence, evidence_count, last_reinforced, private) VALUES (?, ?, ?, ?, 1, ?, ?)",
                (subject, predicate, value, confidence, _now(), flag),
            )
        conn.commit()


def decay_facts(halflife_days: float = 30.0, floor: float = 0.05) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        rows = conn.execute("SELECT id, confidence, last_reinforced FROM facts").fetchall()
        now = datetime.datetime.now()
        for r in rows:
            try:
                last = datetime.datetime.fromisoformat(r["last_reinforced"])
            except Exception:
                continue
            days = (now - last).total_seconds() / 86400.0
            if days <= halflife_days:
                continue
            decayed = max(floor, r["confidence"] * (0.5 ** (days / halflife_days)))
            conn.execute("UPDATE facts SET confidence = ? WHERE id = ?", (decayed, r["id"]))
        conn.commit()


def top_facts(subject: str | None = "Fas", limit: int = 8, include_private: bool = False) -> list[dict]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        if subject:
            rows = conn.execute(
                "SELECT subject, predicate, value, confidence FROM facts WHERE subject = ? AND private <= ? ORDER BY confidence DESC LIMIT ?",
                (subject, int(include_private), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT subject, predicate, value, confidence FROM facts WHERE private <= ? ORDER BY confidence DESC LIMIT ?",
                (int(include_private), limit),
            ).fetchall()
        return [dict(r) for r in rows]


def list_facts(subject: str = "Fas") -> list[dict]:
    init_db()
    with _DB_LOCK:
        rows = _connect().execute(
            "SELECT id, predicate, value, confidence, private FROM facts WHERE subject = ? ORDER BY confidence DESC", (subject,)
        ).fetchall()
        return [dict(r) for r in rows]


def set_fact_private(ids: list[int], private: bool = True) -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        n = sum(conn.execute("UPDATE facts SET private = ? WHERE id = ?", (int(private), i)).rowcount for i in ids)
        conn.commit()
        return n


def delete_facts(ids: list[int]) -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        n = sum(conn.execute("DELETE FROM facts WHERE id = ?", (i,)).rowcount for i in ids)
        conn.commit()
        return n


def has_words(text: str, words: list[str]) -> bool:
    found = set(re.findall(r"[^\W_]+", (text or "").lower()))
    return bool(words) and all(w.lower() in found for w in words)


def delete_turns_matching(words: list[str]) -> int:
    init_db()
    if not words:
        return 0
    with _DB_LOCK:
        conn = _connect()
        ids = {r["id"] for r in conn.execute("SELECT id, text FROM conversations").fetchall() if has_words(r["text"], words)}
        fts = [
            r["rowid"]
            for r in conn.execute("SELECT rowid, turn_id, content FROM conversations_fts").fetchall()
            if int(r["turn_id"]) in ids or has_words(r["content"], words)
        ]
        events = [r["id"] for r in conn.execute("SELECT id, payload FROM events").fetchall() if has_words(r["payload"], words)]
        conn.executemany("DELETE FROM conversations WHERE id = ?", [(i,) for i in ids])
        conn.executemany("DELETE FROM conversations_fts WHERE rowid = ?", [(i,) for i in fts])
        conn.executemany("DELETE FROM events WHERE id = ?", [(i,) for i in events])
        for row in conn.execute("SELECT * FROM active_state").fetchall():
            keep = {k: "" if has_words(row[k], words) else row[k] for k in ("current_project", "last_topic")}
            lists = {
                k: json.dumps([x for x in json.loads(row[k] or "[]") if not has_words(str(x), words)])
                for k in ("open_threads", "pending_followups")
            }
            conn.execute(
                "UPDATE active_state SET current_project = ?, last_topic = ?, open_threads = ?, pending_followups = ? WHERE session_id = ?",
                (keep["current_project"], keep["last_topic"], lists["open_threads"], lists["pending_followups"], row["session_id"]),
            )
        conn.commit()
        return len(ids)


def upsert_skill(name: str, category: str, description: str, pattern: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        row = conn.execute("SELECT id FROM skills WHERE name = ?", (name,)).fetchone()
        if row:
            skill_id = row["id"]
            conn.execute(
                "UPDATE skills SET category = ?, description = ?, pattern = ?, updated_at = ? WHERE id = ?",
                (category, description, pattern, _now(), skill_id),
            )
            conn.execute("DELETE FROM skills_fts WHERE skill_id = ?", (str(skill_id),))
            conn.execute(
                "INSERT INTO skills_fts (skill_id, name, category, description, pattern) VALUES (?, ?, ?, ?, ?)",
                (str(skill_id), name, category, description, pattern),
            )
        else:
            cur = conn.execute(
                "INSERT INTO skills (name, category, description, pattern, usage_count, effectiveness, updated_at) VALUES (?, ?, ?, ?, 1, 1.0, ?)",
                (name, category, description, pattern, _now()),
            )
            skill_id = cur.lastrowid
            conn.execute(
                "INSERT INTO skills_fts (skill_id, name, category, description, pattern) VALUES (?, ?, ?, ?, ?)",
                (str(skill_id), name, category, description, pattern),
            )
        conn.commit()


def query_skills(query: str, limit: int = 2) -> list[dict]:
    init_db()
    tokens = re.findall(r"\w+", query)
    if not tokens:
        return []
    match_query = " OR ".join(f'"{t}"*' for t in tokens)
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT name, category, description, pattern, bm25(skills_fts) AS rank FROM skills_fts WHERE skills_fts MATCH ? ORDER BY rank LIMIT ?",
                (match_query, limit),
            ).fetchall()
            return [
                {
                    "name": row["name"],
                    "category": row["category"],
                    "description": row["description"],
                    "pattern": row["pattern"],
                }
                for row in rows
            ]
        except Exception:
            return []


def record_turn(session_id: str, role: str, text: str, private: bool = False) -> None:
    init_db()
    with _DB_LOCK:
        for attempt in range(5):
            try:
                conn = _connect()
                cur = conn.execute(
                    "INSERT INTO conversations (session_id, role, text, created_at, private) VALUES (?, ?, ?, ?, ?)",
                    (session_id, role, text, _now(), int(private)),
                )
                turn_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO conversations_fts (turn_id, session_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                    (str(turn_id), session_id, role, text, _now()),
                )
                conn.commit()
                return
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 4:
                    time.sleep(0.05 * (2 ** attempt))
                    continue
                raise


def append_turn(session_id: str, role: str, text: str, embedding: object = None, private: bool = False) -> None:
    record_turn(session_id, role, text, private=private)


def recent_turns(session_id: str, n: int = 6, include_private: bool = False) -> list[dict]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        rows = conn.execute(
            "SELECT role, text, created_at FROM conversations WHERE session_id = ? AND private <= ? ORDER BY id DESC LIMIT ?",
            (session_id, int(include_private), n),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


def compact(session_id: str, keep_last: int = 20) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        rows = conn.execute(
            "SELECT id FROM conversations WHERE session_id = ? ORDER BY id DESC", (session_id,)
        ).fetchall()
        if len(rows) <= keep_last:
            return
        stale_ids = [r["id"] for r in rows[keep_last:]]
        old_rows = conn.execute(
            f"SELECT role, text, private FROM conversations WHERE id IN ({','.join('?' * len(stale_ids))}) ORDER BY id",
            stale_ids,
        ).fetchall()
        if not old_rows:
            return
        transcript = "\n".join(f"{r['role']}: {r['text']}" for r in old_rows if not r["private"])
        summary = ""
        if transcript:
            from tools.llm import generate_text
            summary = generate_text(
                f"Summarize this older conversation chunk into 2-3 short factual bullet points worth remembering long-term:\n{transcript}",
                temperature=0.0,
            )
            if not summary or "LLM error" in summary:
                return
        conn.execute(
            f"DELETE FROM conversations WHERE id IN ({','.join('?' * len(stale_ids))})", stale_ids
        )
        conn.execute(
            f"DELETE FROM conversations_fts WHERE CAST(turn_id AS TEXT) IN ({','.join('?' * len(stale_ids))})",
            [str(i) for i in stale_ids],
        )
        if summary:
            cur = conn.execute(
                "INSERT INTO conversations (session_id, role, text, created_at) VALUES (?, 'summary', ?, ?)",
                (session_id, summary, _now()),
            )
            conn.execute(
                "INSERT INTO conversations_fts (turn_id, session_id, role, content, created_at) VALUES (?, ?, 'summary', ?, ?)",
                (str(cur.lastrowid), session_id, summary, _now()),
            )
        conn.commit()


def log_workflow(
    repo_path: str, task: str, agent_used: str, status: str, result_summary: str
) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute(
            "INSERT INTO workflows (repo_path, task, agent_used, status, result_summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (repo_path, task, agent_used, status, (result_summary or "")[:2000], _now()),
        )
        conn.commit()


def last_workflow(repo_path: str | None = None) -> dict | None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        if repo_path:
            row = conn.execute(
                "SELECT * FROM workflows WHERE repo_path = ? ORDER BY id DESC LIMIT 1",
                (repo_path,),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM workflows ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def record_provider_use(provider: str, ok: bool = True) -> None:
    init_db()
    day = datetime.date.today().isoformat()
    with _DB_LOCK:
        conn = _connect()
        conn.execute(
            "INSERT INTO provider_usage (day, provider, requests, failures) VALUES (?, ?, 1, ?) "
            "ON CONFLICT(day, provider) DO UPDATE SET requests = requests + 1, failures = failures + excluded.failures",
            (day, provider, 0 if ok else 1),
        )
        conn.commit()


def provider_requests_today(provider: str) -> int:
    init_db()
    day = datetime.date.today().isoformat()
    row = _connect().execute("SELECT requests FROM provider_usage WHERE day = ? AND provider = ?", (day, provider)).fetchone()
    return int(row[0]) if row else 0


def log_event(kind: str, payload: dict | str | None = None) -> None:
    init_db()
    body = payload if isinstance(payload, str) or payload is None else json.dumps(payload)
    with _DB_LOCK:
        conn = _connect()
        conn.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (_now(), kind, body))
        conn.commit()


def get_control(key: str, default: str = "") -> str:
    init_db()
    row = _connect().execute("SELECT value FROM control WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_control(key: str, value: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute("INSERT INTO control (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
        conn.commit()


def push_inbox(topic: str, summary: str, priority: int = 1, source: str = "") -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        cur = conn.execute(
            "INSERT INTO inbox (topic, summary, priority, source, created_at) VALUES (?, ?, ?, ?, ?)",
            (topic, summary[:600], int(priority), source, _now()),
        )
        conn.commit()
        return cur.lastrowid


def pop_inbox(min_priority: int = 1, limit: int = 3) -> list[dict]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        rows = conn.execute(
            "SELECT id, topic, summary, priority, source, created_at FROM inbox WHERE consumed = 0 AND priority >= ? ORDER BY priority DESC, id ASC LIMIT ?",
            (int(min_priority), int(limit)),
        ).fetchall()
        if rows:
            conn.executemany("UPDATE inbox SET consumed = 1 WHERE id = ?", [(r["id"],) for r in rows])
            conn.commit()
        return [dict(r) for r in rows]


def enqueue_job(kind: str, payload: dict | None = None, run_after: float = 0.0) -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        cur = conn.execute(
            "INSERT INTO jobs (kind, payload, state, run_after, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?, ?)",
            (kind, json.dumps(payload or {}), float(run_after), _now(), _now()),
        )
        conn.commit()
        return cur.lastrowid


def claim_job(kinds: list[str] | None = None) -> dict | None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        params = [time.time()]
        where = "state = 'queued' AND run_after <= ?"
        if kinds:
            where += " AND kind IN (" + ",".join("?" * len(kinds)) + ")"
            params += list(kinds)
        row = conn.execute(f"SELECT id FROM jobs WHERE {where} ORDER BY id ASC LIMIT 1", params).fetchone()
        if not row:
            return None
        cur = conn.execute(
            "UPDATE jobs SET state = 'running', tries = tries + 1, updated_at = ? WHERE id = ? AND state = 'queued'",
            (_now(), row["id"]),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
        job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone())
    job["payload"] = json.loads(job.get("payload") or "{}")
    return job


def finish_job(job_id: int, state: str, result: str = "") -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute("UPDATE jobs SET state = ?, result = ?, updated_at = ? WHERE id = ?", (state, result[:2000], _now(), job_id))
        conn.commit()


def requeue_job(job_id: int, delay_sec: float) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute("UPDATE jobs SET state = 'queued', run_after = ?, updated_at = ? WHERE id = ?", (time.time() + delay_sec, _now(), job_id))
        conn.commit()


def beat(worker: str, state: str, rss_mb: float = 0.0, current_job: int | None = None) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute(
            "INSERT INTO heartbeats (worker, ts, state, rss_mb, current_job) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(worker) DO UPDATE SET ts = excluded.ts, state = excluded.state, rss_mb = excluded.rss_mb, current_job = excluded.current_job",
            (worker, time.time(), state, rss_mb, current_job),
        )
        conn.commit()


def last_beat(worker: str) -> dict | None:
    init_db()
    row = _connect().execute("SELECT * FROM heartbeats WHERE worker = ?", (worker,)).fetchone()
    return dict(row) if row else None


def create_approval(action: str, payload: dict) -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        cur = conn.execute("INSERT INTO approvals (action, payload, created_at) VALUES (?, ?, ?)", (action, json.dumps(payload), _now()))
        conn.commit()
        return cur.lastrowid


def latest_pending_approval(action: str, max_age_sec: float = 3600.0) -> dict | None:
    init_db()
    row = _connect().execute(
        "SELECT * FROM approvals WHERE action = ? AND state = 'pending' ORDER BY id DESC LIMIT 1", (action,)
    ).fetchone()
    if not row:
        return None
    try:
        age = (datetime.datetime.now() - datetime.datetime.fromisoformat(row["created_at"])).total_seconds()
    except (TypeError, ValueError):
        age = 0.0
    if age > max_age_sec:
        return None
    out = dict(row)
    out["payload"] = json.loads(out.get("payload") or "{}")
    return out


def decide_approval(approval_id: int, state: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        conn.execute("UPDATE approvals SET state = ?, decided_at = ? WHERE id = ?", (state, _now(), approval_id))
        conn.commit()


def reset_running_jobs() -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        cur = conn.execute("UPDATE jobs SET state = 'queued', updated_at = ? WHERE state = 'running'", (_now(),))
        conn.commit()
        return cur.rowcount


def has_job(kind: str, states: tuple = ("queued", "running")) -> bool:
    init_db()
    q = "SELECT 1 FROM jobs WHERE kind = ? AND state IN (" + ",".join("?" * len(states)) + ") LIMIT 1"
    return _connect().execute(q, (kind, *states)).fetchone() is not None
