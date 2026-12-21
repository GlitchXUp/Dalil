"""Search and offline routing against the bundled data. No network needed."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from map_engine import OfflineRouter, RoadGraph, RouteError, decode_polyline, metres, turn_icon  # noqa: E402
from saudi_data import CURATED, POI_KINDS, Gazetteer, normalize, parse_coordinates  # noqa: E402

RIYADH, JEDDAH, MAKKAH = (24.7136, 46.6753), (21.5433, 39.1728), (21.4225, 39.8262)
MADINAH, DAMMAM, ABHA, TABUK = (24.4672, 39.6112), (26.4344, 50.1033), (18.2164, 42.5053), (28.3835, 36.5662)


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = Gazetteer(ROOT / "data" / "gazetteer.sqlite")

    @classmethod
    def tearDownClass(cls):
        cls.g.db.close()

    def test_top_result(self):
        for query, expected in {
            "Kingdom Centre": "Kingdom Centre", "kingdom tower": "Kingdom Centre", "برج المملكة": "Kingdom Centre",
            "nabawi": "Al-Masjid an-Nabawi", "المسجد النبوي": "Al-Masjid an-Nabawi", "mecca": "Makkah",
            "مكه": "Makkah", "jeddah": "Jeddah", "الرياض": "Riyadh", "ابها": "Abha", "haram": "Al-Masjid al-Haram",
            "Riyad": "Riyadh", "Jedda": "Jeddah",
        }.items():
            with self.subTest(query):
                self.assertEqual(self.g.search(query)[0].title, expected)

    def test_highways_come_first(self):
        for query, expected in {"King Fahd Road": "King Fahd Road", "طريق الملك فهد": "King Fahd Road", "Route 40": "Route 40",
                                "Makkah-Madinah Highway": "Makkah-Madinah Highway", "طريق الهجرة": "Makkah-Madinah Highway",
                                "haramain": "Al Haramain Highway"}.items():
            with self.subTest(query):
                self.assertEqual(self.g.search(query)[0].title, expected)

    def test_hostile_input_is_harmless(self):
        for query in ('"', "a\" OR *", "'; DROP TABLE places;--", "()", "   ", "NEAR(", "x" * 500):
            with self.subTest(query):
                self.assertIsInstance(self.g.search(query), list)

    def test_coordinates(self):
        self.assertEqual(parse_coordinates("24.7136, 46.6753"), RIYADH)
        self.assertIsNone(parse_coordinates("51.5, -0.12"))
        self.assertEqual(self.g.search("24.7136 46.6753")[0].kind, "pin")

    def test_every_chip_has_places_in_riyadh(self):
        for kind in POI_KINDS:
            with self.subTest(kind):
                self.assertTrue(self.g.pois(kind, 46.3, 24.4, 47.1, 25.1))

    def test_normalize_folds_arabic_variants(self):
        self.assertEqual(normalize("أبها"), normalize("ابها"))
        self.assertEqual(normalize("جدة"), normalize("جده"))


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = RoadGraph(ROOT / "data" / "roads.bin")
        cls.router = OfflineRouter(cls.graph)

    def test_known_trips(self):
        """Distances are checked against typical published road distances, +/- 12%."""
        for a, b, km in ((RIYADH, JEDDAH, 950), (RIYADH, DAMMAM, 410), (JEDDAH, MAKKAH, 80), (MAKKAH, MADINAH, 450),
                         (ABHA, TABUK, 1500)):
            with self.subTest(km=km):
                r = self.router.route(a, b)
                self.assertAlmostEqual(r.distance / 1000, km, delta=km * 0.12)
                self.assertTrue(60 < r.distance / r.duration * 3.6 < 135)

    def test_route_is_continuous_and_steps_add_up(self):
        for a, b in ((RIYADH, (24.9578, 46.6989)), (JEDDAH, MAKKAH), (ABHA, TABUK)):
            r = self.router.route(a, b)
            self.assertLess(max(metres(p, q) for p, q in zip(r.coords, r.coords[1:])), 30_000)
            self.assertAlmostEqual(sum(s.distance for s in r.steps), r.distance, delta=1)
            self.assertAlmostEqual(sum(s.duration for s in r.steps), r.duration, delta=max(2, r.duration * .01))
            self.assertEqual((r.steps[0].icon, r.steps[-1].icon), ("depart", "arrive"))
            starts = [s.start for s in r.steps]
            self.assertEqual(starts, sorted(starts))
            self.assertLess(starts[-1], len(r.coords))

    def test_astar_matches_dijkstra(self):
        """A* must stay optimal: compare with the same search and no heuristic."""
        a, b = self.graph.snap(*RIYADH), self.graph.snap(24.9578, 46.6989)
        _, fast = self.graph.shortest(a, b)
        speed, self.graph.MAX_MS = self.graph.MAX_MS, math.inf
        try:
            _, exact = self.graph.shortest(a, b)
        finally:
            self.graph.MAX_MS = speed
        self.assertAlmostEqual(fast, exact, places=1)

    def test_one_way_streets_are_respected(self):
        for a, b in ((RIYADH, JEDDAH), (MADINAH, TABUK)):
            path, _ = self.graph.shortest(self.graph.snap(*a), self.graph.snap(*b))
            self.assertFalse([arc for arc in path if arc & 1 and self.graph.edge_flags[arc >> 1] & 1])

    def test_far_from_any_road(self):
        with self.assertRaises(RouteError):
            self.router.route((20.0, 37.5), RIYADH)  # Red Sea

    def test_curated_places_are_near_roads(self):
        for _, en, _, lat, lon, *_ in CURATED:
            with self.subTest(en):
                self.assertLess(self.graph.snap(lat, lon)[3], 4000)

    def test_turn_icons(self):
        self.assertEqual([turn_icon(a) for a in (0, -90, 90, -30, 150, 178)],
                         ["straight", "left", "right", "slight-left", "sharp-right", "uturn"])

    def test_polyline(self):
        self.assertEqual(decode_polyline("_p~iF~ps|U_ulLnnqC", 1e5), [(-120.2, 38.5), (-120.95, 40.7)])


if __name__ == "__main__":
    unittest.main()
