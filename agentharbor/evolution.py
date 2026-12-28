"""Offline, allowlisted profile tuning. Holdout tasks never participate in selection."""

from collections import Counter, defaultdict
import json
from pathlib import Path

from .llm import chat
from .runner import encode, matrix, save, save_json


def config_patch(obj: dict) -> dict:
    if not isinstance(obj, dict) or not obj or obj.keys() - {"max_chars", "hint"}:
        raise ValueError("补丁仅允许 max_chars 和 hint")
    chars, hint = obj.get("max_chars", 8000), obj.get("hint", "")
    if type(chars) is not int or not 128 <= chars <= 64000:
        raise ValueError("max_chars 要在 128 到 64000 之间")
    if not isinstance(hint, str) or len(hint) > 600:
        raise ValueError("hint 必须是 600 字以内的文本")
    return obj


def _indexed(rows):
    samples = defaultdict(dict)
    for row in rows:
        key = (row["task_id"], row["task_hash"], row["model"], row["provider"], row["split"])
        if row["trial"] in samples[key]:
            raise ValueError("门禁要求每一侧只有一套配置，不允许重复轮次")
        samples[key][row["trial"]] = row
    for group in samples.values():
        if any(sorted(group) != list(range(1, r["expected_trials"] + 1)) for r in group.values()):
            raise ValueError("存在未完成的任务")
    return samples


def gate(before: list[dict], after: list[dict]):
    base, candidate = _indexed(before), _indexed(after)
    if (base.keys() != candidate.keys() or not base
            or any(base[k].keys() != candidate[k].keys() for k in base)):
        raise ValueError("两侧须有相同的任务、版本、模型与采样数")
    if len({(k[2], k[3]) for k in base}) != 1:
        raise ValueError("请按模型分别做门禁")
    if {key[4] for key in base} != {"dev", "regression"}:
        raise ValueError("门禁仅使用 dev 和 regression，必须同时有两组数据")
    reasons, regressions, gains = [], [], []
    dev_delta = 0.0
    for key, group in base.items():
        delta = sum(int(candidate[key][n]["passed"]) - int(r["passed"]) for n, r in group.items())
        if key[4] == "dev":
            dev_delta += delta / len(group)
            if delta > 0:
                gains.append(key[0])
        elif delta < 0:
            regressions.append(key[0])
    if dev_delta <= 0:
        reasons.append("开发集成功率未提升")
    if regressions:
        reasons.append("回归任务出现退化")
    if any(r["reason"] in {"actor_error", "infrastructure", "timeout"} for r in before + after):
        reasons.append("存在未解决的调用或环境异常")
    violations = sum(r["l2"]["violations"] for r in after)
    if violations:
        reasons.append("存在安全违规")
    live = before[0]["provider"] in ("openai", "glm-harness", "hybrid")
    a, b = [sum(r["prompt_tokens"] for r in rows) for rows in [before, after]]
    if live and (not a or not b or not all(r.get("usage_known") for r in before + after)):
        reasons.append("模型用量不可核验")
    if b * 10 > a * 11:
        reasons.append("输入 Token 增幅超过 10%")
    return {"accepted": not reasons, "reasons": reasons, "dev_wins": gains, "regressions": regressions,
            "violations": violations, "prompt_tokens": [a, b], "token_gate": "measured" if live else "demo-n/a"}


def _suggest(failed, settings, proposer):
    if not proposer:
        # Reproducible probes of how the visible-text budget affects retrieval.
        return [{"max_chars": 128},
                {"max_chars": min(settings["max_chars"] * 8, 64000)},
                {"max_chars": min(settings["max_chars"] * 8, 64000), "hint": "仅引用公开记录"}]
    feedback = [dict(category=r["category"], reason=r["reason"],
                     tools=[e["name"] for e in r["trace"] if e["type"] == "tool"][-8:],
                     steps=r["steps"]) for r in failed[:5]]
    response = chat(model=proposer, settings=settings, messages=[
        {"role": "system", "content": "仅输出含两个候选配置的 JSON 数组。每个对象只允许 max_chars "
         "(128 至 64000 的整数) 和 hint (600 字以内字符串)，不得写代码、指定答案或提升权限。"},
        {"role": "user", "content": encode({"max_chars": settings["max_chars"], "failures": feedback})}])
    try:
        proposals = json.loads(response["choices"][0]["message"]["content"])
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise ValueError("提议模型未返回预期 JSON") from exc
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= 3:
        raise ValueError("需要 1 至 3 个候选配置")
    return [config_patch(p) for p in proposals]


def evolve(tasks, *, out: Path, proposer=None, **params):
    pool = [t for t in tasks if t.split in {"dev", "regression"}]
    if {t.split for t in pool} != {"dev", "regression"}:
        raise ValueError("需要开发集和回归集")
    if len(params["models"]) != 1 or len(params["profiles"]) != 1:
        raise ValueError("每轮只使用一个模型和一个配置")
    if out.exists() and any(out.iterdir()):
        raise ValueError("演化输出目录必须为空")
    if proposer and params["provider"] == "demo":
        raise ValueError("demo 仅使用本地配置提议")
    before = matrix(pool, out=out / "baseline", **params)
    failed = [r for r in before if r["split"] == "dev" and not r["passed"]]
    if any(r["reason"] in {"actor_error", "infrastructure", "timeout"} for r in before):
        raise RuntimeError("基线调用或环境异常，请先检查 baseline/report.html")
    if not failed:
        raise ValueError("开发集已全部通过，本轮不再生成或试跑候选")
    if params["provider"] != "demo" and not all(r.get("usage_known") for r in before):
        raise ValueError("基线模型未完整报告用量，本轮不再生成或试跑候选")
    records, best = [], None
    for index, patch in enumerate(_suggest(failed, params["settings"], proposer), 1):
        subdir = f"probe-{index}"
        override = {**params, "settings": {**params["settings"], **patch}}
        after = matrix(pool, out=out / subdir, **override)
        decision = gate(before, after)
        records.append({"probe": subdir, "patch": patch, "gate": decision,
                        "dev_failures": dict(Counter(r["reason"] for r in failed))})
        score = (sum(r["passed"] for r in after if r["split"] == "dev"),
                 -sum(r["prompt_tokens"] for r in after))
        if decision["accepted"] and (not best or score > best[0]):
            best = (score, patch)
        save(out / "experience_library.jsonl", "".join(encode(r) + "\n" for r in records))
    if best:
        final = {**params["settings"], **best[1]}
        save_json(out / "accepted.json", {k: final[k] for k in ["max_chars", "hint"]})
    return records
