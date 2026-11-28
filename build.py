#!/usr/bin/env python3
"""Dear ImGui for Roblox: set up the toolchains, build, test and benchmark, on Windows, macOS and Linux.

    python build.py setup           download Dear ImGui (master and docking), dear_bindings, the addons' libraries, Emscripten, Spider, Luau
    python build.py                 build every bundle and addon into dist/
    python build.py docking ide     build some of them (names below, without .luau)
    python build.py test            run the headless tests and the examples against every bundle
    python build.py test examples   only run the scripts in examples/ (or: test api_test --only docking)
    python build.py bench           frame time on a demo scene (--bundle, --rounds, --luau-opt)
    python build.py toolchain       compile a small C program through Emscripten, Spider and Luau
    python build.py clean           delete build/ and dist/

Bundles:
    imgui.luau           Dear ImGui (master branch) without the demo window and debug tools
    imgui_debug.luau     Dear ImGui with the demo window, metrics and debug tools
    docking.luau         Dear ImGui docking branch without the demo window and debug tools
    docking_debug.luau   docking branch with the demo window, metrics and debug tools

Addons, loaded next to any bundle with ImGui.Init({ Addons = ... }):
    ide.luau             ImGuiColorTextEdit, a code editor, as ImGui.TextEditor
    implot.luau          ImPlot, interactive plots, as ImGui.ImPlot
    imguizmo.luau        ImGuizmo, 3D move, rotate and scale handles, as ImGui.ImGuizmo
    imnodes.luau         imnodes, a node editor, as ImGui.ImNodes
    markdown.luau        imgui_markdown, Markdown text, as ImGui.Markdown
    notify.luau          ImGuiNotify, toast notifications, as ImGui.InsertNotification

Requirements: Python 3.9 or newer. The first setup also needs Rust (https://rustup.rs), because Spider is compiled from
source.
"""
from __future__ import annotations

import argparse
import datetime
import errno
import io
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / ".tools"
THIRD_PARTY = ROOT / "third_party"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
HARNESS = ROOT / "tests" / "harness"
EXAMPLES = ROOT / "examples"

sys.path[:0] = [str(ROOT / "tools"), str(HARNESS)]
import make_viewer  # noqa: E402
import wasm_info  # noqa: E402
from file_utils import write_atomic  # noqa: E402

# Dependency pins. After changing them, run setup, build and test.
IMGUI_VERSION = "1.93.1"
DEAR_BINDINGS_VERSION = "0.29"
EMSDK_VERSION = "7.0.1"
SPIDER_COMMIT = "938a6d900b17abcf482b362e13c37811497f267a"
LUAU_VERSION = "0.748"
# 1.93.1 has a docking source commit and matching metadata, but no upstream docking tag yet.
DOCKING_OVERRIDES = {
    "1.93.1": ("144727fad6ded3055d388dadc4072c9c25ee1891", "1.93.1-docking"),
}
# Addon library name -> (GitHub repository, commit)
LIBRARIES = {
    "ImGuiColorTextEdit": ("goossens/ImGuiColorTextEdit", "04fb0b5eab590701115bf47167532c1a6bb76935"),
    "implot": ("epezent/implot", "819f200639455a58b6b3d4156b70e4271aeb2d00"),  # v1.1
    "ImGuizmo": ("CedricGuillemet/ImGuizmo", "5b473bc30438dc128520b90b688745bca85c4a91"),
    "imnodes": ("Nelarius/imnodes", "2d0c280b07b2f62b120034811cc6e41251673961"),
    "imgui_markdown": ("enkisoftware/imgui_markdown", "4acbf80584753e15ea54eb271129995862daac8f"),
    "ImGuiNotify": ("TyomaVader/ImGuiNotify", "d00e45f8d6b1e094bc9288d20eb3d2840f6a7d73"),
}
LIBRARY_PATHS = {name: THIRD_PARTY / name / commit for name, (_, commit) in LIBRARIES.items()}
TEXT_EDITOR = LIBRARY_PATHS["ImGuiColorTextEdit"]
IMPLOT = LIBRARY_PATHS["implot"]
IMGUIZMO = LIBRARY_PATHS["ImGuizmo"]
IMNODES = LIBRARY_PATHS["imnodes"]
IMGUI_MARKDOWN = LIBRARY_PATHS["imgui_markdown"]
IMGUI_NOTIFY = LIBRARY_PATHS["ImGuiNotify"]
ADDON_SOURCES = ROOT / "src" / "addons"
BUNDLE_TOOLS = [ROOT / "tools" / name for name in ("bundle.py", "minify_luau.py", "file_utils.py")]
NOTICE = "Dear ImGui (c) Omar Cornut, MIT License; Spider runtime helpers, MPL-2.0"
EXE = ".exe" if os.name == "nt" else ""
EMSDK = TOOLS / f"emsdk-{EMSDK_VERSION}"
SPIDER = TOOLS / f"spider-{SPIDER_COMMIT}"
LUAU = TOOLS / f"luau-{LUAU_VERSION}"

MASTER_TAG = f"v{IMGUI_VERSION}"
DOCKING_TAG = f"{MASTER_TAG}-docking"
DOCKING_REF, DOCKING_BINDINGS_SUFFIX = DOCKING_OVERRIDES.get(IMGUI_VERSION, (DOCKING_TAG, DOCKING_TAG))
BRANCHES = {}
for key, ref, bindings_suffix, label in (
    ("master", MASTER_TAG, MASTER_TAG, IMGUI_VERSION),
    ("docking", DOCKING_REF, DOCKING_BINDINGS_SUFFIX, f"{IMGUI_VERSION} docking"),
):
    release = f"DearBindings_v{DEAR_BINDINGS_VERSION}_ImGui_{bindings_suffix}"
    BRANCHES[key] = {
        "ref": ref,
        "imgui": THIRD_PARTY / "imgui-sources" / ref,
        "bindings": THIRD_PARTY / "binding-metadata" / release / "dcimgui.json",
        "release": release,
        "label": label,
    }
# Without the demo window and debug tools; these bindings have no definition left to link against
LEAN_CFLAGS = ["-DIMGUI_DISABLE_DEMO_WINDOWS", "-DIMGUI_DISABLE_DEBUG_TOOLS"]
LEAN_EXCLUDE = ["ImGui_ShowFontSelector", "ImGui_DebugTextEncoding", "ImGui_DebugFlashStyleColor"]

VARIANTS = {
    "imgui": {"branch": "master", "debug": False},
    "imgui_debug": {"branch": "master", "debug": True},
    "docking": {"branch": "docking", "debug": False},
    "docking_debug": {"branch": "docking", "debug": True},
}

# An addon is C++ built into a position-independent WebAssembly side module per Dear ImGui branch, plus the Luau that
# wraps it. The runtime links the module into the running context (see "Addons" in luau/runtime.luau); every bundle
# exports the Dear ImGui symbols the addons import.
# Optional keys: "flags" (extra compiler flags), "config" (Dear ImGui user config header, default imconfig_roblox.h) and
# "enums" ((header, prefixes): C enums of the header become Luau tables, e.g. ImPlotFlags_ -> Enums.Flags).
ADDONS = {
    "ide": {
        "sources": [TEXT_EDITOR / "TextEditor.cpp", ADDON_SOURCES / "text_editor.cpp"],
        "includes": [TEXT_EDITOR],
        "luau": ROOT / "luau" / "addons" / "ide.luau",
        "notice": "ImGuiColorTextEdit (c) Johan A. Goossens, MIT License; Spider runtime helpers, MPL-2.0",
        "tests": ["text_editor_test"],
    },
    "implot": {
        "sources": [IMPLOT / "implot.cpp", IMPLOT / "implot_items.cpp", ADDON_SOURCES / "implot.cpp"],
        "includes": [IMPLOT],
        "flags": ["-DIMPLOT_CUSTOM_NUMERIC_TYPES=(double)"],  # Luau numbers are doubles: one instantiation per plot type
        "enums": (IMPLOT / "implot.h", ["ImPlot", "Im"]),
        "luau": ROOT / "luau" / "addons" / "implot.luau",
        "notice": "ImPlot (c) Evan Pezent, MIT License; Spider runtime helpers, MPL-2.0",
        "tests": ["implot_test"],
    },
    "imguizmo": {
        "sources": [IMGUIZMO / "src" / "ImGuizmo.cpp", ADDON_SOURCES / "imguizmo.cpp"],
        "includes": [IMGUIZMO / "src"],
        "luau": ROOT / "luau" / "addons" / "imguizmo.luau",
        "notice": "ImGuizmo (c) Cedric Guillemet, MIT License; Spider runtime helpers, MPL-2.0",
        "tests": ["imguizmo_test"],
    },
    "imnodes": {
        "sources": [IMNODES / "imnodes.cpp", ADDON_SOURCES / "imnodes.cpp"],
        "includes": [IMNODES, ADDON_SOURCES / "imnodes"],
        "config": "imconfig_imnodes.h",
        "enums": (IMNODES / "imnodes.h", ["ImNodes"]),
        "luau": ROOT / "luau" / "addons" / "imnodes.luau",
        "notice": "imnodes (c) Johann Muszynski, MIT License; Spider runtime helpers, MPL-2.0",
        "tests": ["imnodes_test"],
    },
    "markdown": {
        "sources": [ADDON_SOURCES / "markdown.cpp"],
        "includes": [IMGUI_MARKDOWN],
        "enums": (IMGUI_MARKDOWN / "imgui_markdown.h", ["ImGuiMarkdown"]),
        "luau": ROOT / "luau" / "addons" / "markdown.luau",
        "notice": "imgui_markdown (c) Juliette Foucaut and Doug Binks, zlib License; Spider runtime helpers, MPL-2.0",
        "tests": ["markdown_test"],
    },
    "notify": {
        "sources": [ADDON_SOURCES / "notify.cpp"],
        # The icon header stand-in comes first; toasts go in the main viewport's corner on both branches
        "includes": [ADDON_SOURCES / "notify", IMGUI_NOTIFY / "unixExample" / "backends"],
        "flags": ["-DNOTIFY_RENDER_OUTSIDE_MAIN_WINDOW=false"],
        "luau": ROOT / "luau" / "addons" / "notify.luau",
        "notice": "ImGuiNotify (c) Patrick and TyomaVader, MIT License; Spider runtime helpers, MPL-2.0",
        "tests": ["notify_test"],
    },
}
# Compiled into every addon module next to its sources
ADDON_SUPPORT = [ADDON_SOURCES / "addon_support.cpp", ROOT / "src" / "rbx_libc.cpp"]
ADDON_EXPORT = re.compile(r"RBX_EXPORT [^(]*?\b(rbx_\w+)\(")
# Emscripten libraries linked into addon modules; malloc and free come from the bundle
PIC_LIBRARIES = ["libc++-noexcept", "libc++abi-noexcept", "libc"]

COMMON_TESTS = [
    "api_test", "api_guide_test", "render_modes_test", "init_options_test", "input_test", "shape_detection_test",
    "measure_test", "text_metrics_test", "shutdown_test", "studio_test", "touch_input_test",
]
DEBUG_TESTS = ["help_section_test", "demo_stress_test"]  # need the demo window
DOCKING_TESTS = ["docking_test"]
# share_test runs two scripts, each with its own copy of a bundle: a second bundle with nothing new joins the first, one
# with more takes over (windows, styles, fonts and addon objects included), and bundles that each lack something the
# other has stay separate
SHARE_PAIRS = [
    ("imgui", "imgui"), ("imgui_debug", "imgui"), ("imgui", "docking_debug"), ("docking", "imgui"),
    ("docking", "imgui_debug"), ("docking_debug", "docking_debug"),
]
# The lines examples load bundles and addons with; the test runs the example against those files from dist/
EXAMPLE_LOAD = re.compile(
    r'loadstring\(game:HttpGet\("https://github\.com/lithium1on/imgui-roblox/releases/latest/download/(\w+)\.luau"\)\)\(\)'
)

class BuildError(Exception):
    pass


@contextmanager
def workspace_writer():
    """Keep two build commands from assigning different inputs to the same output files."""
    TOOLS.mkdir(parents=True, exist_ok=True)
    with (TOOLS / "build.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise BuildError("another command is changing the toolchains or build outputs in this checkout") from None
            raise
        yield


def step(message: str) -> None:
    print(f"== {message}", flush=True)


def run(command, **kwargs) -> subprocess.CompletedProcess:
    command = [str(part) for part in command]
    try:
        return subprocess.run(command, check=True, **kwargs)
    except FileNotFoundError as error:
        raise BuildError(f"cannot run {command[0]}: {error}") from None
    except subprocess.CalledProcessError as error:
        raise BuildError(f"exit code {error.returncode}: {' '.join(command)}") from None


def read(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def relative(path: Path) -> str:
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)


def bundle_path(name: str) -> Path:
    return DIST / f"{name}.luau"


def tests_for(name: str) -> list[str]:
    variant = VARIANTS[name]
    tests = list(COMMON_TESTS)
    if variant["debug"]:
        tests += DEBUG_TESTS
    if variant["branch"] == "docking":
        tests += DOCKING_TESTS
    return tests


# ---------------------------------------------------------------------------------------------------------------- setup

def download(url: str) -> bytes:
    print(f"   downloading {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "imgui-roblox-build"})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return response.read()
    except OSError as error:
        raise BuildError(f"download failed: {url}: {error}") from None


def extract_archive(data: bytes, destination: Path) -> None:
    """Extracts a GitHub source archive (a single top-level folder) as `destination`."""
    if destination.exists():
        raise BuildError(f"{relative(destination)} exists but is incomplete: delete it and run setup again")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(temp)
        entries = list(Path(temp).iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            raise BuildError(f"unexpected archive layout for {relative(destination)}")
        shutil.move(str(entries[0]), str(destination))


def em_tool(name: str) -> Path:
    return EMSDK / "upstream" / "emscripten" / f"{name}.py"


def pic_library(name: str) -> Path:
    return EMSDK / "upstream" / "emscripten" / "cache" / "sysroot" / "lib" / "wasm32-emscripten" / "pic" / f"{name}.a"


def spider_binary() -> Path:
    return SPIDER / "target" / "release" / f"spider-cli{EXE}"


def luau_binary() -> Path:
    return LUAU / f"luau{EXE}"


def find_cargo() -> str | None:
    found = shutil.which("cargo")
    if found:
        return found
    candidate = Path.home() / ".cargo" / "bin" / f"cargo{EXE}"
    return str(candidate) if candidate.exists() else None


def setup_imgui() -> None:
    for branch in BRANCHES.values():
        target = branch["imgui"]
        ref = branch["ref"]
        if (target / "imgui.cpp").exists():
            print(f"   Dear ImGui {branch['label']}: {relative(target)} is ready")
            continue
        step(f"Dear ImGui {branch['label']}")
        extract_archive(download(f"https://github.com/ocornut/imgui/archive/{ref}.zip"), target)


def setup_dear_bindings() -> None:
    for branch in BRANCHES.values():
        target = branch["bindings"]
        if target.exists():
            print(f"   dear_bindings for {branch['label']}: {relative(target)} is ready")
            continue
        step(f"dear_bindings metadata ({branch['release']})")
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/dearimgui/dear_bindings/releases/download/{branch['release']}/dcimgui.json"
        write_atomic(target, download(url))


def setup_libraries() -> None:
    for folder, (repository, commit) in LIBRARIES.items():
        target = LIBRARY_PATHS[folder]
        if target.is_dir():
            print(f"   {folder}: {relative(target)} is ready")
            continue
        step(f"{folder} {commit[:8]}")
        extract_archive(download(f"https://github.com/{repository}/archive/{commit}.zip"), target)


def setup_emscripten() -> None:
    target = EMSDK
    if not (target / "emsdk.py").exists():
        step("Emscripten SDK manager")
        data = download(f"https://github.com/emscripten-core/emsdk/archive/refs/tags/{EMSDK_VERSION}.zip")
        extract_archive(data, target)
    if em_tool("em++").exists() and (target / ".emscripten").exists():
        print(f"   Emscripten: {relative(target)} is ready")
        return
    step(f"Emscripten {EMSDK_VERSION} (downloads the compiler, about 1 GB, the first time)")
    run([sys.executable, target / "emsdk.py", "install", EMSDK_VERSION], cwd=target)
    run([sys.executable, target / "emsdk.py", "activate", EMSDK_VERSION], cwd=target)


def setup_pic_libraries() -> None:
    missing = [name for name in PIC_LIBRARIES if not pic_library(name).exists()]
    if not missing:
        print("   Emscripten libraries for addons are ready")
        return
    step("Emscripten's C and C++ libraries for addons (position-independent, a minute)")
    run([sys.executable, em_tool("embuilder"), "build", *missing, "--pic"], env=emscripten_env())


def setup_spider() -> None:
    if spider_binary().exists():
        print(f"   Spider: {relative(spider_binary())} is ready")
        return
    source = SPIDER
    if not (source / "Cargo.toml").exists():
        step(f"Spider {SPIDER_COMMIT[:8]} (source)")
        extract_archive(download(f"https://github.com/SovereignSatellite/Spider/archive/{SPIDER_COMMIT}.zip"), source)
    cargo = find_cargo()
    if cargo is None:
        raise BuildError(
            "Spider is compiled from source and needs Rust. Install it from https://rustup.rs, "
            "open a new terminal and run python build.py setup again."
        )
    step("compiling Spider (a few minutes the first time)")
    run([cargo, "build", "--release", "-p", "spider-cli"], cwd=source)


def setup_luau() -> None:
    if luau_binary().exists():
        print(f"   Luau: {relative(luau_binary())} is ready")
        return
    system = {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "ubuntu")
    step(f"Luau {LUAU_VERSION} (runs the tests)")
    target = LUAU
    target.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/luau-lang/luau/releases/download/{LUAU_VERSION}/luau-{system}.zip"
    with zipfile.ZipFile(io.BytesIO(download(url))) as archive:
        archive.extractall(target)
    for name in ("luau", "luau-analyze"):
        path = target / f"{name}{EXE}"
        if path.exists():
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if not luau_binary().exists():
        raise BuildError(f"the Luau archive has no luau{EXE}")


def command_setup(args) -> int:
    setup_imgui()
    setup_dear_bindings()
    setup_libraries()
    setup_emscripten()
    setup_pic_libraries()
    setup_spider()
    setup_luau()
    print("Toolchains ready: run python build.py")
    return 0


# ---------------------------------------------------------------------------------------------------------------- build

def require(paths: list[Path]) -> None:
    missing = [relative(path) for path in paths if not path.exists()]
    if missing:
        raise BuildError(f"missing {', '.join(missing)}: run python build.py setup first")


def require_compilers() -> None:
    require([em_tool("em++"), EMSDK / ".emscripten", spider_binary()])


def emscripten_env() -> dict:
    env = dict(os.environ)
    env["EM_CONFIG"] = str(EMSDK / ".emscripten")
    return env


def size(path: Path) -> str:
    return f"{path.stat().st_size / 1e6:.2f} MB"


def file_state(paths: list[Path]) -> dict:
    state = {}
    for path in sorted(set(paths)):
        stat = path.stat()
        state[relative(path)] = [stat.st_mtime_ns, stat.st_size]
    return state


def compiler_inputs() -> list[Path]:
    binaries = EMSDK / "upstream" / "bin"
    return [em_tool("em++"), EMSDK / ".emscripten", *(binaries / f"{name}{EXE}" for name in ("clang", "wasm-ld", "wasm-opt"))]


def cxx_headers(directories: list[Path]) -> list[Path]:
    return [path for directory in directories for path in directory.rglob("*") if path.suffix in {".h", ".hpp", ".inl"}]


def cached_build(record: Path, inputs: dict, outputs: list[Path]) -> dict | None:
    try:
        info = json.loads(read(record))
        if isinstance(info, dict) and info.get("inputs") == inputs and info.get("outputs") == file_state(outputs):
            return info
    except (FileNotFoundError, ValueError):
        pass
    return None


def record_build(record: Path, inputs: dict, outputs: list[Path], **metadata) -> dict:
    info = {"inputs": inputs, "outputs": file_state(outputs), **metadata}
    write_atomic(record, json.dumps(info, indent=1).encode("utf-8"))
    return info


def translate(wasm: Path, out_stem: Path, args) -> Path:
    """WebAssembly -> Luau with Spider, then the optimizer and (unless --no-minify) the minifier. Returns the Luau file."""
    tools = ROOT / "tools"
    raw = out_stem.with_suffix(".luau")
    result = out_stem.with_suffix(".opt.luau")
    record = result.with_suffix(".json")
    command = [spider_binary(), "compile", "-O3", wasm]
    inputs = {"command": list(map(str, command)), "files": file_state([wasm, spider_binary(), tools / "optimize_luau.py"])}
    if cached_build(record, inputs, [result]) is None:
        step("translating to Luau")
        with open(raw, "wb") as output:
            run(command, stdout=output)
        print(f"   {size(raw)}")
        step("optimizing Spider's output")
        run([sys.executable, tools / "optimize_luau.py", raw, result])
        record_build(record, inputs, [result])
    else:
        step("reusing translated Luau")
    if not args.minify:
        return result

    minified = out_stem.with_suffix(".min.luau")
    record = minified.with_suffix(".json")
    inputs = file_state([result, tools / "minify_luau.py"])
    if cached_build(record, inputs, [minified]) is None:
        step("minifying")
        run([sys.executable, tools / "minify_luau.py", result, minified])
        record_build(record, inputs, [minified])
    return minified


def addon_dir(name: str, branch_key: str) -> Path:
    return BUILD / "addons" / name / branch_key


def build_addon_module(name: str, branch_key: str, args) -> dict:
    """Build an addon's side module for one branch and return its import and export metadata."""
    addon = ADDONS[name]
    branch = BRANCHES[branch_key]
    work = addon_dir(name, branch_key)
    info_path = work / "module.json"
    wasm = work / "module.wasm"
    # Assertion paths should use the same spelling in both branch translations.
    flags = [
        "-std=c++17", "-DNDEBUG", "-fno-exceptions", "-fno-rtti", "-Oz",
        "-fPIC", "-fvisibility=hidden", "-fvisibility-inlines-hidden",
        f"-ffile-prefix-map={branch['imgui']}=imgui",
        *(f"-I{path}" for path in addon["includes"]), f"-I{branch['imgui']}", f"-I{ROOT / 'src'}", f"-I{ADDON_SOURCES}",
        f'-DIMGUI_USER_CONFIG="{addon.get("config", "imconfig_roblox.h")}"', *addon.get("flags", []),
    ]
    sources = [*addon["sources"], *ADDON_SUPPORT]
    objects = [work / f"{source.parent.name}_{source.stem}.o" for source in sources]
    compiler = [sys.executable, em_tool("em++")]
    exports = sorted({symbol for source in addon["sources"] for symbol in ADDON_EXPORT.findall(read(source))})
    libraries = [pic_library(library) for library in PIC_LIBRARIES]
    link = [
        *compiler, *objects, "-Oz", "-sSIDE_MODULE=2", "-Wl,-Bsymbolic",
        "-sEXPORTED_FUNCTIONS=" + ",".join(f"_{symbol}" for symbol in exports),
        *libraries, "-o", wasm,
    ]
    headers = [ROOT / "src", ADDON_SOURCES, *addon["includes"], branch["imgui"]]
    inputs = {
        "compile_flags": flags, "link": list(map(str, link)),
        "files": file_state([*sources, *cxx_headers(headers), *libraries, *compiler_inputs(), ROOT / "tools" / "wasm_info.py"]),
    }
    info = cached_build(info_path, inputs, [wasm])
    if info is None:
        print(f"=== {name} addon module, {branch_key} branch", flush=True)
        work.mkdir(parents=True, exist_ok=True)
        env = emscripten_env()
        step("compiling (-Oz, position-independent)")
        for source, obj in zip(sources, objects):
            run([*compiler, "-c", source, *flags, "-o", obj], env=env)
        step("linking the side module")
        run(link, env=env)
        print(f"   {size(wasm)}")
        module = wasm_info.read_module(wasm)
        info = record_build(
            info_path, inputs, [wasm],
            memory_size=module["memory_size"], memory_align=module["memory_align"], table_size=module["table_size"],
            imports=[list(entry) for entry in module["imports"]], exports=[entry[0] for entry in module["exports"]],
            signatures={symbol: module["signatures"][symbol] for symbol in exports},
        )
    else:
        print(f"   {name} module for the {branch_key} branch is up to date", flush=True)
    translate(wasm, work / "module", args)
    return info


LINKING_IMPORTS = {"memory", "__indirect_function_table", "__stack_pointer", "__memory_base", "__table_base"}


def addon_symbols(info: dict) -> list[str]:
    """Symbols an addon module expects the bundle to export: Dear ImGui functions and data, malloc, and the like."""
    own = set(info["exports"])
    wanted = set()
    for module, symbol, kind in info["imports"]:
        if module in ("GOT.mem", "GOT.func") or (module == "env" and kind == "func"):
            if symbol not in own:
                wanted.add(symbol)
    return sorted(wanted)


def runtime_host_imports() -> dict[str, set[str]]:
    """The WebAssembly imports luau/runtime.luau implements, by module."""
    imports: dict[str, set[str]] = {"env": set(), "wasi_snapshot_preview1": set()}
    for space, symbol in re.findall(r"\b(env|wasi)\.(\w+)\s*=\s*Closure", read(ROOT / "luau" / "runtime.luau")):
        imports["env" if space == "env" else "wasi_snapshot_preview1"].add(symbol)
    return imports


def check_addon_imports(addons: dict[str, dict], bundle_wasm: Path) -> None:
    exported = {entry[0] for entry in wasm_info.read_module(bundle_wasm)["exports"]}
    host = runtime_host_imports()
    for name, info in addons.items():
        own = set(info["exports"])
        missing = []
        for module, symbol, _ in info["imports"]:
            if (module == "env" and symbol in LINKING_IMPORTS) or symbol in exported or symbol in own:
                continue
            if symbol in host.get(module, ()):
                continue
            missing.append(f"{module}.{symbol}")
        if missing:
            raise BuildError(f"the {name} addon imports what this bundle does not provide: {', '.join(missing[:20])}")


def build_variant(name: str, args, addon_modules: dict[str, dict]) -> None:
    variant = VARIANTS[name]
    branch = BRANCHES[variant["branch"]]
    build = BUILD / name
    gen = build / "gen"
    gen.mkdir(parents=True, exist_ok=True)
    out = bundle_path(name)
    imgui = branch["imgui"]
    tools = ROOT / "tools"
    cflags = [] if variant["debug"] else LEAN_CFLAGS
    excluded = [] if variant["debug"] else LEAN_EXCLUDE
    print(f"=== {name} -> {relative(out)}", flush=True)

    bindings_tool = tools / "gen_bindings.py"
    bindings_cpp, bindings_luau = gen / "imgui_bindings.cpp", gen / "bindings.luau"
    bindings_command = [
        sys.executable, bindings_tool, "--json", branch["bindings"],
        "--out-cpp", bindings_cpp, "--out-luau", bindings_luau, "--exclude", ",".join(excluded),
        "--expect-version", IMGUI_VERSION,
    ]
    binding_sources = [bindings_tool, tools / "file_utils.py", branch["bindings"]]
    bindings_inputs = {"command": list(map(str, bindings_command)), "files": file_state(binding_sources)}
    bindings_record = gen / "bindings.json"
    if cached_build(bindings_record, bindings_inputs, [bindings_cpp, bindings_luau]) is None:
        step("generating bindings")
        run(bindings_command)
        record_build(bindings_record, bindings_inputs, [bindings_cpp, bindings_luau])

    # What addon modules link against: the stack pointer, a function table they can add to, memalign for their data,
    # and the symbols they import
    addon_exports = sorted({symbol for info in addon_modules.values() for symbol in addon_symbols(info)})
    sources = [ROOT / "src" / file for file in ("imgui_rbx.cpp", "rbx_libc.cpp", "rbx_stbtt_stubs.cpp")]
    sources += [imgui / file for file in ("imgui.cpp", "imgui_draw.cpp", "imgui_widgets.cpp", "imgui_tables.cpp", "imgui_demo.cpp")]
    sources.append(bindings_cpp)
    wasm = build / "imgui.wasm"
    compile_command = [
        sys.executable, em_tool("em++"), *sources,
        "-std=c++17", *args.opt.split(), "-DNDEBUG", "-fno-exceptions", "-fno-rtti",
        f"-I{imgui}", f"-I{ROOT / 'src'}", '-DIMGUI_USER_CONFIG="imconfig_roblox.h"', *cflags,
        "-sSTANDALONE_WASM", "--no-entry",
        "-sEXPORTED_FUNCTIONS=_malloc,_free,_memalign,_emscripten_stack_get_current,__emscripten_stack_restore",
        "-sALLOW_MEMORY_GROWTH=1", "-sINITIAL_MEMORY=16777216", "-sSTACK_SIZE=1048576",
        "-sFILESYSTEM=0", "-sSUPPORT_LONGJMP=0",
        "-Wl,--export=__stack_pointer", "-Wl,--growable-table", *(f"-Wl,--export-if-defined={symbol}" for symbol in addon_exports),
        "-o", wasm,
    ]
    native_inputs = {
        "command": list(map(str, compile_command)),
        "files": file_state([*sources, *cxx_headers([imgui, ROOT / "src"]), *compiler_inputs()]),
    }
    native_record = build / "native.json"
    if cached_build(native_record, native_inputs, [wasm]) is None:
        step(f"compiling to WebAssembly ({args.opt})")
        run(compile_command, env=emscripten_env())
        print(f"   {size(wasm)}")
        record_build(native_record, native_inputs, [wasm])
    else:
        step("reusing compiled WebAssembly")
    check_addon_imports(addon_modules, wasm)

    wasm_luau = translate(wasm, build / "imgui_wasm", args)

    runtime, renderer = ROOT / "luau" / "runtime.luau", ROOT / "luau" / "renderer.luau"
    command = [
        sys.executable, tools / "bundle.py", "--wasm-luau", wasm_luau,
        "--runtime", runtime, "--renderer", renderer,
        "--bindings", bindings_luau, "--version", IMGUI_VERSION, "--date", args.date,
        "--notice", NOTICE, "--build-name", name, "--out", out,
    ]
    if variant["branch"] == "docking":
        command.append("--docking")
    if args.optimize_directive:
        command.append("--optimize-directive")
    if args.minify:
        command.append("--compact")
    bundle_inputs = {
        "command": list(map(str, command)), "files": file_state([*BUNDLE_TOOLS, wasm_luau, runtime, renderer, bindings_luau]),
    }
    bundle_record = build / "bundle.json"
    if cached_build(bundle_record, bundle_inputs, [out]) is None:
        step("bundling")
        run(command)
        record_build(bundle_record, bundle_inputs, [out])
    else:
        step("bundle is up to date")


def extract_enums(header: Path, prefixes: list[str]) -> dict[str, dict[str, int]]:
    """The header's C enums as {table: {name: value}}: enum ImPlotFlags_ { ImPlotFlags_NoTitle = 1 << 0 } with prefix
    ImPlot becomes {"Flags": {"NoTitle": 1}}. Values may name Dear ImGui's constants (ImPlotCond_Once = ImGuiCond_Once);
    entries whose value isn't a constant expression are left out."""
    known: dict[str, int] = {}
    enum_tables(BRANCHES["master"]["imgui"] / "imgui.h", [], known)
    return enum_tables(header, prefixes, known)


def enum_tables(header: Path, prefixes: list[str], known: dict[str, int]) -> dict[str, dict[str, int]]:
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", read(header), flags=re.S)
    tables: dict[str, dict[str, int]] = {}
    for enum_name, body in re.findall(r"\benum\s+(\w+)\s*\{(.*?)\}", text, flags=re.S):
        base = enum_name.rstrip("_")
        table = next((base[len(prefix):] for prefix in prefixes if base.startswith(prefix) and len(base) > len(prefix)), base)
        entries: dict[str, int] = {}
        next_value = 0
        for item in body.split(","):
            key, _, expression = (part.strip() for part in item.partition("="))
            if not re.fullmatch(r"\w+", key):
                continue
            if expression:
                try:
                    value = int(eval(re.sub(r"\b(\d+)[uUlL]+\b", r"\1", expression), {"__builtins__": {}}, known))  # noqa: S307
                except Exception:
                    continue
            else:
                value = next_value
            known[key] = value
            next_value = value + 1
            entries[key[len(enum_name):] if key.startswith(enum_name) else key] = value
        tables[table] = entries
    return tables


def build_addon(name: str, args) -> None:
    addon = ADDONS[name]
    out = bundle_path(name)
    print(f"=== {name} -> {relative(out)}", flush=True)
    bundler, common = ROOT / "tools" / "bundle_addon.py", ROOT / "luau" / "addons" / "common.luau"
    sources = [*BUNDLE_TOOLS, bundler, bundler.with_name("share_addon_code.py"), common, addon["luau"]]
    command = [
        sys.executable, bundler, "--source", addon["luau"], "--common", common,
        "--version", IMGUI_VERSION, "--date", args.date, "--notice", addon["notice"], "--out", out,
    ]
    enums = addon.get("enums")
    work = BUILD / "addons" / name
    enums_path = work / "enums.json"
    if enums is not None:
        sources.append(enums[0])
        command += ["--enums", enums_path]
    for branch_key in BRANCHES:
        branch_dir = addon_dir(name, branch_key)
        readable = branch_dir / "module.opt.luau"
        module = branch_dir / "module.min.luau" if args.minify else readable
        symbols = branch_dir / "module.json"
        sources += [module, symbols, readable]
        command += ["--module", f"{branch_key}={module},{symbols},{readable}"]
    if args.optimize_directive:
        command.append("--optimize-directive")
    if args.minify:
        command.append("--compact")
    inputs = {"command": list(map(str, command)), "files": file_state(sources), "enum_prefixes": enums[1] if enums else []}
    record = work / "bundle.json"
    if cached_build(record, inputs, [out]) is not None:
        step("bundle is up to date")
        return
    if enums is not None:
        write_atomic(enums_path, json.dumps(extract_enums(*enums), indent=1).encode("utf-8"))
    step("bundling")
    run(command)
    record_build(record, inputs, [out])


def selected_targets(names: list[str]) -> tuple[list[str], list[str]]:
    names = [name for name in names if name != "all"] or [*VARIANTS, *ADDONS]
    unknown = [name for name in names if name not in VARIANTS and name not in ADDONS]
    if unknown:
        raise BuildError(f"unknown bundle {', '.join(unknown)} (expected {', '.join([*VARIANTS, *ADDONS])})")
    return [name for name in names if name in VARIANTS], [name for name in names if name in ADDONS]


def selected_variants(names: list[str]) -> list[str]:
    names = [name for name in names if name != "all"] or list(VARIANTS)
    unknown = [name for name in names if name not in VARIANTS]
    if unknown:
        raise BuildError(f"unknown bundle {', '.join(unknown)} (expected {', '.join(VARIANTS)})")
    return names


def command_build(args) -> int:
    variants, addons = selected_targets(args.variants)
    require_compilers()
    branches = [key for key in BRANCHES if addons or any(VARIANTS[name]["branch"] == key for name in variants)]
    require([BRANCHES[key]["imgui"] / "imgui.cpp" for key in branches])
    require([BRANCHES[VARIANTS[name]["branch"]]["bindings"] for name in variants])
    require([path for addon in ADDONS.values() for path in addon["sources"]])
    started = time.time()
    # Every bundle exports what the addons import, so addon modules are built first
    setup_pic_libraries()
    modules = {(addon, key): build_addon_module(addon, key, args) for addon in ADDONS for key in branches}
    for name in variants:
        build_variant(name, args, {addon: modules[(addon, VARIANTS[name]["branch"])] for addon in ADDONS})
    for name in addons:
        build_addon(name, args)
    print(f"Built in {time.time() - started:.0f} s:")
    for name in [*variants, *addons]:
        print(f"   {relative(bundle_path(name)):<24} {size(bundle_path(name))}")
    return 0


# ---------------------------------------------------------------------------------------------------------------- tests

def find_luau(explicit: str | None) -> str:
    for candidate in (explicit, os.environ.get("LUAU"), luau_binary() if luau_binary().exists() else None, shutil.which("luau")):
        if candidate:
            return str(candidate)
    raise BuildError("no Luau CLI found: run python build.py setup, or pass --luau PATH")


def run_luau(name: str, source: str, luau: str, flags: list[str]) -> tuple[int, str]:
    """Runs Luau source with the CLI; writes build/test/<name>.run.luau, .out.txt and a replay .html."""
    test_dir = BUILD / "test"
    test_dir.mkdir(parents=True, exist_ok=True)
    run_path = test_dir / f"{name}.run.luau"
    run_path.write_bytes(source.encode("utf-8"))
    try:
        process = subprocess.run([luau, *flags, str(run_path)], capture_output=True)
    except FileNotFoundError:
        raise BuildError(f"cannot run the Luau CLI at {luau}") from None
    output = (process.stdout + process.stderr).decode("utf-8", "replace").replace("\r\n", "\n")
    out_path = test_dir / f"{name}.out.txt"
    out_path.write_bytes(output.encode("utf-8"))
    make_viewer.write_viewer(out_path, test_dir / f"{name}.html")
    return process.returncode, output


def require_bundle(bundle: Path) -> None:
    if not bundle.exists():
        raise BuildError(f"{relative(bundle)} is missing: run python build.py first")


def addon_prelude(addons: list[str]) -> str:
    """Loads addons from dist/ as ImGuiAddons.<name>, as a script's loadstring would."""
    parts = ["\nImGuiAddons = {}\n"]
    for name in addons:
        require_bundle(bundle_path(name))
        parts.append(f"ImGuiAddons.{name} = (function(...)\n" + read(bundle_path(name)) + "\nend)()\n")
    return "".join(parts)


def run_harness(script: Path, bundle: Path, tag: str, luau: str, flags: list[str], addons: list[str] = ()) -> tuple[int, str]:
    """Runs a tests/harness script against a bundle (and addons)."""
    require_bundle(bundle)
    source = (
        read(HARNESS / "mock_env.luau") + read(HARNESS / "widgets_ui.luau") + addon_prelude(list(addons))
        + "\nImGuiBundle = (function(...)\n" + read(bundle) + "\nend)()\n" + read(script)
    )
    return run_luau(script.stem + tag, source, luau, flags)


def run_example(path: Path, bundle_name: str, addons: list[str], luau: str) -> tuple[int, str]:
    """Runs a script from examples/ against its bundle and addons, with stand-ins for Roblox services and executor functions."""
    bundle = bundle_path(bundle_name)
    require_bundle(bundle)
    script = EXAMPLE_LOAD.sub(lambda m: "ImGuiBundle" if m.group(1) in VARIANTS else f"ImGuiAddons.{m.group(1)}", read(path))
    source = (
        read(HARNESS / "mock_env.luau") + read(HARNESS / "example_env.luau") + addon_prelude(addons)
        + "\nImGuiBundle = (function(...)\n" + read(bundle) + "\nend)()\n"
        + read(HARNESS / "example_prelude.luau") + "\ndo\n" + script + "\nend\n" + read(HARNESS / "example_driver.luau")
    )
    return run_luau(f"example_{path.stem}", source, luau, ["-O2"])


def run_share_pair(first: str, second: str, luau: str) -> tuple[int, str]:
    """Runs tests/harness/share_test.luau with two copies of bundles, as two scripts would load them."""
    for name in (first, second):
        require_bundle(bundle_path(name))
    source = (
        read(HARNESS / "mock_env.luau") + read(HARNESS / "widgets_ui.luau") + addon_prelude(list(ADDONS))
        + f'\nShareBuildA, ShareBuildB = "{first}", "{second}"\n'
        + "ImGuiBundleA = (function(...)\n" + read(bundle_path(first)) + "\nend)()\n"
        + "ImGuiBundleB = (function(...)\n" + read(bundle_path(second)) + "\nend)()\n"
        + read(HARNESS / "share_test.luau")
    )
    return run_luau(f"share_test_{first}_{second}", source, luau, ["-O2"])


def report(label: str, test: str, code: int, output: str, started: float) -> bool:
    lines = output.splitlines()
    passed = code == 0 and any(line.startswith("RESULT 0 ") for line in lines)
    print(f"{'ok  ' if passed else 'FAIL'}  {label:<26} {test} ({time.time() - started:.1f} s)", flush=True)
    if not passed:
        if code != 0:
            shown = [line for line in lines if not line.startswith("JSON:")][-20:]
        else:
            shown = [line for line in lines if line.startswith("FAIL") or "error" in line.lower()] or lines[-10:]
        for line in shown[:20]:
            print(f"      {line[:200]}")
    return passed


def command_test(args) -> int:
    known = {*COMMON_TESTS, *DEBUG_TESTS, *DOCKING_TESTS, "share_test", "examples"}
    known.update(test for addon in ADDONS.values() for test in addon["tests"])
    unknown = sorted(set(args.tests) - known)
    if unknown:
        raise BuildError(f"unknown test: {', '.join(unknown)}")
    luau = find_luau(args.luau)
    names = selected_variants(args.only)
    failures = 0
    for name in names:
        for test in tests_for(name):
            if args.tests and test not in args.tests:
                continue
            started = time.time()
            code, output = run_harness(HARNESS / f"{test}.luau", bundle_path(name), f"_{name}", luau, ["-O2"])
            failures += not report(f"{name}.luau", test, code, output, started)
        for addon_name, addon in ADDONS.items():
            for test in addon["tests"]:
                if args.tests and test not in args.tests:
                    continue
                started = time.time()
                code, output = run_harness(HARNESS / f"{test}.luau", bundle_path(name), f"_{name}", luau, ["-O2"], [addon_name])
                failures += not report(f"{name}.luau + {addon_name}.luau", test, code, output, started)

    if not args.tests or "share_test" in args.tests:
        for first, second in SHARE_PAIRS:
            if first not in names or second not in names:
                continue
            started = time.time()
            code, output = run_share_pair(first, second, luau)
            failures += not report(f"{first}+{second}", "share_test", code, output, started)

    if not args.tests or "examples" in args.tests:
        for example in sorted(EXAMPLES.glob("*.luau")):
            started = time.time()
            loads = [match.group(1) for match in EXAMPLE_LOAD.finditer(read(example))]
            bundles = [load for load in loads if load in VARIANTS]
            label = f"examples/{example.name}"
            if len(bundles) != 1 or any(load not in VARIANTS and load not in ADDONS for load in loads):
                print(f"FAIL  {'?':<26} {label} must load one bundle (and addons) with loadstring(game:HttpGet(.../releases/latest/download/<file>.luau))()")
                failures += 1
                continue
            if bundles[0] not in names:
                continue
            addons = [load for load in loads if load in ADDONS]
            code, output = run_example(example, bundles[0], addons, luau)
            failures += not report(" + ".join(f"{load}.luau" for load in [bundles[0], *addons]), label, code, output, started)

    print(f"{failures} failure(s)")
    return 1 if failures else 0


def command_bench(args) -> int:
    if args.rounds < 1:
        raise BuildError("bench rounds must be positive")
    luau = find_luau(args.luau)
    bundles = [Path(path).resolve() for path in args.bundle] or [bundle_path("imgui_debug")]
    for round_index in range(args.rounds):
        for index, bundle in enumerate(bundles):
            code, output = run_harness(HARNESS / "bench.luau", bundle, f"_bench{index}", luau, [args.luau_opt])
            result = next((line[len("BENCH "):] for line in output.splitlines() if line.startswith("BENCH ")), None)
            if code != 0 or result is None:
                raise BuildError(f"benchmark failed for {relative(bundle)} (see build/test/bench_bench{index}.out.txt)")
            print(f"[round {round_index + 1}] {relative(bundle)}: {result}", flush=True)
    return 0


def command_toolchain(args) -> int:
    require_compilers()
    luau = find_luau(args.luau)
    work = BUILD / "toolchain"
    work.mkdir(parents=True, exist_ok=True)
    pipeline = ROOT / "tests" / "pipeline"
    step("C -> WebAssembly (Emscripten)")
    run([
        sys.executable, em_tool("emcc"), pipeline / "test.c", "-O2", "-sSTANDALONE_WASM", "--no-entry",
        "-sEXPORTED_FUNCTIONS=_malloc,_free", "-o", work / "test.wasm",
    ], env=emscripten_env())
    step("WebAssembly -> Luau (Spider)")
    with open(work / "test.luau", "wb") as output:
        run([spider_binary(), "compile", "-O3", work / "test.wasm"], stdout=output)
    script = work / "test_run.luau"
    script.write_bytes((read(work / "test.luau") + read(pipeline / "footer.luau")).encode("utf-8"))
    step("running with Luau")
    process = subprocess.run([luau, "-O2", str(script)], capture_output=True)
    output = (process.stdout + process.stderr).decode("utf-8", "replace")
    print(output.rstrip())
    passed = process.returncode == 0 and "done: 0 failures" in output
    print("Toolchain works" if passed else "Toolchain check FAILED")
    return 0 if passed else 1


def command_clean(args) -> int:
    for path in (BUILD, DIST):
        if path.exists():
            shutil.rmtree(path)
            print(f"   removed {relative(path)}")
    return 0


# ---------------------------------------------------------------------------------------------------------------- main

def main() -> int:
    if sys.version_info < (3, 9):
        print("Python 3.9 or newer is required", file=sys.stderr)
        return 1
    argv = sys.argv[1:]
    if not argv or argv[0] == "all" or argv[0] in VARIANTS or argv[0] in ADDONS or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["build", *argv]

    parser = argparse.ArgumentParser(prog="build.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="download and prepare every toolchain")
    build = commands.add_parser("build", help="build bundles and addons (the default command)")
    build.add_argument("variants", nargs="*", help=f"what to build: {', '.join([*VARIANTS, *ADDONS])} (default: all)")
    build.add_argument("--opt", default="-Os", help="em++ optimization flags for bundles, e.g. --opt=-O2 for speed (default -Os)")
    build.add_argument("--no-minify", dest="minify", action="store_false", help="keep Spider's names and multiline bundle layout")
    build.add_argument("--no-optimize-directive", dest="optimize_directive", action="store_false", help="leave out --!optimize 2")
    build.add_argument("--date", default=datetime.date.today().isoformat(), help="build date written in the header")
    test = commands.add_parser("test", help="run the headless tests and the examples")
    test.add_argument("tests", nargs="*", help="only these tests, e.g. api_test, or examples for the scripts in examples/")
    test.add_argument("--only", action="append", default=[], help="only this bundle (repeatable)")
    test.add_argument("--luau", help="path to the Luau CLI")
    bench = commands.add_parser("bench", help="measure frame time")
    bench.add_argument("--bundle", action="append", default=[], help="bundle to measure (repeat to compare; default dist/imgui_debug.luau)")
    bench.add_argument("--rounds", type=int, default=2)
    bench.add_argument("--luau-opt", default="-O2", help="Luau optimization level, -O1 or -O2")
    bench.add_argument("--luau", help="path to the Luau CLI")
    toolchain = commands.add_parser("toolchain", help="check Emscripten, Spider and Luau")
    toolchain.add_argument("--luau", help="path to the Luau CLI")
    commands.add_parser("clean", help="delete build/ and dist/")
    args = parser.parse_args(argv)

    handlers = {
        "setup": command_setup, "build": command_build, "test": command_test, "bench": command_bench,
        "toolchain": command_toolchain, "clean": command_clean,
    }
    try:
        if args.command in {"setup", "build", "clean"}:
            with workspace_writer():
                return handlers[args.command](args)
        return handlers[args.command](args)
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
