import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saudi_data import SavedPlaces  # noqa: E402


class SavedPlacesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "saved.json"
        self.saved = SavedPlaces(self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_find_by_any_word(self):
        self.saved.add("My home", 24.70, 46.75, "Ar Rabwah, Riyadh")
        self.saved.add("Office", 24.71, 46.67)
        self.assertEqual([p.title for p in self.saved.match("home")], ["My home"])
        self.assertEqual([p.title for p in self.saved.match("my ho")], ["My home"])
        self.assertEqual([p.title for p in self.saved.match("off")], ["Office"])
        self.assertEqual(self.saved.match("mall"), [])
        self.assertEqual(self.saved.match("home")[0].subtitle, "Saved place · Ar Rabwah, Riyadh")

    def test_arabic_name(self):
        self.saved.add("بيتي", 24.70, 46.75)
        self.assertEqual([p.title for p in self.saved.match("بيت")], ["بيتي"])

    def test_kept_between_runs(self):
        self.saved.add("My home", 24.70, 46.75)
        again = SavedPlaces(self.path)
        self.assertEqual([p.title for p in again.places()], ["My home"])
        self.assertAlmostEqual(again.places()[0].lat, 24.70)

    def test_same_name_replaces(self):
        self.saved.add("Home", 24.70, 46.75)
        self.saved.add("home", 21.50, 39.17)
        self.assertEqual(len(self.saved.items), 1)
        self.assertAlmostEqual(self.saved.places()[0].lat, 21.50)

    def test_rename_and_remove(self):
        self.saved.add("Home", 24.70, 46.75)
        self.saved.rename("Home", "My home")
        self.assertEqual([p.title for p in self.saved.places()], ["My home"])
        self.saved.remove("My home")
        self.assertEqual(SavedPlaces(self.path).places(), [])

    def test_broken_file_starts_empty(self):
        self.path.write_text("{not json", "utf-8")
        self.assertEqual(SavedPlaces(self.path).items, [])


if __name__ == "__main__":
    unittest.main()
