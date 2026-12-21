"""Tile cache, proxy and downloader. A stub stands in for the internet."""
import gzip
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import offline_tiles as ot  # noqa: E402
from saudi_data import REGIONS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class FakeSource(ot.TileSource):
    """Counts upstream fetches and the number running at once."""

    def __init__(self, store, size=100, broken=False):
        super().__init__(store)
        self.size, self.broken = size, broken
        self.fetched, self.running, self.peak = 0, 0, 0
        self.lock = threading.Lock()

    def ping(self):
        return not self.offline

    def download(self, z, x, y):
        if self.offline:
            raise ot.OfflineError
        if self.broken:
            raise ot.requests.ConnectionError
        with self.lock:
            self.fetched += 1
            self.running += 1
            self.peak = max(self.peak, self.running)
        time.sleep(0.001)
        data = gzip.compress(b"t") .ljust(self.size, b"\0")
        self.store.put(z, x, y, data)
        with self.lock:
            self.running -= 1
        return data


class TileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ot.TileStore(Path(self.tmp.name))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.close)

    def download(self, source, bbox, zmin=6, zmax=10, key="r"):
        result = []
        job = ot.RegionDownload(source, key, "R", "ر", bbox, zmin, zmax, lambda *a: None,
                                lambda *a: result.append(a))
        job.run()
        return result[0]

    def test_every_default_region_fits_the_provider_limit(self):
        for r in REGIONS:
            with self.subTest(r.en):
                self.assertLessEqual(ot.count_tiles(r.bbox(), *r.zoom), ot.MAX_TILES_PER_DOWNLOAD)

    def test_count_matches_list(self):
        box = REGIONS[1].bbox()
        tiles = ot.list_tiles(box, 6, 12)
        self.assertEqual(len(tiles), ot.count_tiles(box, 6, 12))
        self.assertIn((10, *ot.tile_at(24.7136, 46.6753, 10)), tiles)

    def test_download_completes_with_at_most_four_in_parallel(self):
        source = FakeSource(self.store)
        status, _ = self.download(source, REGIONS[1].bbox())
        self.assertEqual(status, "done")
        self.assertLessEqual(source.peak, 4)
        self.assertTrue(self.store.regions()[0]["complete"])

    def test_resume_skips_saved_tiles(self):
        source = FakeSource(self.store)
        self.download(source, REGIONS[1].bbox())
        source.fetched = 0
        self.download(source, REGIONS[1].bbox())
        self.assertEqual(source.fetched, 0)

    def test_stops_at_the_size_limit(self):
        source = FakeSource(self.store, size=1_500_000)
        status, _ = self.download(source, REGIONS[1].bbox(), 6, 12)
        self.assertEqual(status, "partial")
        self.assertLessEqual(self.store.size_bytes(), 62_000_000)
        self.assertFalse(self.store.regions()[0]["complete"])

    def test_oversized_area_is_refused(self):
        status, _ = self.download(FakeSource(self.store), (34, 16, 56, 32), 0, 14)
        self.assertEqual(status, "failed")

    def test_offline_mode_never_fetches(self):
        source = FakeSource(self.store)
        source.offline = True
        with self.assertRaises(ot.OfflineError):
            source.tile(10, 644, 438)
        self.assertEqual(source.fetched, 0)

    def test_stale_tile_survives_a_dead_connection(self):
        self.store.put(10, 1, 1, b"old")
        self.store._db.execute("UPDATE tiles SET fetched=0")
        self.assertEqual(FakeSource(self.store, broken=True).tile(10, 1, 1), b"old")

    def test_delete_keeps_tiles_shared_with_another_region(self):
        source = FakeSource(self.store)
        a, b = (46.4, 24.5, 46.8, 24.9), (46.6, 24.5, 47.0, 24.9)
        self.download(source, a, key="a")
        self.download(source, b, key="b")
        self.store.delete_region("a")
        self.assertTrue(all(self.store.get(*t) for t in ot.list_tiles(b, 6, 10)))
        self.assertIsNone(self.store.get(10, *ot.tile_at(24.7, 46.401, 10)))

    def test_clear_cache_keeps_regions(self):
        source = FakeSource(self.store)
        box = (46.4, 24.5, 46.8, 24.9)
        self.download(source, box)
        source.tile(10, 1, 1)
        self.store.clear_browsing_cache()
        self.assertIsNone(self.store.get(10, 1, 1))
        self.assertTrue(all(self.store.get(*t) for t in ot.list_tiles(box, 6, 10)))

    def test_depth_reports_the_deepest_saved_zoom(self):
        self.assertIsNone(self.store.depth(24.7, 46.7))
        self.download(FakeSource(self.store), (46.4, 24.5, 46.8, 24.9), 6, 9)
        self.assertEqual(self.store.depth(24.7, 46.7), 9)

    def test_server_serves_tiles_and_blocks_other_files(self):
        source = FakeSource(self.store)
        server = ot.TileServer(source, ROOT)
        self.addCleanup(server.stop)

        def status(path):
            try:
                with urllib.request.urlopen(server.url + path) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                with e:
                    return e.code

        self.assertEqual(status("/tiles/10/644/438.pbf"), 200)
        self.assertEqual(status("/"), 200)
        self.assertEqual(status("/assets/vendor/maplibre-gl.js"), 200)
        for path in ("/main.py", "/assets/../main.py", "/assets/%2e%2e/main.py", "/offline_tiles/tiles.sqlite",
                     "/tiles/15/0/0.pbf", "/tiles/2/9/9.pbf"):
            with self.subTest(path):
                self.assertEqual(status(path), 404)
        source.offline = True
        self.assertEqual(status("/tiles/10/644/438.pbf"), 200)
        self.assertEqual(status("/tiles/10/600/400.pbf"), 404)


if __name__ == "__main__":
    unittest.main()
