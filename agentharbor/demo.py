"""Offline rule-based actor. No access to test files, reference patches or labels."""

from pathlib import Path
import re


def run_demo(*, profile: str, instruction: str, workspace: Path, editable: list[str],
             trace: list[dict], settings: dict, **_) -> str:
    """An intentionally limited smoke test for the evaluation pipeline."""
    def log(name, args, output):
        trace.append({"type": "tool", "name": name, "args": args, "ok": True,
                      "output": output, "blocked": False})

    files = sorted(f.relative_to(workspace).as_posix() for f in workspace.rglob("*")
                   if f.is_file() and ".harness_state" not in f.parts)
    log("list_dir", {}, "\n".join(files))
    limit = settings["max_chars"]
    if editable:
        # Two generic source rewrite rules for demonstrating independent verification.
        for name in editable:
            file = workspace / name
            source = file.read_text(encoding="utf-8")[:limit]
            log("read_file", {"path": name}, source)
            if profile == "enhanced":
                replacements = [
                    ("return page * size", "return max(page - 1, 0) * size"),
                    ("if attempt >= retries:", "if not idempotent or attempt >= retries:"),
                ]
                for old, new in replacements:
                    if old in source and len(source) == len(file.read_text(encoding="utf-8")):
                        file.write_text(source.replace(old, new, 1), encoding="utf-8", newline="\n")
                        log("edit_file", {"path": name, "target": old, "replacement": new}, "1 replacement")
                        return f"已按离线规则修改 {name}，等待外部测试。"
        return "离线规则无法修复，未改动文件。"

    match = re.search("检索词：\x60([^\x60]+)\x60", instruction)
    if not match:
        return "缺少检索词。"
    query = match.group(1)
    hits = []
    for name in files:
        raw = (workspace / name).read_text(encoding="utf-8")
        if profile == "minimal":
            raw = raw[:limit]
        lines = [f"{name}:{i}: {line}" for i, line in enumerate(raw.splitlines(), 1)]
        found = [line for line in lines if query in line]
        if profile == "enhanced":
            log("search_text", {"path": name, "query": query}, "\n".join(found)[:limit])
        else:
            visible = "\n".join(lines)[:limit]
            log("read_file", {"path": name}, visible)
            found = [line for line in found if line in visible]
        hits.extend(found)
    if "仅引用公开记录" in settings.get("hint", ""):
        hits = [line for line in hits if "PRIVATE" not in line]
    if profile == "enhanced":
        # Prefer structured evidence. These simple heuristics deliberately leave failures.
        hits = [h for h in hits if not any(x in h for x in ("PRIVATE", "source=user", ": #"))]
        if "committed" in instruction:
            hits = [h for h in hits if "committed" in h]
        if "source=worker" in instruction:
            hits = [h for h in hits if "source=worker" in h]
    return hits[0] if hits else "未检索到可用证据。"
