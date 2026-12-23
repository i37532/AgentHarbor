import unittest

from batching import batches


class BatchingTests(unittest.TestCase):
    def test_no_data_loss(self):
        for size in (1, 2, 3, 20):
            rows = list(range(8))
            actual = list(batches(iter(rows), size))
            self.assertEqual(actual, [rows[i:i+size] for i in range(0, len(rows), size)])
            self.assertEqual(len({id(batch) for batch in actual}), len(actual))
        self.assertEqual(list(batches([], 1)), [])

    def test_no_read_ahead(self):
        def events():
            yield 1
            yield 2
            raise AssertionError("consumer has not requested next batch")

        self.assertEqual(next(iter(batches(events(), 2))), [1, 2])

    def test_validation(self):
        def blocked():
            raise AssertionError("invalid size must fail before iteration")
            yield

        for size in (-1, 0):
            with self.assertRaises(ValueError):
                list(batches(blocked(), size))


if __name__ == "__main__":
    unittest.main()
