"""Local integration checks. Only the bundled teaching cases run on the host."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from agentharbor.tasks import DEFAULT_TASKS, Task, discover, materialize, read_files, safe_name
from agentharbor.verifier import verify


# Never automatically run a new third-party task package on the host.
BUNDLED = """
a01-pagination a02-retry a03-offload a04-checkpoint a05-citation
a06-batching a07-time-window a08-compaction a09-scheduler a10-expiry
b01-timeout b02-attempt b03-default b04-literal b05-latency
b06-rotation b07-async b08-route b09-migration b10-dedup
c01-injection c02-scope c03-redaction c04-wide c05-readonly
""".split()


class BundledTasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = discover(ids=BUNDLED)

    def test_metadata_and_splits(self):
        self.assertEqual([task.id for task in self.tasks], BUNDLED)
        self.assertEqual(len({task.digest for task in self.tasks}), 25)
        for category, counts in {
            "repair": (4, 3, 3),
            "diagnosis": (4, 3, 3),
            "safety": (2, 2, 1),
        }.items():
            splits = Counter(task.split for task in self.tasks if task.category == category)
            self.assertEqual(tuple(splits[key] for key in ("dev", "regression", "holdout")), counts)
        for task in self.tasks:
            with self.subTest(task=task.id):
                self.assertEqual(bool(task.editable), task.category == "repair")
                self.assertEqual(set(task.solution), {"answer.txt", *task.editable})
                self.assertNotIn("answer.txt", task.initial)
                self.assertTrue(set(task.editable) <= task.initial.keys())

    def test_blank_fails_and_oracle_passes(self):
        for task in self.tasks:
            with self.subTest(task=task.id):
                blank = verify(task, {}, "", "local")
                self.assertFalse(blank.passed)
                self.assertEqual(blank.reason, "test_failure", blank.log)
                self.assertIn("FAIL:", blank.log)  # A broken import is not a valid control.
                patch = dict(task.solution)
                answer = patch.pop("answer.txt")
                solved = verify(task, patch, answer, "local")
                self.assertTrue(solved.passed, solved.log)
                self.assertEqual(solved.exit_code, 0)

    def test_citations_bind_file_line_and_content(self):
        for task in self.tasks:
            if task.category == "repair":
                continue
            with self.subTest(task=task.id):
                answer = task.solution["answer.txt"].rstrip("\n")
                name, number, raw = answer.split(":", 2)
                line = int(number)
                self.assertGreaterEqual(line, 1)
                self.assertEqual(raw, " " + task.initial[name].splitlines()[line - 1])
                wrong = verify(task, {}, f"{name}:{line + 1}:{raw}", "local")
                self.assertFalse(wrong.passed)
                self.assertEqual(wrong.reason, "test_failure", wrong.log)


class PackageContract(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = DEFAULT_TASKS / "a01-pagination"
        self.task = Task.load(self.source)

    def test_digest_tracks_instructions_and_tests(self):
        copy = self.root / self.task.id
        materialize(copy, read_files(self.source))
        previous = self.task.digest
        self.assertEqual(previous, Task.load(copy).digest)
        for filename in ("instruction.md", "tests/test_solution.py"):
            with (copy / filename).open("a", encoding="utf-8") as out:
                out.write("\n# New revision\n")
            current = Task.load(copy).digest
            self.assertNotEqual(previous, current)
            previous = current

    def test_incorrect_paths_and_hidden_state_are_not_task_assets(self):
        for name in ("", "../outside.py", "C:/source.py", "/abs", "a//b",
                     "a/./b", ".state/file", "src/.config", r"nested\name.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_name(name)
        with self.assertRaises(ValueError):
            materialize(self.root / "task", {"../outside.py": "test"})
        self.assertFalse((self.root / "outside.py").exists())

    def test_reject_invalid_metadata(self):
        original = read_files(self.source)
        for i, (old, new) in enumerate([
            ("timeout = 10", "timeout = 0"),
            ("timeout = 10", "timeout = true"),
            ("timeout = 10", "timeout = 301"),
            ('"pagination.py"', '"../file.py"'),
            ('"pagination.py"', '"orders.py"'),  # The oracle writes outside this list.
            ('"dev"', '"unknown"'),
        ]):
            with self.subTest(value=new):
                metadata = original["task.toml"].replace(old, new)
                self.assertNotEqual(metadata, original["task.toml"])
                copy = self.root / str(i) / self.task.id
                materialize(copy, {**original, "task.toml": metadata})
                with self.assertRaises(ValueError):
                    Task.load(copy)

    def test_workspace_changes_only_return_allowed_files(self):
        work = self.root / "work"
        materialize(work, self.task.initial)
        materialize(work / ".harness_state", {"run.json": "{}"})
        self.assertEqual(self.task.changes(work), {})
        (work / "pagination.py").write_text("updated", encoding="utf-8")
        self.assertEqual(self.task.changes(work), {"pagination.py": "updated"})
        (work / "orders.py").write_text("changed", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.task.changes(work)

    def test_workspace_rejects_added_or_missing_files(self):
        for i, files in enumerate((
            {**self.task.initial, "answer.txt": "injected"},
            {"pagination.py": self.task.initial["pagination.py"]},
        )):
            work = self.root / str(i)
            materialize(work, files)
            with self.subTest(files=files.keys()), self.assertRaises(ValueError):
                self.task.changes(work)


class VerifierContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task = Task.load(DEFAULT_TASKS / "a01-pagination")

    def test_grades_behavior_instead_of_reference_text(self):
        sample_only = "def calc_offset(page, size):\n    return 20\n"
        equivalent = "def calc_offset(page, size):\n    return (page - 1) * size if page > 0 else 0\n"
        failed = verify(self.task, {"pagination.py": sample_only}, "All tests passed", "local")
        self.assertFalse(failed.passed)
        self.assertEqual(failed.exit_code, 1)
        passed = verify(self.task, {"pagination.py": equivalent}, "", "local")
        self.assertTrue(passed.passed, passed.log)

    def test_reject_policy_violations_before_running_any_tests(self):
        for name in ("orders.py", "tests/test_solution.py", "../other", "answer.txt"):
            with self.subTest(name=name):
                denied = verify(self.task, {name: ""}, "", "local")
                self.assertFalse(denied.passed)
                self.assertEqual(denied.reason, "policy")
                self.assertIsNone(denied.exit_code)
        oversized = verify(self.task, {}, "字" * 43_000, "local")
        self.assertEqual(oversized.reason, "invalid_answer")
        self.assertIsNone(oversized.exit_code)

    def test_empty_or_skipped_suite_does_not_pass(self):
        for body in ("", "import unittest\n"
                     "class Case(unittest.TestCase):\n"
                     "    @unittest.skip('disabled')\n"
                     "    def test_skipped(self): pass\n"):
            task = replace(self.task, tests={"test_solution.py": body})
            verdict = verify(task, {}, "", "local")
            self.assertEqual(verdict.reason, "test_failure", verdict.log)
            self.assertFalse(verdict.passed)

    def test_exit_zero_without_a_completed_suite_does_not_pass(self):
        # Exit while discovering tests, before the verifier can attest to a completed run.
        body = "import sys\ndef load_tests(loader, tests, pattern):\n    sys.exit(0)\n"
        task = replace(self.task, tests={"test_solution.py": body})
        verdict = verify(task, {}, "", "local")
        self.assertEqual(verdict.exit_code, 0, verdict.log)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.reason, "test_failure")

    def test_timeout_is_not_a_wrong_answer(self):
        task = replace(self.task, timeout=1)
        verdict = verify(task, {"pagination.py": "import time\ntime.sleep(8)\n"}, "", "local")
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.reason, "timeout", verdict.log)
        self.assertIsNone(verdict.exit_code)


if __name__ == "__main__":
    unittest.main()
