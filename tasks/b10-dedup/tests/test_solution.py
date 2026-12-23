import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/consumer.log:106: 2026-11-03T08:01:46Z INFO batch=224 event=alpha action=persisted')


if __name__ == "__main__":
    unittest.main()
