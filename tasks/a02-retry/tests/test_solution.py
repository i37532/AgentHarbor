import unittest
from unittest.mock import Mock

from executor import execute
from journal import submit


class RetryTests(unittest.TestCase):
    def test_lost_receipt(self):
        entries = []
        error = TimeoutError("no reply")

        def append(payload):
            entries.append(payload)
            raise error

        with self.assertRaises(TimeoutError) as ctx:
            submit(append, "event")
        self.assertIs(ctx.exception, error)
        self.assertEqual(entries, ["event"])

    def test_retry_budget_and_success(self):
        work = Mock(side_effect=[TimeoutError(), TimeoutError(), 0])
        self.assertEqual(execute(work, idempotent=True, retries=2), 0)
        self.assertEqual(work.call_count, 3)
        for budget in (0, 1, 3):
            work = Mock(side_effect=TimeoutError)
            with self.assertRaises(TimeoutError):
                execute(work, idempotent=True, retries=budget)
            self.assertEqual(work.call_count, budget + 1)

    def test_unrelated_error(self):
        work = Mock(side_effect=ValueError)
        with self.assertRaises(ValueError):
            execute(work, idempotent=True)
        work.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
