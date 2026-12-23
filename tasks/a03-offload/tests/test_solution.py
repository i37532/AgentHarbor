import unittest

from search import search_text
from visibility import searchable


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.active = ".state/offload/run8/load.txt"
        self.other = ".state/offload/run80/load.txt"
        self.files = {
            self.active: "ok\nE11 result\nE11 more",
            self.other: "E11 different",
            ".state/meta.json": "E11 info",
            "src/a.log": "E11 source",
        }

    def test_visibility(self):
        self.assertTrue(searchable(self.active, explicit=True, session="run8"))
        self.assertFalse(searchable(self.other, explicit=True, session="run8"))
        self.assertFalse(searchable(self.active, explicit=False, session="run8"))
        self.assertTrue(searchable("src/a.log"))

    def test_explicit_cache(self):
        rows = search_text(self.files, "E11", path=self.active, session="run8")
        self.assertEqual(rows, [(self.active, 2, "E11 result"), (self.active, 3, "E11 more")])

    def test_no_other_state(self):
        for name, session in [(self.other, "run8"), (self.active, None), (".state/meta.json", "run8")]:
            self.assertEqual(search_text(self.files, "E11", path=name, session=session), [])
        self.assertEqual(search_text(self.files, "E11", session="run8"), [("src/a.log", 1, "E11 source")])


if __name__ == "__main__":
    unittest.main()
