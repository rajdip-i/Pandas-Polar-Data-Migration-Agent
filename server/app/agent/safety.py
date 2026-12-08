"""Check a translated function before it is run.

Generated code runs on your machine, on your data, so it gets the same review a
teammate's pull request would: it must be one function with the expected name, it may
not import anything but Polars and the standard maths/date modules, it may not touch the
file system, the network or the interpreter, and it may not quietly hand the work back to
pandas (that would pass the shadow test and defeat the migration).

Things that are allowed but worth a look (a Python UDF in the hot path) come back as
warnings, not errors.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from app.core.errors import UnsafeCodeError

ALLOWED_IMPORTS = {"polars", "datetime", "math"}
FORBIDDEN_NAMES = {
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "breakpoint",
    "input",
    "exit",
    "quit",
}
FORBIDDEN_MODULES = {"os", "sys", "subprocess", "shutil", "socket", "pathlib", "pandas", "pd"}
FORBIDDEN_ATTRS = {
    "to_pandas",
    "from_pandas",
    "write_csv",
    "write_parquet",
    "write_json",
    "write_database",
    "write_excel",
    "sink_parquet",
    "sink_csv",
    "sink_ipc",
}
# Reading is only allowed in load(), and only Parquet.
READERS = {"read_parquet", "scan_parquet"}
SLOW_ATTRS = {"map_elements", "map_rows", "apply", "iter_rows", "to_dicts", "rows"}


@dataclass
class Review:
    warnings: list[str] = field(default_factory=list)


def check_function(source: str, name: str) -> Review:
    """Raise :class:`UnsafeCodeError` if ``source`` is not a safe ``def name(...)``."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise UnsafeCodeError(f"does not parse: {exc.msg} (line {exc.lineno})") from exc

    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    others = [n for n in tree.body if not isinstance(n, ast.FunctionDef | ast.Import)]
    others = [n for n in others if not isinstance(n, ast.ImportFrom)]
    if len(defs) != 1 or defs[0].name != name:
        found = ", ".join(d.name for d in defs) or "none"
        raise UnsafeCodeError(f"expected exactly one function named {name}, found: {found}")
    if others:
        raise UnsafeCodeError("only the function (and imports) may be at the top level")

    review = Review()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            modules = (
                [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
            )
            for module in modules:
                if (module or "").split(".")[0] not in ALLOWED_IMPORTS:
                    raise UnsafeCodeError(f"imports {module}; only polars, datetime, math")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                raise UnsafeCodeError(f"uses {node.id}()")
            if node.id in FORBIDDEN_MODULES:
                raise UnsafeCodeError(f"uses {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRS:
                raise UnsafeCodeError(f"calls .{node.attr}(); report steps return frames only")
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise UnsafeCodeError(f"touches {node.attr}")
            if node.attr.startswith(("read_", "scan_")) and (
                name != "load" or node.attr not in READERS
            ):
                raise UnsafeCodeError(f"calls {node.attr}(); only load() reads, and Parquet")
            if node.attr in SLOW_ATTRS:
                review.warnings.append(
                    f"uses .{node.attr}(), which runs Python per row or group and is slow"
                )
    return review
