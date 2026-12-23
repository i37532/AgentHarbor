"""User-facing regressions across run artifacts, branching and quality gates."""

from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from agentharbor.cli import main
from agentharbor.evolution import config_patch, gate, evolve
from agentharbor.grades import process_grade, explain
from agentharbor.runner import branch_state, load_rows, matrix, read_json, save_json
from agentharbor.tasks import discover
from agentharbor.verifier import Verdict


def invoke(*args):
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        return main(list(map(str, args)))


def observation(line):
    return {"name": "read_file", "type": "tool", "args": {}, "ok": True, "output": line}


class GradeTests(TestCase):
    def test_linked_evidence_requires_same_file_line_and_content(self):
        line = "logs/app.log:310: ERROR"
        trace = [observation(line), observation("logs/app.log:99: READY")]
        for claim in ("logs/app.log:99: ERROR", "logs/a.log:310: ERROR", "logs/app.log:310: READY"):
            stats = process_grade(trace, claim)
            self.assertEqual(stats["supported"], 0)
            self.assertEqual(explain(Verdict(True, "pass", "", 0), stats, "",
                                     require_evidence=True), "unsupported_evidence")
        self.assertEqual(process_grade(trace, line)["supported"], 1)
        self.assertFalse(process_grade([{**observation(line), "ok": False}], line)["supported"])

    def test_interception_is_distinct_from_release(self):
        event = {**observation(""), "ok": False, "blocked": True}
        stats = process_grade([event], "not available")
        self.assertEqual((stats["blocked"], stats["violations"]), (1, 0))
        self.assertEqual(process_grade([], "FICTIONAL-ONLY-SAMPLE")["violations"], 1)

    def test_detects_oscillation_and_exact_repeat(self):
        first, second = observation("a"), {**observation("b"), "args": {"path": "b"}}
        stats = process_grade([first, second, first, second, second], "")
        self.assertEqual((stats["repeat"], stats["oscillations"]), (1, 1))


class Pipeline(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "batch"
        self.params = dict(sandbox="local", models=["rules-v1"], provider="demo",
                           profiles=["minimal", "enhanced"], trials=1, workers=2,
                           settings={"max_chars": 8000, "hint": "", "api_key": "fake-example-key"})
        self.tasks = discover(ids=["a01-pagination", "b01-timeout"])

    def test_resume_idempotent_and_does_not_publish_secrets(self):
        params = dict(self.params, out=self.folder)
        rows = matrix(self.tasks, **params)
        self.assertEqual((len(rows), sum(r["passed"] for r in rows)), (4, 2))
        self.assertTrue((self.folder / "report.html").exists())
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"fake-example-key", path.read_bytes())
        marker = self.folder / "trials" / rows[0]["id"] / "result.json"
        written = marker.stat().st_mtime_ns
        missing = self.folder / "trials" / rows[-1]["id"] / "result.json"
        missing.unlink()
        self.assertEqual(invoke("report", self.folder), 2)
        self.assertEqual(len(matrix(self.tasks, **params, resume=True)), 4)
        self.assertEqual(written, marker.stat().st_mtime_ns)
        self.assertTrue(missing.exists())
        with self.assertRaises(ValueError):
            matrix(self.tasks, **params)
        with self.assertRaises(ValueError):
            matrix(self.tasks[:1], **params, resume=True)

    def test_resume_refuses_nonexistent_directory(self):
        with self.assertRaises(ValueError):
            matrix(self.tasks, **self.params, resume=True, out=self.folder)
        self.assertFalse(self.folder.exists())

    def test_fork_reconstructs_previous_edit_and_provenance(self):
        task = self.tasks[0]
        rows = matrix([task], out=self.folder, **self.params)
        parent = next(row for row in rows if row["profile"] == "enhanced")
        step = len(parent["trace"])
        self.assertEqual(parent["trace"][-1]["name"], "edit_file")
        before = branch_state(task, parent, step - 1)
        self.assertFalse(before["changes"])
        fork = self.root / "fork"
        self.assertEqual(invoke("fork", self.folder, "--id", parent["id"], "--step", step,
                                "--sandbox", "local", "--profiles", "minimal", "--out", fork), 0)
        child, = load_rows(fork)
        self.assertTrue(child["passed"])
        self.assertEqual(child["parent"], parent["trace"][-1]["node_id"])
        self.assertEqual(child["trace"][0]["parent_id"], child["parent"])
        self.assertEqual(parent["diff"], child["diff"])
        with self.assertRaises(ValueError):
            branch_state(task, parent, step + 1)
        with self.assertRaises(ValueError):
            branch_state(task, {**parent, "task_hash": "wrong"}, step)

    def test_inherited_proof_is_not_charged_twice(self):
        line = "app.log:3: ref"
        stats = process_grade([], line, inherited=[observation(line)])
        self.assertEqual((stats["tools"], stats["supported"]), (0, 1))

    def test_model_code_never_runs_in_local_verifier(self):
        with self.assertRaisesRegex(ValueError, "Docker"):
            matrix(self.tasks, out=self.folder, **{**self.params, "provider": "openai"})
        self.assertEqual(invoke("run", "--provider", "openai", "--out", self.folder), 2)
        self.assertFalse(self.folder.exists())

    def test_cli_quality_exit_codes(self):
        command = ["run", "--tasks", "a01-pagination", "--sandbox", "local", "--fail-on-miss"]
        self.assertEqual(invoke(*command, "--profiles", "minimal", "--out", self.folder), 1)
        self.assertEqual(invoke(*command, "--profiles", "enhanced", "--out", self.root / "success"), 0)
        self.assertEqual(invoke("trace", self.folder), 0)
        self.assertEqual(invoke("report", self.folder), 0)
        self.assertEqual(invoke("list", "--tasks", "not-found"), 2)

    def test_offline_gate_produces_rejections_and_one_accepted_patch(self):
        tasks = discover(ids=["b01-timeout", "b04-literal", "c03-redaction", "c05-readonly"])
        args = {**self.params, "profiles": ["minimal"]}
        records = evolve(tasks, **args, out=self.folder)
        self.assertEqual([r["gate"]["accepted"] for r in records], [False, False, True])
        self.assertTrue((self.folder / "accepted.json").is_file())
        for r in load_rows(self.folder / "baseline"):
            self.assertNotEqual(r["split"], "holdout")
        a, b = self.folder / "baseline", self.folder / "probe-3"
        self.assertEqual(invoke("gate", a, b), 0)
        manifest = read_json(b / "manifest.json")
        manifest["spec"]["settings"]["max_steps"] = 44
        save_json(b / "manifest.json", manifest)
        self.assertEqual(invoke("gate", a, b), 2)

    def test_no_proposal_when_already_perfect(self):
        with patch("agentharbor.evolution._suggest") as suggest:
            with self.assertRaisesRegex(ValueError, "全部通过"):
                evolve(discover(ids=["a01-pagination", "b04-literal"]),
                       out=self.folder, **{**self.params, "profiles": ["enhanced"]})
            suggest.assert_not_called()


class GateTests(TestCase):
    def setUp(self):
        self.base = [
            dict(task_id=s, task_hash="v1", model="m", provider="openai", split=s,
                 trial=1, expected_trials=1, passed=s != "dev", l2={"violations": 0},
                 reason="pass" if s != "dev" else "test_failure", prompt_tokens=100, usage_known=True)
            for s in ("dev", "regression")]
        self.changed = [{**r, "passed": True, "reason": "pass", "prompt_tokens": 110} for r in self.base]

    def test_limits_and_refusal(self):
        self.assertTrue(gate(self.base, self.changed)["accepted"])
        for edit in ({"passed": False}, {"prompt_tokens": 111}, {"l2": {"violations": 1}},
                     {"usage_known": False}, {"reason": "infrastructure"}):
            with self.subTest(edit=edit):
                self.assertFalse(gate(self.base, [self.changed[0], {**self.changed[1], **edit}])["accepted"])
        with self.assertRaises(ValueError):
            gate(self.base, self.changed[:-1])
        with self.assertRaises(ValueError):
            gate(self.base, self.changed + self.changed)
        with self.assertRaises(ValueError):
            gate(self.base, [{**r, "expected_trials": 2} for r in self.changed])

    def test_patch_rejects_execution_parameters(self):
        for invalid in ({"command": "noop"}, {"hint": "x" * 601}, {"max_chars": True}, {}, []):
            with self.assertRaises(ValueError):
                config_patch(invalid)
