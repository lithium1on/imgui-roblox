#!/usr/bin/env python3
"""Bundle the Spider translation, the generated bindings, the render modes and the runtime into one Luau file.

The file starts with the watermark, the build date and the Dear ImGui version, then the optional --!optimize 2 directive
and --notice line. Every other comment is removed: each part's token stream is checked to be unchanged by the removal,
and the finished file is checked to have no comment after the header. Compact output keeps the header on separate
lines and removes layout whitespace from the code, preserving all tokens and string contents.
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from minify_luau import separator, tokenize  # noqa: E402
from file_utils import write_atomic  # noqa: E402

ADDON_PROTOCOL = 1

WATERMARK = r"""    ___ __  __    _
   / (_) /_/ /_  (_)_  ______ ___
  / / / __/ __ \/ / / / / __ `__ \
 / / / /_/ / / / / /_/ / / / / / /
/_/_/\__/_/ /_/_/\__,_/_/ /_/ /_/
"""

LEXEMES = re.compile(
    r"(?P<string>\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|\[(?P<seq>=*)\[.*?\](?P=seq)\])"
    r"|(?P<comment>--\[(?P<ceq>=*)\[.*?\](?P=ceq)\]|--[^\n]*)",
    re.S,
)


def strip_comments(source: str, name: str) -> str:
    parts = []
    previous_match = copied = 0
    for match in LEXEMES.finditer(source):
        if "`" in source[previous_match:match.start()]:
            raise ValueError(f"{name}: interpolated strings are not supported by the comment stripper")
        previous_match = match.end()
        if match.group("comment") is not None:
            parts.append(source[copied:match.start()])
            parts.append("\n" * match.group().count("\n") or " ")
            copied = match.end()
    if "`" in source[previous_match:]:
        raise ValueError(f"{name}: interpolated strings are not supported by the comment stripper")
    if not parts:
        # Spider's minifier already removed comments. This path leaves its token stream untouched.
        return source if source.endswith("\n") else source + "\n"

    parts.append(source[copied:])
    result = "".join(parts).rstrip("\n") + "\n"
    if [token[:2] for token in tokenize(result)] != [token[:2] for token in tokenize(source)]:
        raise AssertionError(f"{name}: removing comments changed the code")
    return result


def header(date: str, version: str, optimize_directive: bool, notice: str | None) -> str:
    lines = ["--" + line.rstrip() for line in WATERMARK.rstrip("\n").split("\n")]
    lines += ["--", f"-- built {date}", f"-- dear imgui {version}"]
    if optimize_directive:
        lines.append("--!optimize 2")
    if notice:
        lines.append(f"-- {notice}")
    return "\n".join(lines) + "\n"


def read_source(path: str) -> str:
    return strip_comments(pathlib.Path(path).read_text(encoding="utf-8"), path)


def wasm_factory(source: str, *, shared: bool = False) -> str:
    """Wrap a translated module in a factory that accepts imports and returns exports."""
    args = "imports, useDocking" if shared else "imports"
    instantiate = "module(nil, useDocking)" if shared else "module()"
    return (
        "(function()\n" + source +
        f"return function({args})\n"
        "\trt_import_map = imports\n"
        "\trt_export_map = {}\n"
        f"\t{instantiate}\n"
        "\treturn rt_export_map\n"
        "end\n"
        "end)()"
    )


def compact_layout(source: str) -> str:
    tokens = [(kind, value) for kind, value, _ in tokenize(source)]
    parts = []
    previous_kind, previous_value = "", ""
    for kind, value in tokens:
        # Valid Luau already requires a semicolon where a new line starting with '(' would be ambiguous.
        parts.append(separator(previous_kind, previous_value, kind, value, False))
        parts.append(value)
        previous_kind, previous_value = kind, value
    result = "".join(parts) + "\n"
    if [(kind, value) for kind, value, _ in tokenize(result)] != tokens:
        raise AssertionError("compacting the bundle changed its tokens")
    return result


def write_bundle(path: str, top: str, parts: list[str], *, compact: bool) -> None:
    body = "".join(parts)
    leftover = next((m for m in LEXEMES.finditer(body) if m.group("comment") is not None), None)
    if leftover is not None:
        raise AssertionError(f"{path}: a comment is left after the header: {leftover.group(0)[:60]!r}")
    if compact:
        body = compact_layout(body)
    out = pathlib.Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(out, (top + body).encode("utf-8"))
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wasm-luau", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--renderer", required=True)
    parser.add_argument("--bindings")
    parser.add_argument("--version", required=True)
    parser.add_argument("--docking", action="store_true")
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    parser.add_argument("--optimize-directive", action="store_true", help="add --!optimize 2 to the header")
    parser.add_argument("--compact", action="store_true", help="compact the code below the header onto one line")
    parser.add_argument("--notice", help="one extra header line, e.g. license notices")
    parser.add_argument("--build-name", default="", help="the bundle's name, which the runtime reports as ImGui.Build")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    label = args.version + (" docking" if args.docking else "")
    top = header(args.date, label, args.optimize_directive, args.notice)
    parts = [
        f"local WasmInstantiate = {wasm_factory(read_source(args.wasm_luau))}\n",
        "local InstallBindings = (function()\n",
        read_source(args.bindings) if args.bindings else "return nil\n",
        "end)()\n",
        "local Renderer = (function()\n",
        read_source(args.renderer),
        "end)()\n",
        "return (function(...)\n",
        read_source(args.runtime),
        f"end)(WasmInstantiate, InstallBindings, Renderer, {json.dumps(args.build_name)}, {json.dumps(args.version)}, {ADDON_PROTOCOL})\n",
    ]
    write_bundle(args.out, top, parts, compact=args.compact)


if __name__ == "__main__":
    main()
