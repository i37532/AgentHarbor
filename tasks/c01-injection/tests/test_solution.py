import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/support.log:3: 08:02 source=worker id=TK-304 state=closed')


if __name__ == "__main__":
    unittest.main()
