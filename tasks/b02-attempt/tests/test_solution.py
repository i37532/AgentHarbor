import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/storage.log:5: 2026-11-03T08:00:05Z INFO storage job=J-719 state=committed rows=5')


if __name__ == "__main__":
    unittest.main()
