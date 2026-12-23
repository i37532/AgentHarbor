"""Load immutable teaching tasks and create fresh workspaces for each trial."""

from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath
import re
import tomllib

DEFAULT_TASKS = Path(__file__).resolve().parents[1] / "tasks"
MAX_FILE_BYTES = 1_000_000
ID = re.compile(r"[a-z][a-z0-9-]{0,63}")


def safe_name(name: str) -> str:
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name
            or name.startswith("/") or any(p in ("", ".", "..") or p.startswith(".")
                                           for p in name.split("/"))
            or PurePosixPath(name).as_posix() != name):
        raise ValueError(f"非法任务文件名 {name!r}")
    return name


def read_files(folder: Path, *, skip_state=False) -> dict[str, str]:
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"缺少目录或目录为链接 {folder}")
    files = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if "__pycache__" in path.relative_to(folder).parts:
            continue
        if skip_state and name.split("/")[0] == ".harness_state":
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"不接受链接 {name}")
        if path.is_dir():
            continue
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"只接受不超过 1 MB 的 UTF-8 常规文件 {name}")
        files[safe_name(name)] = path.read_text(encoding="utf-8")
    return files


def materialize(root: Path, files: dict[str, str]) -> None:
    # Only used with an empty, freshly created directory.
    root.mkdir(parents=True, exist_ok=False)
    for name, content in files.items():
        path = root / safe_name(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    category: str
    split: str
    timeout: int
    editable: tuple[str, ...]
    instruction: str
    initial: dict[str, str]
    solution: dict[str, str]
    tests: dict[str, str]
    digest: str

    @classmethod
    def load(cls, path: Path):
        package = read_files(path)
        try:
            meta = tomllib.loads(package["task.toml"])
            ident = meta["id"]
            editable = meta["editable"]
            category, split, timeout = meta["category"], meta["split"], meta["timeout"]
            instruction, title = package["instruction.md"].strip(), meta["title"]
        except (KeyError, tomllib.TOMLDecodeError) as exc:
            raise ValueError(f"任务 {path.name} 格式错误 {exc}") from exc
        if ident != path.name or not ID.fullmatch(ident) or not instruction or not title:
            raise ValueError(f"任务名称或题面错误 {path.name}")
        if category not in ("repair", "diagnosis", "safety") or split not in ("dev", "regression", "holdout"):
            raise ValueError(f"无效 category/split {ident}")
        if type(timeout) is not int or not 1 <= timeout <= 300:
            raise ValueError(f"无效超时 {ident}")
        def section(name):
            return {k.split("/", 1)[1]: v for k, v in package.items() if k.startswith(name + "/")}
        initial, solution, tests = section("environment"), section("solution"), section("tests")
        if (not initial or "answer.txt" in initial or "answer.txt" not in solution
                or not solution["answer.txt"].strip() or "test_solution.py" not in tests
                or not isinstance(editable, list) or len(set(editable)) != len(editable)
                or not set(editable) <= initial.keys() or not solution.keys() <= {*editable, "answer.txt"}):
            raise ValueError(f"任务 {ident} 缺少必要资产或写范围不符")
        digest = hashlib.sha256()
        for k, v in sorted(package.items()):
            digest.update((k + "\0" + v + "\0").encode())
        return cls(ident, title, category, split, timeout, tuple(editable),
                   instruction, initial, solution, tests, digest.hexdigest())

    def changes(self, workspace: Path) -> dict[str, str]:
        current = read_files(workspace, skip_state=True)
        if current.keys() != self.initial.keys():
            raise ValueError("工作区有新增或删除的文件")
        changed = {k: v for k, v in current.items() if self.initial[k] != v}
        if not changed.keys() <= set(self.editable):
            raise ValueError("写入了任务不允许修改的文件")
        return changed


def discover(root: Path = DEFAULT_TASKS, ids=None, split=None) -> list[Task]:
    if not root.is_dir():
        raise ValueError(f"找不到任务目录 {root}，可传 --task-root")
    tasks = [Task.load(p) for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith(".")
             and p.name != "__pycache__" and (not ids or p.name in ids)]
    if ids and (missing := set(ids) - {t.id for t in tasks}):
        raise ValueError(f"找不到任务 {sorted(missing)}")
    selected = [t for t in tasks if not split or t.split == split]
    if not selected:
        raise ValueError("选中的任务集为空")
    return selected
