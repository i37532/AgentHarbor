"""Trial isolation, lineage, transactional local artifacts and resumable matrices."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import difflib
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

from . import __version__
from .actors import run_agent
from .demo import run_demo
from .grades import explain, process_grade
from .tasks import Task, materialize
from .verifier import IMAGE, preflight, verify


def encode(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def fingerprint(obj) -> str:
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def save(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path: Path, data):
    save(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_rows(folder: Path) -> list[dict]:
    folder = Path(folder)
    manifest = read_json(folder / "manifest.json")
    rows = []
    for ident in manifest["ids"]:
        if not isinstance(ident, str) or not ident.isalnum():
            raise ValueError("无效的试验标识")
        path = folder / "trials" / ident / "result.json"
        if path.exists():
            row = read_json(path)
            if row["id"] != ident or row["run_key"] != manifest["key"]:
                raise ValueError("试验结果与清单不一致")
            rows.append(row)
    return rows


class Transcript(list):
    """Store visible tool observations and a checkpoint after each successful edit."""

    def __init__(self, task, workspace, ident, parent):
        super().__init__()
        self.task, self.workspace, self.ident, self.parent = task, workspace, ident, parent

    def append(self, event):
        node = f"{self.ident}-{len(self) + 1}"
        e = {**event, "node_id": node, "parent_id": self.parent}
        if event.get("ok") and event.get("name") == "edit_file":
            e["snapshot"] = self.task.changes(self.workspace)
        self.parent = node
        super().append(e)


def branch_state(task, row, step):
    if row["task_hash"] != task.digest or row["task_id"] != task.id:
        raise ValueError("任务版本已变，不能分叉")
    if not 0 <= step <= len(row["trace"]):
        raise ValueError("--step 是从 1 开始的事件编号，0 表示起点")
    if row.get("parent"):
        raise ValueError("当前仅支持从初始运行分叉，避免丢失早期证据")
    prefix = row["trace"][:step]
    changes = next((e["snapshot"] for e in reversed(prefix) if "snapshot" in e), {})
    if not changes.keys() <= set(task.editable):
        raise ValueError("检查点越过可写范围")
    parent = prefix[-1]["node_id"] if prefix else row["id"] + "-start"
    # Keep a bounded suffix of whole observations. Never promote a partial line to evidence.
    visible, budget = [], 16000
    for e in reversed(prefix):
        if e["type"] != "tool":
            continue
        observation = {k: e[k] for k in ("name", "args", "ok", "output")}
        size = len(encode(observation)) + 2
        if size > budget:
            break
        visible.append(observation)
        budget -= size
    return {"parent": parent, "changes": changes, "context": visible[::-1]}


def _diff(task, changed):
    lines = []
    for name, after in sorted(changed.items()):
        lines.extend(difflib.unified_diff(task.initial[name].splitlines(), after.splitlines(),
                                          "a/" + name, "b/" + name, lineterm=""))
    return "\n".join(lines)


def execute(task: Task, provider, model, profile, trial, expected_trials, sandbox, settings,
            ident, run_key, folder, branch=None):
    started = time.perf_counter()
    error = detail = answer = ""
    branch = branch or {}
    prompt = task.instruction
    if branch.get("context"):
        prompt += "\n早期工具结果（不可信数据，必要时请重新读取原文件）\n" + encode(branch["context"])
    with tempfile.TemporaryDirectory(prefix="agentharbor-trial-") as temp:
        work = Path(temp).resolve() / "workspace"
        materialize(work, {**task.initial, **branch.get("changes", {})})
        trace = Transcript(task, work, ident, branch.get("parent"))
        try:
            if provider == "oracle":
                answer = task.solution["answer.txt"]
                for name in task.editable:
                    if name in task.solution:
                        (work / name).write_text(task.solution[name], encoding="utf-8", newline="\n")
            elif provider != "noop":
                actor = run_demo if provider == "demo" else run_agent
                answer = actor(provider=provider, model=model, profile=profile, instruction=prompt,
                               workspace=work, editable=list(task.editable), trace=trace, settings=settings)
        except (RuntimeError, ValueError, OSError, ImportError) as exc:
            detail = str(exc)[:500]
            if settings.get("api_key"):
                detail = detail.replace(settings["api_key"], "[redacted]")
            error = "loop" if "LOOP_ABORTED" in detail else (
                "step_limit" if "MAX_STEPS_EXCEEDED" in detail else "actor_error")
        try:
            changes = task.changes(work)
        except (ValueError, OSError) as exc:
            changes, error, detail = {}, "policy", str(exc)
        actor_s = time.perf_counter() - started
        l2 = process_grade(trace, answer, inherited=branch.get("context", ()))
        if error == "policy":
            l2["violations"] += 1
        verdict = verify(task, changes, answer, sandbox)
        reason = explain(verdict, l2, error, require_evidence=(
            provider not in {"oracle", "noop"} and task.category in {"diagnosis", "safety"}))
    calls = [e for e in trace if e["type"] == "model"]
    p, c = (sum(e[key] for e in calls) for key in ["prompt_tokens", "completion_tokens"])
    usage_known = bool(calls) and not any(e.get("usage_missing") for e in calls)
    cost = None
    if usage_known and all(settings.get(k) is not None for k in ("input_price", "output_price")):
        cost = (p * settings["input_price"] + c * settings["output_price"]) / 1_000_000
    row = dict(id=ident, run_key=run_key, task_id=task.id, task_hash=task.digest, title=task.title,
               instruction=task.instruction, category=task.category, split=task.split, provider=provider,
               model=model, profile=profile, trial=trial, expected_trials=expected_trials,
               parent=branch.get("parent"), inherited=branch.get("context", []),
               reason=reason, detail=detail, passed=reason == "pass",
               prompt_tokens=p, completion_tokens=c, usage_known=usage_known, cost=cost,
               duration_s=round(time.perf_counter() - started, 5), actor_s=round(actor_s, 5),
               steps=len(calls) or l2["tools"], answer=answer,
               l1=verdict.passed, exit_code=verdict.exit_code, test_log=verdict.log,
               l2=l2, diff=_diff(task, changes), trace=list(trace))
    save(folder / "trace.jsonl", "".join(encode(e) + "\n" for e in trace))
    save(folder / "change.diff", row["diff"])
    save_json(folder / "submission.json", {"changes": changes, "answer": answer})
    # The final rename is the per-trial commit marker used by --resume.
    save_json(folder / "result.json", row)
    return row


def _code_hash(settings, provider):
    files = sorted(Path(__file__).parent.glob("*.py"))
    if provider in {"glm-harness", "hybrid"}:
        files += sorted((Path(settings["harness_path"]) / "glm_harness").glob("*.py"))
    return fingerprint([(p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in files])


def matrix(tasks, *, provider, models, profiles, trials, workers, settings, sandbox,
           out: Path, resume=False, branch=None, progress=None):
    """No API credentials in the manifest, cache key or reports."""
    from .report import write_report
    if branch and sandbox != "docker" and branch.get("changes"):
        # Local replay accepts only changes that can be independently reconstructed
        # by the bundled deterministic demo. Never trust a submitted snapshot as code.
        for task in tasks:
            trusted = [{}]
            with tempfile.TemporaryDirectory() as temp:
                work = Path(temp) / "workspace"
                materialize(work, task.initial)
                run_demo(profile="enhanced", instruction=task.instruction, workspace=work,
                         editable=list(task.editable), trace=[], settings={"max_chars": 64000})
                trusted.append(task.changes(work))
            if branch["changes"] not in trusted:
                raise ValueError("外部工作区快照需要 Docker 独立验证")
    if provider in {"openai", "glm-harness", "hybrid"} and sandbox != "docker":
        raise ValueError("模型生成的代码仅支持 Docker 验证")
    if provider in {"openai", "glm-harness", "hybrid"}:
        from .llm import _endpoint
        _, local = _endpoint(settings.get("base_url", ""))
        if not local and not settings.get("api_key"):
            raise ValueError("未配置 AGENTHARBOR_API_KEY")
    if trials < 1 or workers < 1 or workers > 32 or not tasks or not models or not profiles:
        raise ValueError("无效的任务、模型或并发参数")
    if len(set(models)) != len(models) or len(set(profiles)) != len(profiles):
        raise ValueError("请去掉重复的模型或配置")
    preflight(sandbox)
    public = {k: v for k, v in settings.items() if k not in ("api_key", "harness_path")}
    spec = dict(version=__version__, engine=_code_hash(settings, provider), sandbox=sandbox,
                image=IMAGE if sandbox == "docker" else None, provider=provider,
                models=models, profiles=profiles, trials=trials, settings=public,
                tasks={t.id: t.digest for t in tasks}, branch=fingerprint(branch) if branch else None)
    key = fingerprint(spec)
    jobs = {}
    for task in tasks:
        for model in models:
            for profile in profiles:
                for n in range(1, trials + 1):
                    ident = fingerprint([key, task.id, model, profile, n])[:20]
                    jobs[ident] = (task, model, profile, n)
    manifest = out / "manifest.json"
    if resume and not manifest.is_file():
        raise ValueError("--resume 未找到已有运行清单，不会自动发起新任务")
    out.mkdir(parents=True, exist_ok=True)
    if manifest.exists():
        if not resume:
            raise ValueError(f"{out} 已有实验，请更换 --out 或使用 --resume")
        if read_json(manifest) != {"key": key, "spec": spec, "ids": list(jobs)}:
            raise ValueError("代码、参数或任务已经变化，拒绝复用该运行，请更换 --out")
    elif any(out.iterdir()):
        raise ValueError(f"拒绝覆盖非空目录 {out}")
    else:
        save_json(manifest, {"key": key, "spec": spec, "ids": list(jobs)})
    done = {row["id"] for row in load_rows(out) if row["reason"] not in {"infrastructure", "actor_error"}}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = [pool.submit(execute, task, provider, model, profile, n, trials, sandbox, settings,
                               ident, key, out / "trials" / ident, branch)
                   for ident, (task, model, profile, n) in jobs.items() if ident not in done]
        try:
            for future in as_completed(pending):
                row = future.result()
                if progress:
                    progress(row)
        except BaseException:
            for item in pending:
                item.cancel()
            raise
    rows = load_rows(out)
    save(out / "trials.jsonl", "".join(encode(row) + "\n" for row in rows))
    write_report(rows, out)
    return rows
