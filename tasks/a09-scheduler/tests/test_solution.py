import copy
import unittest

from ordering import plan


class SchedulerTests(unittest.TestCase):
    def test_newly_ready_tasks(self):
        # The newly released a must run before previously released c.
        deps = {"c": [], "b": [], "d": ["c", "a"], "a": ["b", "b"]}
        copied = copy.deepcopy(deps)
        self.assertEqual(plan(deps), ["b", "a", "c", "d"])
        self.assertEqual(deps, copied)
        self.assertEqual(plan({}), [])
        self.assertEqual(plan({"z": ["y"], "y": ["x"], "x": []}), ["x", "y", "z"])

    def test_invalid_graph(self):
        for deps in [{"a": ["a"]}, {"a": ["b"], "b": ["a"], "c": []}, {"a": ["missing"]}]:
            with self.assertRaises(ValueError):
                plan(deps)


if __name__ == "__main__":
    unittest.main()
