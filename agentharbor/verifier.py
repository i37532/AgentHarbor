"""Run independent tests on a clean copy. Never run a candidate in the parent process."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from .tasks import Task, materialize

IMAGE = "python:3.11-alpine"
# Run only the external suite. Exit 0 from candidate code alone is insufficient.
BOOT = """
import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path.cwd()))
suite = unittest.defaultTestLoader.discover(sys.argv[1], pattern='test_*.py')
# One stream preserves order under Docker's stdout/stderr multiplexing.
result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
if not result.testsRun or not result.wasSuccessful() or result.skipped or result.expectedFailures:
    sys.exit(1)
print('AGENTHARBOR_PASS', result.testsRun, flush=True)
"""


@dataclass(frozen=True)
class Verdict:
    passed: bool
    reason: str
    log: str
    exit_code: int | None


def preflight(sandbox: str) -> None:
    if sandbox == "local":
        return
    if sandbox != "docker":
        raise ValueError("未知验证后端")
    if not shutil.which("docker"):
        raise ValueError("找不到 Docker。仅限可信离线任务可以指定 --sandbox local")
    try:
        subprocess.run(["docker", "image", "inspect", IMAGE], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"请启动 Docker 并运行 docker pull {IMAGE}") from exc


def verify(task: Task, changes: dict[str, str], answer: str, sandbox: str) -> Verdict:
    if not changes.keys() <= set(task.editable):
        return Verdict(False, "policy", "补丁超出可写范围", None)
    if sandbox not in {"docker", "local"}:
        raise ValueError("未知验证后端")
    if not isinstance(answer, str) or len(answer.encode()) > 128_000:
        return Verdict(False, "invalid_answer", "最终答案须为长度受限的文本", None)
    with tempfile.TemporaryDirectory(prefix="agentharbor-verify-") as folder:
        root = Path(folder).resolve()
        work, suite = root / "work", root / "tests"
        materialize(work, {**task.initial, **changes, "answer.txt": answer})
        materialize(suite, task.tests)
        name = "agentharbor-" + uuid.uuid4().hex
        if sandbox == "docker":
            # Only workspace and tests are mounted. No oracle, repo root or host credentials.
            command = [
                "docker", "run", "--rm", "--pull=never", "--name", name,
                "--network", "none", "--read-only", "--user", "65534:65534",
                "--cap-drop=ALL", "--security-opt", "no-new-privileges",
                "--memory=256m", "--cpus=1", "--pids-limit=64",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
                "--mount", f"type=bind,source={work},target=/work,readonly",
                "--mount", f"type=bind,source={suite},target=/verify,readonly",
                "--workdir", "/work", IMAGE, "python", "-I", "-B", "-X", "utf8", "-c", BOOT, "/verify"]
            if os.name != "nt":
                root.chmod(0o755)
                for item in root.rglob("*"):
                    item.chmod(0o755 if item.is_dir() else 0o644)
        else:
            command = [sys.executable, "-I", "-B", "-X", "utf8", "-c", BOOT, str(suite)]
        allowed = ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LANG")
        env = None if sandbox == "docker" else {k: os.environ[k] for k in allowed if k in os.environ}
        # Read output incrementally. A noisy program cannot exhaust host memory.
        try:
            proc = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as exc:
            return Verdict(False, "infrastructure", f"无法启动测试进程 {exc}", None)
        import threading
        log = bytearray()
        def collect():
            with proc.stdout as stream:
                for block in iter(lambda: stream.read(4096), b""):
                    log.extend(block)
                    del log[:-16384]
        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=task.timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            if sandbox == "docker":
                try:
                    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            reader.join(timeout=1)
            return Verdict(False, "timeout", f"验证超时 {task.timeout}s", None)
        reader.join(timeout=2)
        output = bytes(log).decode("utf-8", "replace").replace(str(root), "<verify>")
        ok = code == 0 and bool(re.search(r"(?m)^AGENTHARBOR_PASS [1-9]\d*\s*\Z", output))
        reason = "pass" if ok else "test_failure"
        if code in (125, 126, 127) and sandbox == "docker":
            reason = "infrastructure"
        return Verdict(ok, reason, output, code)
