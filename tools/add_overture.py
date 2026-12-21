"""Add Overture Maps places (shops, restaurants, businesses...) to Dalil's place database.

Run after build_data.py. Needs: pip install overturemaps shapely

    overturemaps download -r <release> --bbox=34.4,16.2,55.8,32.3 -f geoparquet --type=place -o places.parquet
    (or read s3://overturemaps-us-west-2/release/<release>/theme=places/type=place/ with pyarrow, same bbox)
    python tools/add_overture.py places.parquet ksa.json data/gazetteer.sqlite

Places already in the database (same name within ~300 m) are skipped, as are low-confidence
entries and anything outside Saudi Arabia. Overture data: CDLA Permissive 2.0.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq
import shapely
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saudi_data import normalize  # noqa: E402

MIN_CONFIDENCE = 0.6
ARABIC = re.compile(r"[\u0600-\u06FF]")
# Overture category -> one of Dalil's map chips
CHIPS = {"mosque": "mosque", "islamic_place_of_worship": "mosque", "muslim_place_of_worship": "mosque",
         "gas_station": "fuel",
         "cafe": "cafe", "coffee_shop": "cafe", "hospital": "hospital", "rest_stop": "rest", "rest_areas": "rest"}
SKIP = {"structure_and_geography", "professional_services", "b2b"}  # too vague to be worth finding


def label(category: str) -> str:
    return category.replace("_", " ").strip().capitalize() if category else "Place"


def main():
    parquet, boundary, db_path = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    t = time.time()
    border = shape(json.loads(Path(boundary).read_text("utf-8"))[0]["geojson"]).buffer(0.003)
    shapely.prepare(border)

    db = sqlite3.connect(db_path)
    if db.execute("SELECT 1 FROM meta WHERE key='overture'").fetchone():
        sys.exit("Overture places are already in this database. Rebuild it with build_data.py first.")
    rows = db.execute("SELECT kind,en,ar,lat,lon,city_en,city_ar FROM places").fetchall()

    hubs = [r for r in rows if r[0] in ("city", "town")]
    hub_tree = shapely.STRtree([shapely.Point(r[4] * 0.91, r[3]) for r in hubs])
    districts = [r for r in rows if r[0] == "district"]
    d_tree = shapely.STRtree([shapely.Point(r[4] * 0.91, r[3]) for r in districts])
    seen = set()  # (name, cell) of every existing named place
    for kind, en, ar, lat, lon, *_ in rows:
        for name in (en, ar):
            if name:
                seen.add((normalize(name), round(lat / 0.003), round(lon / 0.003)))

    def near(lon, lat):  # same rule as build_data: a city claims its surroundings first
        idx = hub_tree.query(shapely.Point(lon * 0.91, lat), predicate="dwithin", distance=0.45)
        if not len(idx):
            return "", ""
        best = min(idx, key=lambda i: math.hypot((hubs[i][4] - lon) * 0.91, hubs[i][3] - lat)
                   - (0.18 if hubs[i][0] == "city" else 0))
        return hubs[best][1], hubs[best][2]

    def area(lon, lat):
        i = d_tree.query_nearest(shapely.Point(lon * 0.91, lat), max_distance=0.025)
        return (districts[i[0]][1] or districts[i[0]][2]) if len(i) else ""

    def duplicate(names, lat, lon):
        cy, cx = round(lat / 0.003), round(lon / 0.003)
        return any((n, cy + dy, cx + dx) in seen for n in names for dy in (-1, 0, 1) for dx in (-1, 0, 1))

    table = pq.read_table(parquet)
    print(f"read {table.num_rows:,} Overture places in {time.time() - t:.0f}s")
    bbox = table.column("bbox").to_pylist()
    xs, ys = [b["xmin"] for b in bbox], [b["ymin"] for b in bbox]
    inside = shapely.contains_xy(border, xs, ys)
    names_col, conf, brands = (table.column(c).to_pylist() for c in ("names", "confidence", "brand"))
    # Releases before late 2026 had categories.primary; newer ones have basic_category.
    if "basic_category" in table.column_names:
        cats = table.column("basic_category").to_pylist()
    else:
        cats = [(c or {}).get("primary") for c in table.column("categories").to_pylist()]
    status = (table.column("operating_status").to_pylist() if "operating_status" in table.column_names
              else [None] * table.num_rows)

    next_id = db.execute("SELECT max(id) FROM places").fetchone()[0] + 1
    added, skipped = Counter(), Counter()
    for i in range(table.num_rows):
        if not inside[i]:
            skipped["outside"] += 1
            continue
        if (conf[i] or 0) < MIN_CONFIDENCE:
            skipped["low confidence"] += 1
            continue
        if status[i] and status[i] != "open":
            skipped["closed"] += 1
            continue
        names = names_col[i] or {}
        primary = (names.get("primary") or "").strip()
        common = dict(names.get("common") or [])
        en, ar = (common.get("en") or "").strip(), (common.get("ar") or "").strip()
        parts = [p.strip() for p in re.split(r"\s[|\-–]\s", primary) if p.strip()]
        if len(parts) == 2 and bool(ARABIC.search(parts[0])) != bool(ARABIC.search(parts[1])):
            # "Dunkin - دانكن": one English half, one Arabic half
            latin, arabic = parts if ARABIC.search(parts[1]) else parts[::-1]
            en, ar, primary = en or latin, ar or arabic, ""
        if primary:
            if ARABIC.search(primary):
                ar = ar or primary
            else:
                en = en or primary
        if en and ARABIC.search(en):
            en = ""
        if not (en or ar):
            skipped["no name"] += 1
            continue
        category = cats[i] or ""
        if category in SKIP:
            skipped["vague category"] += 1
            continue
        lat, lon = ys[i], xs[i]
        keys = [normalize(n) for n in (en, ar) if n]
        if duplicate(keys, lat, lon):
            skipped["already known"] += 1
            continue
        for k in keys:
            seen.add((k, round(lat / 0.003), round(lon / 0.003)))
        kind = CHIPS.get(category, "poi")
        detail = label(category)
        if kind == "hospital" and re.search(r"pharm|صيدلي", f"{en} {ar}", re.I):
            kind, detail = "poi", "Pharmacy"  # Overture files some pharmacies as hospitals
        score = 7 + round((conf[i] - MIN_CONFIDENCE) * 10) + (2 if brands[i] else 0)
        c_en, c_ar = near(lon, lat)
        a = area(lon, lat)
        db.execute("INSERT INTO places VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (next_id, kind, en, ar, round(lat, 6), round(lon, 6), score, c_en, c_ar, detail, a))
        db.execute("INSERT INTO places_fts(rowid, text) VALUES(?,?)",
                   (next_id, normalize(" ".join((en, ar, c_en, c_ar, detail, a)))))
        next_id += 1
        added[kind] += 1
    db.execute("INSERT OR REPLACE INTO meta VALUES('overture', ?)",
               (f"Overture Maps Foundation places, CDLA Permissive 2.0, added {time.strftime('%Y-%m-%d')}",))
    db.commit()
    db.execute("INSERT INTO places_fts(places_fts) VALUES('optimize')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    print("added:", dict(added), f"= {sum(added.values()):,}")
    print("skipped:", dict(skipped))
    print(f"{db_path.stat().st_size / 1e6:.1f} MB, done in {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
