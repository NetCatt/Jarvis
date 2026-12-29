import json
import struct
import time

import pytest

import tools.movies as movies
import tools.stremio as stremio


def _varint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def _entry(name, value):
    key, data = stremio._ORIGIN + b"\x01" + name.encode(), b"\x01" + json.dumps(value).encode("latin1")
    return b"\x01" + _varint(len(key)) + key + _varint(len(data)) + data


def _log(seq, *entries):
    batch = struct.pack("<QI", seq, len(entries)) + b"".join(entries)
    out, first = b"", True
    while batch:
        room = 32768 - len(out) % 32768
        if room < 7:
            out += b"\0" * room
            continue
        part, batch = batch[:room - 7], batch[room - 7:]
        kind = (1 if not batch else 2) if first else (4 if not batch else 3)
        out += b"\0\0\0\0" + struct.pack("<HB", len(part), kind) + part
        first = False
    return out


def _item(i, times=1, kind="movie", **state):
    return {"_id": f"tt{i}", "type": kind, "name": f"Film {i}", "state": {"timesWatched": times, "lastWatched": "2026-12-01T00:00:00Z", **state}}


def test_reads_the_newest_library_from_a_log(tmp_path):
    big = {f"tt{i}": _item(i) for i in range(400)}
    (tmp_path / "1.log").write_bytes(_log(1, _entry("library_recent", {"items": big})))
    (tmp_path / "2.log").write_bytes(_log(9, _entry("library_recent", {"items": {"tt1": _item(1), "tt2": _item(2, 0, timeOffset=30, duration=100)}}), _entry("profile", {"auth": "x"})))
    got = {x["id"]: x for x in stremio.read_library(str(tmp_path))}
    assert set(got) == {"tt1", "tt2"} and got["tt1"]["times"] == 1
    assert got["tt2"]["times"] == 0 and got["tt2"]["started"]


def test_snappy_copies_and_literals():
    assert stremio._unsnappy(bytes([9, 8]) + b"abc" + bytes([(5 << 2) | 2, 3, 0])) == b"abcabcabc"


def test_missing_or_broken_storage_is_not_an_error(tmp_path):
    assert stremio.read_library(str(tmp_path / "none")) is None
    (tmp_path / "1.ldb").write_bytes(b"junk" * 40)
    assert stremio.read_library(str(tmp_path)) is None


def _make(i, name="", people=("Nobody",), genres=("Drama",), rating=7.5, minutes=110, kind="movie", plot="A quiet town.", year=2015):
    return {"id": f"tt{i}", "kind": kind, "name": name or f"Film {i}", "year": year, "rating": rating, "minutes": minutes,
            "genres": list(genres), "cast": [f"{p} {i}" if p == "Nobody" else p for p in people], "director": [], "writer": [], "plot": f"{plot} {i}"}


@pytest.fixture
def cinema(temp_db, monkeypatch):
    library = [
        {"id": "tt1", "kind": "movie", "name": "Heat", "times": 1, "started": True, "last": "2026-12-01"},
        {"id": "tt2", "kind": "movie", "name": "Seen Again", "times": 1, "started": True, "last": "2026-12-02"},
        {"id": "tt3", "kind": "movie", "name": "Dropped", "times": 0, "started": True, "last": "2026-12-03"},
    ]
    monkeypatch.setattr(stremio, "read_library", lambda *a: library)
    monkeypatch.setattr(movies, "_get", lambda path: {})
    movies._save_films([_make(1, "Heat", ("Al Star",), ("Crime",)), _make(2, "Seen Again", ("Al Star",), ("Crime",)), _make(3, "Dropped")], "library")
    pool = [_make(i) for i in range(10, 40)]
    pool += [_make(50, "Star Turn", ("Al Star",), ("Crime",)), _make(51, "Tiny Laugh", genres=("Comedy",), minutes=85), _make(52, "Awful Star", ("Al Star",), ("Crime",), rating=4.0)]
    movies._save_films(pool, "top")
    from memory.store import set_control
    set_control("movies_refreshed", str(time.time()))
    return library


def test_picks_follow_his_people_and_skip_seen_dropped_and_bad(cinema):
    names = [f["name"] for f, _ in movies.choose("movie")]
    assert names[0] == "Star Turn" and len(set(names)) == 3
    assert not {"Heat", "Seen Again", "Dropped", "Awful Star"} & set(names)


def test_the_spoken_reason_is_true_and_never_names_his_history(cinema):
    said = movies.handle_request("Mike, what should I watch tonight?")
    assert "with Al Star, whose work you have finished before" in said
    assert "Heat" not in said and "Seen Again" not in said


def test_films_about_a_star_and_documentaries_are_left_out(cinema):
    movies._save_films([_make(80, "Al Star: A Life", ("Al Star",), ("Drama",), 9.0), _make(81, "Backstage", ("Al Star",), ("Documentary",), 9.0)], "people")
    assert not {"Al Star: A Life", "Backstage"} & {f["name"] for f, _ in movies.choose("movie")}
    movies._save_films([_make(i, genres=("Documentary",)) for i in (82, 83)], "top")
    assert "Backstage" in {f["name"] for f, _ in movies.choose("movie", movies._wish("a good documentary"))}


def test_a_named_film_outweighs_his_usual_people(cinema):
    movies._save_films([_make(84, "Dream Two", genres=("Sci-Fi",), plot="Thieves enter dreams to steal secrets.")], "top")
    model = _make(85, "Dream One", genres=("Sci-Fi",), plot="Thieves enter dreams to steal secrets.")
    assert movies.choose("movie", None, model)[0][0]["name"] == "Dream Two"


def test_he_does_not_repeat_himself(cinema):
    first = {f["id"] for f, _ in movies.choose("movie")}
    movies.suggest("movie")
    assert not first & {f["id"] for f, _ in movies.choose("movie")}


def test_time_limit_and_mood_are_obeyed(cinema):
    movies._save_films([_make(i, genres=("Comedy",), minutes=80) for i in (60, 61)], "top")
    assert {f["minutes"] <= 90 for f, _ in movies.choose("movie", movies._wish("something funny under 90 minutes"))} == {True}
    assert movies._wish("a thriller under two hours")["limit"] == 120
    assert movies._wish("a thriller under an hour and a half")["limit"] == 90
    assert movies._wish("something like Heat tonight")["like"] == "Heat"


def test_series_have_their_own_pool(cinema):
    movies._save_films([_make(i, kind="series") for i in range(70, 75)], "top")
    assert {f["kind"] for f, _ in movies.choose("series")} == {"series"}


def test_votes_change_scores_and_weights_stay_in_bounds(cinema):
    movies.suggest("movie")
    assert "More like Star Turn" in movies.handle_request("I loved Star Turn")
    assert movies.weights("movie")["people"] > 3.0
    for i in range(200):
        movies._write("UPDATE films SET outcome = 0 WHERE id = ?", [("tt50",)])
        movies.learn("tt50", True)
    assert movies.weights("movie")["people"] == 6.0
    assert movies.points({}, -1) == -2.0


def test_finishing_a_pick_teaches_him_once(cinema):
    movies.suggest("movie")
    cinema.append({"id": "tt50", "kind": "movie", "name": "Star Turn", "times": 1, "started": True, "last": "2026-12-05"})
    movies._notice_finished(cinema)
    after = movies.weights("movie")
    movies._notice_finished(cinema)
    assert after["people"] > 3.0 and movies.weights("movie") == after


@pytest.mark.parametrize("text", [
    "I loved the food", "I loved it", "I hated today", "find me a youtube video to watch", "write a review of a movie", "open the second one",
    "what should I watch out for", "recommend a desk lamp", "show me my tasks", "play some music",
])
def test_normal_talk_is_left_alone(cinema, text):
    assert movies.handle_request(text) is None


@pytest.mark.parametrize("text,kind", [
    ("what should I watch tonight?", "movie"), ("recommend me a good thriller movie", "movie"), ("what series should I start?", "series"),
    ("Mike, can you suggest a tv show", "series"), ("I'm in the mood for something light to watch", "movie"),
])
def test_requests_are_understood(cinema, monkeypatch, text, kind):
    monkeypatch.setattr(movies, "suggest", lambda k, t="": k)
    assert movies.handle_request(text) == kind


def test_opening_a_pick(cinema, monkeypatch):
    opened = []
    monkeypatch.setattr(movies.os, "startfile", opened.append, raising=False)
    movies.suggest("movie")
    assert movies.handle_request("open the first one") == "Opening Star Turn in Stremio."
    assert opened == ["stremio:///detail/movie/tt50/tt50"]


def test_no_stremio_is_said_plainly(temp_db, monkeypatch):
    monkeypatch.setattr(stremio, "read_library", lambda *a: None)
    assert "can't find a Stremio library" in movies.suggest("movie")


def test_offline_with_nothing_saved(temp_db, monkeypatch):
    monkeypatch.setattr(stremio, "read_library", lambda *a: [{"id": "tt1", "kind": "movie", "name": "Heat", "times": 1, "started": True, "last": ""}])
    monkeypatch.setattr(movies, "_get", lambda path: {})
    assert "couldn't reach" in movies.suggest("movie")
