import unittest

from collector import count
from window import active


class WindowTests(unittest.TestCase):
    def test_timezones(self):
        start = "2026-10-10T00:00:00Z"
        end = "2026-10-10T00:10:00+00:00"
        self.assertTrue(active(start, end, "2026-10-10T08:00:00+08:00"))
        self.assertTrue(active(start, end, "2026-10-09T17:09:59.999-07:00"))
        self.assertFalse(active(start, end, "2026-10-10T00:10:00Z"))
        self.assertFalse(active(start, end, "2026-10-09T23:59:59Z"))

    def test_half_open_and_duplicates(self):
        start, end = "2026-10-10T12:00:00Z", "2026-10-10T13:00:00Z"
        self.assertFalse(active(start, end, end))
        self.assertFalse(active(start, start, start))
        self.assertEqual(count(start, end, iter([start, start, end])), 2)


if __name__ == "__main__":
    unittest.main()
