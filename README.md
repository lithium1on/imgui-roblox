<div align="center">

# Dear ImGui for Roblox

The real [Dear ImGui](https://github.com/ocornut/imgui), compiled to Luau for Roblox.<br>
Drawn with Potassium's **DrawingImmediate**, an executor's **Drawing** library, or Roblox UI in **Studio** mode.

**[Download](../../releases/latest)** · **[Wiki](../../wiki)** · **[Getting started](../../wiki/Getting-Started)** · **[API guide](../../wiki/Luau-API-Guide)**

</div>

![Dear ImGui's demo window and a simple overlay running in a Roblox game](docs/images/showcase.gif)

## Our goals

| Values | Meaning |
|---|---|
| **Compatibility** | Runs on Potassium's DrawingImmediate, on any executor with a Drawing library and, as Roblox UI instances, in Studio and anywhere else; detected automatically, with any keyboard layout, with a mouse or a finger. |
| **Stability** | Unmodified Dear ImGui, and every bundle, addon and example goes through the headless tests before a release. |
| **Size** | One file per bundle, with addons loaded separately by the scripts that use them. |
| **Parity** | Dear ImGui's API from Luau under its C++ names, generated from Dear ImGui's own metadata, docking branch included. |
| **Optimization** | The C++ core uses size optimization, and the generated source is minified and runs at Luau optimization level 2. |

## Features

- **Unmodified Dear ImGui**: windows, menus, tabs, tables, trees, plots, color pickers, text input, popups, the demo
  window and the metrics tools. C++ compiled to WebAssembly with Emscripten, translated to Luau with
  [Spider](https://github.com/SovereignSatellite/Spider).
- **The ImGui API from Luau**: bindings generated from [dear_bindings](https://github.com/dearimgui/dear_bindings)
  metadata, named like the C++ API. Out parameters come back as return values; draw lists, style and IO are handles.
- **Three render modes, detected automatically**: DrawingImmediate (Potassium), the Drawing library (other executors) and
  **Studio**, which draws with Roblox UI instances (`Frame`, `TextLabel`, `UICorner`, `UIGradient`) in a `ScreenGui`.
  `Auto` selects Studio when the Drawing libraries are unavailable. Set `ImGui.Studio.Parent` before or after `Init`.
- **Real input**: mouse, wheel, keyboard layouts (AZERTY, AltGr, accents), Ctrl+V paste. Clicks and keys don't reach
  the game while you use a window.
- **Touch, in every render mode**: a finger is the mouse (hover, press, drag), two fingers scroll, holding one still is a
  right click, and the on-screen keyboard types, deletes and confirms. A touch that lands on a window never reaches the
  game's camera or thumbstick. Options: `TouchLongPress` (seconds, or `false`), `TouchScrollSpeed`, `TouchKeyboard`, `TouchOffset`.
- **Text measured with the executor's own fonts**, checked against drawn text at runtime so wrapping stays inside windows.
- **Docking**: `docking.luau` is built from Dear ImGui's docking branch, so windows dock into each other and into
  dockspaces.
- **Several scripts, one UI**: scripts using the same render mode can share a Dear ImGui context, so their windows
  stack, take focus and dock together, while each script keeps its own theme and font. `Share = false` opts out.
- **Addons**: extra C++ widgets in their own files, linked into whichever bundle is running with
  `ImGui.Init({ Addons = ... })`:
  - **IDE**: [ImGuiColorTextEdit](https://github.com/goossens/ImGuiColorTextEdit) as `ImGui.TextEditor`, with syntax
    highlighting (Luau, Lua, C/C++, Python, JSON, Markdown, SQL and more), undo/redo, find and replace and multiple cursors;
  - **ImPlot**: [ImPlot](https://github.com/epezent/implot) as `ImGui.ImPlot`, interactive line, bar, scatter, shaded,
    heatmap, histogram and pie plots with zoom, legends and drag tools;
  - **ImGuizmo**: [ImGuizmo](https://github.com/CedricGuillemet/ImGuizmo) as `ImGui.ImGuizmo`, move, rotate and scale
    handles drawn over the game, with `ManipulateCFrame` for parts;
  - **ImNodes**: [imnodes](https://github.com/Nelarius/imnodes) as `ImGui.ImNodes`, a node editor with pins, links and a minimap;
  - **Markdown**: [imgui_markdown](https://github.com/enkisoftware/imgui_markdown) as `ImGui.Markdown(text)`;
  - **Notify**: [ImGuiNotify](https://github.com/TyomaVader/ImGuiNotify) toasts with `ImGui.InsertNotification`.
- **Debug bundles** add the demo window and debug tools.

## Quick start

Load the latest release straight from GitHub:

```lua
local ImGui = loadstring(game:HttpGet("https://github.com/lithium1on/imgui-roblox/releases/latest/download/imgui.luau"))()
ImGui.Init({ Font = "Monospace", FontSize = 14 }) -- Automatically selects a renderer

local speed = 16
ImGui.OnFrame(function()
	if ImGui.Begin("Hello") then
		ImGui.Text("Dear ImGui %s", ImGui.GetVersion())
		if ImGui.Button("Click me") then
			print("clicked")
		end
		local _
		_, speed = ImGui.SliderFloat("WalkSpeed", speed, 0, 100)
	end
	ImGui.End()
end)
```

### Roblox Studio

Select `ReplicatedStorage` in Explorer, then use **File → Import Roblox Model** and select
[ImGui.rbxm](../../releases/latest/download/ImGui.rbxm). The imported `ImGui` ModuleScript provides `GetBuild` and
`GetAddon`. Available builds are `ImGui`, `ImGuiDebug`, `Docking`, and `DockingDebug`.
Available addons are `IDE`, `ImPlot`, `ImGuizmo`, `ImNodes`, `Markdown`, and `Notify`.

Put this in a `LocalScript` under `StarterPlayerScripts` and press Play.

```lua
local ImGuiModule = require(game:GetService("ReplicatedStorage"):WaitForChild("ImGui"))
local ImGui = ImGuiModule:GetBuild("ImGui")
local IDE = ImGuiModule:GetAddon("IDE")
ImGui.Init({ RenderMode = "Studio", Font = "Monospace", FontSize = 14, Addons = IDE })

local editor = ImGui.TextEditor.new()
editor:SetLanguage("Luau")
ImGui.OnFrame(function()
	if ImGui.Begin("Editor") then
		editor:Render("##code")
	end
	ImGui.End()
end)
```

Existing scripts that call `require(ReplicatedStorage.ImGui).Init(...)` still use `DockingDebug`.

### IDE addon

With the IDE addon:

```lua
local IDE = loadstring(game:HttpGet("https://github.com/lithium1on/imgui-roblox/releases/latest/download/ide.luau"))()
local ImGui = loadstring(game:HttpGet("https://github.com/lithium1on/imgui-roblox/releases/latest/download/imgui.luau"))()
ImGui.Init({ Font = "Monospace", FontSize = 14, Addons = IDE })

local editor = ImGui.TextEditor.new()
editor:SetLanguage("Luau")
ImGui.OnFrame(function()
	if ImGui.Begin("Editor") then
		editor:Render("##code")
	end
	ImGui.End()
end)
```

More in the wiki: [Getting started](../../wiki/Getting-Started) · [Init options & render modes](../../wiki/Init-Options-and-Render-Modes) ·
[Luau API guide](../../wiki/Luau-API-Guide) · Addons: [IDE](../../wiki/IDE-Addon), [ImPlot](../../wiki/ImPlot-Addon),
[ImGuizmo](../../wiki/ImGuizmo-Addon), [ImNodes](../../wiki/ImNodes-Addon), [Markdown](../../wiki/Markdown-Addon),
[Notify](../../wiki/Notify-Addon) · [Building & internals](../../wiki/Building-and-Internals).

## Examples

| Script | Shows |
|---|---|
| [`hello_world.luau`](examples/hello_world.luau) | the smallest script: one window |
| [`widgets.luau`](examples/widgets.luau) | buttons, sliders, inputs, combos, lists, trees, tabs and plots |
| [`custom_theme.luau`](examples/custom_theme.luau) | a fully custom theme with a theme switcher, a title font and one-off style overrides |
| [`docking_layout.luau`](examples/docking_layout.luau) | panels that dock into each other, with a main menu bar (`docking.luau`) |
| [`overlay.luau`](examples/overlay.luau) | a click-through stats overlay with a frame time graph, and a crosshair |
| [`settings_persistence.luau`](examples/settings_persistence.luau) | settings and window layout saved between runs, a close button that shuts everything down |
| [`player_list.luau`](examples/player_list.luau) | a searchable table of the players in the server with a right-click menu |
| [`console.luau`](examples/console.luau) | a colored, filterable log with a command line |
| [`text_editor.luau`](examples/text_editor.luau) | a Luau script editor with syntax highlighting, find and replace and a Run button (`ide.luau`) |
| [`plots.luau`](examples/plots.luau) | a scrolling frame time graph with a draggable limit line, bars and a pie chart (`implot.luau`) |
| [`gizmo.luau`](examples/gizmo.luau) | move, rotate and scale a part with handles drawn over the game, with snapping (`imguizmo.luau`) |
| [`node_graph.luau`](examples/node_graph.luau) | a calculator graph: number nodes linked into an add node, and a minimap (`imnodes.luau`) |
| [`markdown_help.luau`](examples/markdown_help.luau) | a help window written in Markdown, with links copied on click (`markdown.luau`) |
| [`notifications.luau`](examples/notifications.luau) | a toast for each type and one with an Undo button (`notify.luau`) |
| [`potassium_demo.luau`](examples/potassium_demo.luau) | the demo window next to a panel of widgets and a draw list (`imgui_debug.luau`) |

`python build.py test` runs every example, so they keep working with each release.

## Downloads

| File | Size | Description |
|---|---|---|
| `ImGui.rbxm` | 7.21 MB | Importable Roblox Studio model with all four builds and six addons |
| `imgui.luau` | 2.85 MB | Dear ImGui widgets |
| `imgui_debug.luau` | 3.99 MB | Widgets, demo window and debug tools |
| `docking.luau` | 3.28 MB | Dear ImGui's docking branch |
| `docking_debug.luau` | 4.49 MB | Docking, demo window and debug tools |
| `ide.luau` | 1.69 MB | `ImGui.TextEditor`, a code editor |
| `implot.luau` | 2.60 MB | `ImGui.ImPlot`, interactive plots |
| `imguizmo.luau` | 0.51 MB | `ImGui.ImGuizmo`, 3D handles |
| `imnodes.luau` | 0.27 MB | `ImGui.ImNodes`, a node editor |
| `markdown.luau` | 0.06 MB | `ImGui.Markdown` |
| `notify.luau` | 0.07 MB | Toast notifications |

Every file loads the same way; change the name at the end of the URL, e.g. `https://github.com/lithium1on/imgui-roblox/releases/latest/download/docking.luau`.

## Building from source

Needs Python 3.9+ and, for the first setup, [Rust](https://rustup.rs) (Spider is compiled from source). Works on Windows,
macOS and Linux (use `python3` where `python` is missing):

```bash
python build.py setup   # downloads Dear ImGui, dear_bindings, the addons' libraries, Emscripten, Spider (compiled with cargo) and Luau
python build.py         # builds the four bundles and the six addons into dist/
python build.py test    # runs the headless tests against every bundle
```

The core bundles use Emscripten's `-Os` by default. Use `python build.py --opt=-O2` to favor runtime speed or
`python build.py --opt=-Oz` for the smallest output. The default build compacts the code below the bundle header onto
one line. Use `python build.py --no-minify` to keep Spider's names and the multiline layout for debugging.

Each addon download supports both the master and docking cores. The default build stores identical translated
code once, with branch-specific imports, layouts, and state selected when the addon loads.

`python build.py --help` lists the other commands. For example, `python build.py docking` builds just the docking bundle.
See [Building & internals](../../wiki/Building-and-Internals) for setup and troubleshooting.

### Updating dependencies

Change `IMGUI_VERSION` near the top of [`build.py`](build.py) and set `DEAR_BINDINGS_VERSION` to the matching metadata
release for both the main and docking builds. The usual tag names are derived from those two pins. Use `DOCKING_OVERRIDES`
if upstream publishes a docking commit or binding asset under a different name. The same pin supplies the bundle headers
and the runtime and addon version checks.

Run `python build.py setup`, `python build.py` and `python build.py test`. Setup downloads missing pins into versioned
directories, so version changes work with an existing checkout and downloaded toolchains are reused. The other toolchain
and addon pins are in the same section of `build.py`.

The build reuses generated bindings, native modules, translations, and bundles while their inputs match. Luau runtime
and renderer edits only rebuild the bundle files. Run `python build.py clean` to rebuild all generated files.

## Repository layout

| Path | |
|---|---|
| `build.py` | setup, build, test and benchmark |
| `src/` | C++ backend: font loader, input, draw data export, libc routed to Luau; `src/addons/`: C++ exports of addons |
| `luau/` | runtime (`ImGui.Init`, sharing between scripts, addon linking, input, WebAssembly imports), renderer, and `luau/addons/` |
| `tools/` | bindings generator, Spider output optimizer and minifier, bundlers |
| `tests/harness/` | headless tests run with the Luau CLI against mock executor libraries |
| `examples/` | example scripts |

## License

[MIT](LICENSE) for this project. The bundles include Dear ImGui (MIT) and Spider's runtime helpers (MPL-2.0); the addons
include ImGuiColorTextEdit, ImPlot, ImGuizmo, imnodes and ImGuiNotify (MIT) and imgui_markdown (zlib): see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
