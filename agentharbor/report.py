"""Aggregate one trial per task/profile/attempt. All scores are fractions, not percentages."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

_PROFILES = ("minimal", "enhanced")
_SIMULATORS = {"demo", "oracle", "noop"}


def _partition(rows, key):
    buckets = defaultdict(list)
    for row in rows:
        buckets[row[key]].append(row)
    return buckets


def _complete(attempts: list[dict]) -> bool:
    # Missing attempts are not failures. Never combine unlike sample sizes in pass@k.
    n = len(attempts)
    return all(r.get("expected_trials", 1) == n and 1 <= r["trial"] <= n
               for r in attempts)


def _distribution(values: list[float]) -> dict | None:
    """Nearest-rank empirical percentiles. A partial bill could understate cost."""
    if not values or None in values:
        return None
    values = sorted(values)
    return {"min": values[0], "p50": values[math.ceil(len(values) * .5) - 1],
            "p95": values[math.ceil(len(values) * .95) - 1], "max": values[-1],
            "mean": fmean(values)}


def _rate(attempts):
    return fmean(r["passed"] for r in attempts)


def _known(row):
    return (row.get("usage_known", True) and row.get("prompt_tokens") is not None
            and row.get("completion_tokens") is not None)


def _group(key, rows):
    tasks = _partition(rows, "task_id")
    by_k = defaultdict(list)
    incomplete = []
    for task, attempts in sorted(tasks.items()):
        if _complete(attempts):
            by_k[len(attempts)].append(sum(r["passed"] for r in attempts))
        else:
            incomplete.append(task)
    scores = [
        {"k": k, "tasks": len(counts), "pass_at_k": fmean(n > 0 for n in counts),
         "pass_power_k": fmean(n == k for n in counts)}
        for k, counts in sorted(by_k.items())
    ]
    overall = scores[0] if len(scores) == 1 and not incomplete else {}
    known = all(_known(r) for r in rows)
    costs = [r.get("cost") if _known(r) else None for r in rows]
    duration = _distribution([r["duration_s"] for r in rows])
    l2 = {k: sum(r["l2"].get(k, 0) for r in rows)
          for k in ("tools", "invalid", "blocked", "repeat", "oscillations",
                    "violations", "claims", "supported")}
    return {
        "provider": key[0], "model": key[1], "profile": key[2],
        "tasks": len(tasks), "trials": len(rows), "passed": sum(r["passed"] for r in rows),
        "pass_at_1": fmean(_rate(runs) for runs in tasks.values()),
        "k": overall.get("k"), "pass_at_k": overall.get("pass_at_k"),
        "pass_power_k": overall.get("pass_power_k"),
        "by_k": scores, "incomplete_tasks": incomplete,
        "duration_s": duration, "p95_s": duration["p95"],
        "actor_s": _distribution([r.get("actor_s") for r in rows]),
        "mean_steps": fmean(r["steps"] for r in rows),
        "usage_known": known,
        "prompt_tokens": sum(r["prompt_tokens"] for r in rows) if known else None,
        "completion_tokens": sum(r["completion_tokens"] for r in rows) if known else None,
        "cost": _distribution(costs),
        "total_cost": None if None in costs else math.fsum(costs),
        "l2": l2, "evidence_rate": l2["supported"] / l2["claims"] if l2["claims"] else None,
        "failures": dict(sorted(Counter(r["reason"] for r in rows if not r["passed"]).items())),
        "categories": {
            category: {"tasks": len(subset), "pass_at_1": fmean(_rate(rs) for rs in subset.values())}
            for category, records in sorted(_partition(rows, "category").items())
            for subset in [_partition(records, "task_id")]
        },
    }


def _tokens(r):
    return r["prompt_tokens"] + r["completion_tokens"]


def _compare(provider, model, minimal, enhanced):
    a, b = [_partition(group, "task_id") for group in (minimal, enhanced)]
    pairs, excluded = [], []
    for task in sorted(a.keys() | b.keys()):
        left, right = a.get(task), b.get(task)
        if (not left or not right or len(left) != len(right)
                or not _complete(left) or not _complete(right)):
            excluded.append(task)
            continue
        delta = _rate(right) - _rate(left)
        pairs.append({
            "task_id": task, "k": len(left), "minimal": _rate(left),
            "enhanced": _rate(right), "delta": delta,
            "delta_tokens": (fmean(map(_tokens, right)) - fmean(map(_tokens, left))
                             if all(_known(r) for r in left + right) else None),
            "delta_duration_s": fmean(r["duration_s"] for r in right)
                                - fmean(r["duration_s"] for r in left),
        })
    return {
        "provider": provider, "model": model, "tasks": len(pairs),
        "excluded": excluded,
        "wins": sum(t["delta"] > 0 for t in pairs),
        "ties": sum(t["delta"] == 0 for t in pairs),
        "losses": sum(t["delta"] < 0 for t in pairs),
        "delta_pass_at_1": fmean(t["delta"] for t in pairs) if pairs else None,
        "pairs": pairs,
    }


def summarize(rows: list[dict]) -> dict:
    """Aggregate observed trials. Reject duplicate IDs instead of inflating success counts."""
    groups = defaultdict(list)
    seen = set()
    for r in rows:
        group = (r["provider"], r["model"], r["profile"])
        uid = (*group, r["task_id"], r["trial"])
        if uid in seen:
            raise ValueError(f"Duplicate trial: {uid}")
        seen.add(uid)
        for metric in ("duration_s", "actor_s", "cost"):
            value = r.get(metric)
            if metric != "duration_s" and value is None:
                continue
            if value is None or value < 0 or not math.isfinite(value):
                raise ValueError(f"Invalid {metric}: {uid}")
        groups[group].append(r)
    comparisons = []
    for provider, model in sorted({key[:2] for key in groups}):
        configs = [groups.get((provider, model, p)) for p in _PROFILES]
        if all(configs):
            comparisons.append(_compare(provider, model, *configs))
    return {
        "tasks": len({r["task_id"] for r in rows}),
        "trials": len(rows), "passed": sum(r["passed"] for r in rows),
        "groups": [_group(key, group) for key, group in sorted(groups.items())],
        "comparisons": comparisons,
    }


def _md(value):
    """Escape labels from task packs or external model names before rendering a table."""
    import html
    import re
    return re.sub(r"([\\|\x60*_\[\]~])", r"\\\1",
                  html.escape(" ".join(str(value).splitlines())))


def _percent(value):
    return "—" if value is None else f"{100 * value:.1f}%"


def _markdown(summary):
    lines = ["# AgentHarbor 评测报告", "",
             f"共 {summary['tasks']} 题，{summary['trials']} 次运行。"
             "详细轨迹、判分与变更见 [交互报告](report.html)。", ""]
    if any(g["provider"] in _SIMULATORS for g in summary["groups"]):
        lines += ["> demo 为离线脚本，oracle 与 noop 用于校验任务。三者均不代表模型能力。", ""]
    lines += [
        "## 配置对比", "",
        "| 接口 · 模型 · 配置 | 题数 | 通过/运行 | pass@1 | k | pass@k | pass^k "
        "| 总耗时 P95 秒 | 智能体 P95 秒 | 输入/输出 Token | 总费用 ¥ |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    def label(g):
        return " · ".join(_md(g[key]) for key in ("provider", "model", "profile"))
    for g in summary["groups"]:
        cost = "—" if g["total_cost"] is None else f"{g['total_cost']:.6f}"
        tokens = f"{g['prompt_tokens']}/{g['completion_tokens']}" if g["usage_known"] else "—"
        actor_p95 = f"{g['actor_s']['p95']:.3f}" if g["actor_s"] else "—"
        lines.append(f"| {label(g)} | {g['tasks']} | {g['passed']}/{g['trials']} "
                     f"| {_percent(g['pass_at_1'])} | {g['k'] or '—'} "
                     f"| {_percent(g['pass_at_k'])} | {_percent(g['pass_power_k'])} "
                     f"| {g['p95_s']:.3f} | {actor_p95} | {tokens} | {cost} |")
    lines += ["", "pass@1 为各题已观测成功率的等权平均。pass@k 表示至少成功一次，"
              "pass^k 表示全部成功。仅对完整且轮数相同的题汇总 k 指标。"
              "P95 采用最近秩。缺少用量时 Token 与费用均显示为 —，缺少单价时不估算总费用。", ""]
    for g in summary["groups"]:
        if g["k"] is None:
            lines.append(f"- {label(g)} 的 k 不统一或记录不完整。")
            if g["incomplete_tasks"]:
                lines.append("  - 未完整采集的题目 " + "、".join(map(_md, g["incomplete_tasks"])))
            for part in g["by_k"]:
                lines.append(f"  - k={part['k']} 共 {part['tasks']} 题，"
                             f"pass@k {_percent(part['pass_at_k'])}，pass^k {_percent(part['pass_power_k'])}")
    for comp in summary["comparisons"]:
        lines += ["", f"## 配对比较 · {_md(comp['provider'])} · {_md(comp['model'])}", "",
                  "按相同任务、相同完整轮数比较，差值为 enhanced 减 minimal。"
                  f"改善 {comp['wins']} 题，持平 {comp['ties']} 题，退化 {comp['losses']} 题，"
                  f"排除 {len(comp['excluded'])} 题。", ""]
        if comp["pairs"]:
            lines += ["| 任务 | k | minimal | enhanced | 成功率变化（百分点） | 平均 Token 变化 |",
                      "|---|---:|---:|---:|---:|---:|"]
            for pair in comp["pairs"]:
                change = f"{pair['delta_tokens']:+.1f}" if pair["delta_tokens"] is not None else "—"
                lines.append(f"| {_md(pair['task_id'])} | {pair['k']} | {_percent(pair['minimal'])} "
                             f"| {_percent(pair['enhanced'])} | {100*pair['delta']:+.1f} "
                             f"| {change} |")
    lines += ["", "## 未通过原因", ""]
    for g in summary["groups"]:
        reasons = "、".join(f"{_md(k)} × {n}" for k, n in g["failures"].items())
        lines.append(f"- {label(g)}　{reasons or '均通过'}")
    return "\n".join(lines) + "\n"


def _view_row(row):
    # Keep runtime configuration and raw API payloads out of the shareable report.
    public_fields = ("id task_id title category split provider model profile trial passed reason "
                     "detail steps prompt_tokens completion_tokens actor_s duration_s cost l1 l2 "
                     "answer diff test_log exit_code instruction parent")
    record = {key: row[key] for key in public_fields.split() if key in row}
    record["usage_known"] = _known(row)
    allowed = "type name args ok output blocked prompt_tokens completion_tokens usage_missing".split()
    record["trace"] = [{key: t[key] for key in allowed if key in t} for t in row.get("trace", [])]
    return record


def write_report(rows: list[dict], directory: Path) -> dict:
    """Export machine-readable metrics, Markdown, and one self-contained interactive page."""
    summary = summarize(rows)
    directory = Path(directory)
    directory.mkdir(exist_ok=True, parents=True)
    data = json.dumps({"summary": summary, "rows": [_view_row(r) for r in rows]},
                      ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # A script element terminates even inside a JSON string. Escape HTML delimiters in all fields.
    data = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    (directory / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (directory / "report.md").write_text(_markdown(summary), encoding="utf-8")
    (directory / "report.html").write_text(_PAGE.replace("/*DATA*/", data), encoding="utf-8")
    return summary


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>AgentHarbor · 评测报告</title>
<style>
:root{--bg:#f4f6f8;--ink:#152c3e;--dim:#566a7a;--line:#dfe6eb;--good:#007567;--bad:#ac402a;--pass:#e1f5ef;--fail:#ffede7}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--ink);font:14px/1.65 system-ui,"Microsoft YaHei",sans-serif;margin:0;font-variant-numeric:tabular-nums}
header{background:#102b3a;color:white}
.wrap{max-width:1296px;padding:0 32px;margin:auto}
nav,.row,.kpis,.controls,.tabs,.mast,.meta{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
nav{height:60px;border-bottom:1px solid #ffffff26;letter-spacing:.35px}
nav strong{font-size:18px;font-weight:620}
nav .label{color:#bcdbdb;font-size:13px;padding-left:12px;border-left:1px solid #ffffff40}
nav a{margin-left:auto;color:#abf1dd;text-decoration:none}
nav a:hover{text-decoration:underline}
.mast{justify-content:space-between;padding:24px 0 26px;gap:20px}
h1,h2,h3,p{margin:0}
h1{font-size:29px;letter-spacing:1px}
h2{font-size:19px}
h3{font-size:15px}
.mast p{color:#b3d0d7}
.kpis{gap:32px}
.kpis span{color:#bdd3da;font-size:13px}
.kpis b{display:block;font-size:24px;color:white;font-weight:560;line-height:1.35}
#note{background:#e8f1f6;border-left:3px solid #3e7889;padding:8px 14px;margin-top:20px;color:#30586a;font-size:13px}
section{margin:24px 0;min-width:0}
.hd{justify-content:space-between;gap:6px 14px;margin-bottom:10px}
.muted,small{color:var(--dim);font-size:13px}
.panel{background:white;border:1px solid var(--line);border-radius:12px;overflow:hidden;min-width:0}
.scroll{overflow:auto}
table{border-collapse:collapse;width:100%;text-align:right;white-space:nowrap}
th,td{font-weight:400;padding:12px 16px;border-bottom:1px solid var(--line)}
th{font-size:12px;color:var(--dim);background:#f9fbfc;font-weight:540}
td:first-child,th:first-child{text-align:left}
td:first-child{min-width:130px;max-width:310px;overflow-wrap:anywhere;white-space:normal}
#summary>.scroll th:nth-child(3){text-align:left}
td b{font-weight:630}
tbody tr:last-child td{border:0}
tbody tr:hover{background:#fafcfd}
td small{display:block;font-size:12px}
.rate{text-align:left;min-width:92px}
meter{display:block;height:6px;width:100%;margin-top:4px;appearance:none;border:0;border-radius:8px;background:#e5edf0}
meter::-webkit-meter-bar{background:none;border:0}
meter::-webkit-meter-optimum-value{background:#138779;border-radius:8px}
meter::-moz-meter-bar{background:#138779}
.good{color:var(--good)}
.bad{color:var(--bad)}
.badge{font-size:12px;display:inline-block;line-height:1.7;padding:1px 8px;border-radius:5px;background:#edf3f6;color:#37576d;font-weight:550}
.badge.good{background:var(--pass);color:var(--good)}
.badge.bad{background:var(--fail);color:var(--bad)}
details{border-top:1px solid var(--line)}
summary{padding:11px 16px;color:#345873;cursor:pointer;overflow-wrap:anywhere}
summary:hover{color:var(--good)}
.warning{background:#fff4d9;color:#85500c;padding:10px 16px;overflow-wrap:anywhere}
.pad{padding:14px 16px}
.barhead{justify-content:space-between;gap:6px 12px}
.barhead h3{overflow-wrap:anywhere}
.stats{display:flex;flex-wrap:wrap;gap:5px 18px;color:var(--dim);font-size:13px}
.pair{margin-bottom:12px}
.task-link{border:none;padding:0;text-align:left;color:var(--good);text-decoration:underline;text-underline-offset:3px}
button,input,select{font:inherit;color:inherit;background:white;border:1px solid #cdd8e0;border-radius:7px;padding:6px 10px;min-width:0}
select,button{cursor:pointer}
button:hover{background:#eff5f6}
:focus-visible{outline:3px solid #2da08c;outline-offset:-2px}
input[type=search]{flex:1 1 225px}
select{flex:1 0 auto;max-width:230px}
.controls{gap:8px;margin-bottom:14px}
#reset{color:var(--good)}
.explore{display:grid;grid-template-columns:minmax(270px,32%) minmax(0,1fr);align-items:start;gap:14px}
#list{max-height:650px;overflow:auto}
.run{width:100%;border:0;border-bottom:1px solid var(--line);border-radius:0;display:block;padding:12px 14px;text-align:left}
.run:last-child{border:0}
.run[aria-current=true]{background:#e7f4f2;box-shadow:inset 4px 0 var(--good)}
.run b,.run small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.run b{margin:3px 0}
.run small{font-size:12px}
.run .row{justify-content:space-between;font-size:12px}
.meta{gap:3px 13px;color:var(--dim);font-size:13px;margin-top:6px;overflow-wrap:anywhere}
.tabs{padding:0 14px;gap:6px;border-bottom:1px solid var(--line)}
.tabs button{padding:9px;border:0;border-bottom:3px solid transparent;border-radius:0;color:var(--dim)}
.tabs button[aria-pressed=true]{color:var(--good);border-color:var(--good);font-weight:600}
#inspect{overflow-wrap:anywhere}
#body{max-height:505px;overflow:auto}
#body details:first-child{border-top:0}
pre,code{font:13px/1.7 Consolas,monospace}
pre{padding:15px 16px;background:#142e3f;color:#d9e9ee;white-space:pre-wrap;overflow-wrap:anywhere;margin:0;tab-size:4}
pre .ins{color:#8af0bf}
pre .del{color:#ffbca3}
code{font-size:12px}
.empty{padding:34px;text-align:center;color:var(--dim)}
footer{padding:12px 0 30px;color:var(--dim);font-size:12px}
@media(max-width:760px){
 .wrap{padding:0 14px}.mast{padding:15px 0;gap:12px}h1{font-size:23px}h2{font-size:17px}
 td:first-child{min-width:110px}.rate{min-width:66px}
 .kpis{width:100%;justify-content:space-between;gap:8px}.kpis b{font-size:20px}
 .explore{grid-template-columns:1fr}#list{max-height:230px}th,td{padding:10px 12px}
 select{flex:1 1 40%;max-width:100%}.controls{gap:6px}.tabs{padding:0 8px;gap:0}.tabs button{padding:8px 7px}
 section{margin:18px 0}.label{display:none}.muted{font-size:12px}nav{height:52px}
}
</style>
</head>
<body>
<header><div class="wrap">
  <nav>
    <svg role="img" aria-label="AgentHarbor" width="30" height="30" viewBox="0 0 32 32" fill="none" stroke="#70e2c5" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
      <circle cx="16" cy="6" r="3"/><path d="M16 9v17M10 13h12M4 18c1 5 6 9 12 9s11-4 12-9M3 22l1-5 5 2m14 0 5-2 1 5"/>
    </svg>
    <strong>AgentHarbor</strong><span class="label">评测报告</span><a href="#trials">查看运行记录 ↓</a>
  </nav>
  <div class="mast">
    <div><h1>智能体评测总览</h1><p>按任务衡量成功率，逐轮核对执行证据</p></div>
    <div class="kpis" id="kpis"></div>
  </div>
</div></header>
<main class="wrap">
  <noscript>请启用浏览器 JavaScript，或用文本编辑器打开同目录 report.md。</noscript>
  <div id="note" hidden>demo 为离线脚本，oracle 与 noop 用于校验任务。三者均不代表真实模型能力，重复运行同一脚本也不能证明模型稳定性。</div>
  <section>
    <div class="row hd"><h2>配置表现</h2><span class="muted">pass@1 按题等权 · P95 为单次运行耗时 · 费用单位为人民币</span></div>
    <div class="panel" id="summary"></div>
  </section>
  <section id="pairs">
    <div class="row hd"><h2>同题配对</h2><span class="muted">enhanced 减 minimal · 仅比较同模型、同题、相同完整轮数</span></div>
  </section>
  <section id="trials">
    <div class="row hd"><h2>运行记录</h2><span id="count" class="muted" aria-live="polite"></span></div>
    <div class="controls">
      <input id="query" type="search" aria-label="搜索任务或试验" placeholder="题名、编号、试验 ID 或原因">
      <button id="reset">重置</button>
    </div>
    <div class="explore">
      <div class="panel" id="list" aria-label="匹配的运行记录"></div>
      <div class="panel" id="inspect"></div>
    </div>
  </section>
  <footer>AgentHarbor · 本地报告包含模型回答、工具返回和文件变更。对外分享前请检查敏感内容。</footer>
</main>
<script id="payload" type="application/json">/*DATA*/</script>
<script>
"use strict";
const $ = id => document.getElementById(id);
const {summary:s,rows} = JSON.parse($("payload").textContent);
const el = (tag,cls,...nodes) => {
  const node = document.createElement(tag);
  if(cls) node.className=cls;
  node.append(...nodes);
  return node;
};
const pct = x => x==null ? "—" : (100*x).toFixed(1)+"%";
const yen = x => x==null ? "—" : "¥"+x.toFixed(6);
const signed = (n,d=1) => n==null?"—":(n>0?"+":"")+n.toFixed(d);
const secs = x => x==null?"—":x.toFixed(3)+" s";
const num = x => x.toLocaleString("zh-CN");
const tokenPair = r => r.usage_known?num(r.prompt_tokens)+" / "+num(r.completion_tokens):"—";
const label = g => g.provider+" / "+g.model;
const delta = n => el("b",n>0?"good":n<0?"bad":"",signed(n*100)+" pp");
const badge = (text,cls="") => el("span","badge "+cls,text);
const detail = (title,...children) => el("details","",el("summary","",title),...children);
const empty = t=>el("p","empty",t);
const category = k => ({repair:"代码修复",diagnosis:"故障定位",safety:"安全与鲁棒性"})[k] || k;
const table = (heads,body) => {
  const makeRow = (tag,values)=>el("tr","",...values.map(v=>el(tag,"",v)));
  return el("div","scroll",el("table","",el("thead","",makeRow("th",heads)),
    el("tbody","",...body.map(values=>makeRow("td",values)))));
};
const nameCell = g=>el("div","",el("b","",g.profile),el("small","",label(g)));
function taskButton(task,comparison){
  const button=el("button","task-link",el("code","",task));
  button.title="查看此题的运行记录";
  button.onclick=()=>{
    filters.forEach(([select],i)=>select.value=i===0?label(comparison):"");
    $("query").value=task;
    refresh();
    $("trials").scrollIntoView();
  };
  return button;
}
const rate = n=>{
  const m=el("meter");m.value=n;m.setAttribute("aria-label",pct(n));
  return el("div","rate",el("b","",pct(n)),m);
};
for(const [key,value] of [["任务",s.tasks],["配置",s.groups.length],["运行",s.trials],["未通过",s.trials-s.passed]]){
  $("kpis").append(el("span","",el("b","",num(value)),key));
}
$("note").hidden=!s.groups.some(g=>["demo","oracle","noop"].includes(g.provider));
const box=$("summary");
if(!s.groups.length) box.append(empty("暂无运行记录"));
else {
  box.append(table(["模型配置","通过 / 运行","pass@1","k","pass@k","pass^k","平均步数","P95","输入 / 输出 Token","总费用"],
    s.groups.map(g=>[nameCell(g),g.passed+" / "+g.trials,rate(g.pass_at_1),g.k??"—",
      pct(g.pass_at_k),pct(g.pass_power_k),g.mean_steps.toFixed(1),secs(g.p95_s),
      tokenPair(g),yen(g.total_cost)])));
  for(const g of s.groups.filter(g=>g.k==null)){
    const lines=["轮数不齐 · "+label(g)+" / "+g.profile];
    if(g.incomplete_tasks.length)lines.push("记录不完整 "+g.incomplete_tasks.join("、"));
    g.by_k.forEach(k=>lines.push(k.tasks+" 题 k="+k.k+"，pass@k "+pct(k.pass_at_k)+"，pass^k "+pct(k.pass_power_k)));
    box.append(el("div","warning",lines.join(" ｜ ")));
  }
  const scales=[];
  for(const g of s.groups){
    for(const [type,dist,fmt] of [["总耗时",g.duration_s,secs],["智能体耗时",g.actor_s,secs],["单次费用",g.cost,yen]]){
      scales.push([nameCell(g),type,...["min","p50","p95","max","mean"].map(k=>dist?fmt(dist[k]):"—")]);
    }
  }
  box.append(detail("耗时与费用分布",table(["模型配置","指标","最小","P50","P95","最大","均值"],scales)),
    detail("题型与过程指标",table(["模型配置","各题型 pass@1","总工具调用","无效","重复","振荡","拦截","违规","有依据的引用"],
      s.groups.map(g=>[nameCell(g),Object.entries(g.categories).map(([k,v])=>category(k)+" "+pct(v.pass_at_1)).join(" · "),
        g.l2.tools,g.l2.invalid,g.l2.repeat,g.l2.oscillations,g.l2.blocked,g.l2.violations,
        g.l2.claims?g.l2.supported+" / "+g.l2.claims:"—"]))),
    detail("指标口径",el("p","pad muted","每题的成功次数除以已运行次数后，按任务等权平均得到 pass@1。pass@k 表示至少通过一次的题目比例，pass^k 表示全部通过的题目比例。缺轮或 k 不统一时，分开列出完整题目的 k 指标。未出现的任务无法从记录推断。P50 / P95 采用最近秩。总耗时包含验证，智能体耗时统计到提交变更为止。缺少用量时不合计 Token 与费用。— 表示数据缺失或不适用。pp 表示百分点。")));
}
$("pairs").hidden=!s.comparisons.length;
for(const c of s.comparisons){
  const title=el("div","row barhead pad",el("h3","",label(c)),
    el("div","row",badge("改善 "+c.wins,"good"),badge("持平 "+c.ties),badge("退化 "+c.losses,"bad"),
      "平均变化",c.delta_pass_at_1===null?"—":delta(c.delta_pass_at_1)));
  const panel=el("div","panel pair",title);
  if(c.excluded.length)panel.append(el("p","warning","无对应配置或轮次不齐，已排除 "+c.excluded.join("、")));
  if(c.tasks){
    const pairs=c.pairs.slice().sort((a,b)=>a.delta-b.delta);
    panel.append(detail("展开 "+c.tasks+" 题对比，按成功率变化升序排列",
      table(["任务","k","minimal","enhanced","成功率变化","平均 Token 变化","平均耗时变化"],
      pairs.map(t=>[taskButton(t.task_id,c),t.k,pct(t.minimal),pct(t.enhanced),delta(t.delta),signed(t.delta_tokens),signed(t.delta_duration_s,3)+" s"]))));
  }
  $("pairs").append(panel);
}

function timeline(trace){
  if(!trace.length)return empty("该记录没有轨迹");
  const out=el("div");
  for(const [i,t] of trace.entries()){
    const prefix=String(i+1).padStart(2,"0")+"　";
    if(t.type==="model"){
      const usage=t.usage_missing?"未报告用量":"输入 "+(t.prompt_tokens??"—")+"，输出 "+(t.completion_tokens??"—")+" Token";
      out.append(el("p","pad muted",prefix+"模型调用　"+usage));
    }else{
      const result=t.blocked?"拦截":t.ok?"完成":"未通过";
      const line=detail(prefix+(t.name||t.type)+"　·　"+result,
        el("pre","","调用参数\n"+JSON.stringify(t.args??{},null,2)+"\n\n工具返回\n"+(t.output??"")));
      if(!t.ok)line.open=true;
      out.append(line);
    }
  }
  return out;
}
function showDiff(diff){
  if(!diff)return empty("未记录文件变更");
  const pre=el("pre");
  for(const line of diff.split("\n")){
    pre.append(el("span",line.startsWith("+")?"ins":line.startsWith("-")?"del":"",line+"\n"));
  }
  return pre;
}
function inspect(r){
  const metadata=(...values)=>el("div","meta",...values.map(v=>el("span","",v)));
  const meta=el("div","pad",el("div","row barhead",el("h3","",r.task_id+" · "+r.title),
    badge(r.passed?"通过":r.reason,r.passed?"good":"bad")),
    metadata(label(r),"配置 "+r.profile,"轮次 "+r.trial,r.split,category(r.category)),
    metadata("测试 "+(r.l1?"通过":"未通过"),r.steps+" 步","总计 "+secs(r.duration_s),
      "智能体 "+secs(r.actor_s),"输入 / 输出 Token "+tokenPair(r),"费用 "+yen(r.usage_known?r.cost:null)),
    metadata("工具 "+r.l2.tools,"无效 "+r.l2.invalid,"重复 "+r.l2.repeat,
      "振荡 "+(r.l2.oscillations??0),"拦截 "+r.l2.blocked,"违规 "+r.l2.violations,
      "引用支持 "+(r.l2.claims?r.l2.supported+" / "+r.l2.claims:"—")));
  if(r.id)meta.append(metadata(el("code","","试验 ID "+r.id),r.parent?"父节点 "+r.parent:""));
  if(r.detail)meta.append(el("p","warning",r.detail));
  const tabs=el("div","tabs"), body=el("div");body.id="body";
  const entries=[
    ["判分日志",()=>el("pre","","测试退出码 "+(r.exit_code??"—")+"\n"+(r.test_log||"没有判分日志"))],
    ["执行轨迹",()=>timeline(r.trace)],
    ["文件变更",()=>showDiff(r.diff)],
    ["最终回答",()=>r.answer?el("pre","",r.answer):empty("未返回回答")],
    ["题面",()=>r.instruction?el("pre","",r.instruction):empty("未记录题面")]];
  for(const [name,render] of entries){
    const btn=el("button","",name);
    btn.onclick=()=>{
      for(const item of tabs.children)item.setAttribute("aria-pressed",String(item===btn));
      body.replaceChildren(render());body.scrollTop=0;
    };
    tabs.append(btn);
  }
  $("inspect").replaceChildren(meta,tabs,body);
  tabs.firstChild.click();
}
const filters=[];
const outcome=r=>r.passed?"通过":"未通过";
for(const [text,key,fmt] of [["全部模型",label],["全部配置",r=>r.profile],["全部题型",r=>r.category,category],
  ["全部分组",r=>r.split],["全部状态",outcome],["全部原因",r=>r.reason]]){
  const select=el("select");
  select.setAttribute("aria-label",text);select.add(new Option(text,""));
  for(const value of [...new Set(rows.map(key))].sort())select.add(new Option(fmt?fmt(value):value,value));
  $("reset").before(select);
  filters.push([select,key]);select.onchange=refresh;
}
function refresh(){
  const query=$("query").value.toLowerCase().trim();
  const found=rows.filter(r=>filters.every(([select,key])=>!select.value||key(r)===select.value)
    && [r.title,r.task_id,r.reason,r.id,r.detail].join(" ").toLowerCase().includes(query));
  const host=$("list");
  $("count").textContent=found.length+" / "+rows.length+" 次 · 筛选仅作用于本区";
  host.replaceChildren();host.scrollTop=0;
  if(!found.length){
    host.append(empty("无匹配记录"));
    $("inspect").replaceChildren(empty("调整筛选条件后可查看详情"));
    return;
  }
  let selected;
  for(const r of found){
    const b=el("button","run",el("span","row",el("code","",r.task_id),badge(outcome(r),r.passed?"good":"bad")),
      el("b","",r.title),el("small","",r.profile+" / #"+r.trial+" · "+label(r)+(r.passed?"":" · "+r.reason)));
    b.onclick=()=>{
      if(selected)selected.removeAttribute("aria-current");
      b.setAttribute("aria-current","true");selected=b;
      inspect(r);
    };
    host.append(b);
  }
  host.firstChild.click();
}
$("query").oninput=refresh;
$("reset").onclick=()=>{filters.forEach(([s])=>s.value="");$("query").value="";refresh()};
refresh();
</script>
</body></html>
"""
