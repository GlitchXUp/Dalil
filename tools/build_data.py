"""Rebuild Dalil's bundled offline data from an OpenStreetMap extract.

You do NOT need this to run the app: its output already ships in ./data.
Run it only to refresh the roads and places with newer OSM data.

    pip install osmium shapely numpy
    curl -L -o gcc.osm.pbf https://download.geofabrik.de/asia/gcc-states-latest.osm.pbf
    curl -o ksa.json "https://nominatim.openstreetmap.org/search?country=Saudi%20Arabia&polygon_geojson=1&polygon_threshold=0.002&format=json&limit=1"
    python tools/build_data.py gcc.osm.pbf ksa.json data [--places-only]

Outputs
    roads.bin            routable road graph (see RoadGraph in map_engine.py)
    gazetteer.sqlite     places, POIs and named roads with English/Arabic names
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import struct
import sys
import time
import zlib
from array import array
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import osmium
import shapely
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saudi_data import normalize  # noqa: E402

CLASSES = ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
           "secondary", "secondary_link", "tertiary", "tertiary_link"]
DEFAULT_SPEED = [120, 60, 100, 50, 80, 45, 60, 40, 50, 35]
GRID = 0.02  # degrees, spatial index cell
ARABIC = re.compile(r"[\u0600-\u06FF]")


def names(tags) -> tuple[str, str]:
    """(english, arabic). Never invents a transliteration: a missing name stays empty."""
    raw = tags.get("name", "")
    en, ar = tags.get("name:en", ""), tags.get("name:ar", "")
    if raw:
        if ARABIC.search(raw):
            ar = ar or raw
        else:
            en = en or raw
    if en and ARABIC.search(en):
        en = ""
    return en.strip(), ar.strip()


def classify(tags):
    """Map OSM tags to (kind, base importance) or None."""
    get = tags.get
    place, amenity, tourism = get("place"), get("amenity"), get("tourism")
    if place == "city":
        return "city", 100
    if place == "town":
        return "town", 70
    if place in ("suburb", "quarter", "neighbourhood"):
        return "district", 45
    if place in ("village", "hamlet"):
        return "village", 25
    if place == "island":
        return "landmark", 40
    if get("highway") in ("rest_area", "services"):
        return "rest", 22
    if amenity == "place_of_worship" and get("religion", "muslim") == "muslim":
        return "mosque", 15
    if amenity == "fuel":
        return "fuel", 15
    if amenity == "cafe":
        return "cafe", 14
    if amenity == "hospital":
        return "hospital", 28
    if get("aeroway") == "aerodrome":
        return "landmark", 55 if get("iata") else 12
    if get("railway") == "station" or get("public_transport") == "station":
        return "landmark", 32
    if amenity == "university":
        return "landmark", 40
    if get("shop") == "mall":
        return "landmark", 36
    if tourism in ("museum", "theme_park", "zoo", "attraction", "viewpoint", "gallery", "aquarium"):
        return "landmark", 36
    if get("leisure") in ("stadium", "park") and get("wikidata"):
        return "landmark", 34
    if get("leisure") == "stadium":
        return "landmark", 30
    if get("historic") or get("man_made") == "tower" and get("tourism"):
        return "landmark", 30
    if get("building") and get("wikidata"):
        return "landmark", 34
    if get("natural") in ("peak", "beach") and get("wikidata"):
        return "landmark", 26
    return None


# Everything else with a name is still a searchable place, labelled by what it is.
GENERIC_KEYS = ["amenity", "shop", "tourism", "healthcare", "leisure", "office", "craft", "historic",
                "aeroway", "railway", "public_transport", "emergency", "sport", "club", "man_made",
                "natural", "building", "landuse", "place", "highway"]
GENERIC_SKIP = {"natural": {"tree", "tree_row", "scrub", "wood", "grassland", "wetland", "water", "coastline",
                            "bare_rock", "sand", "scree", "heath"},
                "highway": None, "landuse": {"grass", "farmland", "meadow", "construction", "brownfield",
                                             "greenfield", "orchard", "basin", "reservoir"}}
GENERIC_HIGHWAY = {"bus_stop": "Bus stop", "motorway_junction": "Exit", "toll_gantry": "Toll gate"}
GENERIC_LABELS = {"atm": "ATM", "doctors": "Doctor", "townhall": "Municipality", "fuel": "Fuel station",
                  "yes": "", "place_of_worship": "Place of worship", "marketplace": "Market",
                  "isolated_dwelling": "Locality", "farm": "Farm", "city_block": "Block", "plot": "Plot",
                  "aerodrome": "Airport", "helipad": "Helipad", "station": "Station", "halt": "Station"}
GENERIC_PLACE = {"locality": ("village", 18), "isolated_dwelling": ("village", 16), "farm": ("village", 14),
                 "plot": ("district", 18), "city_block": ("district", 20), "square": ("landmark", 26),
                 "islet": ("landmark", 24), "state": ("region", 40), "province": ("region", 36),
                 "region": ("region", 34), "county": ("region", 30), "municipality": ("town", 50),
                 "borough": ("district", 40)}


def generic(tags):
    """(kind, score, detail) for any other named feature, or None."""
    for key in GENERIC_KEYS:
        value = tags.get(key)
        if not value or value == "no":
            continue
        if key == "highway":
            if value in GENERIC_HIGHWAY:
                return "poi", 8, GENERIC_HIGHWAY[value]
            continue
        if key == "place":
            if value in GENERIC_PLACE:
                kind, score = GENERIC_PLACE[value]
                return kind, score, GENERIC_LABELS.get(value, value.replace("_", " ").capitalize())
            continue
        if value in GENERIC_SKIP.get(key, ()):
            continue
        label = GENERIC_LABELS.get(value, value.split(";")[0].replace("_", " ").strip().capitalize())
        if not label:
            label = {"shop": "Shop", "office": "Office", "building": "Building", "craft": "Workshop",
                     "historic": "Historic site", "tourism": "Tourist spot", "leisure": "Leisure",
                     "healthcare": "Health centre", "sport": "Sports", "club": "Club"}.get(key, "Place")
        elif key == "office" and label != "Office":
            label += " office"
        elif key == "craft":
            label = f"Workshop ({label.lower()})"
        elif key == "sport":
            label = f"Sports ({label.lower()})"
        elif key == "landuse":
            label = f"Area ({label.lower()})"
        score = {"amenity": 10, "tourism": 14, "historic": 14, "aeroway": 14, "railway": 12,
                 "leisure": 9, "healthcare": 10, "shop": 8, "office": 7, "building": 6, "landuse": 6}.get(key, 7)
        return "poi", score, label
    return None


STREET_TYPES = {"tertiary", "unclassified", "residential", "living_street", "service", "pedestrian", "track",
                "road", "footway", "path", "cycleway", "steps", "busway", "bridleway", "tertiary_link"}


REST_WORDS = re.compile(r"(rest (area|stop|house)|استراح)", re.I)


def parse_speed(value: str | None) -> int:
    m = re.match(r"\s*(\d+)\s*(mph)?", value or "")
    if not m:
        return 0
    v = int(m.group(1)) * (1.609 if m.group(2) else 1)
    return int(v) if 10 <= v <= 140 else 0


def haversine_arr(lon, lat):
    lon, lat = np.radians(lon), np.radians(lat)
    a = np.sin(np.diff(lat) / 2) ** 2 + np.cos(lat[1:]) * np.cos(lat[:-1]) * np.sin(np.diff(lon) / 2) ** 2
    return 12742000.0 * np.arcsin(np.sqrt(a))


def extract(pbf: str):
    class_id = {c: i for i, c in enumerate(CLASSES)}
    ways, pois, streets = [], [], []
    proc = (osmium.FileProcessor(pbf)
            .with_areas()
            .with_filter(osmium.filter.EmptyTagFilter()))
    for o in proc:
        tags = o.tags
        if o.is_way():
            highway = tags.get("highway")
            cls = class_id.get(highway)
            street = highway in STREET_TYPES and ("name" in tags or "name:en" in tags or "name:ar" in tags)
            if cls is None and not street:
                continue
            try:
                refs = [n.ref for n in o.nodes]
                lon = [n.lon for n in o.nodes]
                lat = [n.lat for n in o.nodes]
            except osmium.InvalidLocationError:
                continue
            if len(refs) < 2:
                continue
            if street:
                en, ar = names(tags)
                if en or ar:
                    mid = len(lon) // 2
                    length = float(haversine_arr(np.array(lon), np.array(lat)).sum())
                    streets.append((en, ar, lon[mid], lat[mid], length, highway))
            if cls is None or tags.get("area") == "yes" or tags.get("access") in ("no", "private"):
                continue
            ow = tags.get("oneway", "")
            roundabout = tags.get("junction") in ("roundabout", "circular")
            oneway = -1 if ow == "-1" else int(
                ow in ("yes", "1", "true") or (ow != "no" and (cls <= 1 or roundabout)))
            en, ar = names(tags)
            ways.append((cls, refs, lon, lat, oneway, roundabout, parse_speed(tags.get("maxspeed")),
                         (en, ar, tags.get("ref", "").replace(";", " / "))))
            continue
        if not (o.is_node() or o.is_area()):
            continue
        found = classify(tags)
        if found:
            kind, score = found
            detail = ""
        else:
            if not ("name" in tags or "name:en" in tags or "name:ar" in tags or "brand" in tags):
                continue
            found = generic(tags)
            if not found:
                continue
            kind, score, detail = found
        en, ar = names(tags)
        brand = tags.get("brand:en") or tags.get("brand") or ""
        if not en and not ar:
            b_en, b_ar = (brand, "") if not ARABIC.search(brand) else ("", brand)
            en, ar = b_en, b_ar or tags.get("brand:ar", "")
        if not en and not ar and kind not in ("fuel", "mosque", "rest", "hospital"):
            continue
        if kind in ("fuel", "cafe", "landmark") and REST_WORDS.search(f"{en} {ar}") and kind != "cafe":
            kind, score = "rest", 22
        if o.is_node():
            lon, lat = o.lon, o.lat
        else:
            xs, ys = [], []
            for ring in o.outer_rings():
                for n in ring:
                    xs.append(n.lon)
                    ys.append(n.lat)
            if not xs:
                continue
            lon, lat = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if tags.get("wikidata") or tags.get("wikipedia"):
            score += 12
        try:
            population = int(re.sub(r"\D", "", tags.get("population", "")) or 0)
        except ValueError:
            population = 0
        if population:
            score += min(40, int(math.log10(population) * 6))
        pois.append((kind, en, ar, lat, lon, score, detail))
    return ways, pois, streets


def largest_scc(n, start, to):
    """Iterative Tarjan. Returns a boolean mask of the largest strongly connected component."""
    index = [-1] * n
    low = [0] * n
    comp = [-1] * n
    stack, counter, comps = [], 0, 0
    sizes = []
    for root in range(n):
        if index[root] != -1:
            continue
        work = [(root, start[root])]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        while work:
            v, i = work[-1]
            if i < start[v + 1]:
                work[-1] = (v, i + 1)
                w = to[i]
                if index[w] == -1:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    work.append((w, start[w]))
                elif comp[w] == -1:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    p = work[-1][0]
                    low[p] = min(low[p], low[v])
                if low[v] == index[v]:
                    size = 0
                    while True:
                        w = stack.pop()
                        comp[w] = comps
                        size += 1
                        if w == v:
                            break
                    sizes.append(size)
                    comps += 1
    best = max(range(comps), key=sizes.__getitem__)
    return [c == best for c in comp]


def csr(n, edges):
    """Directed adjacency in CSR form. Arc value = edge * 2 + (1 if travelled backwards)."""
    out = [[] for _ in range(n)]
    for i, e in enumerate(edges):
        out[e[0]].append((e[1], i * 2))
        if not e[2]:
            out[e[1]].append((e[0], i * 2 + 1))
    start, to, arc = [0], [], []
    for lst in out:
        for t, a in lst:
            to.append(t)
            arc.append(a)
        start.append(len(to))
    return start, to, arc


def build_graph(ways, out_path: Path):
    use = Counter()
    for w in ways:
        refs = w[1]
        use.update(refs)
        use[refs[0]] += 1
        use[refs[-1]] += 1
    node_id, node_xy, edges = {}, [], []
    strings = {("", "", ""): 0}

    def nid(ref, x, y):
        if ref not in node_id:
            node_id[ref] = len(node_xy)
            node_xy.append((x, y))
        return node_id[ref]

    for cls, refs, lon, lat, oneway, roundabout, speed, label in ways:
        if oneway == -1:
            refs, lon, lat = refs[::-1], lon[::-1], lat[::-1]
        name = strings.setdefault(label, len(strings))
        a = 0
        for i in range(1, len(refs)):
            if use[refs[i]] < 2 and i < len(refs) - 1:
                continue
            x, y = lon[a:i + 1], lat[a:i + 1]
            length = float(haversine_arr(np.array(x), np.array(y)).sum())
            u, v = nid(refs[a], x[0], y[0]), nid(refs[i], x[-1], y[-1])
            a = i
            if u == v and len(x) < 4:
                continue
            if len(x) > 2:  # drop vertices that move the line by less than ~3 m
                pts = shapely.get_coordinates(shapely.simplify(shapely.linestrings(x, y), 3e-5))
                x, y = pts[:, 0].tolist(), pts[:, 1].tolist()
            edges.append((u, v, bool(oneway), cls, speed or DEFAULT_SPEED[cls], length, name,
                          roundabout, x, y))
    start, to, _ = csr(len(node_xy), edges)
    keep = largest_scc(len(node_xy), start, to)
    print(f"  nodes {len(node_xy):,}, strongly connected {sum(keep):,}")
    remap, xy = {}, []
    for i, k in enumerate(keep):
        if k:
            remap[i] = len(xy)
            xy.append(node_xy[i])
    edges = [(remap[e[0]], remap[e[1]], *e[2:]) for e in edges if keep[e[0]] and keep[e[1]]]
    start, to, arc = csr(len(xy), edges)

    q = lambda v: int(round(v * 1e6))
    cells = defaultdict(set)
    g_start, gx, gy = [0], [], []
    for i, e in enumerate(edges):
        x, y = e[8], e[9]
        gx.extend(map(q, x))
        gy.extend(map(q, y))
        g_start.append(len(gx))
        for k in range(len(x) - 1):  # sample each segment finely enough not to skip a cell
            steps = max(1, math.ceil(max(abs(x[k + 1] - x[k]), abs(y[k + 1] - y[k])) / (GRID / 2)))
            for s in range(steps + 1):
                px = x[k] + (x[k + 1] - x[k]) * s / steps
                py = y[k] + (y[k + 1] - y[k]) * s / steps
                cells[int(px / GRID) * 10000 + int(py / GRID)].add(i)
    cell_keys = sorted(cells)
    cell_start, cell_edges = [0], []
    for key in cell_keys:
        cell_edges.extend(sorted(cells[key]))
        cell_start.append(len(cell_edges))

    arrays = {
        "node_x": array("i", (q(p[0]) for p in xy)), "node_y": array("i", (q(p[1]) for p in xy)),
        "adj_start": array("i", start), "adj_to": array("i", to), "adj_arc": array("i", arc),
        "edge_u": array("i", (e[0] for e in edges)), "edge_v": array("i", (e[1] for e in edges)),
        "edge_flags": array("B", (int(e[2]) | int(e[7]) << 1 for e in edges)),
        "edge_class": array("B", (e[3] for e in edges)), "edge_speed": array("B", (e[4] for e in edges)),
        "edge_len": array("f", (e[5] for e in edges)), "edge_name": array("i", (e[6] for e in edges)),
        "geom_start": array("i", g_start), "geom_x": array("i", gx), "geom_y": array("i", gy),
        "cell_key": array("i", cell_keys), "cell_start": array("i", cell_start),
        "cell_edges": array("i", cell_edges),
    }
    header = {"version": 1, "grid": GRID, "classes": CLASSES, "built": time.strftime("%Y-%m-%d"),
              "source": "(c) OpenStreetMap contributors, ODbL 1.0",
              "names": [list(s) for s in strings],
              "arrays": [[k, a.typecode, len(a)] for k, a in arrays.items()]}
    head = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode()
    payload = struct.pack("<I", len(head)) + head + b"".join(a.tobytes() for a in arrays.values())
    out_path.write_bytes(b"DALILRG1" + zlib.compress(payload, 9))
    km = sum(e[5] for e in edges) / 1000
    print(f"  graph: {len(xy):,} nodes, {len(edges):,} edges, {km:,.0f} km, "
          f"{out_path.stat().st_size / 1e6:.1f} MB")


def build_gazetteer(pois, ways, streets, out_path: Path):
    # Same name, same kind, within ~300 m: keep the highest scored one (node + building duplicates).
    pois.sort(key=lambda p: -p[5])
    seen, unique = set(), []
    for p in pois:
        label = normalize(p[1] or p[2])
        gx, gy = round(p[4] / 0.003), round(p[3] / 0.003)
        wide = 8 if p[0] in ("city", "town", "district") else 1
        if any((p[0], label, gx + dx, gy + dy) in seen
               for dx in range(-wide, wide + 1) for dy in range(-wide, wide + 1)):
            continue
        seen.add((p[0], label, gx, gy))
        unique.append(p)

    hubs = [p for p in unique if p[0] in ("city", "town")]
    tree = shapely.STRtree([shapely.Point(p[4] * 0.91, p[3]) for p in hubs])

    def near(lon, lat):
        # A city claims its surroundings before a nearer small town does.
        idx = tree.query(shapely.Point(lon * 0.91, lat), predicate="dwithin", distance=0.45)
        if not len(idx):
            return "", ""
        best = min(idx, key=lambda i: math.hypot((hubs[i][4] - lon) * 0.91, hubs[i][3] - lat)
                   - (0.18 if hubs[i][0] == "city" else 0))
        return hubs[best][1], hubs[best][2]

    districts = [p for p in unique if p[0] == "district" and p[6] == "" and (p[1] or p[2])]
    d_tree = shapely.STRtree([shapely.Point(p[4] * 0.91, p[3]) for p in districts])

    def area(lon, lat, kind):
        """Nearest neighbourhood name (English if known) within ~2.5 km."""
        if kind in ("city", "town", "district", "village", "region"):
            return ""
        i = d_tree.query_nearest(shapely.Point(lon * 0.91, lat), max_distance=0.025)
        return (districts[i[0]][1] or districts[i[0]][2]) if len(i) else ""

    # A region's centre says nothing about which city it belongs to.
    rows = [(*p[:6], *(near(p[4], p[3]) if p[0] != "region" else ("", "")), p[6], area(p[4], p[3], p[0]))
            for p in unique]

    # Named roads: one row per (name, nearest hub), anchored on the longest piece.
    roads = defaultdict(lambda: [0.0, 0.0, 0, 0, 99])
    for cls, refs, lon, lat, _, _, _, (en, ar, ref) in ways:
        if cls % 2 or cls > 6 or not (en or ar or ref):
            continue
        length = float(haversine_arr(np.array(lon), np.array(lat)).sum())
        mid = len(lon) // 2
        r = roads[(en, ar, ref, *near(lon[mid], lat[mid]))]
        r[0] += length
        if length > r[1]:
            r[1:4] = [length, lat[mid], lon[mid]]
        r[4] = min(r[4], cls)
    merged = {}
    for (en, ar, ref, c_en, c_ar), (total, _, lat, lon, cls) in roads.items():
        if total < 1500:
            continue
        en = en or (f"Route {ref}" if ref else "")
        key = (normalize(en or ar), c_en or c_ar)
        score = 26 + (6 - cls) * 2 + min(14, int(total / 8000))
        if key not in merged or merged[key][5] < score:
            merged[key] = ("road", en, ar, lat, lon, score, c_en, c_ar, "", "")
    rows += merged.values()
    major = {k[0] for k in merged}

    # Every other named street: pieces with the same name that touch (within ~1 km) become one row.
    by_name = defaultdict(list)
    for en, ar, lon, lat, length, highway in streets:
        by_name[(en, ar)].append((lon, lat, length, highway))
    street_rows = 0
    for (en, ar), pieces in by_name.items():
        cell = defaultdict(list)
        for p in pieces:
            cell[(round(p[0] / 0.01), round(p[1] / 0.01))].append(p)
        parent = {c: c for c in cell}

        def root(c):
            while parent[c] != c:
                parent[c] = parent[parent[c]]
                c = parent[c]
            return c
        for cx, cy in cell:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if (cx + dx, cy + dy) in cell:
                        parent[root((cx + dx, cy + dy))] = root((cx, cy))
        groups = defaultdict(list)
        for c, ps in cell.items():
            groups[root(c)].extend(ps)
        for ps in groups.values():
            total = sum(p[2] for p in ps)
            lon, lat, _, highway = max(ps, key=lambda p: p[2])
            c_en, c_ar = near(lon, lat)
            if (normalize(en or ar), c_en or c_ar) in major:
                continue
            kind = "street" if highway not in ("footway", "path", "cycleway", "steps", "bridleway") else "poi"
            detail = {"track": "Track", "service": "Service road", "pedestrian": "Pedestrian street",
                      "footway": "Footpath", "path": "Path", "cycleway": "Cycle path", "steps": "Steps",
                      "bridleway": "Path", "tertiary": "Road", "tertiary_link": "Road"}.get(highway, "Street")
            score = 9 + min(10, int(total / 600)) + (4 if highway == "tertiary" else 0)
            rows.append((kind, en, ar, lat, lon, score, c_en, c_ar, detail, area(lon, lat, kind)))
            street_rows += 1
    print(f"  streets: {len(streets):,} named pieces -> {street_rows:,} rows")

    out_path.unlink(missing_ok=True)
    db = sqlite3.connect(out_path)
    db.executescript("""
        CREATE TABLE places(id INTEGER PRIMARY KEY, kind TEXT, en TEXT, ar TEXT, lat REAL, lon REAL,
                            score INTEGER, city_en TEXT, city_ar TEXT, detail TEXT, area TEXT);
        CREATE VIRTUAL TABLE places_fts USING fts5(text, content='', tokenize='unicode61', prefix='2 3');
        CREATE INDEX places_geo ON places(kind, lat, lon);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
    """)
    for i, r in enumerate(rows, 1):
        db.execute("INSERT INTO places VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (i, r[0], r[1], r[2], round(r[3], 6), round(r[4], 6), r[5], r[6], r[7], r[8], r[9]))
        if r[1] or r[2]:
            db.execute("INSERT INTO places_fts(rowid, text) VALUES(?,?)",
                       (i, normalize(" ".join((r[1], r[2], r[6], r[7], r[8], r[9])))))
    db.executemany("INSERT INTO meta VALUES(?,?)", [
        ("source", "(c) OpenStreetMap contributors, ODbL 1.0"), ("built", time.strftime("%Y-%m-%d"))])
    db.commit()
    db.execute("INSERT INTO places_fts(places_fts) VALUES('optimize')")
    db.commit()
    db.execute("VACUUM")
    print("  gazetteer:", dict(Counter(r[0] for r in rows)), f"{out_path.stat().st_size / 1e6:.1f} MB")
    db.close()


def main():
    pbf, boundary, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    t = time.time()
    border = shape(json.loads(Path(boundary).read_text("utf-8"))[0]["geojson"]).buffer(0.003)
    shapely.prepare(border)
    ways, pois, streets = extract(pbf)
    print(f"read {len(ways):,} ways, {len(pois):,} places, {len(streets):,} streets in {time.time() - t:.0f}s")
    inside = shapely.contains_xy(border, [w[2][0] for w in ways], [w[3][0] for w in ways])
    ways = [w for w, ok in zip(ways, inside) if ok]
    inside = shapely.contains_xy(border, [p[4] for p in pois], [p[3] for p in pois])
    pois = [p for p, ok in zip(pois, inside) if ok]
    inside = shapely.contains_xy(border, [s[2] for s in streets], [s[3] for s in streets])
    streets = [s for s, ok in zip(streets, inside) if ok]
    print(f"inside Saudi Arabia: {len(ways):,} ways, {len(pois):,} places, {len(streets):,} streets")
    if "--places-only" not in sys.argv:
        build_graph(ways, out / "roads.bin")
    build_gazetteer(pois, ways, streets, out / "gazetteer.sqlite")
    print(f"done in {time.time() - t:.0f}s")


if __name__ == "__main__":
    main()
