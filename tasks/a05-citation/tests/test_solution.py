import unittest

from citation import supported
from report import check_all


class CitationTests(unittest.TestCase):
    def setUp(self):
        self.files = {"a": "ok\r\nretry\r\n timeout \r\n", "b": "retry\n\ndone", "c": ""}

    def test_exact(self):
        self.assertTrue(check_all(self.files, [("a", 3, " timeout "), ("b", 2, ""), ("a", 1, "ok")]))

    def test_misattribution(self):
        for claim in [("a", 1, "retry"), ("b", 3, "ok"), ("a", 2, "ret"), ("a", 3, "timeout")]:
            self.assertIs(supported(self.files, *claim), False)

    def test_range(self):
        for claim in [("a", -1, "retry"), ("a", 0, " timeout "), ("a", 4, ""), ("z", 1, ""), ("c", 1, "")]:
            self.assertIs(supported(self.files, *claim), False)


if __name__ == "__main__":
    unittest.main()
