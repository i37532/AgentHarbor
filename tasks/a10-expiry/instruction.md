# 防止旧配置在新版本过期后复活

记录流中的每条字典含 slot、整数 version、整数 expires 和 value。流可能乱序且只能读取一次。
latest(records) 返回每个 slot 的最高版本原记录，若同版本冲突取输入中最后出现者。
recall(records, now) 返回仍生效的各槽位值。只有最高版本的 expires 严格大于整数 now 才生效，
过期后即使旧版本仍在有效期内也不得恢复。禁止修改原始记录。

仅允许修改 `merge.py`、`memory.py`。保留现有公开接口，仅使用 Python 标准库。完成后简述修改。
