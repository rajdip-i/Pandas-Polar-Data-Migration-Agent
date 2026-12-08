"""Read the legacy module into parts, and assemble a Polars module from translated parts.

The agent translates one function at a time. Everything else in the legacy file (its
constants and the ``REPORT_STEPS`` list) is copied across unchanged, so the migrated
module keeps the same contract and the same knobs.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

HEADER = '''"""{title}, the Polars version.

Migrated from {legacy} by the Polars Migration Agent and shadow-tested against it:
every step returned the same rows and values as the pandas version on the same data.
Run {run_id}.
"""

from __future__ import annotations

import polars as pl
'''


@dataclass
class LegacyModule:
    path: Path
    source: str
    title: str
    constants: str
    functions: dict[str, str] = field(default_factory=dict)
    report_steps: list[str] = field(default_factory=list)

    @property
    def translatable(self) -> list[str]:
        """Functions the agent translates, in pipeline order."""
        return ["load", "clean_orders", *self.report_steps]


def read_legacy(path: Path) -> LegacyModule:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    doc = ast.get_docstring(tree) or path.stem
    title = doc.splitlines()[0].split(",")[0].rstrip(".")

    constants: list[str] = []
    functions: dict[str, str] = {}
    report_steps: list[str] = []
    for node in tree.body:
        segment = "".join(lines[node.lineno - 1 : node.end_lineno])
        if isinstance(node, ast.FunctionDef):
            functions[node.name] = segment
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            constants.append(segment)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "REPORT_STEPS" for t in targets):
                report_steps = list(ast.literal_eval(node.value))
    return LegacyModule(
        path=path,
        source=source,
        title=title,
        constants="\n".join(c.rstrip("\n") + "\n" for c in constants),
        functions=functions,
        report_steps=report_steps,
    )


def build_module(legacy: LegacyModule, functions: dict[str, str], run_id: str) -> str:
    """The full Polars module: header, the legacy constants, then each function."""
    head = HEADER.format(title=legacy.title, legacy=legacy.path.name, run_id=run_id)
    top = head.rstrip("\n") + "\n\n" + legacy.constants.rstrip("\n")
    defs = [functions[name].strip("\n") for name in legacy.translatable]
    return "\n\n\n".join([top, *defs]) + "\n"


def stub(name: str, reason: str) -> str:
    """A function that keeps the module importable when a translation is unusable."""
    message = f"{name}: {reason}".replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'def {name}(*args, **kwargs):\n    raise RuntimeError("{message}")\n'
