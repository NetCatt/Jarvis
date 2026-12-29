import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
MIXES = {
    "rating only": {"people": 0, "genre": 0, "plot": 0, "rating": 1},
    "people only": {"people": 1, "genre": 0, "plot": 0, "rating": 0},
    "genre only": {"people": 0, "genre": 1, "plot": 0, "rating": 0},
    "plot only": {"people": 0, "genre": 0, "plot": 1, "rating": 0},
    "equal mix": {"people": 1, "genre": 1, "plot": 1, "rating": 0},
    "people 3, genre 1, plot 1": {"people": 3, "genre": 1, "plot": 1, "rating": 0},
    "same plus rating 2": {"people": 3, "genre": 1, "plot": 1, "rating": 2},
}


def _stem(name: str) -> str:
    words = [w for w in re.findall(r"[a-z]{3,}", name.lower()) if w not in ("the", "and")]
    return words[0] if words else name


def main() -> None:
    import numpy as np
    from tools import movies as m
    if "--refresh" in sys.argv:
        print(m.refresh())
    library = m.history()
    known = m.films()
    pairs = {h["id"]: (known[h["id"]], m.points(h, known[h["id"]]["vote"])) for h in library if h["id"] in known}
    for kind in m.KINDS:
        common, total = m.commonness(kind)
        pool = sorted((f for f in m.films(kind, "top").values() if f["id"] not in pairs and f["plot"]), key=lambda f: f["id"])
        hidden = [f for f, p in pairs.values() if p > 0 and f["kind"] == kind and f["plot"]]
        print(f"\n{kind}: {len(hidden)} hidden titles, pool of {len(pool)}, five draws of 200, sequels hidden")
        ranks = {k: [] for k in MIXES}
        for h in hidden:
            taste = m.Taste([(f, p) for f, p in pairs.values() if f["kind"] == kind and f["id"] != h["id"] and _stem(f["name"]) != _stem(h["name"])])
            for seed in range(5):
                group = random.Random(seed).sample(pool, min(200, len(pool))) + [h]
                signals = m.score(group, taste, common, total)
                for name, mix in MIXES.items():
                    s = np.asarray(m.blend(signals, mix))
                    ranks[name].append(1 + (s[:-1] > s[-1]).sum() + 0.5 * (s[:-1] == s[-1]).sum())
        for name, r in ranks.items():
            r = np.array(r)
            print(f"  {name:26} top 10 {np.mean(r <= 10):4.0%}  top 20 {np.mean(r <= 20):4.0%}  top 50 {np.mean(r <= 50):4.0%}  median rank {np.median(r):.0f}")


if __name__ == "__main__":
    main()
