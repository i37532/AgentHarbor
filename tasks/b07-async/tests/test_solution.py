import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'src/stream.py:5: async def refresh_catalog(rows, *, limit=50):')


if __name__ == "__main__":
    unittest.main()
