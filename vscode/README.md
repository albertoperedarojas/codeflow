# Code Flow Visualizer

Explore a codebase in an interactive 3D map inside VS Code. Browse folders, files and classes, inspect relationships, and follow inferred user actions through the code.

The current package targets **Apple silicon Macs**. The bundled scanner reads saved source files locally, skips symbolic links and does not run workspace commands. No account, API key, Python installation or web server is required. C# analysis requires the .NET 10 runtime or SDK.

## Getting started

1. Right-click a folder in Explorer and choose **Code Flow: Visualize Architecture**. Alternatively run **Code Flow: Visualize Folder…** from the Command Palette.
2. Choose **Files** or **Classes & types**. Open **Relationships** to select the connections you want to see.
3. Click a card to inspect it, or double-click to center it. Use **Open source** to jump to the source file.
4. Click **Actions** to explore inferred user actions. Click it again to return to the relationship view.

Drag to rotate, scroll to zoom, and use **Back** and **Forward** to revisit selections. Saving a supported source file refreshes the graph. **Rescan** picks up changes made outside VS Code.

The scanner combines all supported languages found in a folder (Kotlin, Dart, Python, TypeScript/TSX, Swift, C#, C++, and CUDA). Kotlin scanning includes Android and Jetpack Compose source files and skips Gradle build caches and generated folders. Use `--lang` with the command line scanner to scan only one language. Each language is analyzed independently; cross-language calls are not inferred. Runtime is a static inference. The Dart callback walkthrough illustrates a possible path past guards and does not execute the project or establish actual runtime values.

### Large projects

Folders with more than 150 source files open as a folder overview. Click a folder card to enter it, or a file card to open the file. Use **Back** to return. Smaller folders open as relationship graphs. **Browse folders** lets you explore their subfolders, and **Analyze supported files** opens a graph from an overview when the folder is small enough.

The overview counts C, C++ and CUDA files, including headers. A folder graph includes relationships found within that folder. Use `--overview-page 0` to request an overview from the command line, or `--analyze` to explicitly request analysis.

### C++ and CUDA

The scanner reads C/C++ source and headers and CUDA `.cu` and `.cuh` files. It identifies local includes, types, inheritance, type references, constructor calls, method and function calls, and explicit CUDA kernel launches. Use **Symbols** to see functions and kernels alongside classes. CUDA API calls can also mark a file with a GPU role.

Analysis uses source patterns and requires no compiler or CUDA SDK. Macros, templates, overloads, conditional compilation, external libraries and dynamic dispatch can leave links unresolved or ambiguous. CUDA launch macros and generated code may be missing. The scanner does not build or execute the project. Use `--lang cpp` or `--lang cuda` to scan the combined native source group.

Android projects also show the manifest, Gradle configuration, and a collapsed resources card. The manifest links launcher activities to their source classes. Use **Show resources** to expand individual resource files. Folder highlights and pinned folders are included in Back and Forward history.

## Relationships

Select a connection to inspect its source and UML notation. **Uses** and **Used by** filter the connections around a selected card. The scanner infers links from saved source, so dynamic dispatch and external libraries may remain unresolved.

## C# projects

Use the folder containing a single C# project. The bundled Roslyn helper requires the .NET 10 runtime or SDK. It reads .cs and .xaml files, skips bin and obj, and analyzes project-local symbols without building your project. It recognizes inheritance, interface implementations, typed constructor arguments, common generic DI registrations, method calls and declared return types. It does not evaluate project references, external packages, generators or conditional build settings. Unresolved or ambiguous calls can be missing. The Actions view detects supported C# event subscriptions and local UI helper callbacks, plus Dart callback bindings. It does not run handlers. Static traversal may include alternative branches and omit dynamically bound, external or unresolved calls.

### C# action discovery

- ASP.NET Core supports common MapGet, MapPost, MapPut, MapDelete and MapPatch endpoints with constant route templates, chained MapGroup prefixes and numeric HasApiVersion annotations, and HTTP attributes on controllers.
- WPF and MAUI use XAML class names to resolve event handlers. Simple command bindings can resolve through a declared data type or a single explicit data context and a command constructor. The scanner infers CommunityToolkit RelayCommand properties from annotated source methods without running generators. Saving XAML refreshes the graph.
- Console projects support top-level statements, static Main, local function calls and common System.CommandLine callback registrations.

Dynamic route registration, generated commands, complex binding expressions, middleware and framework internals may be missing. The scanner combines source files without selecting a target platform.

## Actions

Choose **Actions** and select an action by name. Search by name or source file to narrow the list. Choose an outcome or implementation path when available. Expand **Checks** to inspect the inferred conditions or wiring evidence. Click **Actions** again to return to the graph.

Flutter traces can follow a constructor-injected interface into a concrete implementation when the wiring is identifiable. Multiple implementations are offered as separate possible paths. Supported Supabase calls show table names and operations found in source. No code or database requests are executed by the walkthrough.

The scanner explores nested and sequential conditions, short-circuit expressions, switches and project-local methods. It tracks simple boolean values across calls and early returns. This is bounded static analysis. It can miss paths or include infeasible combinations. Loops are approximated by one pass, catch bodies are alternatives without an inferred throw site, and some value-only expressions are skipped. It limits each action to 64 paths, about 240 steps per path, 14 nested calls and a work budget. Partial traces and exploration limits appear in playback.

Use **One by one** to follow individual steps or **Play all** to animate a phase together. Traces are partial static explanations and can omit callbacks, branches or external behavior.
