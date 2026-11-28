#!/usr/bin/env python3
"""Bundle an addon into one Luau file: its WebAssembly side modules (one per Dear ImGui branch, translated by Spider), the
enums extracted from its headers, the shared helpers in luau/addons/common.luau and its Luau source, under the same header
and comment rules as the bundles (see bundle.py).

The file adds the protocol and Dear ImGui version to the table returned by the addon's source.
The source receives (Modules, Enums, Common): Modules = { <branch> = {
MemorySize, MemoryAlign, TableSize, Instantiate(imports) } }, which the runtime links into the running Dear ImGui context.
Common receives the signatures of the modules' exported functions, which are the same for every branch.
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from bundle import ADDON_PROTOCOL, header, read_source, wasm_factory, write_bundle  # noqa: E402
from minify_luau import minify  # noqa: E402
from share_addon_code import share_module  # noqa: E402

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def luau_table(value: dict) -> str:
    """A Luau table literal for nested dicts of numbers."""
    items = []
    for key, item in value.items():
        field = key if IDENTIFIER.match(key) else f'["{key}"]'
        items.append(f"{field} = {luau_table(item) if isinstance(item, dict) else int(item)}")
    return "{ " + ", ".join(items) + " }"


def module_sources(specs: list[str], *, compact: bool) -> tuple[list[str], dict[str, str]]:
    modules = {}
    signatures = None
    for spec in specs:
        branch, _, paths = spec.partition("=")
        luau_path, json_path, comparable_path = paths.split(",")
        info = json.loads(pathlib.Path(json_path).read_text(encoding="utf-8"))
        if signatures is not None and info["signatures"] != signatures:
            raise ValueError(f"the {branch} module's exports have different signatures")
        signatures = info["signatures"]
        modules[branch] = (luau_path, info, comparable_path)

    shared_source = None
    if compact and modules.keys() == {"master", "docking"}:
        master, docking = (modules[branch][2] for branch in ("master", "docking"))
        shared_source = share_module(read_source(master), read_source(docking))
        if shared_source is not None:
            shared_source, _, _ = minify(shared_source)
            separate_size = sum(pathlib.Path(path).stat().st_size for path, _, _ in modules.values())
            if len(shared_source.encode("utf-8")) >= separate_size:
                shared_source = None

    parts = ["local Modules = {}\n"]
    if shared_source is not None:
        parts += [
            "local function instantiate(imports, useDocking)\n",
            f"return {wasm_factory(shared_source, shared=True)}(imports, useDocking)\n",
            "end\n",
        ]
    for branch, (luau_path, info, _) in modules.items():
        parts.append(
            f"Modules.{branch} = {{ MemorySize = {info['memory_size']}, MemoryAlign = {info['memory_align']}, "
            f"TableSize = {info['table_size']}, Instantiate = function(imports)\n"
        )
        if shared_source is None:
            parts += [f"local instantiate = {wasm_factory(read_source(luau_path))}\n", "return instantiate(imports)\n"]
        else:
            parts.append(f"return instantiate(imports, {'true' if branch == 'docking' else 'false'})\n")
        parts.append("end }\n")
    return parts, signatures or {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="the addon's Luau source")
    parser.add_argument("--common", required=True, help="luau/addons/common.luau")
    parser.add_argument("--module", action="append", required=True, metavar="BRANCH=LUAU,JSON,READABLE_LUAU",
                        help="side module, link metadata, and readable translation (repeat per branch)")
    parser.add_argument("--enums", help="JSON {table: {name: value}} extracted from the addon's headers")
    parser.add_argument("--version", required=True)
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    parser.add_argument("--optimize-directive", action="store_true")
    parser.add_argument("--compact", action="store_true", help="compact the code below the header onto one line")
    parser.add_argument("--notice")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    top = header(args.date, args.version, args.optimize_directive, args.notice)
    enums = json.loads(pathlib.Path(args.enums).read_text(encoding="utf-8")) if args.enums else {}
    parts, signatures = module_sources(args.module, compact=args.compact)
    parts += [
        f"local Enums = {luau_table(enums)}\n",
        "local Signatures = { " + ", ".join(f'{name} = "{signature}"' for name, signature in sorted(signatures.items())) + " }\n",
        "local Common = (function(...)\n", read_source(args.common), "end)(Signatures)\n",
        "local Addon = (function(...)\n", read_source(args.source), "end)(Modules, Enums, Common)\n",
        f"Addon.Protocol = {ADDON_PROTOCOL}\n",
        f"Addon.ImGuiVersion = {json.dumps(args.version)}\n",
        "return Addon\n",
    ]
    write_bundle(args.out, top, parts, compact=args.compact)


if __name__ == "__main__":
    main()
