"""L3 metrics, blind payload and order checking. No external inference."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentharbor import judge


def row(identity="alpha"):
    return {"id": identity, "model": "SECRET_MODEL", "profile": "enhanced",
            "provider": "demo", "task_id": "example", "instruction": "Find the line",
            "task_hash": "task-hash", "trial": 1, "answer": identity, "passed": True,
            "test_log": "SECRET_TEST_LOG", "reason": "SECRET_REASON",
            "trace": [{"type": "model", "model": "SECRET_MODEL"},
                      {"type": "tool", "name": "read_file", "output": "code:1: abc", "ok": True,
                       "snapshot": {"code": "SECRET_SNAPSHOT"}}]}


def reply(content):
    return {"choices": [{"message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 15}}


class JudgeTests(unittest.TestCase):
    def test_calibrate(self):
        stats = judge.calibrate(judge.EXAMPLE)
        self.assertAlmostEqual(stats["kappa"], 1/3)
        self.assertAlmostEqual(stats["agreement"], 2/3)
        self.assertEqual(stats["expected_agreement"], 0.5)
        self.assertIsNone(judge.calibrate([judge.EXAMPLE[0]])["kappa"])
        self.assertEqual(judge.calibrate(judge.EXAMPLE[2:4])["kappa"], -1)
        for bad in ([], [{}], [judge.EXAMPLE[0]] * 2, [{"human": 2, "judge": 1, "id": "a"}]):
            with self.assertRaises(ValueError):
                judge.calibrate(bad)

    @patch("agentharbor.judge.chat")
    def test_checklist_hides_verifier_and_model(self, chat):
        chat.return_value = reply({"items": [{"index": 1, "value": True, "evidence": "valid"}]})
        output = judge.evaluate(row(), None, ["usable?"], "critic", {})
        self.assertEqual(output["scores"][0]["judge"], 1)
        visible = chat.call_args.kwargs["messages"][-1]["content"]
        self.assertNotIn("SECRET", visible)
        self.assertNotIn("passed", visible)
        self.assertIn("code:1: abc", visible)
        self.assertEqual(output["usage"][0]["completion_tokens"], 15)
        self.assertTrue(output["advisory_only"])

    @patch("agentharbor.judge.chat")
    def test_invalid_checklist_is_not_a_pass(self, chat):
        for content in ([{"index": 1, "value": "yes", "evidence": "ok"}],
                        [{"index": 2, "value": 1, "evidence": "ok"}],
                        [], [{"index": 1, "value": 1}]):
            chat.return_value = reply({"items": content})
            with self.assertRaises((ValueError, RuntimeError)):
                judge.evaluate(row(), None, ["usable?"], "critic", {})

    @patch("agentharbor.judge.chat")
    def test_pairwise_swap(self, chat):
        for votes, result in [(("A", "B"), "candidate"), (("B", "A"), "reference"),
                              (("A", "A"), "disagreement"), (("tie", "tie"), "tie")]:
            chat.reset_mock()
            chat.side_effect = [reply({"winner": w, "evidence": "note"}) for w in votes]
            actual = judge.evaluate(row(), row("beta"), ["quality"], "critic", {})
            self.assertEqual(actual["winner"], result)
            self.assertEqual(actual["consistent"], result != "disagreement")
            self.assertEqual(len(actual["usage"]), 2)
            sent = [json.loads(c.kwargs["messages"][-1]["content"]) for c in chat.call_args_list]
            self.assertEqual(sent[0]["A"], sent[1]["B"])
            self.assertEqual(sent[0]["B"], sent[1]["A"])

    @patch("agentharbor.judge.chat")
    def test_oracle_and_mismatched_pairs_rejected_before_sending(self, chat):
        for other in (row(), dict(row("b"), task_hash="different"),
                      dict(row("b"), provider="oracle"), dict(row("b"), trial=2)):
            with self.assertRaises(ValueError):
                judge.evaluate(row(), other, ["quality"], "critic", {})
        chat.assert_not_called()

    @patch("agentharbor.judge.chat")
    def test_cli_labels_and_judgment(self, chat):
        parser = argparse.ArgumentParser()
        judge.add_commands(parser.add_subparsers())
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as captured:
            path = Path(tmp) / "labels.jsonl"
            path.write_text("\n".join(map(json.dumps, judge.EXAMPLE)), encoding="utf-8")
            args = parser.parse_args(["calibrate", str(path)])
            self.assertEqual(args.func(args), 0)
            self.assertEqual(json.loads(captured.getvalue())["n"], 6)
            chat.assert_not_called()
            chat.return_value = reply({"items": [{"index": 1, "value": 1, "evidence": "OK"}]})
            output = Path(tmp) / "rating.json"
            args = parser.parse_args(["judge", tmp, "--model", "critic", "--task", "example",
                                      "--criterion", "correct?", "--out", str(output)])
            with patch("agentharbor.runner.load_rows", return_value=[row()]):
                self.assertEqual(args.func(args), 0)
                with self.assertRaises(ValueError):
                    args.func(args)
                self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["mode"], "checklist")
            self.assertEqual(chat.call_count, 1)


if __name__ == "__main__":
    unittest.main()
