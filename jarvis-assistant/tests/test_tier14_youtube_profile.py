import datetime
import json
import zipfile

import tools.youtube_profile as yt

NOW = datetime.datetime(2026, 12, 26)


def _history():
    return [
        {"header": "YouTube", "title": "Watched YOLO11 export to OpenVINO INT8", "titleUrl": "https://www.youtube.com/watch?v=aaaaaaaaaaa",
         "subtitles": [{"name": "Ultralytics"}], "time": "2026-12-20T21:10:00.000Z"},
        {"header": "YouTube", "title": "Watched Japandi bedroom makeover", "titleUrl": "https://www.youtube.com/shorts/bbbbbbbbbbb",
         "subtitles": [{"name": "Room Ideas"}], "time": "2026-11-02T23:00:00.000Z"},
        {"header": "YouTube", "title": "Watched Some ad", "titleUrl": "https://www.youtube.com/watch?v=ccccccccccc",
         "details": [{"name": "From Google Ads"}], "time": "2026-11-02T23:00:00.000Z"},
        {"header": "YouTube", "title": "Watched YOLO tracking with ByteTrack", "titleUrl": "https://www.youtube.com/watch?v=ddddddddddd",
         "subtitles": [{"name": "Ultralytics"}], "time": "2024-01-01T10:00:00.000Z"},
    ]


def _make_takeout(tmp_path, as_zip=True):
    base = "Takeout/YouTube and YouTube Music/"
    files = {
        base + "history/watch-history.json": json.dumps(_history()),
        base + "subscriptions/subscriptions.csv": "Channel Id,Channel Url,Channel Title\nx,https://y,Ultralytics\nz,https://w,Fireship\n",
        base + "playlists/playlists.csv": "Playlist Id,Add new videos to top,Playlist Title (Original)\n1,False,CV papers\n2,False,Lofi\n",
    }
    if as_zip:
        path = tmp_path / "takeout.zip"
        with zipfile.ZipFile(path, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        return str(path)
    for k, v in files.items():
        p = tmp_path / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    return str(tmp_path)


def test_json_history_parsing_skips_ads():
    rows = yt.parse_watch_history(json.dumps(_history()), True)
    assert [r["channel"] for r in rows] == ["Ultralytics", "Room Ideas", "Ultralytics"]
    assert rows[0]["title"] == "YOLO11 export to OpenVINO INT8"


def test_html_history_parsing():
    page = ('<div>Watched\u00a0<a href="https://www.youtube.com/watch?v=aaaaaaaaaaa">Tiny &amp; fast detectors</a><br>'
            '<a href="https://www.youtube.com/channel/x">Two Minute Papers</a><br>Dec 20, 2026, 9:10:00 PM UTC<br></div>')
    rows = yt.parse_watch_history(page, False)
    assert rows[0]["title"] == "Tiny & fast detectors" and rows[0]["channel"] == "Two Minute Papers"
    assert rows[0]["time"].year == 2026


def test_profile_aggregates_last_year_only():
    rows = yt.parse_watch_history(json.dumps(_history()), True)
    p = yt.build_profile(rows, ["Ultralytics"], ["CV papers"], now=NOW)
    assert p["videos_last_year"] == 2
    assert p["top_channels"][0] in ("Ultralytics", "Room Ideas")
    assert p["shorts_share"] == 0.5
    assert "bytetrack" not in p["top_words"]


def test_import_from_zip_and_folder_stores_summary(temp_db, tmp_path):
    from memory.store import get_control
    for as_zip in (True, False):
        path = _make_takeout(tmp_path / ("z" if as_zip else "f"), as_zip) if not as_zip else _make_takeout(tmp_path, True)
        out = yt.import_youtube_takeout(path, thinker=lambda prompt: "Into computer vision and calm interiors.")
        assert "2 subscriptions, 2 playlists" in out
    assert get_control("youtube_profile") == "Into computer vision and calm interiors."
    assert "Into computer vision" in yt.youtube_interests()


def test_summary_stays_local_by_default(temp_db, monkeypatch):
    import brain
    seen = {}
    monkeypatch.delenv("YOUTUBE_PROFILE_CLOUD", raising=False)
    monkeypatch.setattr(brain, "think", lambda prompt, **kw: seen.update(kw) or "ok")
    yt.summarize({"top_channels": []})
    assert seen.get("local_only") is True


def test_missing_path_message():
    assert "Takeout" in yt.import_youtube_takeout("Z:/nope")
