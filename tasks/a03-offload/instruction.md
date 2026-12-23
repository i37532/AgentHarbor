# 查找当前会话的落盘证据

在内存文件表中，默认全局搜索必须继续排除 .state/ 下所有记录。指定完整 path 且给出非空 session 时，
只允许额外检索 .state/offload/<session>/ 下的本会话文本，其他会话、会话元数据仍不可见。
searchable 必须独立遵守此规则，search_text 也要正确传递显式路径和会话信息。
所有路径已经规范化，使用 POSIX 分隔符，会话名为单一标识符。保留按文件名、行号排序的所有匹配。

仅允许修改 `search.py`、`visibility.py`。保留现有公开接口，仅使用 Python 标准库。完成后简述修改。
