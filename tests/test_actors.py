"""Live contracts over a loopback fake server. No model keys or paid calls required."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from agentharbor.actors import run_agent
from agentharbor.llm import chat

KEY = "mock-credential-123456"
CHECKOUT = os.environ.get("AGENTHARBOR_HARNESS_PATH")


def completion(*actions, text=""):
    msg = {"role": "assistant", "content": text}
    if actions:
        msg["tool_calls"] = [
            {"type": "function", "id": f"t{i}", "function": {
                "name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
            for i, (name, args) in enumerate(actions)]
    return {"usage": {"prompt_tokens": 13, "completion_tokens": 7},
            "choices": [{"message": msg}]}


@contextmanager
def endpoint(responses):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), payload))
            reply = responses.pop(0)
            if isinstance(reply, int):
                self.send_response(reply)
                if reply == 307:
                    self.send_header("Location", "/redirect")
                reply = {"error": KEY}
            else:
                self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": KEY,
                   "max_steps": 4, "max_chars": 400, "timeout": 3}, requests
        finally:
            server.shutdown()
            thread.join()


class ActorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.file = self.work / "main.py"
        self.file.write_text("def offset(page):\n    return page\n", encoding="utf-8")
        self.trace = []

    def actor(self, settings, provider="openai", profile="enhanced", editable=("main.py",)):
        return run_agent(provider=provider, profile=profile, model="fake",
                         instruction="Fix offset", workspace=self.work, editable=list(editable),
                         trace=self.trace, settings=settings)

    def test_end_to_end(self):
        actions = [completion(("get_py_outline", {"path": "main.py"}),
                              ("search_text", {"pattern": "page"})),
                   completion(("edit_file", {"path": "main.py", "target": "return page",
                                            "replacement": "return page - 1"})),
                   completion(text="done")]
        with endpoint(actions) as (cfg, calls):
            self.assertEqual(self.actor(cfg), "done")
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][:2], ("/v1/chat/completions", "Bearer " + KEY))
        self.assertNotIn(KEY, json.dumps([r[2] for r in calls] + self.trace))
        self.assertIn("return page - 1", self.file.read_text())
        self.assertEqual(self.trace[4]["args"]["path"], "main.py")
        self.assertEqual([e["type"] for e in self.trace],
                         ["model", "tool", "tool", "model", "tool", "model"])
        self.assertEqual(sum(e.get("prompt_tokens", 0) for e in self.trace), 39)
        tools = calls[1][2]["messages"][-2:]
        self.assertEqual([m["tool_call_id"] for m in tools], ["t0", "t1"])
        self.assertEqual(tools[1]["content"], self.trace[2]["output"])
        self.assertIn("main.py:2:     return page", tools[1]["content"])

    def test_read_only_and_invalid_calls(self):
        response = completion(("read_file", {"path": "../tests/test_solution.py"}),
                              ("edit_file", {"path": "main.py", "target": "page", "replacement": ""}),
                              ("read_file", "{invalid"),
                              ("read_file", {"path": "main.py", "start_line": True}),
                              ("run_shell", {}))
        with endpoint([response, completion(text="ok")]) as (cfg, calls):
            self.actor(cfg, profile="minimal", editable=[])
        tools = calls[0][2]["tools"]
        self.assertEqual({s["function"]["name"] for s in tools}, {"list_files", "read_file"})
        self.assertEqual([e["blocked"] for e in self.trace if e["type"] == "tool"],
                         [True, True, False, False, True])
        self.assertTrue(all(not e["ok"] for e in self.trace if e["type"] == "tool"))

    def test_no_links(self):
        target = self.work / "linked.py"
        try:
            target.symlink_to(self.file)
        except OSError:
            self.skipTest("No symlink privilege")
        response = completion(("read_file", {"path": "linked.py"}))
        with patch("agentharbor.actors.chat", side_effect=[response, completion(text="ok")]):
            self.actor({})
        self.assertTrue(self.trace[1]["blocked"])

    def test_loop_and_step_guards(self):
        msg = completion(("read_file", {"path": "main.py"}))
        with patch("agentharbor.actors.chat", return_value=msg):
            with self.assertRaisesRegex(RuntimeError, "LOOP_ABORTED"):
                self.actor({"max_chars": 40})
            self.assertLessEqual(len(self.trace[1]["output"]), 40)
            with self.assertRaisesRegex(RuntimeError, "MAX_STEPS_EXCEEDED"):
                self.actor({"max_steps": 2}, profile="minimal")

    def test_invalid_reply_and_no_usage(self):
        with patch("agentharbor.actors.chat", return_value={"choices": []}):
            with self.assertRaisesRegex(RuntimeError, "Invalid Chat"):
                self.actor({})
        self.assertTrue(self.trace[0]["usage_missing"])

    def test_error_and_redirect_do_not_leak_keys(self):
        with endpoint([401, 307, completion(text=KEY)]) as (cfg, calls):
            for _ in range(3):
                with self.assertRaises(RuntimeError) as err:
                    self.actor(cfg)
                self.assertNotIn(KEY, str(err.exception))
        self.assertTrue(all(c[0] == "/v1/chat/completions" for c in calls))
        self.assertEqual(self.trace, [])

    def test_refuses_remote_plaintext_and_url_credentials(self):
        for base in ("http://example.org/api", "https://user:" + KEY + "@example.org"):
            with self.assertRaises(RuntimeError) as err:
                chat(model="fake", messages=[{}], settings={"base_url": base, "api_key": KEY})
            self.assertNotIn(KEY, str(err.exception))

    @unittest.skipUnless(CHECKOUT and importlib.util.find_spec("pydantic"),
                         "Set AGENTHARBOR_HARNESS_PATH to a trusted GLM-Harness 0.2 checkout")
    def test_glm_harness_integration(self):
        for profile in ("minimal", "enhanced"):
            self.trace.clear()
            before = self.file.read_text()
            change = {"path": "main.py", "target": before, "replacement": before + "# updated\n"}
            responses = [completion(("read_file", {"path": "main.py"})),
                         completion(("edit_file", change)), completion(text="ok")]
            with endpoint(responses) as (cfg, calls):
                cfg["harness_path"] = CHECKOUT
                self.assertEqual(self.actor(cfg, "glm-harness", profile), "ok")
            self.assertEqual(self.file.read_text(), change["replacement"])
            self.assertNotIn("run_shell", str(calls[0][2]["tools"]))
            self.assertNotIn(str(self.work.resolve()), calls[0][2]["messages"][0]["content"])
            self.assertEqual(self.trace[3]["args"], change)
            self.assertEqual(self.trace[1]["output"], calls[1][2]["messages"][-1]["content"])
            self.assertFalse((self.work / ".harness_state").exists())
            self.assertEqual(sum(e.get("completion_tokens", 0) for e in self.trace), 21)


if __name__ == "__main__":
    unittest.main()
