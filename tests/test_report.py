import json
import re
import tempfile
import unittest
from pathlib import Path

from agentharbor.report import summarize, write_report


def row(task, trial=1, passed=True, profile="minimal", **extra):
    return {
        "task_id": task, "title": "定位超时", "category": "diagnosis", "split": "dev",
        "provider": "demo", "model": "offline", "profile": profile, "trial": trial,
        "expected_trials": 1, "passed": passed, "reason": "pass" if passed else "test_failure",
        "steps": 2, "prompt_tokens": 7, "completion_tokens": 3,
        "duration_s": .08, "cost": None, "l1": passed,
        "l2": dict(tools=2, invalid=0, repeat=1, blocked=0, claims=1, supported=1, violations=0),
        "answer": "", "diff": "", "test_log": "", "trace": [],
        **extra,
    }


class ReportTests(unittest.TestCase):
    def test_complete_fixed_k_groups(self):
        rows = [row(task, trial, trial <= count, expected_trials=3, cost=.1)
                for task, count in [("a", 3), ("b", 1), ("c", 0)] for trial in (1, 2, 3)]
        metrics = summarize(rows)["groups"][0]
        self.assertEqual(metrics["k"], 3)
        self.assertAlmostEqual(metrics["pass_at_1"], 4 / 9)
        self.assertAlmostEqual(metrics["pass_at_k"], 2 / 3)
        self.assertAlmostEqual(metrics["pass_power_k"], 1 / 3)
        self.assertEqual(metrics["failures"], {"test_failure": 5})
        self.assertAlmostEqual(metrics["total_cost"], .9)
        self.assertEqual(metrics["evidence_rate"], 1.0)
        self.assertEqual(metrics["l2"]["repeat"], 9)
        self.assertEqual(metrics["completion_tokens"], 27)

    def test_uneven_and_missing_trials_are_visible(self):
        rows = [row("a", 1, True, expected_trials=2), row("a", 2, True, expected_trials=2),
                row("b", passed=False), row("c", 2, False, expected_trials=2)]
        result = summarize(rows)["groups"][0]
        self.assertAlmostEqual(result["pass_at_1"], 1 / 3)  # Task macro, not trial micro.
        self.assertEqual(result["incomplete_tasks"], ["c"])
        self.assertIsNone(result["pass_at_k"])
        self.assertIsNone(result["pass_power_k"])
        self.assertEqual([k["k"] for k in result["by_k"]], [1, 2])
        self.assertEqual(result["by_k"][0]["pass_at_k"], 0)
        self.assertEqual(result["by_k"][1]["pass_power_k"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            write_report(rows, Path(tmp))
            self.assertIn("未完整采集", (Path(tmp) / "report.md").read_text(encoding="utf-8"))

    def test_comparison_pairs_only_aligned_trials(self):
        rows = [row("win", passed=False), row("win", profile="enhanced", prompt_tokens=4),
                row("tie"), row("tie", profile="enhanced"),
                row("missing"), row("unmatched_k"), row("unmatched_k", profile="enhanced", expected_trials=2),
                row("win", model="unpaired", profile="enhanced")]
        result = summarize(rows)
        self.assertEqual(len(result["groups"]), 3)
        self.assertEqual(len(result["comparisons"]), 1)
        pair = result["comparisons"][0]
        self.assertEqual((pair["wins"], pair["losses"], pair["ties"]), (1, 0, 1))
        self.assertEqual(pair["delta_pass_at_1"], .5)
        self.assertEqual(pair["excluded"], ["missing", "unmatched_k"])
        self.assertEqual(pair["pairs"][1]["delta_tokens"], -3)

    def test_percentiles_and_unknown_cost(self):
        rows = [row(str(n), duration_s=n, cost=0) for n in range(1, 21)]
        grouped = summarize(rows)["groups"][0]
        self.assertEqual(grouped["p95_s"], 19)
        self.assertEqual(grouped["duration_s"]["p50"], 10)
        self.assertEqual(grouped["total_cost"], 0)
        rows[-1]["cost"] = None
        grouped = summarize(rows)["groups"][0]
        self.assertIsNone(grouped["cost"])
        self.assertIsNone(grouped["total_cost"])

    def test_reject_repeated_trial_and_invalid_metric(self):
        with self.assertRaisesRegex(ValueError, "Duplicate trial"):
            summarize([row("a"), row("a")])
        for bad in [float("inf"), float("nan"), -1]:
            with self.assertRaisesRegex(ValueError, "Invalid cost"):
                summarize([row("a", cost=bad)])

    def test_missing_usage_does_not_become_zero(self):
        records = [row("a", passed=False, usage_known=False, cost=0, actor_s=.02,
                       id="ee217d46", reason="actor_error", detail="模型返回错误"),
                   row("a", profile="enhanced")]
        with tempfile.TemporaryDirectory() as temp:
            result = write_report(records, Path(temp))
            minimal = next(g for g in result["groups"] if g["profile"] == "minimal")
            self.assertFalse(minimal["usage_known"])
            self.assertIsNone(minimal["prompt_tokens"])
            self.assertIsNone(minimal["total_cost"])
            self.assertEqual(minimal["actor_s"]["p95"], .02)
            self.assertIsNone(result["comparisons"][0]["pairs"][0]["delta_tokens"])
            html = (Path(temp) / "report.html").read_text(encoding="utf-8")
            self.assertIn("ee217d46", html)
            self.assertIn("模型返回错误", html)

    def test_exports_safe_html_and_json(self):
        value = '</script><img src=x onerror="boom()"><script>|[a](b)&'
        rows = [row("a", model=value, answer=value, api_key="PRIVATE_FIELD",
                    trace=[{"type": "tool", "output": value, "raw": "PRIVATE_FIELD"}])]
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "new"
            metrics = write_report(rows, out)
            self.assertEqual(json.loads((out / "summary.json").read_text(encoding="utf-8")), metrics)
            page = (out / "report.html").read_text(encoding="utf-8")
            self.assertNotIn("<img", page)
            self.assertNotIn("PRIVATE_FIELD", page)
            self.assertNotIn(".innerHTML", page)
            self.assertNotIn("<img", (out / "report.md").read_text(encoding="utf-8"))
            payload = re.search(r'<script id="payload" type="application/json">(.*?)</script>', page, re.S)
            self.assertEqual(json.loads(payload.group(1))["rows"][0]["answer"], value)
            self.assertIn("离线脚本", page)

    def test_empty_export(self):
        with tempfile.TemporaryDirectory() as temp:
            result = write_report([], Path(temp))
            self.assertEqual(result["tasks"], 0)
            self.assertEqual(result["groups"], [])
            self.assertTrue((Path(temp) / "report.html").is_file())
