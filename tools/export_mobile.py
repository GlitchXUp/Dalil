"""Pack Dalil's offline data for the Android app (mobile/www/data).

    python tools/export_mobile.py

places.bin: every searchable place with a token index the phone searches without SQLite.
    "DALILPL1", u32 header length, JSON header, then the arrays the header lists (little-endian).
    Tokens are the same normalised words the desktop full-text index uses, sorted by UTF-16 code
    unit so JavaScript can binary-search prefixes.
roads.bin: the desktop road graph, unchanged.
highways.geojson / cities.geojson: drawn offline where no map tiles are saved.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import struct
import sys
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from map_engine import RoadGraph  # noqa: E402
from saudi_data import CURATED, CURATED_SCORE, normalize  # noqa: E402

OUT = ROOT / "mobile" / "www" / "data"


def utf16_key(s: str) -> bytes:
    return s.encode("utf-16-be")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT / "data" / "gazetteer.sqlite")
    rows = db.execute("SELECT kind,en,ar,lat,lon,score,city_en,city_ar,detail,area FROM places "
                      "WHERE en != '' OR ar != ''").fetchall()
    places = [(*r, "") for r in rows]
    for kind, en, ar, lat, lon, c_en, c_ar, extra in CURATED:
        places.append((kind, en, ar, lat, lon, CURATED_SCORE[kind], c_en, c_ar, "", "", extra))

    kinds = sorted({p[0] for p in places})
    strings = {"": 0}
    sid = lambda s: strings.setdefault(s or "", len(strings))
    words = []
    for p in places:
        kind, en, ar, lat, lon, score, c_en, c_ar, detail, area, extra = p
        words.append(sorted(set(normalize(" ".join((en, ar, c_en, c_ar, detail, area, extra))).split())))
    vocab = sorted({w for ws in words for w in ws}, key=utf16_key)
    tid = {w: i for i, w in enumerate(vocab)}

    a = {k: array(t) for k, t in [("kind", "B"), ("score", "B"), ("lat", "i"), ("lon", "i"), ("city_en", "I"),
                                   ("city_ar", "I"), ("detail", "I"), ("area", "I"), ("en_off", "I"),
                                   ("ar_off", "I"), ("tok_start", "I"), ("tok_ids", "I"), ("text", "B")]}
    text = bytearray()
    a["en_off"].append(0)
    a["tok_start"].append(0)
    ar_text = bytearray()
    a["ar_off"].append(0)
    for p, ws in zip(places, words):
        kind, en, ar, lat, lon, score, c_en, c_ar, detail, area, _ = p
        a["kind"].append(kinds.index(kind))
        a["score"].append(max(0, min(255, int(score))))
        a["lat"].append(round(lat * 1e6))
        a["lon"].append(round(lon * 1e6))
        for col, value in (("city_en", c_en), ("city_ar", c_ar), ("detail", detail), ("area", area)):
            a[col].append(sid(value))
        text += en.encode()
        a["en_off"].append(len(text))
        ar_text += ar.encode()
        a["ar_off"].append(len(ar_text))
        a["tok_ids"].extend(tid[w] for w in ws)
        a["tok_start"].append(len(a["tok_ids"]))
    a["ar_off"] = array("I", (x + len(text) for x in a["ar_off"]))  # one blob: English, then Arabic
    a["text"] = array("B", bytes(text + ar_text))
    a["vocab"] = array("B", "\n".join(vocab).encode())

    order = ["kind", "score", "lat", "lon", "city_en", "city_ar", "detail", "area", "en_off", "ar_off",
             "tok_start", "tok_ids", "text", "vocab"]
    header = {"count": len(places), "curated": len(CURATED), "kinds": kinds, "strings": list(strings),
              "arrays": [[k, a[k].typecode, len(a[k])] for k in order],
              "source": "OpenStreetMap contributors (ODbL); Overture Maps Foundation (CDLA Permissive 2.0)"}
    head = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode()
    body = bytearray(b"DALILPL1" + struct.pack("<I", len(head)) + head)
    for k in order:
        body += b"\0" * (-len(body) % 4)  # typed arrays need 4-byte alignment
        body += a[k].tobytes()
    (OUT / "places.bin").write_bytes(body)
    print(f"places.bin: {len(places):,} places, {len(vocab):,} words, {len(body) / 1e6:.1f} MB")

    shutil.copyfile(ROOT / "data" / "roads.bin", OUT / "roads.bin")
    shutil.copyfile(ROOT / "assets" / "voice.js", OUT.parent / "js" / "voice.js")  # spoken directions, shared
    if (ROOT / "assets" / "esri.key").exists():  # satellite photos, optional
        shutil.copyfile(ROOT / "assets" / "esri.key", OUT.parent / "esri.key")
    graph = RoadGraph(ROOT / "data" / "roads.bin")
    (OUT / "highways.geojson").write_bytes(graph.highways_geojson())
    cities = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"en": en, "ar": ar}, "geometry": {"type": "Point", "coordinates": [lon, lat]}}
        for kind, en, ar, lat, lon, *_ in CURATED if kind == "city"]}
    (OUT / "cities.geojson").write_text(json.dumps(cities, ensure_ascii=False), "utf-8")
    for f in sorted(OUT.iterdir()):
        print(f"  {f.name:18} {f.stat().st_size / 1e6:6.1f} MB")


if __name__ == "__main__":
    main()
