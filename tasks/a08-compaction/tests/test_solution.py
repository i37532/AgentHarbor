import copy
import unittest

from compaction import compact
from conversation import payload


class CompactionTests(unittest.TestCase):
    def test_suffix(self):
        turns = [["query"], ["assistant", "tool1", "tool2"], ["summary", "check"]]
        original = copy.deepcopy(turns)
        for budget, offset in [(0, 3), (1, 3), (2, 2), (3, 2), (4, 2), (5, 1), (6, 0), (30, 0)]:
            self.assertEqual(compact(turns, budget), original[offset:])
            self.assertEqual(turns, original)

    def test_payload(self):
        self.assertEqual(compact([], 5), [])
        turns = [[{"role": "assistant"}], [{"role": "assistant"}, {"role": "tool"}]]
        self.assertEqual(payload(turns, 2), turns[-1])
        self.assertEqual(payload(turns, 1), [])


if __name__ == "__main__":
    unittest.main()
