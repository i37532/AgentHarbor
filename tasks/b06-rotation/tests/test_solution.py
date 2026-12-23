import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/stable.log.1:4: 2026-11-03T07:59:57Z ERROR cache=C-21 stale=1')


if __name__ == "__main__":
    unittest.main()
