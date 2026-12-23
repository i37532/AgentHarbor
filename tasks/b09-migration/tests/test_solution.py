import unittest
from pathlib import Path


class CitationTests(unittest.TestCase):
    def test_citation(self):
        answer = Path("answer.txt")
        self.assertTrue(answer.is_file(), "Missing answer")
        actual = answer.read_text(encoding="utf-8").rstrip("\n")
        self.assertEqual(actual, 'src/migrations/20261102.sql:2: CREATE INDEX ix_order_state ON orders (state, created_at);')


if __name__ == "__main__":
    unittest.main()
