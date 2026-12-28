# AgentHarbor

**用独立测试验收 Agent 的交付，用执行轨迹解释它为什么成功或失败。**

[速通学习手册](docs/速通学习手册.md) · [交互式样例报告](examples/reference/report.html) · [任务目录](docs/任务集.md) · [模型接入](docs/模型接入.md) · [裁判校准](docs/裁判校准.md) · [实测记录](docs/实验记录.md)

从一条分页修复任务开始。假设智能体返回“修好了”，进程也正常退出，你怎样验证修复覆盖了负页码、首页和末页？本项目只接收任务允许的文件变更，在全新工作区中重新执行独立测试。定位题还要核对最终引用是否真的出现在工具结果中。

当前版本包含 25 个自建合成任务、两套工具配置、独立 Docker 验证、批量调度、试验续跑、事件分叉、质量门禁和可选模型裁判。任务设计借鉴了 [Harbor](https://docs.harborframework.com/) 的工作区与验证器分离思路。项目有自己的任务契约与命令行，不兼容上游的全部任务格式。

## 真实模型实验

用 [GLM-Harness v0.2](https://github.com/i37532/glm-agent-harness) 在同一批 25 道合成题上比较四种配置，每个模型每组各跑 3 轮。DeepSeek Flash 基础组通过 66/75，增强组通过 75/75。GLM-4.7-FlashX 两组分别通过 42/75 和 50/75。

[实验设计与结果](docs/benchmarks.md) · [双模型消融](examples/experiments/profiles.csv) · [四框架对比](examples/experiments/frameworks.csv) · [故障恢复](examples/experiments/write-recovery.csv)

## 快速上手

Windows 下可双击 [demo.cmd](demo.cmd) 运行离线对照并打开 HTML 报告。无需密钥。若只想看结果，可在克隆后用浏览器打开 [examples/reference/report.html](examples/reference/report.html)。

```powershell
git clone https://github.com/i37532/AgentHarbor.git
Set-Location AgentHarbor
$py = ".\.venv\Scripts\python.exe"
& $py -m agentharbor list
& $py -m agentharbor run --sandbox local --tasks a01-pagination b01-timeout b02-attempt --out runs/first
Start-Process .\runs\first\report.html
```

新机器需 Python 3.11+。在项目根目录执行 `python -m venv .venv`，然后使用该环境中的 Python。核心运行器只用标准库。可选执行 `python -m pip install -e ".[glm]"`，得到 `agentharbor` 命令和外部 GLM-Harness 所需的 Pydantic。推荐在源码目录以可编辑模式使用，任务包与主仓库一起分发。Linux/macOS 上解释器路径为 `.venv/bin/python`。

**四种运行方式**

| provider | 输入来源 | 用途 |
|---|---|---|
| `demo`（默认） | 有限的手写规则，不联网 | 验证评测器、熟悉报告、复现失败 |
| `openai` | 支持工具调用的 Chat Completions 模型 | 用内置智能体比较工具、提示和上下文策略 |
| `glm-harness` | 本地 GLM-Harness 0.2 + 兼容模型端点 | 复用主循环，限制工具范围，独立验收真实交付 |
| `hybrid` | LangGraph + GLM-Harness + SQLite | 在图中分离模型决策和写入，通过检查点与操作记录恢复任务 |

`minimal` 和 `enhanced` 表示本项目的配置组合。真实模式下，前者读取文件并按需编辑，后者增加检索、AST 导航与额外上下文控制。两者均无任意 Shell 工具。离线模式的两套策略为教学用固定规则，详情见 [demo.py](agentharbor/demo.py)。**离线通过率不能衡量任何模型的编程能力。**

## 跑一轮完整实验

使用 `--provider hybrid` 可组合 LangGraph 和 GLM-Harness。依赖安装、命令行用法、审批与写入恢复的边界见 [Hybrid 运行说明](docs/hybrid.md)。

默认验证器使用 Docker。第一次需要启动 Linux 容器引擎并准备 Python 镜像。下列命令使用 PowerShell，假定已设置上文的 `$py`。

```powershell
docker pull python:3.11-alpine
& $py -m agentharbor validate --workers 4 --out runs/check.json
& $py -m agentharbor run --provider demo --profiles minimal enhanced --trials 3 --workers 4 --out runs/ab
& $py -m agentharbor trace runs/ab
Start-Process .\runs\ab\report.html
```

每题三轮、两种配置共 150 次。`validate` 额外跑 25 次空白和 25 次参考解。复用结果时，对同一条 `run` 命令追加 `--resume`。任务、运行代码、模型或关键参数变化时，换一个新的 `--out`。使用真实模型前先读[模型接入](docs/模型接入.md)，先跑一题估算开销，模型调用次数上界约为任务数 × 配置数 × 模型数 × 重复数 × 每次最大步数。

| 命令 | 用途 |
|---|---|
| `list` / `validate` | 列题、按分组筛选、验证任务的正负对照 |
| `run` / `report` | 运行模型或规则矩阵、从落盘结果重建报告 |
| `trace` / `fork` | 查看试验 ID 和有序事件，恢复指定事件后的文件状态并重新规划 |
| `grade` | 在 Docker 中独立复验一个 JSON 提交的 L1 结果 |
| `gate` / `evolve` | 比较开发集与回归集，受限调整提示和字符预算 |
| `judge` / `calibrate` | 辅助评价开放回答，交换位置复评，计算二元一致率和 Cohen's κ |

每个命令支持 `-h`。`run` 默认以完成整个矩阵为成功，允许题目未通过。加 `--fail-on-miss` 可用于 CI。`0` 表示命令成功，`1` 表示未达到验收条件，`2` 表示参数、调用或环境异常，`130` 表示手动中止。模型可能收费，`--resume` 会重试未完成和接口异常的试验。

## 数据怎样流动

```mermaid
flowchart LR
  A[任务包] --> B[初始工作区]
  B --> C[规则或模型执行器]
  C --> D[回答与文件变更]
  D --> E[重建工作区并运行独立测试]
  C --> F[模型可见的工具结果]
  F --> G[引用校验与过程诊断]
  E --> H[试验记录]
  G --> H
  H --> I[配对报告和回归门禁]
  H --> J[可选模型评审]
```

| 关注点 | 源码入口 |
|---|---|
| 任务格式和限制 | [tasks.py](agentharbor/tasks.py) |
| 参数与试验调度 | [cli.py](agentharbor/cli.py) · [runner.py](agentharbor/runner.py) |
| 真实模型与外部框架 | [actors.py](agentharbor/actors.py) · [llm.py](agentharbor/llm.py) |
| 独立验收、证据和裁判 | [verifier.py](agentharbor/verifier.py) · [grades.py](agentharbor/grades.py) · [judge.py](agentharbor/judge.py) |
| 报表与配置筛选 | [report.py](agentharbor/report.py) · [evolution.py](agentharbor/evolution.py) |

每个输出目录包含 `manifest.json`、`summary.json`、`trials.jsonl`、`report.md` 与 `report.html`。每个 `trials/<id>/` 另存 `result.json`、`trace.jsonl`、`change.diff` 和 `submission.json`。结果默认不纳入 Git，示例报告只包含本仓库的合成数据。真实轨迹可能含业务内容，分享前应审核。

## 测试与使用边界

```powershell
& $py -m unittest discover -s tests -v
# 本机已有 Docker 和可信的相邻 GLM-Harness 0.2 时，可运行全部集成测试
$env:AGENTHARBOR_TEST_DOCKER = '1'
$env:AGENTHARBOR_HARNESS_PATH = (Resolve-Path ..\AIandAgent).Path
& $py -m unittest discover -s tests -v
```

- [CI 配置](.github/workflows/ci.yml)运行单测、Docker 对照和五个确定性回归任务。模型使用回环模拟服务，不需要付费凭据。
- `local` 会在宿主机执行测试和被测代码，仅用于自己信任的任务。真实模型与外部 JSON 提交强制走 Docker。模型编排在宿主机上，模型只通过受限工具访问临时工作区。Docker 负责运行验收代码。
- 容器禁网、非特权运行、只读挂载、限时限资源。测试与候选 Python 模块仍处于同一验证进程，不能保证抵抗恶意代码篡改解释器。不要把系统作为不可信用户的公共代码执行服务。
- 这里的过程核验只覆盖显式行级引用和少量标记，无法自动证明任意自然语言结论。分叉重新执行后续步骤，不恢复外部服务状态或模型随机状态。配置演化是离线筛选，不修改源码或模型权重。
