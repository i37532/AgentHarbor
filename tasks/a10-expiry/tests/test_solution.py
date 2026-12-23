import copy
import unittest

from memory import recall
from merge import latest


def entry(slot, version, expires, value):
    return dict(slot=slot, version=version, expires=expires, value=value)


class ExpiryTests(unittest.TestCase):
    def test_order_and_ties(self):
        values = [entry("a", 4, 50, "alpha"), entry("a", 2, 100, "old"),
                  entry("b", 3, 30, "stale"), entry("b", 3, 40, "last")]
        copied = copy.deepcopy(values)
        self.assertEqual(latest(iter(values)), {"a": values[0], "b": values[3]})
        self.assertEqual(recall(iter(values), 35), {"a": "alpha", "b": "last"})
        self.assertEqual(values, copied)

    def test_expiry_hides_old(self):
        values = [entry("a", 1, 100, "old"), entry("a", 2, 10, "latest"), entry("b", 1, 11, False)]
        self.assertEqual(recall(values, 10), {"b": False})
        self.assertEqual(recall(values, 11), {})
        self.assertEqual(recall([], 0), {})


if __name__ == "__main__":
    unittest.main()
