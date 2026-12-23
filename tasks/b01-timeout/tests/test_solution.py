import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/app.log:310: 2026-11-03T08:05:10Z ERROR gateway req=REQ-C4081 status=504 timeout_ms=1500')


if __name__ == "__main__":
    unittest.main()
