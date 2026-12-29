import glob
import json
import os
import struct

_ORIGIN = b"_https://web.stremio.com\0"
_DEFAULT = r"%LOCALAPPDATA%\Programs\Stremio\stremio-shell-ng.exe.WebView2\EBWebView\Default\Local Storage\leveldb"


def _varint(d: bytes, i: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = d[i]
        i += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, i


def _unsnappy(d: bytes) -> bytes:
    size, i = _varint(d, 0)
    out = bytearray()
    while i < len(d):
        tag = d[i]
        i += 1
        kind = tag & 3
        if kind == 0:
            n = tag >> 2
            if n >= 60:
                extra = n - 59
                n = int.from_bytes(d[i:i + extra], "little")
                i += extra
            out += d[i:i + n + 1]
            i += n + 1
            continue
        if kind == 1:
            n, back = ((tag >> 2) & 7) + 4, ((tag >> 5) << 8) | d[i]
            i += 1
        else:
            width = 2 if kind == 2 else 4
            n, back = (tag >> 2) + 1, int.from_bytes(d[i:i + width], "little")
            i += width
        if not 0 < back <= len(out):
            raise ValueError("bad snappy data")
        for _ in range(n):
            out.append(out[-back])
    if len(out) != size:
        raise ValueError("bad snappy length")
    return bytes(out)


def _block(d: bytes, offset: int, size: int):
    x = d[offset:offset + size]
    if d[offset + size] == 1:
        x = _unsnappy(x)
    end = len(x) - 4 - 4 * struct.unpack("<I", x[-4:])[0]
    i, key = 0, b""
    while i < end:
        shared, i = _varint(x, i)
        fresh, i = _varint(x, i)
        length, i = _varint(x, i)
        key = key[:shared] + x[i:i + fresh]
        i += fresh
        yield key, x[i:i + length]
        i += length


def _table(d: bytes):
    foot = d[-48:]
    _, i = _varint(foot, 0)
    _, i = _varint(foot, i)
    offset, i = _varint(foot, i)
    size, i = _varint(foot, i)
    for _, handle in _block(d, offset, size):
        at, j = _varint(handle, 0)
        n, _ = _varint(handle, j)
        for key, value in _block(d, at, n):
            yield key[:-8], int.from_bytes(key[-8:], "little") >> 8, value if key[-8] == 1 else None


def _batches(d: bytes):
    i, parts = 0, b""
    while i + 7 <= len(d):
        room = 32768 - i % 32768
        if room < 7:
            i += room
            continue
        size, kind = struct.unpack("<HB", d[i + 4:i + 7])
        if kind == 0:
            break
        chunk = d[i + 7:i + 7 + size]
        i += 7 + size
        parts = chunk if kind in (1, 2) else parts + chunk
        if kind in (1, 4):
            yield parts


def _log(d: bytes):
    for batch in _batches(d):
        seq, count = struct.unpack("<QI", batch[:12])
        i = 12
        for n in range(count):
            put = batch[i]
            size, i = _varint(batch, i + 1)
            key = batch[i:i + size]
            i += size
            value = None
            if put:
                size, i = _varint(batch, i)
                value = batch[i:i + size]
                i += size
            yield key, seq + n, value


def _read(folder: str, wanted: tuple) -> dict:
    best = {}
    for path in glob.glob(os.path.join(folder, "*.ldb")) + glob.glob(os.path.join(folder, "*.log")):
        with open(path, "rb") as f:
            data = f.read()
        try:
            for key, seq, value in (_table if path.endswith(".ldb") else _log)(data):
                if key.startswith(_ORIGIN) and key[len(_ORIGIN) + 1:].decode("latin1") in wanted and seq >= best.get(key, (-1,))[0]:
                    best[key] = (seq, value)
        except (IndexError, struct.error):
            if path.endswith(".ldb"):
                raise ValueError("unreadable Stremio storage") from None
    return {
        key[len(_ORIGIN) + 1:].decode("latin1"): json.loads(value[1:].decode("latin1" if value[0] else "utf-16le"))
        for key, (_, value) in best.items() if value
    }


def read_library(folder: str = "") -> list[dict] | None:
    folder = folder or os.path.expandvars(os.getenv("STREMIO_STORAGE", _DEFAULT))
    try:
        found = _read(folder, ("library", "library_recent"))
    except (OSError, ValueError, IndexError):
        return None
    items = {}
    for name in ("library", "library_recent"):
        part = found.get(name) or {}
        items.update(part.get("items", part))
    out = []
    for x in items.values():
        s = x.get("state") or {}
        if x.get("type") not in ("movie", "series") or not str(x.get("_id")).startswith("tt"):
            continue
        times = max(s.get("timesWatched") or 0, 1 if s.get("flaggedWatched") else 0)
        if not times and s.get("duration") and (s.get("timeOffset") or 0) / s["duration"] >= 0.85:
            times = 1
        out.append({"id": x["_id"], "kind": x["type"], "name": x.get("name", ""), "times": times,
                    "started": bool(times or s.get("timeOffset")), "last": (s.get("lastWatched") or "")[:10]})
    return out or None
