"""Local tile cache, tile proxy server and offline region downloader. No Qt in this module.

The map page only ever talks to this server on 127.0.0.1. Each tile request is answered from
SQLite; on a miss, and only when Offline Mode is off, the tile is fetched from OpenFreeMap and
stored. In Offline Mode nothing here opens an outside connection.
"""
from __future__ import annotations

import gzip
import json
import math
import mimetypes
import re
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import unquote, urlsplit

import requests

TILEJSON_URL = "https://tiles.openfreemap.org/planet"
USER_AGENT = "DalilNavigator/1.0 (desktop map app)"
SOURCE_MAX_ZOOM = 14  # vector tiles stay sharp when the map zooms past this

# OpenFreeMap's terms for in-app offline downloads: https://openfreemap.org/tos/
MAX_TILES_PER_DOWNLOAD = 3000
MAX_BYTES_PER_DOWNLOAD = 50_000_000
PARALLEL_DOWNLOADS = 4
REFRESH_AFTER_S = 60 * 86400

Bbox = tuple[float, float, float, float]  # west, south, east, north


# --------------------------------------------------------------------------- tile maths
def tile_at(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 1 << z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def tile_ranges(bbox: Bbox, zmin: int, zmax: int) -> Iterator[tuple[int, int, int, int, int]]:
    """Yield (z, x0, x1, y0, y1), inclusive."""
    w, s, e, n = bbox
    for z in range(zmin, zmax + 1):
        x0, y0 = tile_at(n, w, z)
        x1, y1 = tile_at(s, e, z)
        yield z, x0, x1, y0, y1


def count_tiles(bbox: Bbox, zmin: int, zmax: int) -> int:
    return sum((x1 - x0 + 1) * (y1 - y0 + 1) for _, x0, x1, y0, y1 in tile_ranges(bbox, zmin, zmax))


def list_tiles(bbox: Bbox, zmin: int, zmax: int) -> list[tuple[int, int, int]]:
    return [(z, x, y) for z, x0, x1, y0, y1 in tile_ranges(bbox, zmin, zmax)
            for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


# --------------------------------------------------------------------------- storage
class TileStore:
    """Thread-safe SQLite store. Tiles are kept gzip-compressed; empty data = known-empty tile."""

    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "tiles.sqlite"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.executescript("""
            PRAGMA auto_vacuum=INCREMENTAL;
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            CREATE TABLE IF NOT EXISTS tiles(z INTEGER, x INTEGER, y INTEGER, data BLOB NOT NULL,
                fetched REAL NOT NULL, PRIMARY KEY(z, x, y)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS regions(key TEXT PRIMARY KEY, en TEXT, ar TEXT,
                west REAL, south REAL, east REAL, north REAL, zmin INTEGER, zmax INTEGER,
                tiles INTEGER, complete INTEGER, updated REAL);
        """)

    def get(self, z: int, x: int, y: int) -> tuple[bytes, float] | None:
        with self._lock:
            return self._db.execute("SELECT data, fetched FROM tiles WHERE z=? AND x=? AND y=?",
                                    (z, x, y)).fetchone()

    def put(self, z: int, x: int, y: int, data: bytes) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO tiles VALUES(?,?,?,?,?)", (z, x, y, data, time.time()))

    def depth(self, lat: float, lon: float) -> int | None:
        """Deepest zoom saved at this point, or None."""
        with self._lock:
            for z in range(SOURCE_MAX_ZOOM, -1, -1):
                if self._db.execute("SELECT 1 FROM tiles WHERE z=? AND x=? AND y=?", (z, *tile_at(lat, lon, z))).fetchone():
                    return z
        return None

    def save_region(self, key, en, ar, bbox: Bbox, zmin, zmax, tiles, complete) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO regions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                             (key, en, ar, *bbox, zmin, zmax, tiles, int(complete), time.time()))

    @staticmethod
    def _region_where(bbox: Bbox, zmin: int, zmax: int) -> tuple[str, list[int]]:
        clauses, args = [], []
        for r in tile_ranges(bbox, zmin, zmax):
            clauses.append("(z=? AND x BETWEEN ? AND ? AND y BETWEEN ? AND ?)")
            args += r
        return "(" + " OR ".join(clauses) + ")", args

    def regions(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM regions ORDER BY updated DESC").fetchall()
            out = []
            for key, en, ar, w, s, e, n, zmin, zmax, tiles, complete, updated in rows:
                where, args = self._region_where((w, s, e, n), zmin, zmax)
                size = self._db.execute(f"SELECT COALESCE(SUM(LENGTH(data)),0) FROM tiles WHERE {where}", args)
                out.append({"key": key, "en": en, "ar": ar, "bbox": (w, s, e, n), "zmin": zmin, "zmax": zmax,
                            "tiles": tiles, "complete": bool(complete), "updated": updated,
                            "bytes": size.fetchone()[0]})
            return out

    def has_regions(self) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM regions LIMIT 1").fetchone() is not None

    def _delete_unclaimed(self, where: str, args: list) -> None:
        """Delete matching tiles except those a saved region still needs."""
        for r in self.regions():
            keep, keep_args = self._region_where(r["bbox"], r["zmin"], r["zmax"])
            where += f" AND NOT {keep}"
            args = args + keep_args
        with self._db:
            self._db.execute(f"DELETE FROM tiles WHERE {where}", args)
        self._db.execute("PRAGMA incremental_vacuum").fetchall()
        self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    def delete_region(self, key: str) -> None:
        with self._lock:
            row = self._db.execute("SELECT west,south,east,north,zmin,zmax FROM regions WHERE key=?",
                                   (key,)).fetchone()
            if not row:
                return
            with self._db:
                self._db.execute("DELETE FROM regions WHERE key=?", (key,))
            self._delete_unclaimed(*self._region_where(row[:4], row[4], row[5]))

    def clear_browsing_cache(self) -> None:
        with self._lock:
            self._delete_unclaimed("1=1", [])

    def size_bytes(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COALESCE(SUM(LENGTH(data)),0) FROM tiles").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._db.close()


# --------------------------------------------------------------------------- upstream
class OfflineError(Exception):
    """The tile is not cached and may not, or cannot, be fetched."""


class TileSource:
    """Cache-first tile access. `offline` is the single switch that blocks all outside traffic."""

    def __init__(self, store: TileStore):
        self.store = store
        self.offline = False
        self._template: str | None = None
        self._template_lock = threading.Lock()
        self._session = requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT
        self._session.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))

    def ping(self) -> bool:
        """True if the tile service is reachable."""
        try:
            self._load_template(force=True)
            return True
        except (requests.RequestException, ValueError, KeyError, IndexError):
            return False

    def _load_template(self, force: bool = False) -> str:
        # The path carries a weekly build id, so it has to come from the TileJSON.
        with self._template_lock:
            if self._template is None or force:
                r = self._session.get(TILEJSON_URL, timeout=6)
                r.raise_for_status()
                self._template = r.json()["tiles"][0]
            return self._template

    def download(self, z: int, x: int, y: int) -> bytes:
        """Fetch one tile and store it. Returns the stored (compressed) bytes."""
        if self.offline:
            raise OfflineError
        url = self._load_template().format(z=z, x=x, y=y)
        r = self._session.get(url, timeout=12)
        if r.status_code in (204, 404):
            data = b""
        else:
            r.raise_for_status()
            data = gzip.compress(r.content, 6) if r.content else b""
        self.store.put(z, x, y, data)
        return data

    def tile(self, z: int, x: int, y: int) -> bytes:
        cached = self.store.get(z, x, y)
        if cached and (self.offline or time.time() - cached[1] < REFRESH_AFTER_S):
            return cached[0]
        try:
            return self.download(z, x, y)
        except (requests.RequestException, OfflineError, ValueError, KeyError) as exc:
            if cached:
                return cached[0]
            raise OfflineError from exc


# --------------------------------------------------------------------------- local HTTP server
class TileServer:
    """Serves the map page, vendored assets and tiles on a random loopback port."""

    TILE = re.compile(r"^/tiles/(\d{1,2})/(\d+)/(\d+)\.pbf$")
    DEPTH = re.compile(r"^/depth/(-?[\d.]{1,20})/(-?[\d.]{1,20})$")
    TILEJSON = re.compile(r"^/tiles-(\d{1,2})\.json$")

    def __init__(self, source: TileSource, root: Path):
        self.source = source
        self.root = root.resolve()
        self.extra: dict[str, tuple[str, Callable[[], bytes]]] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                outer._handle(self)

            def log_message(self, *_):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass  # the map cancels tile requests constantly; a dropped socket is normal

        self._httpd = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_port}"
        threading.Thread(target=self._httpd.serve_forever, name="tile-server", daemon=True).start()

    def add_resource(self, path: str, mime: str, producer: Callable[[], bytes]) -> None:
        self.extra[path] = (mime, producer)

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    @staticmethod
    def _send(h, status: int, body: bytes = b"", mime: str = "text/plain", **headers) -> None:
        h.send_response(status)
        if status != 204:
            h.send_header("Content-Type", mime)
            h.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            h.send_header(k.replace("_", "-"), v)
        h.end_headers()
        h.wfile.write(body)

    def _handle(self, h) -> None:
        path = unquote(urlsplit(h.path).path)
        m = self.TILE.match(path)
        if m:
            z, x, y = map(int, m.groups())
            if z > SOURCE_MAX_ZOOM or x >= 1 << z or y >= 1 << z:
                return self._send(h, 404)
            try:
                data = self.source.tile(z, x, y)
            except OfflineError:
                return self._send(h, 404, Cache_Control="no-store")
            if not data:
                return self._send(h, 204, Cache_Control="no-store")
            return self._send(h, 200, data, "application/x-protobuf",
                              Content_Encoding="gzip", Cache_Control="no-store")
        m = self.DEPTH.match(path)
        if m:
            try:
                depth = self.source.store.depth(float(m.group(1)), float(m.group(2)))
            except ValueError:
                return self._send(h, 404)
            return self._send(h, 200, dump_json(depth), "application/json", Cache_Control="no-store")
        m = self.TILEJSON.match(path)
        if m:  # maxzoom tells the map which saved zoom to stretch when it goes deeper
            body = {"tilejson": "3.0.0", "tiles": [f"{self.url}/tiles/{{z}}/{{x}}/{{y}}.pbf?{urlsplit(h.path).query}"],
                    "minzoom": 0, "maxzoom": min(int(m.group(1)), SOURCE_MAX_ZOOM)}
            return self._send(h, 200, dump_json(body), "application/json", Cache_Control="no-store")
        if path in self.extra:
            mime, producer = self.extra[path]
            return self._send(h, 200, producer(), mime)
        if path == "/":
            path = "/index.html"
        if path != "/index.html" and not path.startswith("/assets/"):
            return self._send(h, 404)
        file = (self.root / path.lstrip("/")).resolve()
        allowed = path == "/index.html" or file.is_relative_to(self.root / "assets")
        if not allowed or not file.is_file():
            # An empty glyph range means "no such characters"; a 404 would hide the whole label.
            if path.startswith("/assets/fonts/") and path.endswith(".pbf"):
                return self._send(h, 200, b"", "application/x-protobuf")
            return self._send(h, 404)
        mime = {".js": "text/javascript", ".pbf": "application/x-protobuf"}.get(
            file.suffix, mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        self._send(h, 200, file.read_bytes(), mime, Cache_Control="no-cache")


# --------------------------------------------------------------------------- region downloader
class RegionDownload(threading.Thread):
    """Downloads every tile of a region with at most four parallel requests.

    Callbacks run on this thread: progress(done, total, bytes) and finished(status, message),
    with status one of "done", "partial", "cancelled", "failed".
    """

    def __init__(self, source: TileSource, key: str, en: str, ar: str, bbox: Bbox, zmin: int, zmax: int,
                 progress: Callable[[int, int, int], None], finished: Callable[[str, str], None]):
        super().__init__(name=f"download-{key}", daemon=True)
        self.source, self.key, self.en, self.ar = source, key, en, ar
        self.bbox, self.zmin, self.zmax = bbox, zmin, min(zmax, SOURCE_MAX_ZOOM)
        self.progress, self.finished = progress, finished
        self._stop_requested = threading.Event()

    def cancel(self) -> None:
        self._stop_requested.set()

    def _fetch(self, tile: tuple[int, int, int]) -> int:
        for attempt in range(3):
            if self._stop_requested.is_set():
                return -1
            try:
                return len(self.source.download(*tile))
            except OfflineError:
                return -1
            except (requests.RequestException, ValueError, KeyError):
                self._stop_requested.wait(0.8 * 2 ** attempt)
        return -1

    def run(self) -> None:
        try:
            self.finished(*self._download())
        except Exception as exc:  # report, never die silently behind a frozen progress bar
            self.finished("failed", f"Download failed: {exc}")

    def _download(self) -> tuple[str, str]:
        store = self.source.store
        tiles = list_tiles(self.bbox, self.zmin, self.zmax)
        total = len(tiles)
        if total > MAX_TILES_PER_DOWNLOAD:
            return "failed", f"{total:,} tiles is over the {MAX_TILES_PER_DOWNLOAD:,} tile limit."
        if not self.source.ping():
            return "failed", "The map server can't be reached. Check your connection."

        fresh = time.time() - REFRESH_AFTER_S
        todo = [t for t in tiles if not ((c := store.get(*t)) and c[1] > fresh)]
        done, size, failed, over = total - len(todo), 0, 0, False
        self.progress(done, total, size)
        queue, pending = iter(todo), set()
        with ThreadPoolExecutor(PARALLEL_DOWNLOADS) as pool:
            while True:
                while len(pending) < PARALLEL_DOWNLOADS * 2 and not over and not self._stop_requested.is_set():
                    tile = next(queue, None)
                    if tile is None:
                        break
                    pending.add(pool.submit(self._fetch, tile))
                if not pending:
                    break
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                for f in finished:
                    n = f.result()
                    if n < 0:
                        failed += 1
                    else:
                        done += 1
                        size += n
                # Leave headroom for requests already in flight.
                over = size > MAX_BYTES_PER_DOWNLOAD - 2_000_000
                if failed > 25:
                    self._stop_requested.set()
                self.progress(done, total, size)

        if done:
            store.save_region(self.key, self.en, self.ar, self.bbox, self.zmin, self.zmax, done, done == total)
        if done == total:
            return "done", f"{self.en} is ready for offline use."
        missing = total - done
        if over:
            return "partial", f"Stopped at the 50 MB limit with {missing:,} tiles left. Download again to continue."
        if failed > 25:
            return "partial", f"Connection lost with {missing:,} tiles left. Download again to continue."
        if self._stop_requested.is_set():
            return "cancelled", f"Download stopped. {done:,} of {total:,} tiles are saved."
        return "partial", f"{missing:,} tiles couldn't be fetched. Download again to fill the gaps."


def dump_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
