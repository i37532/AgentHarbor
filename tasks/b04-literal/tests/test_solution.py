import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'logs/releases.log:57: 2026-11-03T08:00:57Z INFO deployer tag=reader.v2[qa] state=ready')


if __name__ == "__main__":
    unittest.main()
