"""Command-line entry points for local development, CI and model experiments."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import math
import os
from pathlib import Path
import sys

from . import __version__
from .evolution import config_patch, evolve, gate
from .report import write_report
from .runner import branch_state, load_rows, matrix, read_json, save_json
from .tasks import DEFAULT_TASKS, discover
from .verifier import preflight, verify


def _price(value):
    price = float(value)
    if not math.isfinite(price) or price < 0:
        raise argparse.ArgumentTypeError("价格必须是非负有限数")
    return price


def _selection(parser):
    parser.add_argument("--task-root", type=Path, default=DEFAULT_TASKS, help="任务包根目录")
    parser.add_argument("--tasks", nargs="+", help="空格分隔的任务 ID，缺省使用全部")
    parser.add_argument("--split", choices=["dev", "regression", "holdout"])


def _backend(parser):
    parser.add_argument("--sandbox", choices=["docker", "local"], default="docker",
                        help="默认 Docker；local 仅用于可信任务与内置离线规则")
    parser.add_argument("--workers", type=int, choices=range(1, 33), default=2, metavar="N")


def _runtime(p, mode):
    _backend(p)
    p.add_argument("--provider", choices=["demo", "openai", "glm-harness", "hybrid"], default="demo")
    p.add_argument("--models", nargs="+", help="真实 provider 必填，空格分隔")
    p.add_argument("--profiles", nargs="+", choices=["minimal", "enhanced"],
                   default=["minimal", "enhanced"] if mode == "run" else ["minimal"])
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--max-steps", type=int, default=12)
    p.add_argument("--max-chars", type=int, default=8000)
    p.add_argument("--timeout", type=int, default=60, help="单次模型请求套接字超时（秒）")
    p.add_argument("--base-url", default=os.getenv("AGENTHARBOR_BASE_URL", ""))
    p.add_argument("--input-price", type=_price, help="每百万输入 Token 人民币单价")
    p.add_argument("--output-price", type=_price, help="每百万输出 Token 人民币单价")
    p.add_argument("--harness-path", type=Path, default=Path(os.getenv(
        "AGENTHARBOR_HARNESS_PATH", str(DEFAULT_TASKS.parents[1] / "AIandAgent"))))
    p.add_argument("--patch", type=Path, help="允许 max_chars、hint 的 JSON 配置")
    p.add_argument("--out", type=Path, help="默认 runs/日期-时间")
    if mode == "run":
        p.add_argument("--resume", action="store_true", help="需要 --out，重试环境错误与未完成项")
        p.add_argument("--fail-on-miss", action="store_true", help="任一题失败即返回退出码 1")


def _tasks(args):
    return discover(args.task_root, args.tasks, args.split)


def _params(a):
    if not 1 <= a.max_steps <= 256 or not 1 <= a.timeout <= 600 or a.trials < 1:
        raise ValueError("检查 max-steps (1..256)、timeout (1..600) 和 trials (>=1)")
    if a.provider != "demo" and (not a.models or not a.base_url):
        raise ValueError("真实模型需要 --models 和 --base-url 或环境变量 AGENTHARBOR_BASE_URL")
    if a.provider == "demo" and a.models:
        raise ValueError("demo 固定标记为 rules-v1，切换模型请指定 --provider")
    if (a.input_price is None) != (a.output_price is None):
        raise ValueError("请同时提供输入和输出单价")
    settings = dict(max_chars=a.max_chars, max_steps=a.max_steps, hint="", timeout=a.timeout,
                    input_price=a.input_price, output_price=a.output_price,
                    harness_path=str(a.harness_path.resolve()),
                    base_url=a.base_url if a.provider != "demo" else "",
                    api_key=os.getenv("AGENTHARBOR_API_KEY", "") if a.provider != "demo" else "")
    config_patch({"max_chars": a.max_chars})
    if a.patch:
        settings.update(config_patch(read_json(a.patch)))
    if not a.out:
        if getattr(a, "resume", False):
            raise ValueError("--resume 需要 --out 指定已有目录")
        a.out = Path("runs") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return dict(provider=a.provider, profiles=a.profiles, models=a.models or ["rules-v1"],
                trials=a.trials, workers=a.workers, settings=settings, sandbox=a.sandbox, out=a.out)


def _list(a):
    for task in _tasks(a):
        print(f"{task.id:20} {task.split:11} {task.category:10} {task.title}")
    return 0


def _validate(a):
    if a.out and a.out.exists():
        raise ValueError("验证输出文件已存在，请更换 --out")
    preflight(a.sandbox)
    def check(t):
        empty = verify(t, {}, "", a.sandbox)
        patch = {k: t.solution[k] for k in t.editable if k in t.solution}
        ref = verify(t, patch, t.solution["answer.txt"], a.sandbox)
        valid = empty.reason == "test_failure" and "FAIL:" in empty.log and ref.passed
        return {"task_id": t.id, "task_hash": t.digest, "valid": valid, "noop": empty.passed,
                "oracle": ref.passed, "diagnostic": "" if valid else "noop\n" + empty.log[-250:] + "\noracle\n" + ref.log[-300:]}
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        rows = list(pool.map(check, _tasks(a)))
    for r in rows:
        print("OK" if r["valid"] else "FAIL", r["task_id"], r["diagnostic"][:600])
    print(f"空跑通过 {sum(r['noop'] for r in rows)}/{len(rows)}，"
          f"参考解通过 {sum(r['oracle'] for r in rows)}/{len(rows)}")
    if a.out:
        save_json(a.out, {"sandbox": a.sandbox, "tasks": rows})
    return 0 if all(r["valid"] for r in rows) else 1


def _pick(folder, ident):
    choices = [r for r in load_rows(folder) if r["id"].startswith(ident)]
    if len(choices) != 1:
        raise ValueError("请传入唯一试验 ID 或足够长的唯一前缀")
    return choices[0]


def _trace(a):
    if not a.id:
        for row in load_rows(a.folder):
            print(row["id"], row["task_id"], row["model"], row["profile"], row["trial"], row["reason"])
        return 0
    row = _pick(a.folder, a.id)
    for n, event in enumerate(row["trace"], 1):
        print(f"{n:3} {event['type']:6} {event.get('name', '')} {event['node_id']}")
        if a.full:
            print(json.dumps(event, ensure_ascii=False, indent=2))
    print(row["reason"], row.get("detail", ""), row["answer"])
    return 0


def _run(a):
    params = _params(a)
    if a.command == "fork":
        row = _pick(a.folder, a.id)
        tasks = discover(a.task_root, [row["task_id"]])
        branch = branch_state(tasks[0], row, a.step)
        if a.provider == "demo" and row["provider"] != "demo":
            raise ValueError("从真实模型轨迹分叉需要显式指定 --provider 和 --models")
    else:
        tasks, branch = _tasks(a), None
    count = len(tasks) * len(params["models"]) * len(params["profiles"]) * a.trials
    print(f"{a.provider} · {count} 次试验 · {a.sandbox} · {a.out}", flush=True)
    if a.provider == "demo":
        print("离线教学规则，不代表任何模型能力。", flush=True)
    def show(row):
        print(row["id"], row["task_id"], row["profile"], row["model"], row["trial"],
              row["reason"], row["detail"][:100], flush=True)
    rows = matrix(tasks, **params, branch=branch, progress=show, resume=getattr(a, "resume", False))
    print(f"通过 {sum(r['passed'] for r in rows)}/{len(rows)} · {(a.out / 'report.html').resolve()}")
    if any(r["reason"] in {"actor_error", "infrastructure"} for r in rows):
        return 2
    return int(getattr(a, "fail_on_miss", False) and not all(r["passed"] for r in rows))


def _report(a):
    rows = load_rows(a.folder)
    if len(rows) != len(read_json(a.folder / "manifest.json")["ids"]):
        raise ValueError("矩阵尚未完成，请先按原配置 --resume")
    write_report(rows, a.folder)
    print((a.folder / "report.html").resolve())
    return 0


def _grade(a):
    task = discover(a.task_root, [a.task])[0]
    submission = read_json(a.submission)
    if not isinstance(submission, dict) or set(submission) != {"changes", "answer"}:
        raise ValueError("提交格式为含 changes 与 answer 的 JSON 对象")
    changes = submission["changes"]
    if not isinstance(changes, dict) or not all(isinstance(v, str) for v in changes.values()):
        raise ValueError("changes 须为路径到完整文本的字典")
    preflight("docker")
    result = verify(task, changes, submission["answer"], "docker")
    print(result.reason, result.log)
    return int(not result.passed)


def _gate(a):
    before, after = [read_json(p / "manifest.json") for p in (a.before, a.after)]
    def fixed(spec):
        return {k: v for k, v in spec["settings"].items() if k not in {"hint", "max_chars"}}
    if fixed(before["spec"]) != fixed(after["spec"]):
        raise ValueError("两侧模型端点、预算或计费条件不一致")
    for key in ("sandbox", "engine", "image", "tasks", "trials", "branch"):
        if before["spec"][key] != after["spec"][key]:
            raise ValueError(f"两次实验的 {key} 不一致")
    left, right = load_rows(a.before), load_rows(a.after)
    if len(left) != len(before["ids"]) or len(right) != len(after["ids"]):
        raise ValueError("实验尚未完成")
    result = gate(left, right)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["accepted"])


def _evolve(a):
    params = _params(a)
    tasks = discover(a.task_root, a.tasks)
    records = evolve(tasks, proposer=a.proposer, **params)
    print(json.dumps(records, ensure_ascii=False, indent=2))
    print(a.out.resolve())
    return 0 if any(record["gate"]["accepted"] for record in records) else 1


def parser():
    p = argparse.ArgumentParser(prog="agentharbor", description="可复现的 Agent 离线回归与模型评测")
    p.add_argument("--version", action="version", version=__version__)
    commands = p.add_subparsers(dest="command", required=True)
    def command(name, func, help_text):
        child = commands.add_parser(name, help=help_text)
        child.set_defaults(func=func)
        return child
    _selection(command("list", _list, "列出任务目录"))
    v = command("validate", _validate, "独立运行空白提交和参考解")
    _selection(v)
    _backend(v)
    v.add_argument("--out", type=Path, help="验证结果 JSON 文件")
    r = command("run", _run, "运行评测矩阵，保存试验和报告")
    _selection(r)
    _runtime(r, "run")
    f = command("fork", _run, "恢复到指定事件后的工作区，开启新分支")
    f.add_argument("folder", type=Path)
    f.add_argument("--id", required=True)
    f.add_argument("--step", type=int, required=True)
    f.add_argument("--task-root", type=Path, default=DEFAULT_TASKS)
    _runtime(f, "fork")
    t = command("trace", _trace, "查看试验 ID 及工具证据")
    t.add_argument("folder", type=Path)
    t.add_argument("--id")
    t.add_argument("--full", action="store_true")
    command("report", _report, "根据完整运行重建报告").add_argument("folder", type=Path)
    g = command("grade", _grade, "在 Docker 中复验一份 JSON 提交的 L1 得分")
    g.add_argument("task")
    g.add_argument("submission", type=Path)
    g.add_argument("--task-root", type=Path, default=DEFAULT_TASKS)
    q = command("gate", _gate, "比较两份单配置开发与回归结果")
    q.add_argument("before", type=Path)
    q.add_argument("after", type=Path)
    e = command("evolve", _evolve, "对受限的配置补丁做提议、验证和择优")
    e.add_argument("--task-root", type=Path, default=DEFAULT_TASKS)
    e.add_argument("--tasks", nargs="+")
    e.add_argument("--proposer", help="可选，使用指定模型生成受限配置")
    _runtime(e, "evolve")
    from .judge import add_commands
    add_commands(commands)
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        return a.func(a)
    except (RuntimeError, ValueError, OSError, ImportError) as exc:
        print(f"错误 · {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("运行中断，已落盘的试验可以复用。", file=sys.stderr)
        return 130
