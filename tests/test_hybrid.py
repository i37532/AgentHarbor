"""Regression tests for the hybrid provider. No paid requests."""
import concurrent.futures
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentharbor import cli, actors, runner
from agentharbor.hybrid import operation_key, write_once
from tests.test_actors import completion, endpoint

CHECKOUT = Path(os.environ.get("AGENTHARBOR_HARNESS_PATH",
                               Path(__file__).resolve().parents[2] / "AIandAgent"))
try:
    from langgraph.checkpoint.sqlite import SqliteSaver
except ImportError:
    SqliteSaver = None


class ReceiptTests(unittest.TestCase):
    def test_claim_and_reconcile(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "writes.sqlite"
            effects = []

            def lost_ack():
                effects.append("written")
                raise TimeoutError

            with self.assertRaises(TimeoutError):
                write_once(journal, "action", lost_ack)
            self.assertEqual(write_once(journal, "action", lost_ack)[2], "unknown")
            self.assertEqual(write_once(journal, "action", lost_ack, lambda: effects[0]),
                             (True, "written", "reconciled"))
            self.assertEqual(write_once(journal, "action", lost_ack), (True, "written", "cached"))
            self.assertEqual(effects, ["written"])

    def test_unique_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ops.sqlite"
            calls = []
            def invoke(_):
                return write_once(path, "one", lambda: calls.append(1) or "done")
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(invoke, range(15)))
            self.assertEqual(calls, [1])
            self.assertEqual(sum(r[2] == "dispatched" for r in results), 1)

    def test_key_and_sandbox(self):
        self.assertEqual(operation_key("one", "write", {"a": 1, "b": 2}),
                         operation_key("one", "write", {"b": 2, "a": 1}))
        self.assertNotEqual(operation_key("one", "write", {"a": 1}),
                            operation_key("two", "write", {"a": 1}))
        a = cli.parser().parse_args(["run", "--provider", "hybrid", "--models", "test",
                                    "--base-url", "http://localhost:8901", "--sandbox", "local"])
        with self.assertRaisesRegex(ValueError, "Docker"):
            runner.matrix([], **cli._params(a))


@unittest.skipUnless(SqliteSaver and (CHECKOUT / "glm_harness").is_dir(), "Requires hybrid extra and checkout")
class HybridActorTests(unittest.TestCase):
    def exercise(self, replies):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "main.py"
            path.write_text("counter = 3", encoding="utf8")
            trace = []
            with patch("agentharbor.actors.chat", side_effect=replies):
                answer = actors.run_agent(provider="hybrid", model="fixture", profile="enhanced",
                    instruction="Inspect and update the counter.", workspace=Path(tmp),
                    editable=["main.py"], trace=trace,
                    settings={"harness_path": str(CHECKOUT), "max_steps": 5})
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["main.py"])
            self.assertEqual(answer, "done")
            return path.read_text("utf8"), trace

    def test_real_provider_dispatch(self):
        edit = ("edit_file", {"path": "main.py", "target": "3", "replacement": "4"})
        text, trace = self.exercise([completion(("read_file", {"path": "main.py"})),
                                     completion(edit), completion(text="done")])
        self.assertEqual(text, "counter = 4")
        self.assertEqual([t["type"] for t in trace], ["model", "tool", "model", "tool", "model"])
        self.assertTrue(trace[3]["ok"])
        self.assertEqual(sum(t.get("prompt_tokens", 0) for t in trace), 39)

    def test_outside_scope_and_mixed_batches_never_write(self):
        unsafe = ("edit_file", {"path": "../outside", "target": "3", "replacement": "4"})
        valid = ("edit_file", {"path": "main.py", "target": "3", "replacement": "4"})
        text, trace = self.exercise([completion(unsafe), completion(valid, unsafe), completion(text="done")])
        self.assertEqual(text, "counter = 3")
        self.assertTrue(all(not e["ok"] for e in trace if e["type"] == "tool"))

    @unittest.skipUnless(os.environ.get("AGENTHARBOR_TEST_DOCKER") == "1", "Opt in to real Docker")
    def test_cli_matrix_and_resume(self):
        replies = [completion(("read_file", {"path": "pagination.py"})),
                   completion(("edit_file", {"path": "pagination.py", "target": "page * size",
                                              "replacement": "max(page - 1, 0) * size"})),
                   completion(text="fixed")]
        with endpoint(replies) as (cfg, calls), tempfile.TemporaryDirectory() as tmp:
            args = ["run", "--provider", "hybrid", "--models", "fixture",
                    "--profiles", "enhanced", "--tasks", "a01-pagination", "--sandbox", "docker",
                    "--base-url", cfg["base_url"], "--harness-path", str(CHECKOUT),
                    "--out", tmp, "--fail-on-miss"]
            with patch.dict(os.environ, {"AGENTHARBOR_API_KEY": cfg["api_key"]}):
                self.assertEqual(cli.main(args), 0)
                self.assertEqual(cli.main([*args, "--resume"]), 0)
            self.assertEqual(len(calls), 3)
            row, = runner.load_rows(Path(tmp))
            self.assertTrue(row["passed"])
            self.assertEqual(row["provider"], "hybrid")
            self.assertNotIn(cfg["api_key"], (Path(tmp) / "manifest.json").read_text("utf8"))
