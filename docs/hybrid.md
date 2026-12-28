# Hybrid 运行说明

AgentHarbor 的 `hybrid` provider 在已有文件工具和 Docker 验收之外，使用 LangGraph 调度审批与写入，使用 GLM-Harness 处理模型推理、只读工具、上下文压缩和防循环。普通任务的可写范围仍由任务声明决定。

## 本机入口

在 AgentHarbor 根目录用 Python 3.11 虚拟环境执行 `python -m pip install -e ".[hybrid]"`。将 [GLM-Harness 0.2](https://github.com/i37532/glm-agent-harness) 克隆到相邻的 `AIandAgent` 目录，或通过 `--harness-path` 指定源码路径。

以下命令展示命令行选项并运行本地回归测试。测试采用模拟模型响应，Docker 集成用例需要单独启用。

```powershell
python -m agentharbor run --help
python -m unittest tests.test_hybrid -v
```

真实接入时，按照[模型接入](模型接入.md)准备端点和 Docker，将运行命令的 provider 改为 `--provider hybrid`。远程调用会产生费用。不要把密钥写到命令行、报告、日志或工具参数里。

## 在进程间继续任务

普通 AgentHarbor 矩阵的 `--resume` 会跳过已经完成的试验。单轮的临时工作区和数据库随试验结束而清理。需要应用层审批或进程恢复时，使用 [agentharbor.hybrid.workflow](../agentharbor/hybrid.py) 并提供独立的持久目录、相同的任务、配置、工具注册表和线程编号。

1. 由 GLM-Harness 推理和调用只读工具。连续两次读同一文件且输出相同，增强模式会提示模型。第三次相同则停止。该机制使用模型可见的文本，截断内容相同也可能触发。
2. 写调用只可单独提交。参数经注册表校验后进入图。打开 `require_approval=True` 会以 `PAUSED_FOR_APPROVAL` 停留，只有受信任的调用方可以用 `resume=True, decision=True` 批准，或用 `decision=False` 拒绝。模型回复不能授权。
3. 提交节点在 SQLite 中登记操作，再调用 `dispatch(name, args)`。写入键由线程、工具和规范化参数构成，同一线程重复同一操作只返回此前回执。需要有意执行两次同参数操作时，应在工具参数里提供不同的业务操作编号。
4. 调用方在超时、进程退出后用 `resume=True` 恢复。若写入已登记但回执尚未保存，`lookup(name, args)` 必须通过唯一业务编号查询可信记录。查到时返回确认文本，否则返回 `None` 并停在 `OUTCOME_UNKNOWN`，需要人工查账。业务写入方也应校验唯一编号。普通文件任务只支持可写白名单内的编辑，没有外部回执查询器。

一个工作流目录只给一个受信任任务使用。SQLite 图保存明文任务上下文，由调用方负责限制访问和清理。演示账本每轮隔离，只有一个可写操作，因此用 demo 引用和唯一账本条目做核对。该约束不能直接代替真实业务的收据校验。

## 实验与复核

[四框架实验](benchmarks.md)中，混合组新增 30 轮，另外三组复用同批故障条件下的 90 轮。审批决定、故障和账本均由本地测试程序控制，模型决策来自 GLM-4.7-FlashX。可以用[写入与恢复统计](../examples/experiments/write-recovery.csv)区分写入一次、重复写入和已确认完成。引擎源码变化后应使用新的输出目录。
