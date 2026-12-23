"""Optional full-path tests. Only a loopback fake HTTP endpoint is used."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from agentharbor.runner import matrix, branch_state
from agentharbor.tasks import discover
from tests.test_actors import CHECKOUT, KEY, completion, endpoint


@unittest.skipUnless(os.environ.get("AGENTHARBOR_TEST_DOCKER") == "1", "Opt in to real Docker")
class DockerTrials(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.opts = dict(models=["stub"], trials=1, workers=1, sandbox="docker",
                         profiles=["enhanced"], provider="openai")

    def test_live_contract_resume_and_cost(self):
        task, = discover(ids=["a01-pagination"])
        replies = [completion(("read_file", {"path": "pagination.py"})),
                   completion(("edit_file", {"path": "pagination.py", "target": "page * size",
                                             "replacement": "max(page - 1, 0) * size"})),
                   completion(text="fixed")]
        with endpoint(replies) as (cfg, calls):
            cfg.update(input_price=1, output_price=2)
            rows = matrix([task], **self.opts, settings=cfg, out=self.out)
            self.assertTrue(rows[0]["passed"], rows[0]["test_log"])
            self.assertAlmostEqual(rows[0]["cost"], (13 + 7 * 2) * 3 / 1e6)
            self.assertEqual(rows, matrix([task], **self.opts, settings=cfg, out=self.out, resume=True))
            self.assertEqual(len(calls), 3)
            self.assertNotIn("test_solution.py", json.dumps(calls))
            for f in self.out.rglob("*"):
                if f.is_file():
                    self.assertNotIn(KEY.encode(), f.read_bytes())

    def test_fork_preserves_citation_without_second_tool_call(self):
        task, = discover(ids=["b01-timeout"])
        line = task.solution["answer.txt"].strip()
        replies = [completion(("search_text", {"pattern": "REQ-C4081"})),
                   completion(text="wrong"), completion(text=line)]
        with endpoint(replies) as (cfg, calls):
            row, = matrix([task], **self.opts, settings=cfg, out=self.out / "parent")
            self.assertFalse(row["passed"])
            child, = matrix([task], **self.opts, settings=cfg, out=self.out / "child",
                            branch=branch_state(task, row, 2))
            self.assertIn(line, calls[-1][-1]["messages"][1]["content"])
            self.assertTrue(child["passed"], child)
            self.assertEqual(child["l2"]["tools"], 0)
            self.assertEqual(child["l2"]["supported"], 1)

    @unittest.skipUnless(CHECKOUT, "Opt in to trusted GLM-Harness checkout")
    def test_glm_verified_in_docker(self):
        task, = discover(ids=["a02-retry"])
        replies = [completion(("read_file", {"path": "executor.py"})),
                   completion(("edit_file", {"path": "executor.py", "target": "if attempt >= retries",
                                             "replacement": "if not idempotent or attempt >= retries"})),
                   completion(text="fixed")]
        with endpoint(replies) as (cfg, _):
            cfg["harness_path"] = CHECKOUT
            row, = matrix([task], **{**self.opts, "provider": "glm-harness"}, settings=cfg, out=self.out)
            self.assertTrue(row["passed"], row)
            self.assertIn("executor.py", row["trace"][3]["snapshot"])
