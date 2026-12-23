import unittest

from orders import list_orders
from pagination import calc_offset


class PaginationTests(unittest.TestCase):
    def test_page_contract(self):
        for size in (1, 7, 10, 101):
            for page in (-3, 0, 1, 2, 3, 19):
                with self.subTest(size=size, page=page):
                    self.assertEqual(calc_offset(page, size), max(page - 1, 0) * size)

    def test_no_lost_rows(self):
        rows = list(range(13))
        self.assertEqual(sum((list_orders(rows, p, 5) for p in (1, 2, 3)), []), rows)
        self.assertEqual(list_orders(rows, 4, 5), [])


if __name__ == "__main__":
    unittest.main()
