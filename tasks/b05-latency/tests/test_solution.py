import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/api.log:350: 2026-11-03T08:05:50Z INFO web route=/api/list status=200 latency_ms=235')


if __name__ == "__main__":
    unittest.main()
