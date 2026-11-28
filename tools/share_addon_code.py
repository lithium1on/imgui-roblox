"""Share identical statements between the two translations of an addon.

Spider emits one module initializer with a fixed indentation scheme. Keep its
prelude and local declarations intact, and choose differing statements when
the module is linked. Each branch keeps its own ABI and imports.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher


MODULE_START = "\nlocal module = (function(loc_0_)\n"
MODULE_END = "end)\n"
STATEMENT = re.compile(r"\t(?:local |return\b|if |(?:loc_\d+_|stack)[ \[,=]|\(|(?:rt_\w+|stack_release)\()")
CONTINUATION = re.compile(r"\t(?:else\b|elseif\b|end\b)")


def split_module(source: str) -> tuple[str, list[str]] | None:
    prelude, marker, body = source.partition(MODULE_START)
    if not marker or not body.endswith(MODULE_END) or "useDocking" in source:
        return None
    groups: list[list[str]] = []
    for line in body[:-len(MODULE_END)].splitlines(keepends=True):
        if STATEMENT.match(line):
            groups.append([line])
        elif groups and (line.startswith("\t\t") or not line.strip() or CONTINUATION.match(line)):
            groups[-1].append(line)
        else:
            return None
    return prelude, ["".join(lines) for lines in groups]


def share_module(master: str, docking: str) -> str | None:
    """Return a single translation, or None for an unrecognized Spider layout."""
    first, second = split_module(master), split_module(docking)
    if first is None or second is None or first[0] != second[0]:
        return None
    prelude, master_statements = first
    _, docking_statements = second
    parts = [prelude, MODULE_START.replace("loc_0_)", "loc_0_, useDocking)")]
    for op, start_master, end_master, start_docking, end_docking in SequenceMatcher(
        None, master_statements, docking_statements, autojunk=False,
    ).get_opcodes():
        a = master_statements[start_master:end_master]
        if op == "equal":
            parts.extend(a)
            continue
        b = docking_statements[start_docking:end_docking]
        if any(statement.startswith(("\tlocal ", "\treturn")) for statement in a + b):
            return None
        parts.extend(("\tif useDocking then\n", *b, "\telse\n", *a, "\tend\n"))
    parts.append(MODULE_END)
    return "".join(parts)
